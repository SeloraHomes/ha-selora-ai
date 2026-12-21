"""Reading the recorder over a time range, and its long-term statistics.

History was one entity, the last 24 hours and the latest 50 changes, with no
way past any of them: "how much energy did we use each day last month?" or
"when did the door open last Tuesday?" had no answer, and an entity that had
since been removed was refused although the recorder still held its past.
These run against a real recorder.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.selora_ai.mcp_server import dispatch as mcp_dispatch
from custom_components.selora_ai.mcp_server.definitions import _TOOL_DEFINITIONS
from custom_components.selora_ai.mcp_server.names import TOOL_GET_ENTITY_HISTORY


@pytest.fixture(autouse=True)
def _enable_custom_component(recorder_db_url: str, enable_custom_integrations: None) -> None:
    """Overrides the repo-wide one: the recorder's database must be set up
    before ``hass``."""


@pytest.fixture
async def recorder(recorder_mock: Any, hass: HomeAssistant) -> HomeAssistant:
    return hass


async def _read(hass: HomeAssistant, **arguments: Any) -> dict[str, Any]:
    return await mcp_dispatch._get_tool_handlers()[TOOL_GET_ENTITY_HISTORY](hass, arguments)


async def _record(hass: HomeAssistant, entity_id: str, *states: str, **attrs: Any) -> None:
    for state in states:
        hass.states.async_set(entity_id, state, attrs)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)


async def test_repeats_are_folded_and_paging_reaches_the_oldest(recorder: HomeAssistant) -> None:
    await _record(recorder, "light.hall", "off", "on", "off", "on", "off", "on", "off")

    newest = await _read(recorder, entity_id="light.hall", limit=3)
    before = await _read(recorder, entity_id="light.hall", limit=3, offset=newest["next_offset"])
    oldest = await _read(recorder, entity_id="light.hall", limit=3, offset=6)

    assert [c["state"] for c in newest["changes"]] == ["off", "on", "off"]
    assert newest["older"] == 4
    assert before["older"] == 1
    assert [c["state"] for c in oldest["changes"]] == ["off"]
    assert "older" not in oldest


async def test_an_explicit_range_reads_only_inside_it(recorder: HomeAssistant) -> None:
    """A naive time is the home's local time, as the user would say it."""
    start = dt_util.now().replace(tzinfo=None) - timedelta(hours=1)
    await _record(recorder, "binary_sensor.door", "off", "on")
    middle = dt_util.utcnow()
    await _record(recorder, "binary_sensor.door", "unlocked_by_mistake")

    before = await _read(
        recorder, entity_id="binary_sensor.door", start=start.isoformat(), end=middle.isoformat()
    )
    after = await _read(recorder, entity_id="binary_sensor.door", start=middle.isoformat())

    assert [c["state"] for c in before["changes"]] == ["off", "on"]
    # The state the range opens on, then what changed inside it.
    assert [c["state"] for c in after["changes"]] == ["on", "unlocked_by_mistake"]


async def test_a_range_past_the_cap_is_refused_with_why(recorder: HomeAssistant) -> None:
    result = await _read(
        recorder, entity_id="light.hall", start="2026-01-01T00:00:00", end="2026-03-01T00:00:00"
    )

    assert "31 days" in result["error"]


async def test_several_entities_in_one_call(recorder: HomeAssistant) -> None:
    await _record(recorder, "light.hall", "off", "on")
    await _record(recorder, "switch.fan", "on")

    result = await _read(recorder, entity_ids=["light.hall", "switch.fan"])

    assert [e["entity_id"] for e in result["entities"]] == ["light.hall", "switch.fan"]
    assert result["entities"][0]["changes"][-1]["state"] == "on"


async def test_a_removed_entity_still_has_its_history(recorder: HomeAssistant) -> None:
    await _record(recorder, "sensor.old_probe", "12", "13")
    recorder.states.async_remove("sensor.old_probe")
    await async_wait_recording_done(recorder)

    result = await _read(recorder, entity_id="sensor.old_probe")

    assert "error" not in result, result
    assert [c["state"] for c in result["changes"]][:2] == ["12", "13"]


async def test_an_id_nobody_knows_says_so(recorder: HomeAssistant) -> None:
    result = await _read(recorder, entity_id="light.nope")

    assert result["changes"] == []
    assert "search_entities" in result["note"]


async def test_a_password_field_history_is_withheld(recorder: HomeAssistant) -> None:
    await _record(recorder, "input_text.wifi_key", "hunter2", "swordfish", mode="password")

    result = await _read(recorder, entity_id="input_text.wifi_key")

    assert {c["state"] for c in result["changes"]} == {"***"}


async def test_a_removed_password_field_stays_withheld(recorder: HomeAssistant) -> None:
    """The secret was recorded while the entity was one; removing the entity
    does not make its past values readable."""
    await _record(recorder, "text.alarm_code", "1234", "5678", mode="password")
    recorder.states.async_remove("text.alarm_code")
    await async_wait_recording_done(recorder)

    result = await _read(recorder, entity_id="text.alarm_code")

    assert result["changes"]
    assert {c["state"] for c in result["changes"]} == {"***"}


async def test_too_many_entities_or_a_bad_id_is_refused(recorder: HomeAssistant) -> None:
    many = await _read(recorder, entity_ids=[f"light.l{i}" for i in range(11)])
    bad = await _read(recorder, entity_id="not an id")

    assert "At most 10" in many["error"]
    assert "not an entity_id" in bad["error"]


# ── statistics ──────────────────────────────────────────────────────────────


def _import(
    hass: HomeAssistant, statistic_id: str, rows: list[dict[str, Any]], **meta: Any
) -> None:
    from homeassistant.components.recorder.models import StatisticMeanType
    from homeassistant.components.recorder.statistics import async_import_statistics

    async_import_statistics(
        hass,
        {
            "has_sum": False,
            "mean_type": StatisticMeanType.NONE,
            "name": None,
            "source": "recorder",
            "statistic_id": statistic_id,
            "unit_class": None,
            "unit_of_measurement": None,
            **meta,
        },
        rows,
    )


def _hours_ago(n: int) -> Any:
    return dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=n)


async def test_a_meter_reads_as_consumption_per_period(recorder: HomeAssistant) -> None:
    recorder.states.async_set(
        "sensor.energy", "10", {"unit_of_measurement": "kWh", "state_class": "total_increasing"}
    )
    _import(
        recorder,
        "sensor.energy",
        [{"start": _hours_ago(n), "state": 10 - n, "sum": 10 - n} for n in range(5, 1, -1)],
        has_sum=True,
        unit_of_measurement="kWh",
    )
    await async_wait_recording_done(recorder)

    result = await _read(recorder, entity_id="sensor.energy", source="statistics", hours=12)

    assert result["period"] == "hour"
    assert result["unit"] == "kWh"
    assert [set(r) for r in result["rows"]] == [{"start", "change"}] * len(result["rows"])
    assert [r["change"] for r in result["rows"]][-3:] == [1.0, 1.0, 1.0]


async def test_a_measurement_reads_as_mean_min_max(recorder: HomeAssistant) -> None:
    from homeassistant.components.recorder.models import StatisticMeanType

    _import(
        recorder,
        "sensor.temp",
        [{"start": _hours_ago(3), "mean": 20.5, "min": 19.0, "max": 22.25}],
        mean_type=StatisticMeanType.ARITHMETIC,
        unit_of_measurement="°C",
    )
    await async_wait_recording_done(recorder)

    result = await _read(recorder, entity_id="sensor.temp", source="statistics", hours=12)
    only_max = await _read(
        recorder, entity_id="sensor.temp", source="statistics", hours=12, statistic_types=["max"]
    )

    assert result["rows"][0]["mean"] == 20.5
    assert result["rows"][0]["min"] == 19.0
    assert set(only_max["rows"][0]) == {"start", "max"}


async def test_an_entity_without_statistics_is_pointed_at_history(
    recorder: HomeAssistant,
) -> None:
    recorder.states.async_set("light.hall", "on")

    result = await _read(recorder, entity_id="light.hall", source="statistics")

    assert result["rows"] == []
    assert "state_class" in result["note"]


async def test_too_many_buckets_asks_for_a_coarser_period(recorder: HomeAssistant) -> None:
    result = await _read(
        recorder, entity_id="sensor.temp", source="statistics", period="5minute", hours=24 * 30
    )

    assert "coarser period" in result["error"]


def test_mcp_and_chat_share_one_schema() -> None:
    from custom_components.selora_ai.tool_registry import TOOL_MAP

    (mcp,) = [t for t in _TOOL_DEFINITIONS if t.name == TOOL_GET_ENTITY_HISTORY]
    chat = TOOL_MAP["get_entity_history"].to_anthropic()["input_schema"]

    assert mcp.inputSchema == chat
    assert {"entity_ids", "start", "end", "source", "period", "offset"} <= set(chat["properties"])


async def test_a_busy_entity_is_read_from_its_newest_end(
    recorder: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At most _ROW_CAP rows are read per entity, whatever the range holds; the
    range narrows toward the newest so what comes back is still the newest."""
    from custom_components.selora_ai import history_reader

    monkeypatch.setattr(history_reader, "_ROW_CAP", 3)
    await _record(recorder, "sensor.power", *[str(n) for n in range(12)])

    result = await _read(recorder, entity_id="sensor.power", hours=1)

    # The newest three — not one or two left by over-narrowing.
    assert [c["state"] for c in result["changes"]] == ["9", "10", "11"]
    assert "range_start" in result


# ── summary and pinned pages ────────────────────────────────────────────────


async def _timeline(
    hass: HomeAssistant, entity_id: str, steps: list[tuple[str, float]], **attrs: Any
) -> Any:
    """Record each state ``hours`` before a fixed now; returns that now. The
    first is recorded a minute early: it is the state a range starting at its
    hour opens on, and the recorder reads that from before the start."""
    now = dt_util.utcnow().replace(microsecond=0)
    for index, (state, hours) in enumerate(steps):
        at = now - timedelta(hours=hours, minutes=0 if index else 1)
        hass.states.async_set(entity_id, state, attrs, timestamp=at.timestamp())
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    return now


def _span(now: Any, hours_back: float) -> dict[str, str]:
    return {
        "start": (now - timedelta(hours=hours_back)).isoformat(),
        "end": now.isoformat(),
    }


async def test_a_summary_is_time_in_each_state(recorder: HomeAssistant) -> None:
    """'How long was the heating on?' is one number, not a month of rows."""
    now = await _timeline(
        recorder, "switch.heating", [("off", 4), ("on", 3), ("off", 2), ("on", 1)]
    )

    result = await _read(recorder, entity_id="switch.heating", source="summary", **_span(now, 4))

    summary = result["summary"]
    by_state = {s["state"]: s for s in summary["states"]}
    assert by_state["on"]["seconds"] == 2 * 3600
    assert by_state["on"]["periods"] == 2
    assert by_state["off"]["percent"] == 50.0
    assert summary["changes"] == 3
    assert summary["state_at_start"] == "off"
    assert summary["state_at_end"] == "on"
    assert "reading" not in summary


async def test_time_before_the_first_record_is_not_guessed(recorder: HomeAssistant) -> None:
    now = await _timeline(recorder, "light.new", [("on", 1)])

    summary = (await _read(recorder, entity_id="light.new", source="summary", **_span(now, 3)))[
        "summary"
    ]

    # Recorded 61 minutes ago (see _timeline): nothing before that is counted.
    assert summary["unrecorded_seconds"] == 3 * 3600 - 3660
    assert "state_at_start" not in summary
    assert summary["states"] == [{"state": "on", "periods": 1, "seconds": 3660, "percent": 33.9}]


async def test_a_sensor_summary_is_a_time_weighted_reading(recorder: HomeAssistant) -> None:
    """Three hours at 10 and one at 30 average 15, not 20: the mean is
    weighted by how long each reading held. Unavailable time is listed, not
    averaged."""
    now = await _timeline(
        recorder,
        "sensor.temp",
        [("10", 5), ("30", 2), ("unavailable", 1)],
        unit_of_measurement="°C",
    )

    summary = (await _read(recorder, entity_id="sensor.temp", source="summary", **_span(now, 5)))[
        "summary"
    ]

    assert summary["reading"] == {"min": 10.0, "max": 30.0, "mean": 15.0, "unit": "°C"}
    assert [s["state"] for s in summary["states"]] == ["unavailable"]


async def test_a_few_numeric_values_without_a_unit_are_states(recorder: HomeAssistant) -> None:
    """A fan speed or scene number: how long in each is the answer."""
    now = await _timeline(recorder, "input_number.fan_speed", [("1", 3), ("3", 1)])

    summary = (
        await _read(recorder, entity_id="input_number.fan_speed", source="summary", **_span(now, 3))
    )["summary"]

    assert "reading" not in summary
    assert {s["state"] for s in summary["states"]} == {"1", "3"}


async def test_a_summary_lists_the_longest_states_first(recorder: HomeAssistant) -> None:
    now = await _timeline(
        recorder, "select.mode", [("eco", 6), ("boost", 5.9), ("away", 5), ("home", 1)]
    )

    summary = (
        await _read(recorder, entity_id="select.mode", source="summary", limit=2, **_span(now, 6))
    )["summary"]

    assert [s["state"] for s in summary["states"]] == ["away", "home"]
    assert summary["states_left_out"] == 2


async def test_a_password_field_summary_names_no_value(recorder: HomeAssistant) -> None:
    await _record(recorder, "input_text.wifi_key", "hunter2", "swordfish", mode="password")

    result = await _read(recorder, entity_id="input_text.wifi_key", source="summary")

    assert "hunter2" not in str(result) and "swordfish" not in str(result)
    assert result["summary"]["states"][0]["state"] == "***"


async def test_a_removed_password_field_summary_names_no_value(recorder: HomeAssistant) -> None:
    await _record(recorder, "text.alarm_code", "1234", "5678", mode="password")
    recorder.states.async_remove("text.alarm_code")
    await async_wait_recording_done(recorder)

    result = await _read(recorder, entity_id="text.alarm_code", source="summary")

    assert "1234" not in str(result) and "5678" not in str(result)


async def test_a_summary_walks_past_the_row_cap(
    recorder: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Totals cover every change, not the newest page of them."""
    from custom_components.selora_ai import history_reader

    monkeypatch.setattr(history_reader, "_ROW_CAP", 3)
    states = ["on", "off"] * 6
    now = await _timeline(recorder, "light.busy", [(s, 6 - n * 0.5) for n, s in enumerate(states)])

    summary = (await _read(recorder, entity_id="light.busy", source="summary", **_span(now, 6)))[
        "summary"
    ]

    assert summary["changes"] == 11
    assert {s["state"]: s["periods"] for s in summary["states"]} == {"on": 6, "off": 6}


async def test_a_summary_too_busy_to_finish_says_where_it_stopped(
    recorder: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.selora_ai import history_reader

    monkeypatch.setattr(history_reader, "_ROW_CAP", 2)
    monkeypatch.setattr(history_reader, "_MAX_CHUNKS", 2)
    now = await _timeline(recorder, "sensor.flood", [(str(n), 6 - n * 0.5) for n in range(10)])

    result = await _read(recorder, entity_id="sensor.flood", source="summary", **_span(now, 6))

    assert "range_end" in result
    assert "range_end" in result["range_note"]


async def test_a_summary_has_no_pages(recorder: HomeAssistant) -> None:
    result = await _read(recorder, entity_id="light.hall", source="summary", offset=5)

    assert "no pages" in result["error"]


async def test_an_unknown_id_summary_says_so(recorder: HomeAssistant) -> None:
    result = await _read(recorder, entity_id="light.nope", source="summary")

    assert result["summary"] == {}
    assert "search_entities" in result["note"]


async def test_next_page_pins_the_range(recorder: HomeAssistant) -> None:
    """Paging by offset from a moving `now` would skip the rows that arrive
    between calls; next_page holds both ends where the first page put them."""
    await _record(recorder, "light.hall", "off", "on", "off", "on", "off")

    first = await _read(recorder, entity_id="light.hall", limit=2)
    page = first["next_page"]
    await _record(recorder, "light.hall", "on")
    second = await _read(recorder, **page)

    assert page["start"] == first["start"] and page["end"] == first["end"]
    assert page["offset"] == 2
    assert [c["state"] for c in first["changes"]] == ["on", "off"]
    # Counted from a moving end, the new "on" would have shifted this page.
    assert [c["state"] for c in second["changes"]] == ["on", "off"]


async def test_the_last_page_has_no_next_page(recorder: HomeAssistant) -> None:
    await _record(recorder, "light.hall", "off", "on")

    result = await _read(recorder, entity_id="light.hall")

    assert "next_page" not in result


async def test_changes_sharing_a_timestamp_are_all_counted(recorder: HomeAssistant) -> None:
    """Only a chunk's leading rows can repeat the previous chunk's last one."""
    at = (dt_util.utcnow() - timedelta(hours=1)).timestamp()
    for state in ("off", "on"):
        recorder.states.async_set("light.tie", state, timestamp=at)
        await recorder.async_block_till_done()
    await async_wait_recording_done(recorder)

    summary = (await _read(recorder, entity_id="light.tie", source="summary", hours=2))["summary"]

    assert summary["state_at_end"] == "on"
    assert {s["state"] for s in summary["states"]} == {"off", "on"}


async def test_a_tie_across_a_chunk_edge_is_not_dropped(
    recorder: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recorder reads strictly after a chunk's start: started at the tie,
    the next chunk would never see the tie's last change."""
    from custom_components.selora_ai import history_reader

    monkeypatch.setattr(history_reader, "_ROW_CAP", 3)
    now = await _timeline(
        recorder, "select.scene", [("1", 4), ("2", 3), ("3", 2), ("4", 2), ("5", 1)]
    )

    summary = (await _read(recorder, entity_id="select.scene", source="summary", **_span(now, 4)))[
        "summary"
    ]

    assert {s["state"] for s in summary["states"]} == {"1", "2", "3", "4", "5"}
    assert summary["changes"] == 4
    assert summary["state_at_end"] == "5"


async def test_values_past_the_tally_cap_are_added_up_not_kept(
    recorder: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.selora_ai import history_reader

    monkeypatch.setattr(history_reader, "_MAX_STATES", 2)
    now = await _timeline(recorder, "select.mode", [("a", 4), ("b", 3), ("c", 2), ("d", 1)])

    summary = (await _read(recorder, entity_id="select.mode", source="summary", **_span(now, 4)))[
        "summary"
    ]

    assert {s["state"] for s in summary["states"]} == {"a", "b"}
    assert summary["states_untallied"] == {"periods": 2, "seconds": 2 * 3600}


async def test_unavailable_time_is_listed_after_the_tally_fills(
    recorder: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.selora_ai import history_reader

    monkeypatch.setattr(history_reader, "_MAX_STATES", 2)
    now = await _timeline(
        recorder,
        "sensor.power",
        [("1", 4), ("2", 3), ("3", 2), ("unavailable", 1)],
        unit_of_measurement="W",
    )

    summary = (await _read(recorder, entity_id="sensor.power", source="summary", **_span(now, 4)))[
        "summary"
    ]

    assert summary["states"][0]["state"] == "unavailable"
    assert summary["states"][0]["seconds"] == 3600


async def test_a_statistics_next_page_reads_statistics_again(recorder: HomeAssistant) -> None:
    """Followed alone, next_page asks for the same kind of rows."""
    from homeassistant.components.recorder.models import StatisticMeanType

    _import(
        recorder,
        "sensor.outdoor",
        [
            {"start": _hours_ago(n), "mean": float(n), "min": 0.0, "max": 9.0}
            for n in range(6, 0, -1)
        ],
        mean_type=StatisticMeanType.ARITHMETIC,
    )
    await async_wait_recording_done(recorder)

    first = await _read(
        recorder,
        entity_id="sensor.outdoor",
        source="statistics",
        hours=8,
        limit=2,
        statistic_types=["mean"],
    )
    second = await _read(recorder, **first["next_page"])

    assert first["next_page"]["source"] == "statistics"
    assert second["source"] == "statistics"
    assert [set(r) for r in second["rows"]] == [{"start", "mean"}] * 2
    assert second["rows"][-1]["start"] < first["rows"][0]["start"]
