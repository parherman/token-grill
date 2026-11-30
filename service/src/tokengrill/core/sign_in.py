"""The CLI login that Sign In Again in a Terminal opens for an account."""

from typing import NamedTuple

from tokengrill.core.paths import expand_path, home_is_default
from tokengrill.core.types import AccountApp, ProviderInstance, SignInView


class _Login(NamedTuple):
    argv: tuple[str, ...]
    # The variable that points the CLI at another home; None for a CLI that has no such variable.
    home_variable: str | None


# Copilot CLI signs in with /login inside its own session, so a terminal cannot do it for the user.
_LOGINS: dict[AccountApp, _Login] = {
    "codex-cli": _Login(("codex", "login"), "CODEX_HOME"),
    "claude-code": _Login(("claude", "auth", "login"), "CLAUDE_CONFIG_DIR"),
    "github-cli": _Login(("gh", "auth", "login"), "GH_CONFIG_DIR"),
    "kiro-cli": _Login(("kiro-cli", "login"), None),
    "cursor-agent": _Login(("agent", "login"), None),
    "opencode": _Login(("opencode", "auth", "login"), None),
    "kimi-cli": _Login(("kimi", "login"), "KIMI_CODE_HOME"),
}


def sign_in_view(instance: ProviderInstance) -> SignInView | None:
    """None when no login in a terminal reaches this account."""
    login = _LOGINS.get(instance["app"])
    if login is None:
        return None
    text = " ".join(login.argv)
    if home_is_default(instance):
        return {"login": text, "home": None}
    if login.home_variable is None:
        return None
    return {"login": text, "home": {"variable": login.home_variable, "path": expand_path(instance["accountHome"])}}


def sign_in_argv(instance: ProviderInstance) -> list[str] | None:
    view = sign_in_view(instance)
    if view is None:
        return None
    argv = list(_LOGINS[instance["app"]].argv)
    home = view["home"]
    return argv if home is None else ["env", f"{home['variable']}={home['path']}", *argv]
