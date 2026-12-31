"""Binary sensor platform — whether device problems pull the health score down."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)

from .const import HEALTH_GOOD_BANDS, HEALTH_PROBLEM_UNIQUE_ID
from .health_store import get_health_store
from .sensor import HealthIssuesEntity

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HealthProblemBinarySensor(hass)])


class HealthProblemBinarySensor(HealthIssuesEntity, BinarySensorEntity):
    """On while a confirmed issue is open and the health score is not green.

    Most homes always have some device offline, so "any issue" would leave this
    on for good and contradict the gauge. The count is ``HealthIssuesSensor``.
    """

    _attr_unique_id = HEALTH_PROBLEM_UNIQUE_ID
    _attr_name = "Health problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass)
        self._band = ""

    async def _async_refresh(self) -> None:
        await super()._async_refresh()
        store = get_health_store(self.hass)
        audit = await store.get_last_audit() if store is not None else None
        if not audit or audit.get("score") is None:
            # No score to judge by: unknown, never "no problem".
            self._attr_available = False
            return
        self._band = audit.get("band") or ""

    @property
    def is_on(self) -> bool:
        return bool(self._issues) and self._band not in HEALTH_GOOD_BANDS
