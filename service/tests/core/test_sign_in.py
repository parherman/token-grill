import shlex
from pathlib import Path

import pytest

from tokengrill.core.config import new_provider
from tokengrill.core.sign_in import sign_in_argv, sign_in_view
from tokengrill.terminal import desktop_entry


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.delenv(name, raising=False)


def test_an_account_in_the_default_home_runs_the_bare_login() -> None:
    assert sign_in_argv(new_provider("codex", "codex-cli", "~/.codex")) == ["codex", "login"]
    assert sign_in_argv(new_provider("claude", "claude-code", "~/.claude")) == ["claude", "auth", "login"]
    assert sign_in_argv(new_provider("cursor", "cursor-agent", "~/.config/cursor")) == ["agent", "login"]
    assert sign_in_argv(new_provider("opencode-go", "opencode", "~/.local/share/opencode")) == [
        "opencode",
        "auth",
        "login",
    ]
    assert sign_in_view(new_provider("kimi", "kimi-cli", "~/.kimi-code")) == {"login": "kimi login", "home": None}


def test_an_account_in_another_home_sets_the_variable_of_its_cli(tmp_path: Path) -> None:
    home = str(tmp_path / "home")
    assert sign_in_argv(new_provider("codex", "codex-cli", "~/.codex-work")) == [
        "env",
        f"CODEX_HOME={home}/.codex-work",
        "codex",
        "login",
    ]
    assert sign_in_argv(new_provider("copilot", "github-cli", "~/gh work")) == [
        "env",
        f"GH_CONFIG_DIR={home}/gh work",
        "gh",
        "auth",
        "login",
    ]
    assert sign_in_view(new_provider("kimi", "kimi-cli", "~/kimi-work")) == {
        "login": "kimi login",
        "home": {"variable": "KIMI_CODE_HOME", "path": f"{home}/kimi-work"},
    }


def test_no_terminal_login_reaches_some_accounts() -> None:
    # Neither CLI has a variable for another home.
    assert sign_in_argv(new_provider("cursor", "cursor-agent", "~/other")) is None
    assert sign_in_argv(new_provider("kiro", "kiro-cli", "~/other")) is None
    assert sign_in_argv(new_provider("cursor", "cursor", "~/.config/Cursor")) is None
    assert sign_in_argv(new_provider("deepseek", "keyring", "")) is None
    # Copilot CLI signs in with /login inside its own session.
    assert sign_in_argv(new_provider("copilot", "copilot-cli", "")) is None


def test_the_desktop_entry_keeps_each_argument_whole() -> None:
    argv = ["env", "CODEX_HOME=/home/a b/100% it's\\x", "codex", "login"]
    entry = desktop_entry(argv)
    assert "Terminal=true\n" in entry
    exec_line = next(line for line in entry.splitlines() if line.startswith("Exec="))[len("Exec=") :]
    # GLib unescapes the key-file value, expands %% to %, then splits as a shell would.
    unescaped = exec_line.replace("\\\\", "\\").replace("%%", "%")
    assert shlex.split(unescaped) == argv
