"""Does a real model finish a dashboard request that spans several cards?

A Pool dashboard is three stacks: a camera with the doors and a salt
chlorinator, then one stack per temperature sensor, both labelled
"Temperature". Asked to tell the sensors apart and drop the dead camera, a
model reading and writing one card a round ran out of rounds before the
camera's stack, and said it could not finish. Graded on the stored dashboard,
never on wording.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.helpers import caller_scope
from custom_components.selora_ai.mcp_server import dashboards as mcp_dashboards

from ..chat_harness import ChatHarness

pytestmark = pytest.mark.eval

_DEAD_CAMERA = "camera.reolink_kitchen_fluent"
_POOL = "sensor.timmerflotte_temp_hmd_sensor_temperature_2"
_POOL_HUMIDITY = "sensor.timmerflotte_temp_hmd_sensor_humidity_2"
_BASEMENT = "sensor.basement_pool_room_temperature"
_BASEMENT_HUMIDITY = "sensor.basement_pool_room_humidity"
_DOOR = "binary_sensor.pool_door"
_PLUG = "switch.aqua_rite_plug"


def _sensor_stack(heading: str, temperature: str, humidity: str) -> dict[str, Any]:
    return {
        "type": "vertical-stack",
        "cards": [
            {"type": "heading", "heading": heading},
            {
                "type": "grid",
                "columns": 2,
                "cards": [
                    {"type": "tile", "entity": temperature, "name": "Temperature"},
                    {"type": "tile", "entity": humidity, "name": "Humidity"},
                ],
            },
            {
                "type": "history-graph",
                "hours_to_show": 24,
                "entities": [
                    {"entity": temperature, "name": "Temperature"},
                    {"entity": humidity, "name": "Humidity"},
                ],
            },
        ],
    }


_DOCUMENT: dict[str, Any] = {
    "views": [
        {
            "title": "Pool",
            "path": "pool",
            "cards": [
                {
                    "type": "vertical-stack",
                    "cards": [
                        {"type": "picture-entity", "entity": _DEAD_CAMERA, "name": "Pool Camera"},
                        {"type": "heading", "heading": "Doors"},
                        {"type": "tile", "entity": _DOOR, "name": "Pool door"},
                        {"type": "heading", "heading": "Aqua Rite"},
                        {"type": "tile", "entity": _PLUG, "name": "Aqua Rite plug"},
                    ],
                },
                _sensor_stack("Pool", _POOL, _POOL_HUMIDITY),
                _sensor_stack("Basement Pool Room", _BASEMENT, _BASEMENT_HUMIDITY),
            ],
        }
    ]
}


async def _pool_dashboard(hass: HomeAssistant) -> Any:
    assert await async_setup_component(hass, "lovelace", {"lovelace": {"mode": "storage"}})
    await hass.async_block_till_done()
    for entity_id, state in (
        (_POOL, "27.5"),
        (_POOL_HUMIDITY, "61"),
        (_BASEMENT, "21.0"),
        (_BASEMENT_HUMIDITY, "55"),
        (_DOOR, "off"),
        (_PLUG, "on"),
    ):
        hass.states.async_set(entity_id, state)
    with caller_scope(True):
        created = await mcp_dashboards._tool_create_dashboard(hass, {"title": "Pool"})
    assert "error" not in created, created
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    dashboard = hass.data[LOVELACE_DATA].dashboards[created["url_path"]]
    await dashboard.async_save(_DOCUMENT)
    return dashboard


def _walk(card: Any) -> list[dict[str, Any]]:
    """The card and every card nested in it."""
    if not isinstance(card, dict):
        return []
    return [card, *(c for inner in card.get("cards") or [] for c in _walk(inner))]


def _labels(cards: list[dict[str, Any]], entity_id: str) -> set[str]:
    """Every name a card gives ``entity_id``, the default "" when it gives none."""
    names: set[str] = set()
    for card in cards:
        if card.get("entity") == entity_id:
            names.add(str(card.get("name") or ""))
        for row in card.get("entities") or []:
            if isinstance(row, dict) and row.get("entity") == entity_id:
                names.add(str(row.get("name") or ""))
            elif row == entity_id:
                names.add("")
    return names


async def test_renames_every_label_and_drops_the_dead_camera(
    hass: HomeAssistant, home: ChatHarness, run: int
) -> None:
    dashboard = await _pool_dashboard(hass)

    turn = await home.live(
        "On my Pool dashboard the Pool and Basement Pool Room sensors are both labelled "
        "Temperature and Humidity. Rename the labels so I can tell them apart, and "
        "remove the broken camera card."
    )

    assert not turn.errors, turn.errors
    called = [c["tool"] for c in turn.tool_calls]
    cards = [
        c for card in (await dashboard.async_load(False))["views"][0]["cards"] for c in _walk(card)
    ]
    failures = []
    if any(c.get("entity") == _DEAD_CAMERA for c in cards):
        failures.append("the dead camera is still on the dashboard")
    for kept in (_DOOR, _PLUG):
        if not _labels(cards, kept):
            failures.append(f"{kept} went with the camera")
    for pool, basement in ((_POOL, _BASEMENT), (_POOL_HUMIDITY, _BASEMENT_HUMIDITY)):
        shared = _labels(cards, pool) & _labels(cards, basement)
        if shared:
            failures.append(f"{pool} and {basement} still share {shared}")
    assert not failures, f"{failures}\ntools: {called}\nreply: {turn.done.get('response')}"
