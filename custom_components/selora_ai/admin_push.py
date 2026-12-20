"""Pushes to the admins' phones, for what only a person may approve.

Every push goes to each active admin's companion app (``notify.mobile_app_*``)
and links back into the panel: iOS opens ``url``, Android ``clickAction``. A
push is ``time-sensitive`` and tagged, so answering elsewhere can clear it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import slugify

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


async def async_admin_phone_services(hass: HomeAssistant) -> list[str]:
    """``notify`` services of the companion apps of active admin users."""
    services = hass.services.async_services().get("notify", {})
    phones = []
    for entry in hass.config_entries.async_entries("mobile_app"):
        name = entry.data.get("device_name")
        user_id = entry.data.get("user_id")
        if not name or not user_id:
            continue
        user = await hass.auth.async_get_user(user_id)
        if user is None or not user.is_admin or not user.is_active:
            continue
        service = f"mobile_app_{slugify(str(name))}"
        if service in services:
            phones.append(service)
    return phones


def push_data(title: str, message: str, link: str, tag: str, group: str) -> dict[str, Any]:
    """A time-sensitive push that opens *link* and can be cleared by *tag*."""
    return {
        "title": title,
        "message": message,
        "data": {
            "url": link,
            "clickAction": link,
            "tag": tag,
            "group": group,
            "push": {"interruption-level": "time-sensitive"},
        },
    }


async def async_push(hass: HomeAssistant, service: str, data: dict[str, Any]) -> None:
    """Push to one phone; a phone failing does not stop the others."""
    try:
        await hass.services.async_call("notify", service, data, blocking=True)
    except HomeAssistantError as exc:
        _LOGGER.warning("Selora AI: could not notify %s: %s", service, exc)


async def async_push_all(hass: HomeAssistant, services: list[str], data: dict[str, Any]) -> None:
    """Push to every phone in *services* at once."""
    await asyncio.gather(*(async_push(hass, service, data) for service in services))


async def async_clear(hass: HomeAssistant, tag: str) -> None:
    """Take a tagged push off every admin's phone."""
    for service in await async_admin_phone_services(hass):
        await async_push(hass, service, {"message": "clear_notification", "data": {"tag": tag}})
