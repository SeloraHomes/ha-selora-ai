"""The event-loop watchdog and the Health check that reads its stalls.

What matters most is that the watchdog can't become a load itself: one beat
pending at any time (a freeze never stacks them or brings catch-up beats), no
thread on a healthy loop, and nothing scheduled on the loop by the sampler.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.selora_ai import loop_watchdog as lw
from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.health_store import HealthStore
from custom_components.selora_ai.insights_checks import async_run_checks, flatten_findings

from .conftest import MockStore


@pytest.fixture
def health_store(hass: HomeAssistant) -> Iterator[HealthStore]:
    with patch("custom_components.selora_ai.health_store.Store") as mock_cls:
        mock_cls.return_value = MockStore()
        store = HealthStore(hass)
        store._store = MockStore()
        hass.data.setdefault(DOMAIN, {})["e1"] = {"health_store": store}
        yield store


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _frame(path: str, line: int, func: str, back: Any = None) -> Any:
    return SimpleNamespace(
        f_code=SimpleNamespace(co_filename=path, co_name=func), f_lineno=line, f_back=back
    )


def _pending_beats(hass: HomeAssistant, watchdog: lw.LoopWatchdog) -> int:
    return sum(
        1
        for h in hass.loop._scheduled  # noqa: SLF001
        if not h.cancelled() and h._callback == watchdog._beat  # noqa: SLF001
    )


# ── attribution ─────────────────────────────────────────────────────────


def test_attribute_names_the_innermost_integration() -> None:
    outer = _frame("/usr/src/homeassistant/homeassistant/helpers/update_coordinator.py", 3, "_r")
    core = _frame(
        "/usr/src/homeassistant/homeassistant/components/sensor/__init__.py", 9, "st", outer
    )
    mine = _frame("/config/custom_components/thread_rssi/coordinator.py", 142, "_fetch", core)
    lib = _frame("/usr/local/lib/python3.13/ssl.py", 1103, "read", mine)

    assert lw.attribute(lib) == lw.Culprit(
        "thread_rssi", True, "coordinator.py:142 in _fetch", "ssl.py:1103 in read"
    )


def test_attribute_core_component_and_nobody() -> None:
    core = _frame("/usr/src/homeassistant/homeassistant/components/zha/radio.py", 7, "probe")
    assert lw.attribute(core) == lw.Culprit(
        "zha", False, "radio.py:7 in probe", "radio.py:7 in probe"
    )
    asyncio_only = _frame("/usr/local/lib/python3.13/asyncio/base_events.py", 5, "_run_once")
    assert lw.attribute(asyncio_only).domain is None
    assert lw.attribute(None) == lw.Culprit(None, False, None, None)


# ── heartbeat ───────────────────────────────────────────────────────────


async def test_one_beat_pending_and_no_catch_up_after_a_freeze(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    clock = _Clock()
    watchdog = lw.LoopWatchdog(hass, clock=clock)
    watchdog.start()
    watchdog.start()
    assert _pending_beats(hass, watchdog) == 1

    with patch.object(watchdog, "_ensure_sampler"):
        # A healthy beat records nothing.
        clock.now += lw.BEAT_SECONDS
        watchdog._beat_handle.cancel()
        watchdog._beat()
        assert watchdog._pending == []
        assert _pending_beats(hass, watchdog) == 1

        # A 10 s freeze: the one overdue beat fires once, records one stall
        # and re-arms one beat a second from now, not ten.
        clock.now += lw.BEAT_SECONDS + 10.0
        watchdog._beat_handle.cancel()
        watchdog._beat()
    assert _pending_beats(hass, watchdog) == 1
    assert watchdog._due == clock.now + lw.BEAT_SECONDS

    await hass.async_block_till_done()
    stalls = await health_store.get_loop_stalls()
    assert len(stalls) == 1
    assert stalls[0]["seconds"] == pytest.approx(10.0 + lw.STALL_UNCERTAINTY, abs=0.1)
    assert "domain" not in stalls[0]

    await watchdog.async_stop()
    assert _pending_beats(hass, watchdog) == 0


async def test_healthy_loop_never_starts_the_sampler(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    watchdog = lw.LoopWatchdog(hass)
    watchdog.start()
    await asyncio.sleep(lw.BEAT_SECONDS * 1.5)
    assert watchdog.running
    assert not watchdog.sampling
    await watchdog.async_stop()


async def test_sampler_names_the_integration_blocking_the_loop(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    """End to end on a real loop: code living in a custom integration blocks
    it, and the stall the next beat records names that integration."""
    namespace: dict[str, Any] = {}
    exec(  # noqa: S102 — gives the blocking call a custom_components path
        compile(
            "import time\ndef poll(s):\n    time.sleep(s)\n",
            "/config/custom_components/fake_rssi/coordinator.py",
            "exec",
        ),
        namespace,
    )
    watchdog = lw.LoopWatchdog(hass)
    watchdog.start()
    watchdog._ensure_sampler()  # as after a first stall
    await asyncio.sleep(0)

    namespace["poll"](2.3)  # blocks the loop
    await asyncio.sleep(lw.BEAT_SECONDS * 0.5)
    await hass.async_block_till_done()

    stalls = await health_store.get_loop_stalls()
    await watchdog.async_stop()
    assert not watchdog.sampling
    assert len(stalls) == 1
    assert stalls[0]["domain"] == "fake_rssi"
    assert stalls[0]["custom"] is True
    assert stalls[0]["where"] == "coordinator.py:3 in poll"
    assert stalls[0]["samples"] >= 1


async def test_armed_by_timer_shared_by_entries_and_stopped_with_the_last(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    watchdog = lw.async_setup_loop_watchdog(hass, "a")
    assert lw.async_setup_loop_watchdog(hass, "b") is watchdog
    await hass.async_block_till_done()
    assert not watchdog.running

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=lw.START_DELAY_SECONDS + 1))
    await hass.async_block_till_done()
    assert watchdog.running
    assert _pending_beats(hass, watchdog) == 1

    await lw.async_release_loop_watchdog(hass, "b", health_store)
    assert watchdog.running
    await lw.async_release_loop_watchdog(hass, "a", health_store)
    assert not watchdog.running
    assert lw._WATCHDOG_KEY not in hass.data[DOMAIN]
    watchdog.start()  # a late timer after unload stays a no-op
    assert not watchdog.running


async def test_store_keeps_the_newest_stalls_without_writing(health_store: HealthStore) -> None:
    await health_store.add_loop_stalls([{"at": str(i), "seconds": 1.0} for i in range(250)])
    stalls = await health_store.get_loop_stalls()
    assert len(stalls) == 200
    assert stalls[-1]["at"] == "249"
    assert health_store._store.saved_data == []


# ── Health check ────────────────────────────────────────────────────────


def _ago(minutes: float) -> str:
    return (dt_util.utcnow() - timedelta(minutes=minutes)).isoformat()


async def _stall_findings(hass: HomeAssistant) -> list[dict[str, Any]]:
    findings = flatten_findings(await async_run_checks(hass))
    return [f for f in findings if f["check_id"] == "loop_stalls"]


async def test_check_names_a_repeatedly_freezing_integration(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    stall = {
        "seconds": 10.8,
        "samples": 20,
        "domain": "thread_rssi",
        "custom": True,
        "where": "coordinator.py:142 in _fetch",
    }
    await health_store.add_loop_stalls(
        [
            {"at": _ago(40), "seconds": 10.5, "samples": 0},  # before sampling
            *({**stall, "at": _ago(m)} for m in (30, 19, 8)),
        ]
    )
    findings = await _stall_findings(hass)
    assert len(findings) == 1
    card = findings[0]
    assert card["severity"] == "critical"
    assert card["title"] == "thread_rssi is freezing Home Assistant"
    assert "3 times in the last 24 hours, for up to 11 seconds" in card["detail"]
    assert "custom integration" in card["detail"]
    assert "uninstall it" in card["detail"]
    # The code location is for developers: collapsed, not in the sentence.
    assert "coordinator.py" not in card["detail"]
    rows = {r["label"]: r["value"] for r in card["technical"]}
    assert rows["Integration"] == "thread_rssi (custom integration)"
    assert rows["Code running"] == "coordinator.py:142 in _fetch"
    assert rows["Freezes in 24 h"] == "3, longest 10.8 s"
    last = next(r for r in card["technical"] if r["label"] == "Last freeze")
    assert last.get("time") and not last.get("code")  # the panel formats it
    assert card["link"] == "/config/integrations/integration/thread_rssi"


async def test_check_thresholds_and_window(hass: HomeAssistant, health_store: HealthStore) -> None:
    await health_store.add_loop_stalls(
        [
            {"at": _ago(10), "seconds": 1.5, "domain": "zha"},  # one short freeze
            {"at": _ago(60 * 30), "seconds": 30.0, "domain": "hue"},  # outside 24 h
        ]
    )
    assert await _stall_findings(hass) == []

    await health_store.add_loop_stalls([{"at": _ago(5), "seconds": 6.0}])
    [card] = await _stall_findings(hass)
    assert card["title"] == "Home Assistant keeps freezing"
    assert card["severity"] == "warning"


async def test_check_allows_for_the_measurement_uncertainty(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    """A 10 s freeze can be recorded a little short; it is still critical, and
    freezes recorded just under 1 s still count as repeats."""
    await health_store.add_loop_stalls(
        [{"at": _ago(5), "seconds": 9.8, "domain": "loop_blocker"}]
        + [{"at": _ago(m), "seconds": 0.8, "domain": "zha"} for m in (1, 2, 3)]
    )
    cards = {c["link"]: c for c in await _stall_findings(hass)}
    assert cards["/config/integrations/integration/loop_blocker"]["severity"] == "critical"
    assert cards["/config/integrations/integration/zha"]["severity"] == "warning"


async def test_samples_that_disagree_or_stand_alone_name_nobody(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    """A backlog of short callbacks delays the beat too; whoever the samples
    happened to catch is not blamed for it."""
    hue = lw.Culprit("hue", False, "light.py:1 in a", "x")
    zha = lw.Culprit("zha", False, "radio.py:2 in b", "y")
    clock = _Clock()
    watchdog = lw.LoopWatchdog(hass, clock=clock)
    watchdog.start()
    with patch.object(watchdog, "_ensure_sampler"):
        for samples in ([hue, zha, hue], [hue], [hue, hue]):
            beat = watchdog._last_beat
            watchdog._samples.extend((beat, c) for c in samples)
            clock.now += lw.BEAT_SECONDS + 3.0
            watchdog._beat_handle.cancel()
            watchdog._beat()
    await hass.async_block_till_done()
    stalls = await health_store.get_loop_stalls()
    await watchdog.async_stop()
    assert [s.get("domain") for s in stalls] == [None, None, "hue"]


async def test_unsaved_stalls_are_written_on_unload_and_shutdown(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    """Stalls wait for the next scan's save, so a reload or restart before it
    would drop them; nothing is written when none are pending."""
    writes = health_store._store.saved_data
    await health_store.async_save_stalls()
    assert writes == []

    lw.async_setup_loop_watchdog(hass, "a")
    await health_store.add_loop_stalls([{"at": _ago(1), "seconds": 4.0}])
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert len(writes) == 1
    assert writes[0]["meta"]["loop_stalls"][0]["seconds"] == 4.0

    await health_store.add_loop_stalls([{"at": _ago(0), "seconds": 2.0}])
    await lw.async_release_loop_watchdog(hass, "a", health_store)
    await health_store.async_save_stalls()
    assert len(writes) == 2
    await health_store.async_save_stalls()
    assert len(writes) == 2


async def test_a_stall_pending_at_unload_reaches_the_entrys_store(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    """By unload the entry has left hass.data; the flush still pending must
    land in its store rather than find none and drop the stall."""
    clock = _Clock()
    watchdog = lw.async_setup_loop_watchdog(hass, "a")
    watchdog._clock = clock
    watchdog.start()
    del hass.data[DOMAIN]["e1"]  # the entry is gone from hass.data
    with patch.object(watchdog, "_ensure_sampler"):
        clock.now += lw.BEAT_SECONDS + 3.0
        watchdog._beat_handle.cancel()
        watchdog._beat()  # flush task created, not yet run
    await lw.async_release_loop_watchdog(hass, "a", health_store)
    assert [s["seconds"] for s in await health_store.get_loop_stalls()] == [3.2]
