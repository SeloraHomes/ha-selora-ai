"""Selora AI Local — one-shot conditional thermostat commands.

"If the guest room is above 23, set the target temperature to 22" is spoken
once, about now: check the condition and act once, or don't act. The intent
classifier files it under ``automation`` (it has an ``if``), where the
numeric-threshold override would build a standing automation instead, and the
1.7B model cannot be trusted with the comparison itself — retrains have flipped
it in both directions. So the comparison is code, here.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .cover_climate import (
    _SELORA_LOCAL_CLIMATE_CONDITION_ABOVE,
    _SELORA_LOCAL_CLIMATE_CONDITION_RE,
)

# A conditional spoken about now.
_ONE_SHOT_IF_RE = re.compile(r"\bif\b", re.IGNORECASE)

# Wording that makes the request standing rather than one-shot.
_RECURRENCE_RE = re.compile(
    r"\b(?:when|whenever|every|each|automatically|from\s+now\s+on|always|"
    r"any\s*time|as\s+soon\s+as|once|while|until)\b",
    re.IGNORECASE,
)

# A change ("gets warmer than", "drops below") is an event to wait for, not a state to check now.
_CHANGE_VERB_RE = re.compile(
    r"\b(?:gets?|getting|goes|going|drops?|dropping|falls?|falling|rises?|rising|"
    r"reaches?|exceeds?|becomes?|climbs?|hits?|crosses|turns)\b",
    re.IGNORECASE,
)

# Asking for a standing rule outright.
_AUTOMATION_REQUEST_RE = re.compile(
    r"\b(?:automations?|automate|rules?|routines?|schedules?|remind)\b", re.IGNORECASE
)

# A negated condition ("is not above 23") reverses the comparison; let the model answer.
_NEGATION_RE = re.compile(r"\b(?:not|never|no\s+longer)\b|n't\b", re.IGNORECASE)

# A second condition this override cannot evaluate ("… and I am home").
_EXTRA_CONDITION_RE = re.compile(
    r"\b(?:and|or|unless|but|except|otherwise|else|instead)\b", re.IGNORECASE
)

# A condition on something other than the room temperature ("if the CO2 is above 900").
_OTHER_MEASUREMENT_RE = re.compile(
    r"\b(?:co2|carbon|humidity|lux|illuminance|brightness|pressure|battery|power|"
    r"energy|watts?|noise|pm\s*2\.?5|pm10|aqi|air\s+quality|vocs?|moisture|wind|"
    r"rain|uv|price|level)\b",
    re.IGNORECASE,
)

# A unit the user spelled out; the request's numbers are then in that unit.
_FAHRENHEIT_RE = re.compile(r"\bfahrenheit\b|°\s*f\b|\b\d+\s*f\b", re.IGNORECASE)
_CELSIUS_RE = re.compile(r"\bcelsius\b|\bcentigrade\b|°\s*c\b|\b\d+\s*c\b", re.IGNORECASE)


def is_one_shot_conditional(msg: str) -> bool:
    """Whether ``msg`` is a conditional about NOW ("if the guest room is above 23, set it to 22").

    It is not when it names recurrence ("when", "whenever", "every time" …), a change
    to wait for ("gets warmer than", "drops below"), or asks for an automation outright.
    """
    return bool(
        _ONE_SHOT_IF_RE.search(msg)
        and not _RECURRENCE_RE.search(msg)
        and not _CHANGE_VERB_RE.search(msg)
        and not _AUTOMATION_REQUEST_RE.search(msg)
    )


# The condition must be about temperature.
_TEMPERATURE_SUBJECT_RE = re.compile(
    r"\b(?:temperature|temp|thermostat|degrees?|warmer|cooler|hotter|colder)\b|°",
    re.IGNORECASE,
)

# The setpoint: "set … to N" first, else "to N" anywhere.
_SET_TO_RE = re.compile(r"\bset\b[^.?!]*?\bto\s+(-?\d+(?:\.\d+)?)\b", re.IGNORECASE)
_TO_N_RE = re.compile(r"\bto\s+(-?\d+(?:\.\d+)?)\b", re.IGNORECASE)

# Any other device in the request: the "set … to N" may be about it, not the thermostat.
_OTHER_DEVICE_RE = re.compile(
    r"\b(?:lights?|lamps?|fans?|blinds?|shades?|curtains?|shutters?|covers?|"
    r"tv|television|speakers?|volume|plugs?|outlets?|switch(?:es)?|"
    r"brightness|humidifier|dehumidifier|vacuum)\b",
    re.IGNORECASE,
)

# The setpoint clause names what it sets: a thermostat or temperature, or a pronoun for one.
_SETPOINT_SUBJECT_RE = re.compile(
    r"\b(?:thermostat|temperature|temp|set\s*point|heat(?:ing|er)?|a/?c|climate|it)\b",
    re.IGNORECASE,
)

# A condition about somewhere other than a room the thermostat can be in.
_OUTDOOR_RE = re.compile(r"\b(?:outside|outdoors?|exterior|external)\b", re.IGNORECASE)

_UNAVAILABLE = frozenset({"unavailable", "unknown", "none", ""})


def _fmt(value: float) -> str:
    return f"{round(value, 1):g}"


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip().lower() not in _UNAVAILABLE:
        try:
            return float(value)
        except ValueError:
            return None
    return None


class _CommandsConditionalClimateMixin:
    """Selora AI Local — one-shot conditional thermostat override (mixed into ``SeloraLocalProvider``)."""

    def _one_shot_conditional_message(self) -> str | None:
        """The lower-cased message when this turn is a one-shot conditional setpoint request, else ``None``."""
        if self._current_chat_kind() not in ("chat_automation", "chat_command"):
            return None
        msg = (self._current_user_message() or "").lower().strip()
        if not msg or "?" in msg:
            return None
        if not is_one_shot_conditional(msg) or _EXTRA_CONDITION_RE.search(msg):
            return None
        if _NEGATION_RE.search(msg) or _OTHER_MEASUREMENT_RE.search(msg):
            return None
        if re.search(r"\bhumid", msg) or not _TEMPERATURE_SUBJECT_RE.search(msg):
            return None
        if _OTHER_DEVICE_RE.search(msg) or _OUTDOOR_RE.search(msg):
            return None
        return msg

    def _registry_area_of(self, entity_id: str) -> str | None:
        """The entity's area id, its own or its device's."""
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er

        entry = er.async_get(self._hass).async_get(entity_id)
        if entry is None:
            return None
        if entry.area_id:
            return entry.area_id
        if entry.device_id:
            device = dr.async_get(self._hass).async_get(entry.device_id)
            return device.area_id if device else None
        return None

    def _areas_named_in(self, msg: str) -> dict[str, str]:
        """Area id → area name for every area whose name or alias ``msg`` names."""
        from homeassistant.helpers import area_registry as ar

        named: dict[str, str] = {}
        for area in ar.async_get(self._hass).async_list_areas():
            for name in (area.name, *(getattr(area, "aliases", None) or ())):
                lowered = str(name or "").strip().lower()
                if len(lowered) >= 3 and re.search(rf"\b{re.escape(lowered)}\b", msg):
                    named[area.id] = area.name
                    break
        return named

    def _resolve_named_climate(
        self, msg: str, climates: list[Any]
    ) -> tuple[Any, str | None] | None:
        """The one climate entity the request names, by name or by area, and the place to call it by.

        ``None`` when none or several match: the model answers instead.
        """
        _eid, _fname, named_state, _len = self._match_named_state(msg, climates)
        named_areas = self._areas_named_in(msg)
        room_words = [
            room for room in self._PRESENCE_ROOM_WORDS if re.search(rf"\b{re.escape(room)}\b", msg)
        ]
        places_named = {name.lower() for name in named_areas.values()} | set(room_words)
        if len(places_named) > 1:
            # "If the kitchen is above 23, set the guest room thermostat to 22": the
            # reading and the target are different rooms.
            return None
        if named_state is not None:
            area_id = self._registry_area_of(named_state.entity_id)
            place = named_areas.get(area_id or "")
            if places_named and place is None:
                # "If the kitchen is above 23, set Nest to 22": the condition is about a
                # room this thermostat is not in, unless its own name says otherwise.
                fname = str((named_state.attributes or {}).get("friendly_name") or "").lower()
                slug = named_state.entity_id.split(".", 1)[-1].replace("_", " ")
                (only_place,) = places_named
                pattern = rf"\b{re.escape(only_place)}\b"
                if not (re.search(pattern, fname) or re.search(pattern, slug)):
                    return None
                return named_state, only_place
            return named_state, place.lower() if place else None
        places = [name.lower() for name in named_areas.values()] + room_words
        matches: list[tuple[Any, str]] = []
        for state in climates:
            area_id = self._registry_area_of(state.entity_id)
            if area_id in named_areas:
                matches.append((state, named_areas[area_id].lower()))
                continue
            fname = str((state.attributes or {}).get("friendly_name") or "").lower()
            slug = state.entity_id.split(".", 1)[-1].replace("_", " ")
            hit = next(
                (
                    place
                    for place in places
                    if re.search(rf"\b{re.escape(place)}\b", fname)
                    or re.search(rf"\b{re.escape(place)}\b", slug)
                ),
                None,
            )
            if hit is not None:
                matches.append((state, hit))
        if len(matches) != 1:
            return None
        return matches[0]

    def _climate_reading(self, climate: Any) -> tuple[float, str] | None:
        """The room temperature by ``climate`` and its unit: its ``current_temperature``, else a temperature sensor in its area."""
        attrs = climate.attributes or {}
        home_unit = str(self._hass.config.units.temperature_unit)
        reading = _as_float(attrs.get("current_temperature"))
        if reading is not None:
            # A climate entity reports in the home's unit.
            return reading, home_unit
        if "current_temperature" in attrs:
            # The thermostat reports a reading, and it is unavailable right now.
            return None
        area_id = self._registry_area_of(climate.entity_id)
        if area_id is None:
            return None
        from homeassistant.helpers import entity_registry as er

        ent_reg = er.async_get(self._hass)
        climate_entry = ent_reg.async_get(climate.entity_id)
        climate_device = climate_entry.device_id if climate_entry else None
        in_area: list[Any] = []
        for state in self._filtered_domain_states("sensor"):
            if str((state.attributes or {}).get("device_class") or "") != "temperature":
                continue
            if self._registry_area_of(state.entity_id) != area_id:
                continue
            entry = ent_reg.async_get(state.entity_id)
            if climate_device and entry is not None and entry.device_id == climate_device:
                in_area = [state]
                break
            in_area.append(state)
        if len(in_area) != 1:
            return None
        sensor = in_area[0]
        reading = _as_float(sensor.state)
        if reading is None:
            return None
        # The request's numbers and climate.set_temperature are in the home's unit, a sensor may not be.
        sensor_unit = (sensor.attributes or {}).get("unit_of_measurement")
        if isinstance(sensor_unit, str) and sensor_unit and sensor_unit != home_unit:
            from homeassistant.exceptions import HomeAssistantError
            from homeassistant.util.unit_conversion import TemperatureConverter

            try:
                reading = TemperatureConverter.convert(reading, sensor_unit, home_unit)
            except HomeAssistantError:
                return None
        return reading, home_unit

    def _maybe_conditional_climate_envelope(self) -> str | None:
        """Check a one-shot thermostat condition now and act once, or don't act.

        "If the temperature in the guest room is above 23 then set the target
        temperature to 22": one ``climate.set_temperature`` when the reading is
        above 23, an answer saying it was left alone otherwise. A reading equal
        to the threshold is neither above nor below it.
        """
        if not self._hass:
            return None
        msg = self._one_shot_conditional_message()
        if msg is None:
            return None
        conditions = list(_SELORA_LOCAL_CLIMATE_CONDITION_RE.finditer(msg))
        if len(conditions) != 1:
            return None
        cond = conditions[0]
        # The setpoint is read with the condition clause removed, so "to" can never pick the threshold.
        rest = msg[: cond.start()] + " " + msg[cond.end() :]
        target_m = _SET_TO_RE.search(rest) or _TO_N_RE.search(rest)
        if target_m is None:
            return None
        # The words before "to N" in its clause say what is set; it must be the thermostat.
        clause_start = max(rest.rfind(sep, 0, target_m.start()) for sep in (",", " then ", " if "))
        if not _SETPOINT_SUBJECT_RE.search(rest[clause_start + 1 : target_m.end()]):
            return None
        climates = self._command_domain_states("climate")
        if not climates:
            return None
        resolved = self._resolve_named_climate(msg, climates)
        if resolved is None:
            return None
        climate, place = resolved
        reading_unit = self._climate_reading(climate)
        if reading_unit is None:
            return None
        reading, unit = reading_unit
        # Numbers spoken in another unit than the home's are not converted; let the model answer.
        spoken_f = bool(_FAHRENHEIT_RE.search(msg))
        spoken_c = bool(_CELSIUS_RE.search(msg))
        if (spoken_f and unit != "°F") or (spoken_c and unit != "°C"):
            return None
        threshold = float(cond.group("val"))
        target = float(target_m.group(1))
        above = " ".join(cond.group("dir").lower().split()) in _SELORA_LOCAL_CLIMATE_CONDITION_ABOVE
        direction = "above" if above else "below"
        holds = reading > threshold if above else reading < threshold

        attrs = climate.attributes or {}
        fname = str(attrs.get("friendly_name") or "").strip() or climate.entity_id
        subject = f"The {place}" if place else fname
        measured = f"{subject} is at {_fmt(reading)}{unit}"
        bound = f"{direction} {_fmt(threshold)}{unit}"
        if not holds:
            setpoint = _as_float(attrs.get("temperature"))
            left = f"at {_fmt(setpoint)}{unit}" if setpoint is not None else "unchanged"
            response = f"{measured}, not {bound}, so I left the {fname} {left}."
            return json.dumps({"intent": "answer", "response": response})
        out_temp: float | int = int(target) if target.is_integer() else round(target, 1)
        call: dict[str, Any] = {
            "service": "climate.set_temperature",
            "target": {"entity_id": climate.entity_id},
            "data": {"temperature": out_temp},
        }
        response = f"{measured}, {bound}: {fname} set to {_fmt(target)}{unit}."
        return json.dumps({"intent": "command", "response": response, "calls": [call]})
