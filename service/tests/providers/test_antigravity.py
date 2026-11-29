import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from tokengrill.core.errors import ServiceError
from tokengrill.core.types import ProviderInstance, RefreshSource, SourceResult, empty_snapshot
from tokengrill.net.http import HttpClient
from tokengrill.providers.antigravity import auth as auth_module
from tokengrill.providers.antigravity import keyring_auth
from tokengrill.providers.antigravity.auth import (
    antigravity_credential_status,
    resolve_antigravity_auth,
)
from tokengrill.providers.antigravity.collector import AntigravityCollector
from tokengrill.providers.antigravity.endpoints import (
    FETCH_AVAILABLE_MODELS_URL,
    GOOGLE_OAUTH_TOKEN_URL,
    LOAD_CODE_ASSIST_URL,
    RETRIEVE_USER_QUOTA_SUMMARY_URL,
)
from tokengrill.providers.antigravity.keyring_payload import (
    AGY_KEYRING_ATTRIBUTES,
    AGY_KEYRING_SCHEMA,
    parse_agy_keyring_payload,
)
from tokengrill.providers.antigravity.normalize import (
    antigravity_plan,
    extract_quota_summary_buckets,
    needs_model_list,
    normalize_quota_summary,
)
from tokengrill.providers.base import CollectorContext
from tokengrill.providers.registry import create_collectors
from tokengrill.storage.aggregate import AggregateStore
from tokengrill.storage.balances import BalanceStore
from tokengrill.storage.checkpoints import CheckpointStore

# --- antigravity.test.mjs


def _ms(text: str) -> int:
    from datetime import datetime

    return int(datetime.fromisoformat(text).timestamp() * 1000)


def test_request_endpoints_point_to_the_google_cloud_code_apis() -> None:
    assert GOOGLE_OAUTH_TOKEN_URL == "https://oauth2.googleapis.com/token"
    assert LOAD_CODE_ASSIST_URL == "https://daily-cloudcode-pa.googleapis.com/v1internal:loadCodeAssist"
    assert (
        RETRIEVE_USER_QUOTA_SUMMARY_URL
        == "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary"
    )
    assert FETCH_AVAILABLE_MODELS_URL == "https://daily-cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels"


def test_plan_comes_from_the_current_tier_only() -> None:
    assert antigravity_plan({"currentTier": {"id": "standard-tier", "name": "Antigravity Pro"}}) == "Antigravity Pro"
    assert antigravity_plan({"allowedTiers": [], "ineligibleTiers": []}) is None
    assert antigravity_plan(None) is None


def test_cli_keyring_entry_is_addressed_by_the_go_keyring_attribute_pair() -> None:
    assert AGY_KEYRING_ATTRIBUTES == {"service": "gemini", "username": "antigravity"}
    assert AGY_KEYRING_SCHEMA == "org.freedesktop.Secret.Generic"


def test_cli_keyring_payload_parses_the_agy_token_envelope() -> None:
    payload = json.dumps(
        {
            "token": {
                "access_token": "ya29.access-token-value",
                "token_type": "Bearer",
                "refresh_token": "1//refresh-token-value",
                "expiry": "2026-09-14T21:49:50.679262266+05:30",
            },
            "auth_method": "consumer",
            "id_token": "eyJhbGciOi.payload.signature",
        }
    )
    assert parse_agy_keyring_payload(payload) == {
        "accessToken": "ya29.access-token-value",
        "refreshToken": "1//refresh-token-value",
        "expiresAt": _ms("2026-09-14T16:19:50.679+00:00"),
        "authMethod": "consumer",
    }


def test_cli_keyring_payload_rejects_unusable_entries() -> None:
    assert parse_agy_keyring_payload("not json") is None
    assert parse_agy_keyring_payload("[]") is None
    assert parse_agy_keyring_payload("{}") is None
    assert parse_agy_keyring_payload(json.dumps({"token": {}})) is None
    assert parse_agy_keyring_payload(json.dumps({"token": {"refresh_token": "only-refresh"}})) is None

    no_expiry = parse_agy_keyring_payload(
        json.dumps({"token": {"access_token": "token-value", "expiry": "not-a-date"}})
    )
    assert no_expiry is not None
    assert no_expiry["expiresAt"] is None
    assert no_expiry["refreshToken"] is None


QUOTA_SUMMARY_PAYLOAD: dict[str, Any] = {
    "groups": [
        {
            "displayName": "Gemini Models",
            "description": "Models within this group: Gemini Flash, Gemini Pro",
            "buckets": [
                {
                    "bucketId": "gemini-weekly",
                    "displayName": "Weekly Limit Remaining",
                    "window": "weekly",
                    "resetTime": "2026-09-14T16:17:29Z",
                    "remainingFraction": 0.64553386,
                },
                {
                    "bucketId": "gemini-5h",
                    "displayName": "Five Hour Limit Remaining",
                    "window": "5h",
                    "resetTime": "2026-09-14T20:42:38Z",
                    "remainingFraction": 0.9877525,
                },
            ],
        },
        {
            "displayName": "Claude and GPT models",
            "buckets": [
                {
                    "bucketId": "3p-weekly",
                    "displayName": "Weekly Limit Remaining",
                    "window": "weekly",
                    "resetTime": "2026-09-21T16:05:39Z",
                    "remainingFraction": 1,
                },
                {
                    "bucketId": "3p-5h",
                    "displayName": "Five Hour Limit Remaining",
                    "window": "5h",
                    "resetTime": "2026-09-14T21:05:39Z",
                    "remainingFraction": 1,
                },
            ],
        },
    ]
}


def test_quota_summary_flattens_every_group_bucket() -> None:
    buckets = extract_quota_summary_buckets(QUOTA_SUMMARY_PAYLOAD)
    assert len(buckets) == 4
    assert buckets[0] == {
        "canonicalWindow": "weekly",
        "remainingFraction": 0.64553386,
        "resetAt": _ms("2026-09-14T16:17:29+00:00"),
    }
    assert buckets[3]["canonicalWindow"] == "five-hour"


def test_quota_summary_reports_one_overall_window_per_canonical_window() -> None:
    windows = normalize_quota_summary(QUOTA_SUMMARY_PAYLOAD)
    assert len(windows) == 2

    five_hour = next(w for w in windows if w["canonicalWindow"] == "five-hour")
    assert five_hour["id"] == "five-hour"
    assert five_hour["label"] == "Five-hour"
    assert five_hour["percent"] is not None
    assert round(five_hour["percent"] * 10000) / 100 == 1.22
    assert five_hour["resetAt"] == _ms("2026-09-14T20:42:38+00:00")
    assert five_hour["durationSeconds"] == 5 * 3600

    weekly = next(w for w in windows if w["canonicalWindow"] == "weekly")
    assert weekly["label"] == "Weekly"
    assert weekly["percent"] is not None
    assert round(weekly["percent"] * 100) == 35
    assert weekly["resetAt"] == _ms("2026-09-14T16:17:29+00:00")
    assert weekly["durationSeconds"] == 7 * 86400
    assert weekly["used"] is None
    assert weekly["limit"] is None
    assert weekly["unit"] is None
    assert weekly["pace"] is None


def test_quota_summary_breaks_remaining_fraction_ties_on_the_earliest_reset() -> None:
    payload = {
        "groups": [
            {"buckets": [{"window": "weekly", "resetTime": "2026-09-20T00:00:00Z", "remainingFraction": 1}]},
            {"buckets": [{"window": "weekly", "resetTime": "2026-09-18T00:00:00Z", "remainingFraction": 1}]},
        ]
    }
    windows = normalize_quota_summary(payload)
    assert len(windows) == 1
    assert windows[0]["resetAt"] == _ms("2026-09-18T00:00:00+00:00")


def test_quota_summary_ignores_unknown_windows_and_malformed_payloads() -> None:
    assert extract_quota_summary_buckets(None) == []
    assert extract_quota_summary_buckets({"groups": "nope"}) == []
    assert (
        extract_quota_summary_buckets({"groups": [{"buckets": [{"window": "hourly", "remainingFraction": 1}]}]}) == []
    )
    assert (
        extract_quota_summary_buckets({"groups": [{"buckets": [{"window": "weekly", "remainingFraction": "high"}]}]})
        == []
    )
    assert normalize_quota_summary(None) == []


# --- auth and collector

FUTURE_MS = int(time.time() * 1000) + 3_600_000
PAST_MS = int(time.time() * 1000) - 3_600_000


def make_instance(home: Path, live: bool = True, renew: bool = False) -> ProviderInstance:
    return {
        "schemaVersion": 2,
        "id": "acct",
        "kind": "antigravity",
        "app": "antigravity-cli",  # type: ignore[typeddict-item]
        "displayName": "x",
        "accent": "teal",
        "enabled": True,
        "sortOrder": 0,
        "accountHome": str(home),
        "authFileOverride": None,
        "sessionsDirectoryOverride": None,
        "liveUsageEnabled": live,
        "localHistoryEnabled": False,
        "topBar": {"automatic": True, "limits": []},
        "lowBalance": None,
        "showPace": True,
        "renewSignIn": renew,
    }


def write_auth(home: Path, name: str = "acp_token.json", **fields: Any) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / name).write_text(json.dumps(fields))


def fake_keyring(
    monkeypatch: pytest.MonkeyPatch, result: str | ServiceError | None
) -> list[tuple[str, dict[str, str], str]]:
    calls: list[tuple[str, dict[str, str], str]] = []

    async def lookup(schema: str, attributes: dict[str, str], unavailable_id: str) -> str | None:
        calls.append((schema, attributes, unavailable_id))
        if isinstance(result, ServiceError):
            raise result
        return result

    monkeypatch.setattr(keyring_auth, "lookup_secret", lookup)
    return calls


def keyring_payload(access: str = "agy-access", expires_ms: int = FUTURE_MS, refresh: str = "agy-refresh") -> str:
    from datetime import UTC, datetime

    expiry = datetime.fromtimestamp(expires_ms / 1000, UTC).isoformat()
    return json.dumps({"token": {"access_token": access, "refresh_token": refresh, "expiry": expiry}})


@pytest.fixture(autouse=True)
def _no_real_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_keyring(monkeypatch, None)


class Recorder:
    def __init__(self) -> None:
        self.sources: list[tuple[RefreshSource, SourceResult]] = []


def make_ctx(tmp_path: Path, transport: httpx.MockTransport, recorder: Recorder | None = None) -> CollectorContext:
    rec = recorder or Recorder()
    return CollectorContext(
        http=HttpClient(transport=transport),
        pricing={},
        aggregates=AggregateStore(tmp_path / "agg.json"),
        checkpoints=CheckpointStore(tmp_path / "cp.json"),
        balances=BalanceStore(tmp_path / "balances.json"),
        on_source=lambda source, result: rec.sources.append((source, result)),
    )


def quota_handler(seen: list[httpx.Request], refresh_status: int = 200) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url)
        if url == GOOGLE_OAUTH_TOKEN_URL:
            if refresh_status != 200:
                return httpx.Response(refresh_status, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "refreshed", "expires_in": 3600})
        if url == LOAD_CODE_ASSIST_URL:
            return httpx.Response(200, json={"currentTier": {"name": "Antigravity Pro"}})
        assert url == RETRIEVE_USER_QUOTA_SUMMARY_URL
        return httpx.Response(200, json=QUOTA_SUMMARY_PAYLOAD)

    return handler


async def test_a_fresh_file_token_collects_windows_and_plan(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="file-access", expiry_date=FUTURE_MS)
    seen: list[httpx.Request] = []
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(quota_handler(seen)))
    )
    assert snap["state"] == "ready"
    assert snap["plan"] == "Antigravity Pro"
    assert [w["id"] for w in snap["windows"]] == ["weekly", "five-hour"]
    assert {str(r.url) for r in seen} == {LOAD_CODE_ASSIST_URL, RETRIEVE_USER_QUOTA_SUMMARY_URL}
    assert all(r.headers["authorization"] == "Bearer file-access" for r in seen)
    assert all(r.method == "POST" and json.loads(r.content) == {} for r in seen)


async def test_live_usage_disabled_reads_nothing(tmp_path: Path) -> None:
    snapshot = empty_snapshot("acct")
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none", live=False),
        snapshot,
        make_ctx(tmp_path, httpx.MockTransport(lambda r: httpx.Response(500))),
    )
    assert snap is snapshot


async def test_an_expired_refreshable_file_token_refreshes_in_memory_and_is_reused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(
        home, access_token="old", expiry_date=PAST_MS, refresh_token="r1", client_id="cid", client_secret="csecret"
    )
    before = (home / "acp_token.json").read_text()
    seen: list[httpx.Request] = []
    collector = AntigravityCollector()
    ctx = make_ctx(tmp_path, httpx.MockTransport(quota_handler(seen)))
    first = await collector.collect(make_instance(home), empty_snapshot("acct"), ctx)
    second = await collector.collect(make_instance(home), empty_snapshot("acct"), ctx)
    assert first["state"] == second["state"] == "ready"
    refreshes = [r for r in seen if str(r.url) == GOOGLE_OAUTH_TOKEN_URL]
    assert len(refreshes) == 1
    assert json.loads(refreshes[0].content) == {
        "client_id": "cid",
        "client_secret": "csecret",
        "refresh_token": "r1",
        "grant_type": "refresh_token",
    }
    assert refreshes[0].headers["content-type"] == "application/json"
    assert all(r.headers["authorization"] == "Bearer refreshed" for r in seen if str(r.url) != GOOGLE_OAUTH_TOKEN_URL)
    assert (home / "acp_token.json").read_text() == before


async def test_a_refreshed_token_is_not_reused_for_another_refresh_token(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="old", expiry_date=PAST_MS, refresh_token="r1", client_id="c", client_secret="s")
    seen: list[httpx.Request] = []
    collector = AntigravityCollector()
    ctx = make_ctx(tmp_path, httpx.MockTransport(quota_handler(seen)))
    await collector.collect(make_instance(home), empty_snapshot("acct"), ctx)
    write_auth(home, access_token="old", expiry_date=PAST_MS, refresh_token="r2", client_id="c", client_secret="s")
    await collector.collect(make_instance(home), empty_snapshot("acct"), ctx)
    assert len([r for r in seen if str(r.url) == GOOGLE_OAUTH_TOKEN_URL]) == 2


async def test_a_rejected_refresh_is_an_expired_sign_in(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="old", expiry_date=PAST_MS, refresh_token="r1", client_id="c", client_secret="s")
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(quota_handler([], 400)))
    )
    assert snap["errorInfo"] is not None
    assert (snap["errorInfo"]["code"], snap["errorInfo"]["messageId"]) == ("auth-expired", "antigravity.auth-expired")


async def test_an_offline_refresh_stays_transient(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="old", expiry_date=PAST_MS, refresh_token="r1", client_id="c", client_secret="s")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(handler))
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["code"] == "offline"


async def test_an_expired_file_token_without_a_client_is_expired(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="old", expiry_date=PAST_MS)
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(quota_handler([])))
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.auth-expired"


async def test_the_agy_keyring_token_is_used_when_there_is_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_keyring(monkeypatch, keyring_payload())
    seen: list[httpx.Request] = []
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none"),
        empty_snapshot("acct"),
        make_ctx(tmp_path, httpx.MockTransport(quota_handler(seen))),
    )
    assert snap["state"] == "ready"
    assert all(r.headers["authorization"] == "Bearer agy-access" for r in seen)
    assert calls == [
        (
            "org.freedesktop.Secret.Generic",
            {"service": "gemini", "username": "antigravity"},
            "antigravity.keyring-unavailable",
        )
    ]


async def test_an_expired_keyring_token_is_never_refreshed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_keyring(monkeypatch, keyring_payload(expires_ms=PAST_MS))
    seen: list[httpx.Request] = []
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none"),
        empty_snapshot("acct"),
        make_ctx(tmp_path, httpx.MockTransport(quota_handler(seen))),
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.agy-expired"
    assert seen == []


async def test_an_unreadable_keyring_payload_is_auth_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_keyring(monkeypatch, "not json")
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none"),
        empty_snapshot("acct"),
        make_ctx(tmp_path, httpx.MockTransport(quota_handler([]))),
    )
    assert snap["errorInfo"] is not None
    assert (snap["errorInfo"]["code"], snap["errorInfo"]["messageId"]) == (
        "auth-invalid",
        "antigravity.keyring-unreadable",
    )


async def test_a_broken_keyring_explains_more_than_the_missing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_keyring(monkeypatch, ServiceError("dependency", "antigravity.keyring-unavailable"))
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none"),
        empty_snapshot("acct"),
        make_ctx(tmp_path, httpx.MockTransport(quota_handler([]))),
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.keyring-unavailable"


async def test_nothing_anywhere_is_not_signed_in(tmp_path: Path) -> None:
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none"),
        empty_snapshot("acct"),
        make_ctx(tmp_path, httpx.MockTransport(quota_handler([]))),
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.auth-missing"


async def test_a_file_with_neither_token_is_not_signed_in(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, client_id="c")
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(quota_handler([])))
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.auth-missing"


async def test_the_first_existing_candidate_file_wins(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, "oauth_creds.json", access_token="second", expiry_date=FUTURE_MS)
    write_auth(home, "credentials.json", access_token="third", expiry_date=FUTURE_MS)
    auth = await resolve_antigravity_auth(make_instance(home))
    assert auth.access_token == "second"
    assert auth.source == "file"


async def test_a_live_keyring_token_replaces_a_stale_unrefreshable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="stale", expiry_date=PAST_MS)
    fake_keyring(monkeypatch, keyring_payload())
    auth = await resolve_antigravity_auth(make_instance(home))
    assert (auth.source, auth.access_token) == ("keyring", "agy-access")


async def test_a_refreshable_file_wins_over_the_keyring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="stale", expiry_date=PAST_MS, refresh_token="r", client_id="c", client_secret="s")
    calls = fake_keyring(monkeypatch, keyring_payload())
    auth = await resolve_antigravity_auth(make_instance(home))
    assert auth.source == "file"
    assert calls == []


async def test_a_response_without_usage_is_a_shape_error(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(handler))
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["code"] == "response-shape"


async def test_a_failing_plan_call_does_not_hide_the_limits(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == LOAD_CODE_ASSIST_URL:
            return httpx.Response(500, json={})
        return httpx.Response(200, json=QUOTA_SUMMARY_PAYLOAD)

    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(handler))
    )
    assert snap["state"] == "ready"
    assert snap["plan"] is None


async def test_a_rejected_token_on_the_plan_call_is_an_error(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == LOAD_CODE_ASSIST_URL:
            return httpx.Response(401, json={})
        return httpx.Response(200, json=QUOTA_SUMMARY_PAYLOAD)

    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(handler))
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["code"] == "auth-invalid"


async def test_credential_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    assert await antigravity_credential_status(make_instance(home)) == "login-required"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)
    assert await antigravity_credential_status(make_instance(home)) == "authenticated"
    write_auth(home, access_token="a", expiry_date=PAST_MS, refresh_token="r", client_id="c", client_secret="s")
    assert await antigravity_credential_status(make_instance(home)) == "expired-refreshable"
    write_auth(home, access_token="a", expiry_date=PAST_MS)
    assert await antigravity_credential_status(make_instance(home)) == "login-required"
    fake_keyring(monkeypatch, json.dumps({"token": {"access_token": "k"}}))
    (home / "acp_token.json").unlink()
    assert await antigravity_credential_status(make_instance(home)) == "expired-external"
    fake_keyring(monkeypatch, ServiceError("dependency", "antigravity.keyring-unavailable"))
    assert await antigravity_credential_status(make_instance(home)) == "dependency-missing"


def test_the_registry_creates_an_antigravity_collector() -> None:
    assert isinstance(create_collectors()["antigravity"], AntigravityCollector)


def test_module_exports_are_wired() -> None:
    assert auth_module.TOKEN_SKEW_MS == 60 * 1000


# The shape of a real retrieveUserQuotaSummary response that has one "All Models" group with model
# buckets and no `window` (key names as observed; the values are synthetic).
MODEL_BUCKETS = {
    "description": "View your available model quota.",
    "groups": [
        {
            "displayName": "All Models",
            "description": "Each pool has a per-week and a per-5-hour cap; this shows the one closest to being reached.",
            "buckets": [
                {
                    "bucketId": "claude-sonnet-4-6",
                    "displayName": "Claude Sonnet 4.6 (Thinking)",
                    "resetTime": "2030-01-07T03:00:00Z",
                    "description": "Quota resets in 6 days, 3 hours.",
                    "remainingFraction": 0,
                },
                {
                    "bucketId": "gpt-oss-120b-medium",
                    "displayName": "GPT-OSS 120B (Medium)",
                    "resetTime": "2030-01-01T04:00:00Z",
                    "description": "Quota resets in 4 hours.",
                    "remainingFraction": 0.75,
                },
            ],
        }
    ],
}


def test_model_buckets_without_a_window_are_limits_of_their_own_with_no_pace() -> None:
    windows = normalize_quota_summary(MODEL_BUCKETS)
    assert [(w["id"], w["label"], w["canonicalWindow"], w["percent"], w["durationSeconds"]) for w in windows] == [
        ("model:claude-sonnet-4-6", "Claude Sonnet 4.6 (Thinking)", "other", 1, None),
        ("model:gpt-oss-120b-medium", "GPT-OSS 120B (Medium)", "other", 0.25, None),
    ]
    assert windows[0]["resetAt"] == 1_893_985_200_000


# The shape of a real fetchAvailableModels response (key names as observed; the values are synthetic). A
# used-up model has no remainingFraction, only its reset time.
MODEL_LIST = {
    "models": {
        "gemini-tiered": {
            "displayName": "Gemini Tiered",
            "quotaInfo": {"remainingFraction": 0.6, "resetTime": "2030-01-01T05:00:00Z"},
        },
        "gemini-lite": {
            "displayName": "Gemini Lite",
            "quotaInfo": {"remainingFraction": 0.4, "resetTime": "2030-01-01T02:00:00Z"},
        },
        "gemini-pro": {"displayName": "Gemini Pro Model", "quotaInfo": {"resetTime": "2030-01-02T00:00:00Z"}},
        "claude-sonnet-4-6": {"quotaInfo": {"resetTime": "2030-01-07T03:00:00Z"}},
        "chat_1": {"quotaInfo": {"remainingFraction": 1}},
    },
    "tieredModelIds": {"flashLite": ["gemini-lite"], "flash": ["gemini-tiered"], "pro": ["gemini-pro"]},
}


def test_gemini_pools_that_the_summary_leaves_out_come_from_the_model_list() -> None:
    windows = normalize_quota_summary(MODEL_BUCKETS, MODEL_LIST)
    assert [(w["id"], w["label"], w["canonicalWindow"], w["percent"], w["durationSeconds"]) for w in windows] == [
        ("model:claude-sonnet-4-6", "Claude Sonnet 4.6 (Thinking)", "other", 1, None),
        ("model:gpt-oss-120b-medium", "GPT-OSS 120B (Medium)", "other", 0.25, None),
        # A model without a fraction is used up.
        ("pool:gemini-pro", "Gemini Pro", "other", 1, None),
        # Flash Lite is a Flash tier: the tightest model of both counts.
        ("pool:gemini-flash", "Gemini Flash", "other", 0.6, None),
    ]
    assert windows[3]["resetAt"] == 1_893_463_200_000


def test_a_pool_whose_model_the_summary_lists_gets_no_second_limit() -> None:
    summary = json.loads(json.dumps(MODEL_BUCKETS))
    summary["groups"][0]["buckets"].append(
        {"bucketId": "gemini-pro", "displayName": "Gemini Pro Model", "remainingFraction": 0.5}
    )
    ids = [w["id"] for w in normalize_quota_summary(summary, MODEL_LIST)]
    assert ids == ["model:claude-sonnet-4-6", "model:gpt-oss-120b-medium", "model:gemini-pro", "pool:gemini-flash"]


def test_a_pro_tier_that_names_only_flash_models_is_one_gemini_pool() -> None:
    # Seen live: both tiers name one "tiered" Flash model.
    models = json.loads(json.dumps(MODEL_LIST))
    models["tieredModelIds"]["pro"] = ["gemini-tiered"]
    windows = normalize_quota_summary(MODEL_BUCKETS, models)
    assert [(w["id"], w["label"], w["percent"]) for w in windows][2:] == [("pool:gemini", "Gemini", 0.6)]


# The shape of a real summary that has only the Claude and GPT group, while the Gemini models are in use.
THIRD_PARTY_ONLY = {"groups": [QUOTA_SUMMARY_PAYLOAD["groups"][1]]}


def test_a_summary_without_a_gemini_group_gets_the_pools_from_the_model_list() -> None:
    assert needs_model_list(THIRD_PARTY_ONLY)
    windows = normalize_quota_summary(THIRD_PARTY_ONLY, MODEL_LIST)
    assert [w["id"] for w in windows] == ["weekly", "five-hour", "pool:gemini-pro", "pool:gemini-flash"]


def test_a_summary_with_a_gemini_group_needs_no_model_list() -> None:
    assert not needs_model_list(QUOTA_SUMMARY_PAYLOAD)
    assert [w["id"] for w in normalize_quota_summary(QUOTA_SUMMARY_PAYLOAD, MODEL_LIST)] == ["weekly", "five-hour"]


@pytest.mark.parametrize(
    "models",
    [
        None,
        [],
        {},
        {"models": {}},
        {"tieredModelIds": {"pro": ["x"]}, "models": {"x": {}}},
        {"tieredModelIds": {"pro": "x"}, "models": {}},
    ],
)
def test_a_missing_or_malformed_model_list_adds_nothing(models: object) -> None:
    ids = [w["id"] for w in normalize_quota_summary(MODEL_BUCKETS, models)]
    assert ids == ["model:claude-sonnet-4-6", "model:gpt-oss-120b-medium"]


def _model_handler(seen: list[str], models_status: int = 200) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if url == LOAD_CODE_ASSIST_URL:
            return httpx.Response(200, json={"currentTier": {"name": "Antigravity Pro"}})
        if url == FETCH_AVAILABLE_MODELS_URL:
            return httpx.Response(models_status, json=MODEL_LIST if models_status == 200 else {})
        return httpx.Response(200, json=MODEL_BUCKETS)

    return handler


async def test_a_summary_of_model_buckets_also_reads_the_model_list(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)
    seen: list[str] = []
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(_model_handler(seen)))
    )
    assert snap["state"] == "ready"
    assert [w["id"] for w in snap["windows"]][-2:] == ["pool:gemini-pro", "pool:gemini-flash"]
    assert seen.count(FETCH_AVAILABLE_MODELS_URL) == 1


async def test_a_failing_model_list_keeps_the_summary_limits(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(_model_handler([], 404)))
    )
    assert snap["state"] == "ready"
    assert [w["id"] for w in snap["windows"]] == ["model:claude-sonnet-4-6", "model:gpt-oss-120b-medium"]


async def test_a_rejected_token_on_the_model_list_is_an_error(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write_auth(home, access_token="a", expiry_date=FUTURE_MS)
    snap = await AntigravityCollector().collect(
        make_instance(home), empty_snapshot("acct"), make_ctx(tmp_path, httpx.MockTransport(_model_handler([], 401)))
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["code"] == "auth-invalid"


FAKE_AGY = """#!/usr/bin/env python3
import json, os, sys
state = os.environ["FAKE_AGY_STATE"]
with open(state + ".calls", "a") as calls:
    calls.write(json.dumps({"argv": sys.argv[1:], "display": os.environ.get("DISPLAY"),
                            "browser": os.environ.get("BROWSER")}) + "\\n")
for line in sys.stdin:
    request = json.loads(line)
    with open(state + ".calls", "a") as calls:
        calls.write(json.dumps({"method": request["method"], "params": request["params"]}) + "\\n")
    if request["method"] == "authenticate" and os.environ.get("FAKE_AGY_FAIL"):
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32000, "message": "no"}}), flush=True)
        continue
    if request["method"] == "authenticate":
        open(state + ".renewed", "w").close()
    print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {}}), flush=True)
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {}}), flush=True)
"""


def _agy_ctx(tmp_path: Path, seen: list[httpx.Request]) -> CollectorContext:
    return CollectorContext(
        http=HttpClient(transport=httpx.MockTransport(quota_handler(seen))),
        pricing={},
        aggregates=AggregateStore(tmp_path / "agg.json"),
        checkpoints=CheckpointStore(tmp_path / "cp.json"),
        balances=BalanceStore(tmp_path / "balances.json"),
    )


def _install_fake_agy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, auth_method: str = "consumer") -> Path:
    """A fake agy on PATH and a fake keyring whose token agy renews."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    agy = bin_dir / "agy"
    agy.write_text(FAKE_AGY)
    agy.chmod(0o755)
    state = tmp_path / "agy"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_AGY_STATE", str(state))
    monkeypatch.setenv("DISPLAY", ":0")

    async def lookup(schema: str, attributes: dict[str, str], unavailable_id: str) -> str | None:
        expires = FUTURE_MS if (tmp_path / "agy.renewed").exists() else PAST_MS
        payload = json.loads(keyring_payload(access="renewed" if expires == FUTURE_MS else "old", expires_ms=expires))
        payload["auth_method"] = auth_method
        return json.dumps(payload)

    monkeypatch.setattr(keyring_auth, "lookup_secret", lookup)
    return state


def _agy_calls(state: Path) -> list[dict[str, Any]]:
    path = Path(str(state) + ".calls")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def test_agy_renews_an_expired_keyring_sign_in_when_the_user_turned_it_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _install_fake_agy(tmp_path, monkeypatch)
    seen: list[httpx.Request] = []
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none", renew=True), empty_snapshot("acct"), _agy_ctx(tmp_path, seen)
    )
    assert snap["errorInfo"] is None
    calls = _agy_calls(state)
    assert calls[0] == {"argv": ["acp"], "display": None, "browser": "true"}
    assert [call["method"] for call in calls[1:]] == ["initialize", "authenticate"]
    assert calls[2]["params"] == {"methodId": "oauth-personal"}
    assert all(request.headers["authorization"] == "Bearer renewed" for request in seen)


async def test_agy_is_not_started_when_renewal_is_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _install_fake_agy(tmp_path, monkeypatch)
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none"), empty_snapshot("acct"), _agy_ctx(tmp_path, [])
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.agy-expired"
    assert _agy_calls(state) == []


async def test_agy_is_not_started_for_an_unknown_sign_in_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _install_fake_agy(tmp_path, monkeypatch, auth_method="enterprise")
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none", renew=True), empty_snapshot("acct"), _agy_ctx(tmp_path, [])
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.agy-expired"
    assert _agy_calls(state) == []


async def test_a_failed_agy_renewal_waits_before_the_next_try(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _install_fake_agy(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_AGY_FAIL", "1")
    collector = AntigravityCollector()
    for _ in range(2):
        snap = await collector.collect(
            make_instance(tmp_path / "none", renew=True), empty_snapshot("acct"), _agy_ctx(tmp_path, [])
        )
        assert snap["errorInfo"] is not None
        assert snap["errorInfo"]["messageId"] == "antigravity.agy-expired"
    assert [call.get("method") for call in _agy_calls(state)].count("authenticate") == 1


async def test_a_missing_agy_is_an_expired_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_agy(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "nohome")
    snap = await AntigravityCollector().collect(
        make_instance(tmp_path / "none", renew=True), empty_snapshot("acct"), _agy_ctx(tmp_path, [])
    )
    assert snap["errorInfo"] is not None
    assert snap["errorInfo"]["messageId"] == "antigravity.agy-expired"
