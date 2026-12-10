"""Does a real model build an automation from what it was given, in a home too
big to show whole?

Past the entity cap the prompt keeps the devices a request needs but does not
name (need pinning, need_decisions.py): the motion sensor behind "quand
quelqu'un passe". Each search the model makes for a device it already holds is
a whole model round, longer than the decision that kept it. So each case checks
the automation is right AND counts the searches, printing them to compare two
prompts.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
import pytest
import yaml

from ..chat_harness import ChatHarness

pytestmark = pytest.mark.eval

# room -> its lights, a few per room as a home has them
_LIGHTS = {
    "Kitchen": ("Ceiling", "Island", "Under Cabinet"),
    "Living Room": ("Ceiling", "Floor Lamp", "Reading Lamp"),
    "Hallway": ("Ceiling", "Night Light"),
    "Bedroom": ("Ceiling", "Bedside Left", "Bedside Right"),
    "Office": ("Ceiling", "Desk Lamp"),
    "Bathroom": ("Ceiling", "Mirror"),
    "Garage": ("Ceiling",),
}
_MOTION = {
    "binary_sensor.backyard_motion": ("Backyard Motion", "Backyard"),
    "binary_sensor.front_door_motion": ("Front Door Motion", "Entrance"),
    "binary_sensor.garage_motion": ("Garage Motion", "Garage"),
    "binary_sensor.hallway_motion": ("Hallway Motion", "Hallway"),
    "binary_sensor.driveway_camera_motion": ("Driveway Camera Motion", None),
}
_DOORS = {
    "binary_sensor.front_door_contact": ("Front Door Contact", "Entrance"),
    "binary_sensor.patio_door_contact": ("Patio Door Contact", "Living Room"),
}
_SEARCH_TOOLS = {"search_entities", "find_entities_by_area", "get_home_snapshot", "list_entities"}


def _for_sensor(arguments: dict[str, object]) -> bool:
    """A search for a binary sensor: the trigger the prompt already holds."""
    text = " ".join(str(v) for v in arguments.values()).lower()
    return "binary_sensor" in text or any(w in text for w in ("motion", "door", "contact"))


async def _big_home(hass: HomeAssistant) -> None:
    """A home past the 500 entities the cloud prompt keeps: a few lights per
    room, the trigger sensors, and the per-outlet power readings that make up
    most of a real hub."""
    entities = er.async_get(hass)
    areas = ar.async_get(hass)

    def add(entity_id: str, attrs: dict[str, object], area: str | None, state: str = "off") -> None:
        domain, object_id = entity_id.split(".", 1)
        entry = entities.async_get_or_create(
            domain, "eval", entity_id, suggested_object_id=object_id
        )
        if area:
            entities.async_update_entity(
                entry.entity_id, area_id=areas.async_get_or_create(area).id
            )
        hass.states.async_set(entity_id, state, attrs)

    for room, names in _LIGHTS.items():
        for name in names:
            slug = f"{room} {name}".lower().replace(" ", "_")
            add(
                f"light.{slug}",
                {"friendly_name": f"{room} {name}", "supported_color_modes": ["onoff"]},
                room,
            )
    for entity_id, (name, area) in _MOTION.items():
        add(entity_id, {"friendly_name": name, "device_class": "motion"}, area)
    for entity_id, (name, area) in _DOORS.items():
        add(entity_id, {"friendly_name": name, "device_class": "door"}, area)
    for i in range(280):
        add(f"switch.outlet_{i:03d}", {"friendly_name": f"Smart Outlet {i:03d}"}, None)
        add(
            f"sensor.outlet_{i:03d}_power",
            {
                "friendly_name": f"Smart Outlet {i:03d} Power",
                "device_class": "power",
                "unit_of_measurement": "W",
            },
            None,
            state="3.1",
        )
    await hass.async_block_till_done()


# (request, the trigger entity the automation must use)
_CASES = [
    ("allume la cuisine quand quelqu'un passe dans le jardin", "binary_sensor.backyard_motion"),
    ("allume le salon quand la porte-fenêtre s'ouvre", "binary_sensor.patio_door_contact"),
    (
        "turn on the hallway lights when someone walks in the backyard",
        "binary_sensor.backyard_motion",
    ),
]


@pytest.mark.parametrize(("message", "trigger"), _CASES, ids=[c[0][:40] for c in _CASES])
async def test_automation_from_pinned_devices(
    hass: HomeAssistant, home: ChatHarness, message: str, trigger: str, run: int
) -> None:
    await _big_home(hass)

    turn = await home.live(message)

    tools = [(c["tool"], c["arguments"]) for c in turn.tool_calls]
    searches = [t for t in tools if t[0] in _SEARCH_TOOLS]
    for_sensor = [t for t in searches if _for_sensor(t[1])]
    print(  # noqa: T201 -- the eval's report
        f"\n{message!r}: {len(for_sensor)} sensor search(es) of {len(searches)} {searches}"
    )
    proposal = yaml.safe_load(str(turn.done.get("automation_yaml") or "")) or {}
    triggers = proposal.get("triggers") or proposal.get("trigger") or []
    used = {
        eid
        for t in triggers
        for eid in (
            [t.get("entity_id")]
            if isinstance(t.get("entity_id"), str)
            else t.get("entity_id") or []
        )
    }
    assert trigger in used, (
        f"triggers: {triggers}\ntools: {tools}\nreply: {turn.done.get('response')}"
    )
