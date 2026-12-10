import asyncio
import contextlib
import logging
import random
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import TypedDict

from tokengrill.core.types import ProviderInstance

WAKE_SECONDS = 15
RESET_DELAY_MS = 30_000

_log = logging.getLogger(__name__)


class SchedulerJob(TypedDict):
    provider: ProviderInstance
    manual: bool


class Scheduler:
    """Hands due accounts to the callback, one batch at a time.

    Providers are spread over the interval on first sight so accounts sharing a
    service do not all hit it in the same second.
    """

    def __init__(
        self,
        callback: Callable[[list[SchedulerJob]], Awaitable[None]],
        interval_seconds: int,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        *,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._callback = callback
        self._interval = interval_seconds
        self._clock = clock
        self._wall_clock = wall_clock
        self._rng = rng or random.Random()
        self._task: asyncio.Task[None] | None = None
        self._wake: asyncio.Event | None = None
        self._running = False
        self._paused = False
        self._providers: list[ProviderInstance] = []
        self._due: dict[str, float] = {}
        self._quota_resets: dict[str, list[int]] = {}
        self._manual: set[str] = set()

    @property
    def paused(self) -> bool:
        return self._paused

    def start(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._wake = asyncio.Event()
        self._task = asyncio.get_running_loop().create_task(self._loop(self._wake))

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._task = None
        self._wake = None
        self._due.clear()
        self._quota_resets.clear()
        self._manual.clear()
        self._providers = []

    def set_interval(self, seconds: int) -> None:
        self._interval = seconds

    def set_providers(self, providers: list[ProviderInstance]) -> None:
        self._providers = providers
        ids = {provider["id"] for provider in providers}
        for gone in [key for key in self._due if key not in ids]:
            del self._due[gone]
        self._manual &= ids
        live_ids = {provider["id"] for provider in providers if provider["enabled"] and provider["liveUsageEnabled"]}
        for gone in self._quota_resets.keys() - live_ids:
            self.clear_quota_resets(gone)
        now = self._clock()
        for provider in providers:
            if provider["id"] not in self._due:
                self._due[provider["id"]] = now + self._rng.random() * self._interval

    def set_quota_resets(self, provider_id: str, reset_times: Iterable[int | None], fetched_at: int) -> None:
        deadlines = {reset_at + RESET_DELAY_MS for reset_at in reset_times if reset_at is not None}
        upcoming = sorted(due for due in deadlines if due > fetched_at)
        if upcoming:
            self._quota_resets[provider_id] = upcoming
        else:
            self.clear_quota_resets(provider_id)

    def clear_quota_resets(self, provider_id: str) -> None:
        self._quota_resets.pop(provider_id, None)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def request(self, ids: list[str]) -> bool:
        """Queue accounts for an immediate refresh; False while paused."""
        if self._paused:
            return False
        now = self._clock()
        for provider_id in ids:
            self._manual.add(provider_id)
            self._due[provider_id] = now
        if self._wake is not None:
            self._wake.set()
        return True

    async def _loop(self, wake: asyncio.Event) -> None:
        while True:
            await self._tick()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), WAKE_SECONDS)
            wake.clear()

    async def _tick(self) -> None:
        # Jobs queued while the callback runs are picked up by the next pass.
        while not (self._running or self._paused):
            now = self._clock()
            wall_now_ms = self._wall_clock() * 1000
            jobs: list[SchedulerJob] = []
            for provider in self._providers:
                if not provider["enabled"]:
                    continue
                provider_id = provider["id"]
                resets = self._quota_resets.get(provider_id)
                if resets and resets[0] <= wall_now_ms:
                    upcoming = [due for due in resets if due > wall_now_ms]
                    if upcoming:
                        self._quota_resets[provider_id] = upcoming
                    else:
                        self.clear_quota_resets(provider_id)
                elif self._due.get(provider_id, float("inf")) > now:
                    continue
                manual = provider_id in self._manual
                self._manual.discard(provider_id)
                jobs.append({"provider": provider, "manual": manual})
                self._due[provider_id] = now + self._interval
            if not jobs:
                return
            self._running = True
            try:
                await self._callback(jobs)
            except Exception:  # noqa: BLE001 - a failing callback must not end the loop
                _log.exception("scheduler callback failed")
            finally:
                self._running = False
