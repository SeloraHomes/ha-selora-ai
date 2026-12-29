"""Record every edit of automations.yaml and scenes.yaml in the version history.

Selora's own writes add their version as they land, with the message and the
chat session behind them. Everything else that changes the files — Home
Assistant's automation and scene editors, a hand edit followed by a reload —
is seen here: each reload of the domain is followed by a scan of its file, and
``VersionStore.async_observe`` records whatever no kept version already says.
The same scan gives a first version to every entry with an id that has none
(so every automation and scene has a history to start from) and retires the
history of entries that are gone. Both kinds go through the same code, so
they behave the same.

Home Assistant fires ``automation_reloaded`` / ``scene_reloaded`` after each
reload; the names are copied, not imported (``core-internal-imports``). The
event says nothing of what changed, so the file is read as soon as it fires: a
scan put off to gather a burst would read only the last save, and lose every
edit before it. A reload during a scan asks for one more after it, so a burst
costs two reads at most. Scans run as background tasks, and the start-up one
off a timer, never a task that sleeps, so nothing waiting for Home Assistant
to settle waits for them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

# Both stores are imported here, not where they are first asked for: that is on
# the event loop, inside the scan, and a first import reads files.
from .automation_store import AutomationStore  # noqa: F401 — get_automation_store imports it
from .automation_utils import (
    AutomationsYamlError,
    _read_automations_yaml,
)
from .const import DOMAIN
from .helpers import get_automation_store, get_scene_version_store
from .scene_utils import (
    ScenesYamlError,
    _get_scenes_path,
    _read_scenes_yaml,
)
from .version_store import VersionStore

_LOGGER = logging.getLogger(__name__)

# Seconds after start-up before the first scan, which seeds the histories.
_STARTUP_DELAY = 45.0


@dataclass(frozen=True)
class _WatchedFile:
    """How one kind's file is found and read."""

    event: str
    path: Callable[[HomeAssistant], Path]
    read: Callable[[Path], list[Any]]
    store: Callable[[HomeAssistant], VersionStore]
    # What the reader raises for a file it cannot parse.
    unreadable: type[Exception]


_FILES: tuple[_WatchedFile, ...] = (
    _WatchedFile(
        event="automation_reloaded",
        path=lambda hass: Path(hass.config.config_dir) / "automations.yaml",
        read=_read_automations_yaml,
        store=get_automation_store,
        unreadable=AutomationsYamlError,
    ),
    _WatchedFile(
        event="scene_reloaded",
        path=_get_scenes_path,
        read=_read_scenes_yaml,
        store=get_scene_version_store,
        unreadable=ScenesYamlError,
    ),
)


async def async_scan(hass: HomeAssistant, watched: _WatchedFile) -> int:
    """Record what the file holds that its history does not. Returns how many."""
    path = watched.path(hass)
    store = watched.store(hass)
    # No lock: every writer replaces the file atomically, so this reads one
    # version or the other whole, and a scan never holds up a write. A write
    # that lands while the scan runs is newer than what it read: the mark
    # keeps the scan off that subject, and the write's reload scans again.
    mark = store.write_mark()
    if not await hass.async_add_executor_job(path.exists):
        # No file is not "every entry deleted": the domain may simply not be
        # set up from YAML, and its histories stay as they are.
        return 0
    entries = await hass.async_add_executor_job(watched.read, path)
    present: set[str] = set()
    recorded = 0
    for entry in entries:
        # Only a text id: Selora's scene writers find an entry by one, so a
        # version of a numeric scene id could never be restored (the
        # automations reader already turns a numeric id into text).
        subject_id = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(subject_id, str) or not subject_id:
            continue
        present.add(subject_id)
        if await store.async_observe(subject_id, dict(entry), since=mark):
            recorded += 1
    await store.async_retire_missing(present, since=mark)
    return recorded


async def _scan_safely(hass: HomeAssistant, watched: _WatchedFile) -> None:
    try:
        await async_scan(hass, watched)
    except (watched.unreadable, HomeAssistantError, OSError, ValueError) as exc:
        # An unreadable file is retried on the next reload; the history is a
        # record of the file, never a reason to fail anything.
        _LOGGER.debug("Version scan of %s skipped: %s", watched.event, exc)


def async_start_version_watch(hass: HomeAssistant) -> CALLBACK_TYPE:
    """Watch both files: a scan at start-up, then one after each reload.

    Returns the canceller, called on unload before anything is awaited.
    """
    files = _FILES
    timers: dict[str, CALLBACK_TYPE] = {}
    running: dict[str, asyncio.Task[None]] = {}
    again: set[str] = set()

    async def _scan_until_settled(watched: _WatchedFile) -> None:
        try:
            while True:
                again.discard(watched.event)
                await _scan_safely(hass, watched)
                if watched.event not in again:
                    return
        finally:
            running.pop(watched.event, None)

    @callback
    def _scan(watched: _WatchedFile) -> None:
        if DOMAIN not in hass.data:
            return  # torn down
        if watched.event in running:
            again.add(watched.event)
            return
        running[watched.event] = hass.async_create_background_task(
            _scan_until_settled(watched), name=f"{DOMAIN}_version_scan_{watched.event}"
        )

    unsubs: list[CALLBACK_TYPE] = []
    for watched in files:

        @callback
        def _on_reload(_event: Event, watched: _WatchedFile = watched) -> None:
            _scan(watched)

        @callback
        def _at_startup(_now: Any, watched: _WatchedFile = watched) -> None:
            timers.pop(watched.event, None)
            _scan(watched)

        unsubs.append(hass.bus.async_listen(watched.event, _on_reload))
        timers[watched.event] = async_call_later(hass, _STARTUP_DELAY, _at_startup)

    @callback
    def _stop() -> None:
        for unsub in unsubs:
            unsub()
        for cancel in timers.values():
            cancel()
        timers.clear()
        for task in running.values():
            task.cancel()
        again.clear()

    return _stop


def scan_now(hass: HomeAssistant, kind: str) -> Awaitable[int]:
    """Scan one kind's file now (``automation`` / ``scene``), for tests and tools."""
    event = f"{kind}_reloaded"
    watched = next(w for w in _FILES if w.event == event)
    return async_scan(hass, watched)
