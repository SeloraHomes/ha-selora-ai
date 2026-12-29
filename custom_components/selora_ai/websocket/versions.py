"""Selora AI websocket handlers: version history, for automations and scenes.

One pair of commands per kind — ``get_<kind>_versions`` and
``get_<kind>_diff`` — built from the same handlers, so the History tab reads
either kind the same way. The automation command names are kept as they were:
a panel served fresh against Python modules still loaded from before a deploy
calls them by name.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import decorators
import voluptuous as vol

from .. import _require_admin
from ..const import DOMAIN
from ..conversation_store import ConversationStore
from ..helpers import get_automation_store, get_scene_version_store
from ..version_summaries import schedule_missing_summaries

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..version_store import VersionStore

_LOGGER = logging.getLogger(__name__)

_Handler = Callable[[Any, websocket_api.ActiveConnection, dict[str, Any]], Any]


async def own_session_id(
    conv_store: ConversationStore, session_id: str | None, owner: str
) -> str | None:
    """``session_id`` if the caller may open it, else None.

    A history names the conversation that wrote each version, which may be
    another user's: its preview and link are left out, like any version that
    came from no conversation.
    """
    if not session_id or await conv_store.belongs_to_other(session_id, owner):
        return None
    return session_id


def _versions_command(kind: str, store_of: Callable[[HomeAssistant], VersionStore]) -> _Handler:
    id_field = f"{kind}_id"

    @websocket_api.async_response
    @decorators.websocket_command(
        {
            vol.Required("type"): f"selora_ai/get_{kind}_versions",
            vol.Required(id_field): str,
        }
    )
    async def _handle(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Return ordered version history with session previews joined in."""
        if not _require_admin(connection, msg):
            return

        try:
            store = store_of(hass)
            versions = await store.get_versions(msg[id_field])

            conv_store: ConversationStore = hass.data[DOMAIN].setdefault(
                "_conv_store", ConversationStore(hass)
            )
            result = []
            for v in versions:
                entry = dict(v)
                sid = await own_session_id(conv_store, v.get("session_id"), connection.user.id)
                entry["session_id"] = sid
                entry["session_preview"] = (
                    await conv_store.get_session_preview(sid) if sid else None
                )
                result.append(entry)

            connection.send_result(msg["id"], result)
            # Versions saved before summaries existed get theirs now, in the
            # background; they show the change-list wording until the next open.
            schedule_missing_summaries(hass, store, msg[id_field], versions)
        except Exception as exc:
            _LOGGER.exception("Error in get_%s_versions", kind)
            connection.send_error(msg["id"], "unknown_error", str(exc))

    return _handle


def _diff_command(kind: str, store_of: Callable[[HomeAssistant], VersionStore]) -> _Handler:
    id_field = f"{kind}_id"

    @websocket_api.async_response
    @decorators.websocket_command(
        {
            vol.Required("type"): f"selora_ai/get_{kind}_diff",
            vol.Required(id_field): str,
            vol.Required("version_id_a"): str,
            vol.Required("version_id_b"): str,
        }
    )
    async def _handle(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Return a unified diff between two versions."""
        if not _require_admin(connection, msg):
            return

        try:
            diff = await store_of(hass).get_diff(
                msg[id_field], msg["version_id_a"], msg["version_id_b"]
            )
            if diff is None:
                connection.send_error(msg["id"], "not_found", "One or both version IDs not found")
                return
            connection.send_result(msg["id"], {"diff": diff})
        except Exception as exc:
            _LOGGER.exception("Error in get_%s_diff", kind)
            connection.send_error(msg["id"], "unknown_error", str(exc))

    return _handle


# Module attributes, so what scans the package for commands (the panel
# contract test) finds them like any other handler.
_handle_get_automation_versions = _versions_command("automation", get_automation_store)
_handle_get_automation_diff = _diff_command("automation", get_automation_store)
_handle_get_scene_versions = _versions_command("scene", get_scene_version_store)
_handle_get_scene_diff = _diff_command("scene", get_scene_version_store)


def async_register(hass: HomeAssistant) -> None:
    """Register the version history commands of every kind."""
    for handler in (
        _handle_get_automation_versions,
        _handle_get_automation_diff,
        _handle_get_scene_versions,
        _handle_get_scene_diff,
    ):
        websocket_api.async_register_command(hass, handler)
