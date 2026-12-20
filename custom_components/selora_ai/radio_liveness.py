"""Devices their radio network reports dead while Home Assistant shows them fine.

Z-Wave JS keeps a node's entities available when the node stops answering: a
thermostat whose 24 V supply tripped still reads ``heat_cool`` at 71 °F, frozen
at its last report, for as long as nobody looks. The only place the outage shows
is the node's own status sensor, which Z-Wave JS moves to ``dead`` once the
controller fails to reach it. Every "is this device offline" judgment that reads
entity states — the health monitor, the export's roster Connect labels devices
from — has to read that sensor too, or a dead node reports OK.

Read from the entity registry, not the Z-Wave JS client: the status sensor's
``unique_id`` (``<home_id>.<node_id>.node_status``) is persisted in every hub's
registry, so core cannot change it without a migration, and reading it needs
neither the integration's runtime data nor its client library. The sensor is
enabled by default; a hub that disabled it simply loses this signal.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, State
    from homeassistant.helpers.entity_registry import EntityRegistry, RegistryEntry

_ZWAVE_PLATFORM: Final = "zwave_js"
_ZWAVE_STATUS_SUFFIX: Final = ".node_status"
_ZWAVE_DEAD: Final = "dead"


def is_dead_node_status(entry: RegistryEntry, state: State | None) -> bool:
    """True when ``entry`` is a node status sensor and ``state`` says dead."""
    return (
        state is not None
        and entry.platform == _ZWAVE_PLATFORM
        and entry.unique_id.endswith(_ZWAVE_STATUS_SUFFIX)
        and state.state == _ZWAVE_DEAD
    )


def dead_radio_devices(hass: HomeAssistant, ent_reg: EntityRegistry) -> dict[str, float]:
    """Device id → when its radio network marked it dead (epoch seconds).

    The time is the status sensor's ``last_changed``, which a restart resets
    to boot like any entity's; callers that persist an outage's start keep
    their own earlier anchor.
    """
    dead: dict[str, float] = {}
    for entry in ent_reg.entities.values():
        if (
            entry.device_id is None
            or entry.disabled_by is not None
            or entry.platform != _ZWAVE_PLATFORM
            or not entry.unique_id.endswith(_ZWAVE_STATUS_SUFFIX)
        ):
            continue
        state = hass.states.get(entry.entity_id)
        if state is not None and is_dead_node_status(entry, state):
            dead[entry.device_id] = state.last_changed.timestamp()
    return dead
