"""Event-loop stall watchdog: notices when something freezes Home Assistant.

Every integration runs on Core's one event loop, so a blocking call in any of
them stops the web server, the app, voice and remote access until it returns.
Nothing in the loop can report while it is frozen, but it can measure the
freeze afterwards and, with a sampling thread, see who caused it.

Two parts, sized so the watchdog never becomes the problem it watches for:

- **Heartbeat, always on.** One ``loop.call_later`` callback every
  ``BEAT_SECONDS`` that compares the time it was due with the time it ran.
  A beat late by ``late`` means a freeze of ``late`` to ``late + BEAT_SECONDS``
  (it may have begun anywhere between two beats); the midpoint is recorded,
  within ``STALL_UNCERTAINTY`` of the truth. Each beat
  schedules the next one itself, so exactly one is ever pending: a freeze
  delays it, never stacks it, and no catch-up beats follow.
- **Sampler thread, only after a stall.** For ``SAMPLING_WINDOW`` after the
  last stall, a daemon thread checks the heartbeat's age twice a second and,
  while it is overdue, reads the loop thread's stack and names the integration
  whose code is running. It never schedules anything on the loop: it appends
  to a bounded deque the next beat reads, so a frozen loop queues nothing
  from us. A healthy home never starts it.

Stalls are handed to the health store in one coalesced task and judged by the
``loop_stalls`` check (``insights_checks``). See ``docs/dev/loop-stalls.md``.
"""

from __future__ import annotations

import asyncio
from collections import Counter, deque
from datetime import timedelta
import logging
from pathlib import PurePath
import re
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .health_store import get_health_store

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from types import FrameType

    from .health_store import HealthStore
    from .types import LoopStall

_LOGGER = logging.getLogger(__name__)

BEAT_SECONDS = 0.5
# How far a recorded duration can be from the real one, either way.
STALL_UNCERTAINTY = BEAT_SECONDS / 2
# A beat this late is a freeze; every freeze of 1 s or more is caught.
STALL_SECONDS = 1.0 - BEAT_SECONDS
# The sampler reads the stack once the heartbeat is this overdue.
SAMPLE_AFTER_SECONDS = BEAT_SECONDS + 0.5
SAMPLE_EVERY_SECONDS = 0.5
# How long the sampler keeps running after the last stall.
SAMPLING_WINDOW_SECONDS = 3600.0
# Starting up blocks the loop legitimately (integrations importing, setting
# up); watching begins this long after Home Assistant has started.
START_DELAY_SECONDS = 120
# Stalls held while no store is there to take them.
_MAX_PENDING = 200
# Samples, all agreeing, needed to name an integration.
MIN_SAMPLES_TO_NAME = 2
# Bounds the samples held between two beats: a 10 s stall is ~20.
_MAX_SAMPLES = 256

_WATCHDOG_KEY = "_loop_watchdog"

_COMPONENT_RE = re.compile(
    r"[/\\](?P<root>custom_components|homeassistant[/\\]components)[/\\]"
    r"(?P<domain>[a-z0-9_]+)[/\\](?P<rest>.+)$"
)


class Culprit(NamedTuple):
    """Whose code a stack sample caught running."""

    domain: str | None
    custom: bool
    where: str | None  # "coordinator.py:142 in _fetch", inside the integration
    blocked_in: str | None  # innermost frame: the call that was waiting


def _frame_label(frame: FrameType, path: str | None = None) -> str:
    name = path or PurePath(frame.f_code.co_filename).name
    return f"{name}:{frame.f_lineno} in {frame.f_code.co_name}"


def attribute(frame: FrameType | None) -> Culprit:
    """Name the integration a stack belongs to, walking from the innermost
    frame outwards: the first frame inside an integration's package is the
    code that made the blocking call, whoever called it."""
    if frame is None:
        return Culprit(None, False, None, None)
    blocked_in = _frame_label(frame)
    current: FrameType | None = frame
    while current is not None:
        match = _COMPONENT_RE.search(current.f_code.co_filename)
        if match:
            return Culprit(
                match["domain"],
                match["root"] == "custom_components",
                _frame_label(current, match["rest"].replace("\\", "/")),
                blocked_in,
            )
        current = current.f_back
    return Culprit(None, False, None, blocked_in)


def _sole_domain(culprits: list[Culprit]) -> str | None:
    """The integration every sample caught, if there are enough to tell.

    One call blocking the loop shows in every sample. A heartbeat delayed by
    a backlog of short callbacks catches whoever was running at each sample,
    so samples that disagree, or a single one, name nobody: a card telling
    the owner to disable an integration must not rest on a coincidence."""
    if len(culprits) < MIN_SAMPLES_TO_NAME:
        return None
    domains = {c.domain for c in culprits}
    return domains.pop() if len(domains) == 1 else None


class LoopWatchdog:
    """Heartbeat on the loop plus an on-demand sampling thread."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._hass = hass
        self._clock = clock
        self._loop = hass.loop
        self._loop_thread_id: int | None = None
        # The one pending beat. Only ``_beat`` re-arms it.
        self._beat_handle: asyncio.TimerHandle | None = None
        self._due = 0.0
        # Read by the sampler thread; a float assignment is atomic.
        self._last_beat = 0.0
        self._samples: deque[tuple[float, Culprit]] = deque(maxlen=_MAX_SAMPLES)
        self._sampler: threading.Thread | None = None
        self._sampler_stop = threading.Event()
        self._sample_until = 0.0
        self._pending: list[LoopStall] = []
        self._flush_task: asyncio.Task[None] | None = None
        self._unsub_started: CALLBACK_TYPE | None = None
        self._unsub_delay: CALLBACK_TYPE | None = None
        self._unsub_hass_stop: CALLBACK_TYPE | None = None
        # The unloading entry's store, for a flush still pending when its
        # entry has already left ``hass.data``.
        self._fallback_store: HealthStore | None = None
        self._stopped = False
        # Entries sharing this watchdog (``async_setup_loop_watchdog``).
        self.owners: set[str] = set()

    # ── lifecycle ───────────────────────────────────────────────────────

    @callback
    def async_arm(self) -> None:
        """Start watching ``START_DELAY_SECONDS`` after Home Assistant has
        started, through timers: setup never waits on it."""
        self._unsub_started = async_at_started(self._hass, self._on_started)
        self._unsub_hass_stop = self._hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._on_hass_stop
        )

    async def _on_hass_stop(self, _event: Event) -> None:
        """Entries are not unloaded at shutdown, so save what a restart
        would otherwise lose (stalls wait for the next scan's save)."""
        self._unsub_hass_stop = None
        await self.async_save_stalls()

    async def async_save_stalls(self) -> None:
        """Hand over any stall still queued and write the store if it holds
        stalls not yet on disk."""
        if self._flush_task is not None and not self._flush_task.done():
            await self._flush_task
        await self._flush()
        if (store := get_health_store(self._hass)) is not None:
            await store.async_save_stalls()

    async def _on_started(self, _hass: HomeAssistant) -> None:
        self._unsub_started = None
        if self._stopped:
            return
        self._unsub_delay = async_call_later(self._hass, START_DELAY_SECONDS, self._on_delay)

    @callback
    def _on_delay(self, _now: datetime) -> None:
        self._unsub_delay = None
        self.start()

    @callback
    def start(self) -> None:
        """Begin the heartbeat. A second call while running changes nothing."""
        if self._stopped or self._beat_handle is not None:
            return
        self._loop_thread_id = threading.get_ident()
        now = self._clock()
        self._last_beat = now
        self._schedule(now)
        _LOGGER.debug("Watching the event loop for stalls")

    @property
    def running(self) -> bool:
        return self._beat_handle is not None

    @property
    def sampling(self) -> bool:
        return self._sampler is not None and self._sampler.is_alive()

    async def async_stop(self) -> None:
        self._stopped = True
        for unsub in (self._unsub_started, self._unsub_delay, self._unsub_hass_stop):
            if unsub is not None:
                unsub()
        self._unsub_started = self._unsub_delay = self._unsub_hass_stop = None
        if self._beat_handle is not None:
            self._beat_handle.cancel()
            self._beat_handle = None
        self._sampler_stop.set()
        sampler, self._sampler = self._sampler, None
        if sampler is not None and sampler.is_alive():
            # It wakes on the event at once; joined off the loop all the same.
            await self._hass.async_add_executor_job(sampler.join, 2.0)
        # The flush only copies into the store's memory: let it finish, then
        # hand over what waited for a store.
        if self._flush_task is not None and not self._flush_task.done():
            await self._flush_task
        self._flush_task = None
        await self._flush()

    # ── heartbeat (loop) ────────────────────────────────────────────────

    def _schedule(self, now: float) -> None:
        self._due = now + BEAT_SECONDS
        self._beat_handle = self._loop.call_later(BEAT_SECONDS, self._beat)

    def _beat(self) -> None:
        self._beat_handle = None
        if self._stopped:
            return
        now = self._clock()
        previous = self._last_beat
        self._last_beat = now
        late = now - self._due
        samples = self._drain_samples()
        if late >= STALL_SECONDS:
            self._record(late + STALL_UNCERTAINTY, [c for key, c in samples if key == previous])
        # Due one beat from NOW, never from the missed slot: no catch-up.
        self._schedule(now)

    def _drain_samples(self) -> list[tuple[float, Culprit]]:
        out: list[tuple[float, Culprit]] = []
        while True:
            try:
                out.append(self._samples.popleft())
            except IndexError:
                return out

    def _record(self, seconds: float, culprits: list[Culprit]) -> None:
        stall: LoopStall = {
            "at": (dt_util.utcnow() - timedelta(seconds=seconds)).isoformat(),
            "seconds": round(seconds, 1),
            "samples": len(culprits),
        }
        if domain := _sole_domain(culprits):
            stall["domain"] = domain
            stall["custom"] = culprits[0].custom
            stall["where"] = Counter(c.where for c in culprits).most_common(1)[0][0]
            stall["blocked_in"] = Counter(c.blocked_in for c in culprits).most_common(1)[0][0]
        _LOGGER.warning(
            "Home Assistant's event loop was blocked for %.1f s%s",
            seconds,
            f" by {stall['domain']} ({stall.get('where')})" if "domain" in stall else "",
        )
        self._ensure_sampler()
        self._pending = [*self._pending, stall][-_MAX_PENDING:]
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = self._hass.async_create_background_task(
                self._flush(), "selora_ai_loop_stall_flush"
            )

    async def _flush(self) -> None:
        while self._pending:
            # The store the Health check reads, looked up each time: the
            # entry that armed the watchdog may not be the one that owns it.
            # With none (between an unload and the next setup) the stalls
            # wait for the next flush.
            store = get_health_store(self._hass) or self._fallback_store
            if store is None:
                return
            batch, self._pending = self._pending, []
            await store.add_loop_stalls(batch)

    # ── sampler (thread) ────────────────────────────────────────────────

    def _ensure_sampler(self) -> None:
        self._sample_until = self._clock() + SAMPLING_WINDOW_SECONDS
        if self.sampling:
            return
        self._sampler_stop.clear()
        self._sampler = threading.Thread(
            target=self._sample_loop, name="selora_ai_loop_sampler", daemon=True
        )
        self._sampler.start()

    def _sample_loop(self) -> None:
        while not self._sampler_stop.wait(SAMPLE_EVERY_SECONDS):
            now = self._clock()
            if now > self._sample_until:
                return
            beat = self._last_beat
            if now - beat < SAMPLE_AFTER_SECONDS or self._loop_thread_id is None:
                continue
            frame = sys._current_frames().get(self._loop_thread_id)  # noqa: SLF001
            self._samples.append((beat, attribute(frame)))
            del frame


# ── setup helpers ───────────────────────────────────────────────────────


def async_setup_loop_watchdog(hass: HomeAssistant, entry_id: str) -> LoopWatchdog:
    """The one watchdog of this Home Assistant, shared by every entry that
    runs Insights: two heartbeats would each see the other's freezes. The
    first entry arms it; it stops when the last one unloads."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    watchdog = domain_data.get(_WATCHDOG_KEY)
    if not isinstance(watchdog, LoopWatchdog):
        watchdog = LoopWatchdog(hass)
        domain_data[_WATCHDOG_KEY] = watchdog
        watchdog.async_arm()
    watchdog.owners.add(entry_id)
    return watchdog


async def async_release_loop_watchdog(
    hass: HomeAssistant, entry_id: str, store: HealthStore | None
) -> None:
    """Drop an entry's hold on the watchdog, stopping it with the last one.
    ``store`` is the entry's own: by unload it is no longer in ``hass.data``,
    and a stall still being handed over goes there."""
    domain_data = hass.data.get(DOMAIN, {})
    watchdog = domain_data.get(_WATCHDOG_KEY)
    if not isinstance(watchdog, LoopWatchdog):
        return
    watchdog.owners.discard(entry_id)
    if watchdog.owners:
        return
    domain_data.pop(_WATCHDOG_KEY)
    watchdog._fallback_store = store  # noqa: SLF001
    await watchdog.async_stop()
