"""GET on the MCP endpoint: 401 without a credential, 405 with one, never a 200.

A Streamable HTTP client reads a 200 as an event stream that opened and closed,
and reconnects in a loop; the remote access health check expects the 401.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.selora_auth import AuthenticationError, SeloraAuthContext

_URL = "/api/selora_ai/mcp"
_FLOOD = 3
AUTH_CTX = SeloraAuthContext(
    user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id="t1"
)


@pytest.fixture
async def client(hass: HomeAssistant, hass_client_no_auth: Any) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)
    hass.data.setdefault(DOMAIN, {})["selora_jwt_validator"] = object()
    with patch.object(mcp_http, "_mcp_flood_limiter", mcp_http._RateLimiter(60, _FLOOD)):  # noqa: SLF001
        yield await hass_client_no_auth()


@pytest.fixture
def auth() -> Any:
    with patch.object(mcp_http, "authenticate_request", AsyncMock()) as mock:
        mock.return_value = AUTH_CTX
        yield mock


async def test_unauthenticated_get_is_401_with_the_oauth_metadata(client: Any, auth: Any) -> None:
    auth.side_effect = AuthenticationError("no token")
    resp = await client.get(_URL)
    assert resp.status == 401
    challenge = resp.headers["WWW-Authenticate"]
    assert challenge.startswith('Bearer realm="selora-ai"')
    assert "/.well-known/oauth-protected-resource" in challenge
    assert "resource_metadata=" in challenge


async def test_authenticated_get_is_405_naming_the_methods_served(client: Any, auth: Any) -> None:
    resp = await client.get(_URL, headers={"Accept": "text/event-stream"})
    assert resp.status == 405
    assert resp.headers["Allow"] == "POST, OPTIONS"


async def test_a_browser_client_can_read_the_405(client: Any, auth: Any) -> None:
    origin = "http://localhost:6274"
    resp = await client.get(_URL, headers={"Origin": origin})
    assert resp.status == 405
    assert resp.headers["Access-Control-Allow-Origin"] == origin
    preflight = await client.options(_URL, headers={"Origin": origin})
    assert "GET" in preflight.headers["Access-Control-Allow-Methods"]


async def test_get_still_counts_against_the_flood_guard(client: Any, auth: Any) -> None:
    assert [(await client.get(_URL)).status for _ in range(_FLOOD + 1)] == [405] * _FLOOD + [429]


async def test_a_support_session_get_is_still_logged(client: Any, auth: Any) -> None:
    with patch.object(mcp_http, "_log_support_session") as log:
        await client.get(_URL)
    log.assert_called_once_with(AUTH_CTX, "GET")


async def test_post_is_unchanged(client: Any, auth: Any) -> None:
    resp = await client.post(
        _URL,
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert resp.status == 200
    assert (await resp.json())["id"] == 1
