"""Whether a recipe card can say the home is ready for it (``recipes/readiness.py``)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.selora_ai.recipes.readiness import catalog_readiness

LOCKS = {"id": "locks", "kind": "lock", "min_count": 1}
DOOR_SENSORS = {
    "id": "door_sensors",
    "kind": "binary_sensor",
    "device_class": "door",
    "min_count": 0,
}
COLOR_BULBS = {"id": "color_bulbs", "kind": "light", "features": ["color"], "min_count": 1}


async def test_a_home_with_the_devices_is_ready(hass: HomeAssistant) -> None:
    hass.states.async_set("lock.front", "locked")
    hass.states.async_set("lock.back", "locked")
    ready = catalog_readiness(hass, {"roles": [LOCKS, DOOR_SENSORS]})
    # An optional role never blocks, so it is not named.
    assert ready == {
        "ready": True,
        "needs": [{"kind": "device", "label": "locks", "count": 2, "met": True}],
    }


async def test_a_missing_device_is_named_first(hass: HomeAssistant) -> None:
    hass.states.async_set("lock.front", "locked")
    # A light without colour does not count as a colour bulb.
    hass.states.async_set("light.desk", "on", {"supported_color_modes": ["brightness"]})
    ready = catalog_readiness(hass, {"roles": [LOCKS, COLOR_BULBS]})
    assert ready is not None
    assert ready["ready"] is False
    assert ready["needs"][0] == {
        "kind": "device",
        "label": "color bulbs",
        "count": 0,
        "met": False,
    }


async def test_an_integration_counts_once_set_up(hass: HomeAssistant) -> None:
    entry = {"roles": [], "integrations": [{"domain": "teamtracker"}]}
    assert catalog_readiness(hass, entry) == {
        "ready": False,
        "needs": [{"kind": "integration", "label": "teamtracker", "count": 0, "met": False}],
    }
    hass.config.components.add("teamtracker")
    ready = catalog_readiness(hass, entry)
    assert ready is not None
    assert ready["ready"] is True


async def test_an_integration_named_by_its_domain_alone_counts(hass: HomeAssistant) -> None:
    # The manifest's shorthand: a bare domain instead of a mapping.
    ready = catalog_readiness(hass, {"roles": [], "integrations": ["teamtracker"]})
    assert ready == {
        "ready": False,
        "needs": [{"kind": "integration", "label": "teamtracker", "count": 0, "met": False}],
    }


async def test_a_role_that_does_not_parse_gives_no_answer(hass: HomeAssistant) -> None:
    assert catalog_readiness(hass, {"roles": [{"id": "x", "kind": "spaceship"}]}) is None
    bad_match = {"id": "x", "kind": "sensor", "match": "(", "min_count": 1}
    hass.states.async_set("sensor.a", "1")
    assert catalog_readiness(hass, {"roles": [bad_match]}) is None
