"""Opens a CLI login in the user's terminal when the user clicks Sign In Again in a Terminal.

gio launches a private desktop entry with Terminal=true, so GLib picks the terminal as it does for
any app that needs one, and no shell parses the command.
"""

import asyncio
import contextlib
import logging
import os
import shlex
import tempfile

from tokengrill.core.paths import runtime_dir

LAUNCH_TIMEOUT_SECONDS = 30
_LOG = logging.getLogger("tokengrill.terminal")


class TerminalUnavailable(Exception):
    pass


def desktop_entry(argv: list[str]) -> str:
    # GLib splits Exec with g_shell_parse_argv after it expands the % field codes.
    exec_line = " ".join(shlex.quote(arg).replace("%", "%%") for arg in argv)
    for raw, escaped in (("\\", "\\\\"), ("\n", "\\n"), ("\t", "\\t"), ("\r", "\\r")):
        exec_line = exec_line.replace(raw, escaped)
    return (
        "[Desktop Entry]\nType=Application\nName=Token Grill Sign-In\nNoDisplay=true\n"
        f"Terminal=true\nExec={exec_line}\n"
    )


def _write_entry(argv: list[str]) -> str:
    folder = runtime_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, path = tempfile.mkstemp(prefix="sign-in-", suffix=".desktop", dir=folder)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(desktop_entry(argv))
    return path


async def open_in_terminal(argv: list[str]) -> None:
    path = await asyncio.to_thread(_write_entry, argv)
    try:
        try:
            process = await asyncio.create_subprocess_exec(
                "gio",
                "launch",
                path,
                cwd=os.path.expanduser("~"),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as error:
            raise TerminalUnavailable("gio could not start") from error
        try:
            async with asyncio.timeout(LAUNCH_TIMEOUT_SECONDS):
                _, errors = await process.communicate()
        except TimeoutError as error:
            raise TerminalUnavailable("gio launch timed out") from error
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        if process.returncode != 0:
            _LOG.warning("gio launch failed: %s", errors.decode(errors="replace").strip())
            raise TerminalUnavailable(f"gio launch exited with status {process.returncode}")
    finally:
        # GLib has read the entry by the time gio exits.
        await asyncio.to_thread(os.unlink, path)
