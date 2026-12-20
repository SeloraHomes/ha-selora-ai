"""A Z-Wave node its network reports dead is offline, whatever its entities show.

Z-Wave JS keeps a dead node's entities available at the last values it sent: a
thermostat that lost its 24 V supply still reads ``heat_cool`` at 71 °F. Only
its ``node_status`` sensor says ``dead``. The Health view and the export's
roster (Connect's device status) both judged entity states alone, so four dead
thermostats read OK for days.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.health_monitor import (
    HealthMonitor,
    _device_unreachable,
    _EntityTrack,
)
from custom_components.selora_ai.health_store import HealthStore
from custom_components.selora_ai.insights_audit import AuditRunner
from custom_components.selora_ai.insights_roster import build_home_roster
from custom_components.selora_ai.radio_liveness import dead_radio_devices

from .conftest import MockStore

_HOME_ID = "3967834321"


@pytest.fixture
def health_store(hass: HomeAssistant) -> Iterator[HealthStore]:
    with patch("custom_components.selora_ai.health_store.Store") as mock_cls:
        mock_cls.return_value = MockStore()
        hs = HealthStore(hass)
        hs._store = MockStore()
        hass.data.setdefault(DOMAIN, {})["e1"] = {"health_store": hs}
        yield hs


@pytest.fixture(autouse=True)
def _no_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "custom_components.selora_ai.health_monitor.HEALTH_UNAVAILABLE_GRACE_SECS", 0
    )


def _thermostat(hass: HomeAssistant, node: int, status: str, name: str) -> dict[str, str]:
    """A Z-Wave thermostat whose entities show live values; ``status`` is the
    node status sensor's state. Returns its device id and entity ids."""
    entry_id = "zwave_e"
    if hass.config_entries.async_get_entry(entry_id) is None:
        MockConfigEntry(domain="zwave_js", entry_id=entry_id, title="Z-Wave").add_to_hass(hass)
    entry = hass.config_entries.async_get_entry(entry_id)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry_id,
        identifiers={("zwave_js", f"{_HOME_ID}-{node}")},
        name=name,
        manufacturer="Trane",
        model="XR524",
    )
    ent_reg = er.async_get(hass)
    base = f"{_HOME_ID}.{node}"
    climate = ent_reg.async_get_or_create(
        "climate", "zwave_js", f"{base}-67-0-setpoint", device_id=device.id, config_entry=entry
    )
    temp = ent_reg.async_get_or_create(
        "sensor",
        "zwave_js",
        f"{base}-49-0-Air temperature",
        device_id=device.id,
        config_entry=entry,
    )
    status_sensor = ent_reg.async_get_or_create(
        "sensor",
        "zwave_js",
        f"{base}.node_status",
        device_id=device.id,
        config_entry=entry,
        entity_category=EntityCategory.DIAGNOSTIC,
    )
    hass.states.async_set(climate.entity_id, "heat_cool", {"current_temperature": 71})
    hass.states.async_set(
        temp.entity_id, "71", {"state_class": "measurement", "unit_of_measurement": "°F"}
    )
    hass.states.async_set(status_sensor.entity_id, status)
    return {
        "device_id": device.id,
        "climate": climate.entity_id,
        "temp": temp.entity_id,
        "status": status_sensor.entity_id,
    }


async def _unavailable(health_store: HealthStore) -> dict[str, dict[str, Any]]:
    sigs = await health_store.get_signals(status="active", kind="unavailable")
    return {s["target"]: s for s in sigs}


def test_dead_radio_devices_reads_the_node_status_sensor(hass: HomeAssistant) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    alive = _thermostat(hass, 3, "alive", "Bedroom Thermostat")
    asleep = _thermostat(hass, 93, "asleep", "Office Thermostat")

    found = dead_radio_devices(hass, er.async_get(hass))

    assert set(found) == {dead["device_id"]}
    ent_reg = er.async_get(hass)
    assert _device_unreachable(hass, ent_reg, dead["device_id"])
    assert not _device_unreachable(hass, ent_reg, alive["device_id"])
    assert not _device_unreachable(hass, ent_reg, asleep["device_id"])


def test_another_integrations_node_status_entity_is_not_read(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="other", entry_id="o").add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id="o", identifiers={("other", "x")}, name="X"
    )
    ent = er.async_get(hass).async_get_or_create(
        "sensor", "other", "x.node_status", device_id=device.id
    )
    hass.states.async_set(ent.entity_id, "dead")

    assert dead_radio_devices(hass, er.async_get(hass)) == {}


@pytest.mark.asyncio
async def test_dead_thermostat_is_offline_on_the_health_view(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    alive = _thermostat(hass, 3, "alive", "Bedroom Thermostat")

    await HealthMonitor(hass, health_store).async_scan(trigger_audit=False)

    sigs = await _unavailable(health_store)
    assert {dead["climate"], dead["temp"]} <= set(sigs)
    assert not {alive["climate"], alive["temp"], alive["status"]} & set(sigs)
    sig = sigs[dead["climate"]]
    assert sig["evidence"]["node_dead"] is True
    assert sig["evidence"]["state"] == "heat_cool"
    assert sig["severity"] == "warning"

    record = await AuditRunner(hass, health_store).async_run()
    offline = [f for f in record["recommendations"] if f["check_id"] == "offline_devices"]
    assert [f["device_id"] for f in offline] == [dead["device_id"]]
    assert offline[0]["title"] == "Hallway Thermostat is offline"
    assert "stopped answering its radio network" in offline[0]["detail"]
    # The diagnostic status sensor is not what the card lists.
    assert dead["status"] not in offline[0]["entities"]


@pytest.mark.asyncio
async def test_outage_starts_when_the_node_was_marked_dead(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    marked = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    hass.states.async_set(dead["status"], "alive", timestamp=marked - 1)
    hass.states.async_set(dead["status"], "dead", timestamp=marked)

    await HealthMonitor(hass, health_store).async_scan(trigger_audit=False)

    secs = (await _unavailable(health_store))[dead["climate"]]["evidence"]["unavailable_seconds"]
    assert 3 * 86400 - 60 <= secs <= 3 * 86400 + 60


@pytest.mark.asyncio
async def test_revived_node_clears_its_outage(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    monitor = HealthMonitor(hass, health_store)
    await monitor.async_scan(trigger_audit=False)
    assert dead["climate"] in await _unavailable(health_store)

    hass.states.async_set(dead["status"], "alive")
    await monitor.async_scan(trigger_audit=False)

    assert not {dead["climate"], dead["temp"]} & set(await _unavailable(health_store))


@pytest.mark.asyncio
async def test_dead_thermostat_is_not_also_reported_quiet(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    monitor = HealthMonitor(hass, health_store)
    # A six-hour reporting cadence, last heard four days ago.
    now = datetime.now(UTC).timestamp()
    for entity_id in (dead["climate"], dead["temp"], dead["status"]):
        track = monitor._tracks.setdefault(entity_id, _EntityTrack())
        track.ema_interval = 6 * 3600
        track.interval_samples = 10
        track.last_update_ts = now - 4 * 86400

    await monitor.async_scan(trigger_audit=False)

    assert await health_store.get_signals(status="active", kind="silent") == []


def test_roster_counts_a_dead_nodes_entities_unavailable(hass: HomeAssistant) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    alive = _thermostat(hass, 3, "alive", "Bedroom Thermostat")
    # A real Z-Wave device ships some entities disabled by default.
    ent_reg = er.async_get(hass)
    for uid in ("-112-0-1", "-112-0-2"):
        ent_reg.async_get_or_create(
            "number",
            "zwave_js",
            f"{_HOME_ID}.2{uid}",
            device_id=dead["device_id"],
            config_entry=hass.config_entries.async_get_entry("zwave_e"),
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        )

    roster = build_home_roster(hass)

    devices = {d["id"]: d for d in roster["devices"]}
    row = devices[dead["device_id"]]
    assert row["entities"] == 5
    # Only the enabled ones are unavailable; disabled ones stay counted apart.
    assert row["unavailable_entities"] == 3
    assert row["disabled_entities"] == 2
    assert devices[alive["device_id"]]["unavailable_entities"] == 0
    entities = {e["entity_id"]: e for e in roster["entities"]}
    assert entities[dead["climate"]]["available"] is False
    # The state stays what Home Assistant shows.
    assert entities[dead["climate"]]["state"] == "heat_cool"
    assert entities[alive["climate"]]["available"] is True
    assert roster["unavailable_total"] == 3


@pytest.mark.asyncio
async def test_long_dead_node_is_never_offered_for_deletion(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    dead = _thermostat(hass, 2, "dead", "Hallway Thermostat")
    marked = (datetime.now(UTC) - timedelta(days=8)).timestamp()
    hass.states.async_set(dead["status"], "alive", timestamp=marked - 1)
    hass.states.async_set(dead["status"], "dead", timestamp=marked)
    await HealthMonitor(hass, health_store).async_scan(trigger_audit=False)

    # Even where the integration would accept a removal, a dead node is not.
    with patch(
        "custom_components.selora_ai.insights_checks.device_is_removable", return_value=True
    ):
        record = await AuditRunner(hass, health_store).async_run()

    (finding,) = [f for f in record["recommendations"] if f["check_id"] == "offline_devices"]
    assert "removable" not in finding
    assert "It's been offline for 8 days." in finding["detail"]
    assert "Remove failed node" in finding["detail"]
