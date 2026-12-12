"""The models repo's ``selora`` benchmark home, built in a test hass.

A three-floor house (Basement / Ground / Upstairs) copied from
``eval/datasets/selora/large-home/_fixtures.yaml`` in selora-ai/models, cut to
the devices the regression tests in ``test_selora_local_large_home.py`` touch
and their near-namesakes. Each entity is registered under its device the way
the benchmark's synthetic home does it: ``has_entity_name`` off, so its
friendly name is its own ("Back Door", on the device "Back Door Sensor"), and
areas reach entities through their device. ``joined_names`` registers them the
way most integrations do instead, where Home Assistant joins the device's name
to the entity's ("Back Door Sensor Back Door").

``LargeHomeTurn`` drives one Assist turn through a real ``LLMClient`` and
``SeloraLocalProvider``, stubbing only the completion: it records the user
turn the model would have been sent and answers with ``reply``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity
from homeassistant.components.todo.const import DATA_COMPONENT as TODO_COMPONENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai import _collect_entity_states
from custom_components.selora_ai.const import (
    CONF_COMMAND_HANDLERS_ENABLED,
    CONF_ENTRY_TYPE,
    CONF_LLM_PROVIDER,
    DOMAIN,
    ENTRY_TYPE_LLM,
)
from custom_components.selora_ai.conversation import speaker_location
from custom_components.selora_ai.llm_client import LLMClient
from custom_components.selora_ai.providers import create_provider

FLOORS = ("Basement", "Ground", "Upstairs")

AREAS: dict[str, str] = {
    "Basement": "Basement",
    "Laundry Room": "Basement",
    "Basement Stairs": "Basement",
    "Kitchen": "Ground",
    "Living Room": "Ground",
    "Dining Room": "Ground",
    "Hallway": "Ground",
    "Entry": "Ground",
    "Office": "Ground",
    "Garage": "Ground",
    "Front Porch": "Ground",
    "Backyard": "Ground",
    "Upstairs Hallway": "Upstairs",
    "Primary Bedroom": "Upstairs",
    "Primary Bathroom": "Upstairs",
    "Kids Room": "Upstairs",
    "Kids Bathroom": "Upstairs",
    "Guest Room": "Upstairs",
}

# (entity_id, device name, entity name or None for the device's own, area,
#  state, attributes)
_ENTITIES: tuple[tuple[str, str, str | None, str, str, dict[str, Any]], ...] = (
    ("light.kitchen_ceiling_light", "Kitchen Ceiling Light", None, "Kitchen", "off", {}),
    ("light.kitchen_island_pendants", "Kitchen Island Pendants", None, "Kitchen", "off", {}),
    (
        "light.kitchen_under_cabinet_lights",
        "Kitchen Under Cabinet Lights",
        None,
        "Kitchen",
        "off",
        {},
    ),
    (
        "light.living_room_ceiling_light",
        "Living Room Ceiling Light",
        None,
        "Living Room",
        "off",
        {},
    ),
    ("light.living_room_floor_lamp", "Living Room Floor Lamp", None, "Living Room", "off", {}),
    ("light.dining_room_chandelier", "Dining Room Chandelier", None, "Dining Room", "off", {}),
    ("light.hallway_light", "Hallway Light", None, "Hallway", "off", {}),
    ("light.entry_light", "Entry Light", None, "Entry", "off", {}),
    ("light.office_lamp", "Office Lamp", None, "Office", "off", {}),
    ("light.office_desk_lamp", "Office Desk Lamp", None, "Office", "off", {}),
    ("light.office_ceiling_light", "Office Ceiling Light", None, "Office", "off", {}),
    ("light.garage_light", "Garage Light", None, "Garage", "off", {}),
    ("light.front_porch_light", "Front Porch Light", None, "Front Porch", "off", {}),
    ("light.patio_lights", "Patio Lights", None, "Backyard", "off", {}),
    ("light.basement_lights", "Basement Lights", None, "Basement", "off", {}),
    ("light.basement_stair_light", "Basement Stair Light", None, "Basement Stairs", "off", {}),
    ("light.laundry_light", "Laundry Light", None, "Laundry Room", "off", {}),
    ("light.upstairs_hallway_light", "Upstairs Hallway Light", None, "Upstairs Hallway", "off", {}),
    (
        "light.primary_bedroom_ceiling_light",
        "Primary Bedroom Ceiling Light",
        None,
        "Primary Bedroom",
        "off",
        {},
    ),
    (
        "light.primary_bedroom_nightstand_lamp",
        "Primary Bedroom Nightstand Lamp",
        None,
        "Primary Bedroom",
        "off",
        {},
    ),
    (
        "light.primary_bathroom_vanity_light",
        "Primary Bathroom Vanity Light",
        None,
        "Primary Bathroom",
        "off",
        {},
    ),
    ("light.kids_room_light", "Kids Room Light", None, "Kids Room", "off", {}),
    ("light.kids_room_nightlight", "Kids Room Nightlight", None, "Kids Room", "off", {}),
    ("light.kids_bathroom_light", "Kids Bathroom Light", None, "Kids Bathroom", "off", {}),
    ("light.guest_room_light", "Guest Room Light", None, "Guest Room", "off", {}),
    (
        "climate.main_floor_thermostat",
        "Main Floor Thermostat",
        None,
        "Hallway",
        "heat",
        {"current_temperature": 20, "temperature": 21, "hvac_modes": ["off", "heat"]},
    ),
    (
        "climate.upstairs_thermostat",
        "Upstairs Thermostat",
        None,
        "Upstairs Hallway",
        "heat",
        {"current_temperature": 22, "temperature": 22, "hvac_modes": ["off", "heat"]},
    ),
    (
        "climate.basement_mini_split",
        "Basement Mini Split",
        None,
        "Basement",
        "heat",
        {"current_temperature": 18, "temperature": 19, "hvac_modes": ["off", "heat"]},
    ),
    (
        "cover.living_room_blinds",
        "Living Room Blinds",
        None,
        "Living Room",
        "closed",
        {"current_position": 0, "device_class": "blind", "supported_features": 15},
    ),
    (
        "cover.office_blinds",
        "Office Blinds",
        None,
        "Office",
        "closed",
        {"current_position": 0, "device_class": "blind", "supported_features": 15},
    ),
    (
        "cover.garage_door",
        "Garage Door",
        None,
        "Garage",
        "closed",
        {"device_class": "garage", "supported_features": 3},
    ),
    ("fan.office_fan", "Office Fan", None, "Office", "off", {"supported_features": 49}),
    ("media_player.office_speaker", "Office Speaker", None, "Office", "idle", {}),
    (
        "fan.primary_bedroom_fan",
        "Primary Bedroom Fan",
        None,
        "Primary Bedroom",
        "off",
        {"supported_features": 49},
    ),
    ("switch.christmas_lights", "Christmas Lights", None, "Front Porch", "off", {}),
    ("lock.back_door_lock", "Back Door Lock", None, "Kitchen", "locked", {}),
    (
        "binary_sensor.front_door",
        "Front Door Sensor",
        "Front Door",
        "Hallway",
        "off",
        {"device_class": "door"},
    ),
    (
        "binary_sensor.back_door",
        "Back Door Sensor",
        "Back Door",
        "Kitchen",
        "off",
        {"device_class": "door"},
    ),
    (
        "binary_sensor.kitchen_window",
        "Kitchen Window Sensor",
        "Kitchen Window",
        "Kitchen",
        "off",
        {"device_class": "window"},
    ),
    (
        "binary_sensor.water_heater_leak",
        "Water Heater Leak Sensor",
        "Water Heater Leak",
        "Basement",
        "off",
        {"device_class": "moisture"},
    ),
)


def friendly_name(device: str, name: str | None, *, joined: bool) -> str:
    """Home Assistant's friendly name for an entity named under a device."""
    if name is None:
        return device
    return f"{device} {name}" if joined else name


def build_large_home(
    hass: HomeAssistant, states: dict[str, str] | None = None, *, joined_names: bool = False
) -> dict[str, str]:
    """Register the floors, areas, devices and entities, and set their states.

    Returns each device's registry id by its name, for a speaker.
    """
    states = states or {}
    entry = MockConfigEntry(domain="synthetic_home")
    entry.add_to_hass(hass)
    floor_reg = fr.async_get(hass)
    area_reg = ar.async_get(hass)
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    floor_ids = {name: floor_reg.async_create(name).floor_id for name in FLOORS}
    area_ids = {
        name: area_reg.async_create(name, floor_id=floor_ids[floor]).id
        for name, floor in AREAS.items()
    }
    device_ids: dict[str, str] = {}
    for entity_id, device, name, area, state, attrs in _ENTITIES:
        domain, object_id = entity_id.split(".", 1)
        dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={("synthetic_home", device)},
            name=device,
        )
        dev_reg.async_update_device(dev.id, area_id=area_ids[area])
        device_ids[device] = dev.id
        ent_reg.async_get_or_create(
            domain,
            "synthetic_home",
            object_id,
            suggested_object_id=object_id,
            config_entry=entry,
            device_id=dev.id,
            has_entity_name=joined_names,
            original_name=name if joined_names else friendly_name(device, name, joined=False),
        )
        hass.states.async_set(
            entity_id,
            states.get(entity_id, state),
            {"friendly_name": friendly_name(device, name, joined=joined_names), **attrs},
        )
    return device_ids


class _TodoList(TodoListEntity):
    def __init__(self, entity_id: str, name: str, items: list[str]) -> None:
        self.entity_id = entity_id
        self._attr_name = name
        self._attr_todo_items = [
            TodoItem(summary=summary, uid=str(i), status=TodoItemStatus.NEEDS_ACTION)
            for i, summary in enumerate(items)
        ]


async def add_todo_lists(hass: HomeAssistant) -> None:
    """The home's three lists: Costco holds two open items, the others none."""
    assert await async_setup_component(hass, "todo", {})
    await hass.data[TODO_COMPONENT].async_add_entities(
        [
            _TodoList("todo.shopping_list", "Shopping List", []),
            _TodoList("todo.costco", "Costco", ["Olive oil", "Dog food"]),
            _TodoList("todo.chores", "Chores", []),
        ]
    )
    await hass.async_block_till_done()


@dataclass
class LargeHomeTurn:
    """What one Assist turn sent the model and what it answered."""

    result: dict[str, Any]
    kind: str | None
    user_turn: str | None

    @property
    def calls(self) -> list[dict[str, Any]]:
        return list(self.result.get("calls") or [])


async def run_turn(
    hass: HomeAssistant,
    message: str,
    *,
    reply: str | dict[str, Any] | None = None,
    handlers: bool = True,
    speaker_device_id: str | None = None,
) -> LargeHomeTurn:
    """One Assist turn: real client and provider, a canned completion.

    ``speaker_device_id`` is the Assist device the sentence was said to.
    """
    if not hass.config_entries.async_entries(DOMAIN):
        MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ENTRY_TYPE: ENTRY_TYPE_LLM, CONF_LLM_PROVIDER: "selora_local"},
            options={CONF_COMMAND_HANDLERS_ENABLED: handlers},
        ).add_to_hass(hass)
    if reply is None:
        reply = {"r": "The model's own answer.", "q": []}
    text = reply if isinstance(reply, str) else json.dumps(reply)
    provider = create_provider("selora_local", hass)
    seen: dict[str, Any] = {}

    async def send_request(*_args: Any, **_kwargs: Any) -> tuple[str | None, str | None]:
        seen["kind"] = provider._call_kind.get()
        seen["turn"] = provider._build_training_user_content()
        converted = provider.extract_text_response(
            {"choices": [{"message": {"role": "assistant", "content": text}}]}
        )
        return converted, None

    provider.send_request = send_request  # type: ignore[method-assign]
    result = await LLMClient(hass, provider).architect_chat(
        message,
        entities=_collect_entity_states(hass),
        for_assist=True,
        speaker=speaker_location(hass, speaker_device_id),
    )
    return LargeHomeTurn(result=result, kind=seen.get("kind"), user_turn=seen.get("turn"))
