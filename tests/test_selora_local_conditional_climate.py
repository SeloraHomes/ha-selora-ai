"""One-shot conditional thermostat commands on Selora AI Local.

"If the guest room is above 23, set the target temperature to 22" is spoken
once, about now. The classifier files it as an automation (it has an ``if``),
and the 1.7B model can't be trusted to compare a reading with a threshold, so
``_maybe_conditional_climate_envelope`` checks the condition in code and acts
once, or not at all. A standing request ("when …", "whenever …") stays an
automation.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest

from custom_components.selora_ai.llm_client.parsers import parse_architect_response
from custom_components.selora_ai.providers.selora_local import SeloraLocalProvider

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_MODEL_TEXT = json.dumps({"r": "the model's own answer", "q": []})

_IF_THEN = "If the temperature in the guest room is above 23 then set the target temperature to 22"
_TRAILING_IF = "Set the target temperature to 22 in the guest room if it is above 23"


def _register(hass: HomeAssistant, entity_id: str, area_id: str | None) -> None:
    domain, object_id = entity_id.split(".", 1)
    ent_reg = er.async_get(hass)
    entry = ent_reg.async_get_or_create(domain, "test", object_id, suggested_object_id=object_id)
    ent_reg.async_update_entity(entry.entity_id, area_id=area_id)


async def _guest_room(
    hass: HomeAssistant,
    *,
    current: Any = 25,
    setpoint: float = 26,
    sensor: Any = 24.5,
    sensor_unit: str = "°C",
) -> str:
    """The benchmark's guest room: a thermostat and its temperature sensor."""
    area = ar.async_get(hass).async_create("Guest Room")
    attrs: dict[str, Any] = {"friendly_name": "Guest Room Thermostat", "temperature": setpoint}
    if current is not None:
        attrs["current_temperature"] = current
    _register(hass, "climate.guest_room_thermostat", area.id)
    hass.states.async_set("climate.guest_room_thermostat", "heat", attrs)
    _register(hass, "sensor.guest_room_thermostat_temperature", area.id)
    hass.states.async_set(
        "sensor.guest_room_thermostat_temperature",
        str(sensor),
        {
            "friendly_name": "Guest Room Thermostat Temperature",
            "device_class": "temperature",
            "unit_of_measurement": sensor_unit,
        },
    )
    hass.states.async_set("light.guest_room_light", "off", {"friendly_name": "Guest Room Light"})
    return area.id


def _turn(hass: HomeAssistant, message: str, kind: str = "chat_automation") -> dict[str, Any]:
    provider = SeloraLocalProvider(hass, host="http://hub.invalid:8080")
    provider.set_call_kind(kind)
    provider.set_chat_context(user_message=message)
    return json.loads(provider._convert_slim_shape(_MODEL_TEXT))


def _set_temperature(entity_id: str, temperature: float) -> list[dict[str, Any]]:
    return [
        {
            "service": "climate.set_temperature",
            "target": {"entity_id": entity_id},
            "data": {"temperature": temperature},
        }
    ]


# ── The benchmark pair ──────────────────────────────────────────────────────


async def test_condition_met_sets_the_thermostat_once(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, _IF_THEN)
    assert out["intent"] == "command"
    assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 22)
    assert out["response"] == (
        "The guest room is at 25°C, above 23°C: Guest Room Thermostat set to 22°C."
    )


async def test_condition_not_met_leaves_it_alone(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=21)
    out = _turn(hass, _TRAILING_IF)
    assert out == {
        "intent": "answer",
        "response": (
            "The guest room is at 21°C, not above 23°C, so I left the "
            "Guest Room Thermostat at 26°C."
        ),
    }


@pytest.mark.parametrize("message", [_IF_THEN, _TRAILING_IF])
@pytest.mark.parametrize("current", [21, 25])
async def test_both_phrasings_answer_the_reading(
    hass: HomeAssistant, message: str, current: float
) -> None:
    await _guest_room(hass, current=current)
    out = _turn(hass, message)
    assert ("calls" in out) is (current > 23)


async def test_the_command_survives_the_command_policy(hass: HomeAssistant) -> None:
    """Emitted through the shared command envelope, so the policy reads it."""
    await _guest_room(hass, current=25)
    provider = SeloraLocalProvider(hass, host="http://hub.invalid:8080")
    provider.set_call_kind("chat_automation")
    provider.set_chat_context(user_message=_IF_THEN)
    converted = (
        provider.extract_text_response(
            {"choices": [{"message": {"role": "assistant", "content": _MODEL_TEXT}}]}
        )
        or ""
    )
    entities = [
        {"entity_id": s.entity_id, "state": s.state, "attributes": dict(s.attributes)}
        for s in hass.states.async_all()
    ]
    parsed = parse_architect_response(converted, hass, entities)
    assert parsed["intent"] == "command"
    assert parsed["calls"] == _set_temperature("climate.guest_room_thermostat", 22)


# ── Direction, units, the boundary ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("current", "acts"),
    [(16, True), (18, False), (20, False)],
)
async def test_below(hass: HomeAssistant, current: float, acts: bool) -> None:
    await _guest_room(hass, current=current, setpoint=17)
    out = _turn(hass, "if the guest room is colder than 18, set the thermostat to 21")
    if acts:
        assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 21)
        assert out["response"] == (
            f"The guest room is at {current}°C, below 18°C: Guest Room Thermostat set to 21°C."
        )
    else:
        assert "calls" not in out
        assert out["response"] == (
            f"The guest room is at {current}°C, not below 18°C, so I left the "
            "Guest Room Thermostat at 17°C."
        )


async def test_a_reading_at_the_threshold_is_not_above_it(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=23)
    out = _turn(hass, _IF_THEN)
    assert "calls" not in out
    assert out["response"].startswith("The guest room is at 23°C, not above 23°C")


async def test_fahrenheit_home(hass: HomeAssistant) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    await _guest_room(hass, current=78, setpoint=76)
    out = _turn(hass, "if the guest room temperature is over 75, set it to 72")
    assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 72)
    assert out["response"] == (
        "The guest room is at 78°F, above 75°F: Guest Room Thermostat set to 72°F."
    )


async def test_falls_back_to_the_area_sensor(hass: HomeAssistant) -> None:
    """No ``current_temperature`` on the thermostat: the area's sensor reads the room."""
    await _guest_room(hass, current=None, sensor=25)
    out = _turn(hass, _IF_THEN)
    assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 22)
    assert out["response"].startswith("The guest room is at 25°C, above 23°C")


@pytest.mark.parametrize(("sensor_f", "acts"), [(77, True), (71.6, False)])
async def test_a_sensor_in_another_unit_is_converted(
    hass: HomeAssistant, sensor_f: float, acts: bool
) -> None:
    """A °F sensor in a °C home: 77°F is 25°C (above 23), 71.6°F is 22°C (not)."""
    await _guest_room(hass, current=None, sensor=sensor_f, sensor_unit="°F")
    out = _turn(hass, _IF_THEN)
    assert ("calls" in out) is acts
    reading = "25°C" if acts else "22°C"
    assert out["response"].startswith(f"The guest room is at {reading}")


@pytest.mark.parametrize("current", ["unavailable", None])
async def test_no_reading_lets_the_model_answer(hass: HomeAssistant, current: Any) -> None:
    await _guest_room(hass, current=current, sensor="unavailable")
    out = _turn(hass, _IF_THEN)
    # Not ours, and not a light-switching automation either: the model's reply stands.
    assert "calls" not in out
    assert "automation" not in out


# ── Which thermostat ────────────────────────────────────────────────────────


async def test_two_thermostats_in_the_room_fall_through(hass: HomeAssistant) -> None:
    area_id = await _guest_room(hass, current=25)
    _register(hass, "climate.guest_room_radiator", area_id)
    hass.states.async_set(
        "climate.guest_room_radiator",
        "heat",
        {"friendly_name": "Radiator", "current_temperature": 25, "temperature": 20},
    )
    out = _turn(hass, _IF_THEN)
    assert "calls" not in out


async def test_no_room_named_falls_through(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, "if it is above 23 then set the target temperature to 22")
    assert "calls" not in out


@pytest.mark.parametrize(
    "message",
    [
        # The condition is about somewhere else than the thermostat's room.
        "if the outside temperature is above 23, set the guest room thermostat to 22",
        "if the kitchen temperature is above 23, set the guest room thermostat to 22",
        # The "set … to N" is about another device.
        "if the guest room temperature is above 23, set the lights to 50",
        "if the guest room temperature is above 23, set the fan to 3",
        # It names nothing that takes a setpoint.
        "if the guest room temperature is above 23, set the mode to 2",
    ],
)
async def test_not_a_thermostat_setpoint_falls_through(hass: HomeAssistant, message: str) -> None:
    await _guest_room(hass, current=25)
    ar.async_get(hass).async_create("Kitchen")
    out = _turn(hass, message)
    assert "calls" not in out or all(
        call["service"] != "climate.set_temperature" for call in out["calls"]
    )


@pytest.mark.parametrize(
    "message",
    [
        # A second condition it cannot evaluate.
        "if the guest room temperature is above 23 and I am home, set the thermostat to 22",
        # Numbers in a unit the home does not use.
        "if the guest room is above 75 degrees fahrenheit, set the thermostat to 72",
        "if the guest room is above 75°F, set the thermostat to 72°F",
    ],
)
async def test_what_it_cannot_check_falls_through(hass: HomeAssistant, message: str) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, message)
    assert "calls" not in out


async def test_spoken_unit_matching_the_home_is_fine(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, "if the guest room is above 23°C, set the thermostat to 22")
    assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 22)


async def test_unresolved_one_shot_is_not_made_an_automation(hass: HomeAssistant) -> None:
    """No reading for the guest room, but another temperature sensor exists: the
    model answers, rather than a standing rule that changes the thermostat later."""
    await _guest_room(hass, current="unavailable", sensor="unavailable")
    hass.states.async_set(
        "sensor.kitchen_temperature",
        "20",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
    )
    out = _turn(hass, _IF_THEN)
    assert "calls" not in out
    assert "automation" not in out


@pytest.mark.parametrize(
    "message",
    [
        "create an automation: if the guest room temperature is above 23, set the target temperature to 22",
        "if the guest room temperature goes above 23, set the target temperature to 22",
        "if it gets warmer than 23 in the guest room, set the target temperature to 22",
    ],
)
async def test_standing_wording_is_not_one_shot(hass: HomeAssistant, message: str) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, message)
    assert "calls" not in out
    assert out["intent"] == "automation"
    assert out["automation"]["actions"][0]["service"] == "climate.set_temperature"


@pytest.mark.parametrize(
    "message",
    [
        "if the guest room temperature is not above 23, set the thermostat to 22",
        "if the guest room isn't above 23, set the thermostat to 22",
        # A thermostat named outright, in another room than the condition's.
        "if the kitchen temperature is above 23, set the nest thermostat to 22",
    ],
)
async def test_negated_or_mismatched_conditions_fall_through(
    hass: HomeAssistant, message: str
) -> None:
    await _guest_room(hass, current=25)
    ar.async_get(hass).async_create("Kitchen")
    hallway = ar.async_get(hass).async_create("Hallway")
    _register(hass, "climate.nest_thermostat", hallway.id)
    hass.states.async_set(
        "climate.nest_thermostat",
        "heat",
        {"friendly_name": "Nest Thermostat", "current_temperature": 25, "temperature": 20},
    )
    out = _turn(hass, message)
    assert "calls" not in out


async def test_a_named_thermostat_in_the_named_room(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, "if the guest room is above 23, set the guest room thermostat to 22")
    assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 22)


@pytest.mark.parametrize(
    "message",
    [
        "if the guest room co2 is above 23, set the target temperature to 22",
        "if the guest room temperature is above 23, set the thermostat to 22, otherwise set it to 20",
    ],
)
async def test_other_measurements_and_alternatives_fall_through(
    hass: HomeAssistant, message: str
) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, message)
    assert "calls" not in out


async def test_on_a_command_turn_too(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, _IF_THEN, kind="chat_command")
    assert out["calls"] == _set_temperature("climate.guest_room_thermostat", 22)


# ── Standing requests stay automations ──────────────────────────────────────


@pytest.mark.parametrize(
    ("message", "service", "data"),
    [
        (
            "when the temperature drops below 18, turn up the thermostat",
            "climate.turn_on",
            {},
        ),
        (
            "whenever the humidity goes above 70 percent, turn on the fan",
            "fan.turn_on",
            {},
        ),
        (
            "when the guest room temperature goes above 23, set the target temperature to 22",
            "climate.set_temperature",
            {"temperature": 22},
        ),
        (
            "every time the guest room is above 23, set the target temperature to 22",
            "climate.set_temperature",
            {"temperature": 22},
        ),
    ],
)
async def test_standing_requests_stay_automations(
    hass: HomeAssistant, message: str, service: str, data: dict[str, Any]
) -> None:
    await _guest_room(hass, current=25)
    hass.states.async_set("fan.guest_room_fan", "off", {"friendly_name": "Guest Room Fan"})
    hass.states.async_set(
        "sensor.guest_room_humidity",
        "60",
        {"device_class": "humidity", "unit_of_measurement": "%"},
    )
    out = _turn(hass, message)
    assert out["intent"] == "automation"
    action = out["automation"]["actions"][0]
    assert action["service"] == service
    assert action["data"] == data
    assert out["automation"]["triggers"][0]["trigger"] == "numeric_state"


async def test_a_decimal_threshold_is_kept(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, "when the temperature goes above 23.5, set the target temperature to 22")
    assert out["automation"]["triggers"][0]["above"] == 23.5
    assert out["automation"]["actions"][0]["data"] == {"temperature": 22}


@pytest.mark.parametrize(
    "message",
    [
        "when the temperature rises above 23, set the brightness to 50",
        "when the thermostat reads above 23, set the brightness to 50",
    ],
)
async def test_a_non_temperature_set_to_is_not_a_setpoint(
    hass: HomeAssistant, message: str
) -> None:
    await _guest_room(hass, current=25)
    out = _turn(hass, message)
    if "automation" in out:
        assert out["automation"]["actions"][0]["service"] != "climate.set_temperature"


async def test_the_set_clause_room_picks_the_thermostat(hass: HomeAssistant) -> None:
    await _guest_room(hass, current=25)
    hass.states.async_set(
        "climate.living_room_thermostat",
        "heat",
        {"friendly_name": "Living Room Thermostat", "current_temperature": 21},
    )
    hass.states.async_set(
        "climate.bedroom_thermostat",
        "heat",
        {"friendly_name": "Bedroom Thermostat", "current_temperature": 21},
    )
    out = _turn(
        hass,
        "when the living room temperature goes above 23, set the bedroom thermostat to 22",
    )
    action = out["automation"]["actions"][0]
    assert action["target"] == {"entity_id": "climate.bedroom_thermostat"}
    assert action["data"] == {"temperature": 22}


async def test_an_unresolvable_action_is_not_a_light(hass: HomeAssistant) -> None:
    """A numeric automation whose action names no device never falls back to a light."""
    await _guest_room(hass, current=25)
    out = _turn(hass, "when the temperature goes above 23, turn it on")
    assert "automation" not in out
