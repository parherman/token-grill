"""Let kiro-cli renew its own expired sign-in.

kiro-cli keeps its sign-in in its own database and deletes it when a refresh is rejected, so only kiro-cli
may spend the refresh token. `kiro-cli whoami` renews an expired sign-in and saves it, without a prompt.
"""

import asyncio
import contextlib
from pathlib import Path
from time import monotonic

from tokengrill.core.errors import ServiceError
from tokengrill.core.paths import default_home, provider_paths
from tokengrill.core.types import ProviderInstance
from tokengrill.providers.base import CollectorContext
from tokengrill.providers.kiro.auth import is_kiro_refreshable, is_kiro_token_fresh, read_kiro_auth
from tokengrill.providers.stdio_rpc import cli_environment

RENEWAL_TIMEOUT_SECONDS = 30
RETRY_SECONDS = 300
MAX_RETRY_SECONDS = 3600


class KiroRenewal:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._retry_after: dict[str, float] = {}
        # A database whose renewal keeps failing is tried less often; a success starts over.
        self._waits: dict[str, float] = {}

    async def renew(self, instance: ProviderInstance, ctx: CollectorContext) -> None:
        """Runs kiro-cli for an expired sign-in of an account that allows it. The caller reads the database
        again afterwards; a failure leaves the sign-in expired."""
        if not instance["renewSignIn"] or instance["app"] != "kiro-cli":
            return
        path = Path(provider_paths(instance)["authFile"])
        key = str(await asyncio.to_thread(path.resolve))
        # kiro-cli has no option for another database, so only its own one can be renewed.
        default = Path(default_home("kiro")) / "data.sqlite3"
        if key != str(await asyncio.to_thread(default.resolve)):
            return
        async with self._locks.setdefault(key, asyncio.Lock()):
            try:
                auth = await read_kiro_auth(str(path))
            except ServiceError:
                return
            # A waiter finds the sign-in that the first renewal saved.
            if is_kiro_token_fresh(auth.expires_at) or not is_kiro_refreshable(auth):
                return
            now = monotonic()
            self._retry_after = {file: due for file, due in self._retry_after.items() if due > now}
            if key in self._retry_after:
                return
            wait = self._waits.get(key, RETRY_SECONDS)
            self._retry_after[key] = now + wait
            ctx.record("sign-in", await _run_cli())
            try:
                renewed = is_kiro_token_fresh((await read_kiro_auth(str(path))).expires_at)
            except ServiceError:
                renewed = False
            if renewed:
                self._waits.pop(key, None)
                self._retry_after[key] = now + RETRY_SECONDS
            else:
                self._waits[key] = min(wait * 2, MAX_RETRY_SECONDS)


async def _run_cli() -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            "kiro-cli",
            "whoami",
            cwd="/",
            env=cli_environment(),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return "kiro-cli could not start"
    try:
        async with asyncio.timeout(RENEWAL_TIMEOUT_SECONDS):
            code = await process.wait()
        return f"kiro-cli exited with status {code}"
    except TimeoutError:
        return "kiro-cli timed out"
    finally:
        if process.returncode is None:
            # The child can exit between the returncode check and the signal.
            with contextlib.suppress(ProcessLookupError):
                process.kill()
        await process.wait()
