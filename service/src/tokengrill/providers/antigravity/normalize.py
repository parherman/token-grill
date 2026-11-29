"""The daily-cloudcode-pa responses as plan and usage windows."""

from typing import Any, TypedDict

from tokengrill.core.json_util import clamp_fraction, is_record, number_at, record_at, string_at, to_epoch_ms
from tokengrill.core.limits import MAX_LISTED
from tokengrill.core.types import CanonicalQuotaWindow, UsageWindow
from tokengrill.providers.windows import named_length, window_label


class QuotaSummaryBucket(TypedDict):
    canonicalWindow: CanonicalQuotaWindow
    remainingFraction: float
    resetAt: int | None


_BUCKET_WINDOWS: dict[str, CanonicalQuotaWindow] = {"5h": "five-hour", "weekly": "weekly"}

# The summary can leave the Gemini pools out, used or not; it was seen listing only the Claude and GPT group.
# fetchAvailableModels names the models of each Gemini tier in `tieredModelIds`; Flash Lite is a Flash tier.
_PRO_TIERS = ("pro",)
_FLASH_TIERS = ("flash", "flashLite")


def antigravity_plan(payload: object) -> str | None:
    """The subscription tier from a loadCodeAssist response."""
    tier = record_at(payload, "currentTier") if is_record(payload) else None
    return string_at(tier, "name") if tier else None


def _model_window(bucket: dict[str, Any]) -> UsageWindow | None:
    """A summary may have one "All Models" group with a bucket for each model and no `window`: the group
    says that each bucket shows whichever of its pool's five-hour and weekly caps is closest. The window
    is not named, so the bucket is a limit of its own, with no length and so no pace."""
    bucket_id = string_at(bucket, "bucketId")
    remaining = number_at(bucket, "remainingFraction")
    if bucket_id is None or remaining is None:
        return None
    reset = to_epoch_ms(bucket.get("resetTime"))
    return {
        "id": f"model:{bucket_id}",
        "canonicalWindow": "other",
        "label": string_at(bucket, "displayName") or bucket_id,
        "used": None,
        "limit": None,
        "percent": 1 - clamp_fraction(remaining),
        "resetAt": None if reset is None else int(reset),
        "durationSeconds": None,
        "unit": None,
        "pace": None,
    }


def _buckets(payload: object) -> list[dict[str, Any]]:
    groups = payload.get("groups") if is_record(payload) else None
    found: list[dict[str, Any]] = []
    for group in groups if isinstance(groups, list) else []:
        items: Any = group.get("buckets") if is_record(group) else None
        found.extend(bucket for bucket in (items if isinstance(items, list) else []) if is_record(bucket))
    return found


def extract_quota_summary_buckets(payload: object) -> list[QuotaSummaryBucket]:
    """retrieveUserQuotaSummary groups models (Gemini, Claude and GPT) and gives each group its own
    five-hour and weekly bucket."""
    buckets: list[QuotaSummaryBucket] = []
    for bucket in _buckets(payload):
        canonical = _BUCKET_WINDOWS.get(string_at(bucket, "window") or "")
        remaining = number_at(bucket, "remainingFraction")
        reset = to_epoch_ms(bucket.get("resetTime"))
        if canonical and remaining is not None:
            buckets.append(
                {
                    "canonicalWindow": canonical,
                    "remainingFraction": clamp_fraction(remaining),
                    "resetAt": None if reset is None else int(reset),
                }
            )
    return buckets


def _tighter(a: QuotaSummaryBucket, b: QuotaSummaryBucket) -> QuotaSummaryBucket:
    """The tightest bucket decides what the user can do next, so the lowest remaining fraction wins;
    ties go to the earliest reset."""
    if a["remainingFraction"] != b["remainingFraction"]:
        return a if a["remainingFraction"] < b["remainingFraction"] else b
    b_reset = b["resetAt"]
    a_reset = a["resetAt"]
    if b_reset is not None and (a_reset is None or b_reset < a_reset):
        return b
    return a


def _model_quota(model: object) -> tuple[float, int | None] | None:
    quota = record_at(model, "quotaInfo") if is_record(model) else None
    if quota is None:
        return None
    reset = to_epoch_ms(quota.get("resetTime"))
    remaining = number_at(quota, "remainingFraction")
    if remaining is None:
        # The response leaves out a fraction of zero: a used-up model has only its reset time.
        if reset is None:
            return None
        remaining = 0
    return clamp_fraction(remaining), None if reset is None else int(reset)


def _tier_ids(tiers: dict[str, Any], names: tuple[str, ...]) -> set[str]:
    lists = [tiers.get(name) for name in names]
    return {model_id for found in lists if isinstance(found, list) for model_id in found if isinstance(model_id, str)}


def _tier_windows(models_payload: object, listed: set[str]) -> list[UsageWindow]:
    """A limit for each Gemini pool that the summary leaves out: its tightest model, as in the summary."""
    tiers = record_at(models_payload, "tieredModelIds") if is_record(models_payload) else None
    models = record_at(models_payload, "models") if is_record(models_payload) else None
    if tiers is None or models is None:
        return []
    pro = _tier_ids(tiers, _PRO_TIERS)
    flash = _tier_ids(tiers, _FLASH_TIERS)
    # A Pro tier that names only Flash models (seen: both tiers name one "tiered" Flash model) is not a pool
    # of its own, and a Pro row would show the Flash numbers under the wrong name.
    pools = (
        [("gemini", "Gemini", flash)]
        if pro <= flash
        else [("gemini-pro", "Gemini Pro", pro), ("gemini-flash", "Gemini Flash", flash)]
    )
    windows: list[UsageWindow] = []
    for pool, label, ids in pools:
        if not ids or ids & listed:
            continue
        quotas = [quota for quota in (_model_quota(models.get(model_id)) for model_id in ids) if quota]
        if not quotas:
            continue
        remaining, reset = min(quotas, key=lambda q: (q[0], float("inf") if q[1] is None else q[1]))
        windows.append(
            {
                "id": f"pool:{pool}",
                "canonicalWindow": "other",
                "label": label,
                "used": None,
                "limit": None,
                "percent": 1 - remaining,
                "resetAt": reset,
                "durationSeconds": None,
                "unit": None,
                "pace": None,
            }
        )
    return windows


def _covers_gemini(payload: object) -> bool:
    """A summary with a Gemini group has five-hour and weekly buckets such as `gemini-5h` for it."""
    return any(
        "window" in bucket and (string_at(bucket, "bucketId") or "").startswith("gemini")
        for bucket in _buckets(payload)
    )


def needs_model_list(payload: object) -> bool:
    """Only the model list has the Gemini pools that the summary leaves out."""
    return not _covers_gemini(payload)


def normalize_quota_summary(payload: object, models_payload: object = None) -> list[UsageWindow]:
    tightest: dict[CanonicalQuotaWindow, QuotaSummaryBucket] = {}
    for bucket in extract_quota_summary_buckets(payload):
        current = tightest.get(bucket["canonicalWindow"])
        tightest[bucket["canonicalWindow"]] = _tighter(current, bucket) if current else bucket
    named: list[UsageWindow] = [
        {
            "id": bucket["canonicalWindow"],
            "canonicalWindow": bucket["canonicalWindow"],
            "label": window_label(bucket["canonicalWindow"], bucket["canonicalWindow"]),
            "used": None,
            "limit": None,
            "percent": 1 - bucket["remainingFraction"],
            "resetAt": bucket["resetAt"],
            # The buckets are named "5h" and "weekly".
            "durationSeconds": named_length(bucket["canonicalWindow"]),
            "unit": None,
            "pace": None,
        }
        for bucket in tightest.values()
    ]
    if named:
        return named if _covers_gemini(payload) else (named + _tier_windows(models_payload, set()))[:MAX_LISTED]
    model_buckets = [bucket for bucket in _buckets(payload) if "window" not in bucket]
    models = [window for window in (_model_window(bucket) for bucket in model_buckets) if window]
    listed = {bucket_id for bucket in model_buckets if (bucket_id := string_at(bucket, "bucketId"))}
    return (models + _tier_windows(models_payload, listed))[:MAX_LISTED]
