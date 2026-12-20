"""Selora AI websocket handlers: approving risky MCP calls from a phone.

Changing which kinds need approval, and answering a request, need an admin on a
LOGIN session (the browser or the companion app). A long-lived access token is
refused: an agent connected with one could otherwise approve its own request,
or turn the approval off.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import decorators
import voluptuous as vol

from .. import _require_admin
from ..mcp_approvals import CATEGORIES, ApprovalError, ApprovalManager, manager
from .file_access import _require_login_session

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _manager(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> ApprovalManager | None:
    found = manager(hass)
    if found is None:
        connection.send_error(msg["id"], "not_ready", "Selora AI is still starting")
    return found


@websocket_api.async_response
@decorators.websocket_command({vol.Required("type"): "selora_ai/mcp_approvals/get"})
async def _handle_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The gated kinds, pending requests and live grants."""
    if not _require_admin(connection, msg) or (found := _manager(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], found.snapshot())


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/mcp_approvals/set",
        vol.Required("categories"): [vol.In(CATEGORIES)],
    }
)
async def _handle_set(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Choose which kinds of call need the owner's approval."""
    if not _require_admin(connection, msg) or not _require_login_session(hass, connection, msg):
        return
    if (found := _manager(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], {"enabled": await found.async_set_enabled(msg["categories"])})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/mcp_approvals/decide",
        vol.Required("request_id"): str,
        vol.Required("approve"): bool,
    }
)
async def _handle_decide(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Allow or refuse a request."""
    if not _require_admin(connection, msg) or not _require_login_session(hass, connection, msg):
        return
    if (found := _manager(hass, connection, msg)) is None:
        return
    try:
        result = await found.async_decide(msg["request_id"], msg["approve"], connection.user)
    except ApprovalError as exc:
        connection.send_error(msg["id"], exc.code, str(exc))
        return
    connection.send_result(msg["id"], result)


def async_register(hass: HomeAssistant) -> None:
    """Register the approval commands."""
    websocket_api.async_register_command(hass, _handle_get)
    websocket_api.async_register_command(hass, _handle_set)
    websocket_api.async_register_command(hass, _handle_decide)
