"""How many tool calls each connected app may have running at once.

Tools run on Home Assistant's own event loop, often on a small board, and one
agent fanning out twenty parallel reads, or looping over writes, would slow the
home and starve every other app on it. So each app gets its own lane, a few
reads and one write in flight, under a cap shared by all of them.

An app is the credential plus the client name it gave in ``initialize``
(:mod:`.clients`): two apps on one Selora account queue apart. The name is
self-reported, so it only spreads load fairly; the per-credential call rate
(:mod:`.http`) and the shared cap are what bound a credential.

One write per app also keeps an agent's parallel edits to the same dashboard or
automation from racing each other. Edits from two different apps can still
interleave.

A call that cannot get a slot within :data:`QUEUE_WAIT_S` is refused with a
tool error naming what is running, which the model can read and wait on;
an HTTP 429 would look like a broken server instead.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import contextlib
from dataclasses import dataclass, field
import json
import logging
import math
from typing import TYPE_CHECKING, Any, Final

from ..const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..helpers import CallerCredential

_LOGGER = logging.getLogger(__name__)

GLOBAL_SLOTS: Final = 8
READS_PER_APP: Final = 3
WRITES_PER_APP: Final = 1
QUEUE_WAIT_S: Final = 30.0

_DATA_KEY: Final = "mcp_admission"


class Busy(Exception):
    """No slot came free in time; the message is for the model."""

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def refusal(message: str, retry_after: int) -> dict[str, Any]:
    """A tool result saying the call did not run and when to try again."""
    return {"error": message, "retry_after": retry_after}


def refusal_result(message: str, retry_after: int) -> dict[str, Any]:
    """:func:`refusal` as a whole ``tools/call`` result."""
    text = json.dumps(refusal(message, retry_after), ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}]}


@dataclass
class _Lane:
    reads: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(READS_PER_APP))
    writes: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(WRITES_PER_APP))
    # Calls holding or waiting for one of this lane's slots; the lane is
    # dropped at zero so the map stays the size of the apps active right now.
    users: int = 0


class Admission:
    """The shared cap and one lane per app."""

    def __init__(self, *, global_slots: int = GLOBAL_SLOTS, wait: float = QUEUE_WAIT_S) -> None:
        self._global = asyncio.Semaphore(global_slots)
        self._wait = wait
        self._lanes: dict[str, _Lane] = {}

    @contextlib.asynccontextmanager
    async def slot(
        self, credential: CallerCredential, tool: str, *, write: bool
    ) -> AsyncIterator[None]:
        """Hold a slot for *tool* while the block runs, or raise :class:`Busy`.

        The app's own lane is taken before the shared cap, so an app's queued
        calls wait in its lane and never sit on a shared slot.
        """
        key = f"{credential.key}|{credential.client or ''}"
        lane = self._lanes.get(key)
        if lane is None:
            lane = self._lanes[key] = _Lane()
        lane.users += 1
        own = lane.writes if write else lane.reads
        in_lane = False
        try:
            try:
                async with asyncio.timeout(self._wait):
                    await own.acquire()
                    in_lane = True
                    try:
                        await self._global.acquire()
                    except BaseException:
                        own.release()
                        raise
            except TimeoutError:
                raise self._busy(credential, tool, write=write, shared=in_lane) from None
            try:
                yield
            finally:
                self._global.release()
                own.release()
        finally:
            lane.users -= 1
            if lane.users == 0 and self._lanes.get(key) is lane:
                del self._lanes[key]

    def _busy(self, credential: CallerCredential, tool: str, *, write: bool, shared: bool) -> Busy:
        """Why the call did not run: its own app's calls, or every app's."""
        app = credential.client or "This app"
        kind = "change" if write else "read"
        waited = f"this {kind} waited {self._wait:.0f}s"
        _LOGGER.warning(
            "MCP %s waited %.0fs for a %s slot; refused %s",
            app,
            self._wait,
            "shared" if shared else "lane",
            tool,
        )
        if shared:
            # Its own lane had room: other apps hold every shared slot, and
            # nothing this app has running is to wait for.
            return Busy(
                f"This home is busy with other apps' calls and {waited} for a slot. "
                "Retry this one shortly.",
                retry_after=math.ceil(self._wait / 3),
            )
        return Busy(
            f"{app} already has as many calls running on this home as it may "
            f"({READS_PER_APP} reads and {WRITES_PER_APP} change at a time), "
            f"and {waited} for one to finish. "
            "Wait for your running calls to return, then retry this one; "
            "run changes one after another.",
            retry_after=math.ceil(self._wait / 3),
        )


def admission(hass: HomeAssistant) -> Admission:
    """This Home Assistant's admission, made on first use."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    current = domain_data.get(_DATA_KEY)
    if not isinstance(current, Admission):
        current = domain_data[_DATA_KEY] = Admission()
    return current
