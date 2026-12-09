"""How an entity's name and state read in a sentence.

A binary sensor's state is ``on`` or ``off`` whatever it senses; Home
Assistant's own UI says what that means through the device class ("Open",
"Wet", "Detected"). Shown raw, "is the back door open?" was answered "No,
Back Door Sensor Back Door is on.", which is wrong twice: ``on`` IS open,
and the name says the device twice. The words are for what a person is
told; Selora AI Local's entity lines keep ``on``/``off`` beside the device
class, the format its model reads (``docs/dev/selora-local-prompts.md``).

The name comes from Home Assistant joining the device's name to the
entity's: "Back Door Sensor" + "Back Door". Where one already contains the
other, the longer one says it all.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

# device_class -> (word for "on", word for "off"), as Home Assistant's
# frontend renders them. A class missing here keeps "on"/"off".
BINARY_SENSOR_STATE_WORDS: dict[str, tuple[str, str]] = {
    "battery": ("low", "normal"),
    "battery_charging": ("charging", "not charging"),
    "carbon_monoxide": ("detected", "clear"),
    "cold": ("cold", "normal"),
    "connectivity": ("connected", "disconnected"),
    "door": ("open", "closed"),
    "garage_door": ("open", "closed"),
    "gas": ("detected", "clear"),
    "heat": ("hot", "normal"),
    "light": ("light detected", "no light"),
    "lock": ("unlocked", "locked"),
    "moisture": ("wet", "dry"),
    "motion": ("detected", "clear"),
    "moving": ("moving", "not moving"),
    "occupancy": ("detected", "clear"),
    "opening": ("open", "closed"),
    "plug": ("plugged in", "unplugged"),
    "presence": ("home", "away"),
    "problem": ("problem", "OK"),
    "running": ("running", "not running"),
    "safety": ("unsafe", "safe"),
    "smoke": ("detected", "clear"),
    "sound": ("detected", "clear"),
    "tamper": ("tampering detected", "clear"),
    "update": ("update available", "up-to-date"),
    "vibration": ("detected", "clear"),
    "window": ("open", "closed"),
}


def state_word(entity_id: str, state: str, device_class: object = None) -> str:
    """``state`` as a person would say it: a binary sensor's through its device class."""
    if not entity_id.startswith("binary_sensor.") or state not in ("on", "off"):
        return state
    words = BINARY_SENSOR_STATE_WORDS.get(str(device_class or ""))
    if words is None:
        return state
    return words[0] if state == "on" else words[1]


def display_name(hass: HomeAssistant | None, entity_id: str, friendly_name: str) -> str:
    """``friendly_name`` without the device's name repeated in front of the entity's.

    "Back Door Sensor Back Door" reads "Back Door Sensor"; "Hue Bulb Hue Bulb
    Light" reads "Hue Bulb Light". A name that is not the device name joined to an
    entity name it overlaps with is returned unchanged.
    """
    if hass is None or not friendly_name:
        return friendly_name
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or not entry.has_entity_name or not entry.device_id:
        return friendly_name
    device = dr.async_get(hass).async_get(entry.device_id)
    device_name = (device.name_by_user or device.name) if device else None
    own_name = entry.name or entry.original_name
    if not device_name or not isinstance(own_name, str) or not own_name:
        return friendly_name
    if friendly_name != f"{device_name} {own_name}":
        return friendly_name
    device_folded, own_folded = device_name.casefold(), own_name.casefold()
    if device_folded in own_folded:
        return own_name
    if own_folded in device_folded:
        return device_name
    return friendly_name
