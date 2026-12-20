"""MCP 2026-07-28 next to the ``initialize`` era, on the same endpoint.

Claude asks ``server/discover`` first and falls back to ``initialize`` when the
answer does not list 2026-07-28; anything newer than the handshake (asking the
person mid-call) only reaches a client that stays on the modern era.
"""

from __future__ import annotations

import base64
import json
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.mcp_server import modern
from custom_components.selora_ai.selora_auth import SeloraAuthContext

MODERN = "2026-07-28"


def _ctx() -> SeloraAuthContext:
    return SeloraAuthContext(
        user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id="t1"
    )


@pytest.fixture
async def client(hass: HomeAssistant, hass_client_no_auth: Any) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)
    with patch.object(mcp_http, "authenticate_request", AsyncMock(return_value=_ctx())):
        yield await hass_client_no_auth()


def _meta(version: str = MODERN, **caps: Any) -> dict[str, Any]:
    return {
        modern.META_PROTOCOL_VERSION: version,
        modern.META_CLIENT_CAPABILITIES: caps,
        modern.META_CLIENT_INFO: {"name": "claude-ai", "version": "1"},
    }


def _body(method: str, rid: int = 1, **params: Any) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": rid,
        "method": method,
        "params": {**params, "_meta": params.pop("_meta", _meta())},
    }


def _headers(method: str, name: str | None = None, version: str = MODERN) -> dict[str, str]:
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": version,
        "Mcp-Method": method,
    }
    if name is not None:
        headers["Mcp-Name"] = name
    return headers


async def _post(client: Any, body: dict[str, Any], headers: dict[str, str]) -> Any:
    return await client.post("/api/selora_ai/mcp", json=body, headers=headers)


async def test_discover_lists_the_modern_version(client: Any) -> None:
    resp = await _post(client, _body("server/discover"), _headers("server/discover"))
    assert resp.status == 200
    result = (await resp.json())["result"]
    assert result["resultType"] == "complete"
    assert MODERN in result["supportedVersions"]
    assert result["capabilities"] == {"tools": {}}
    assert result["cacheScope"] == "private"
    assert isinstance(result["ttlMs"], int)
    assert result["_meta"][modern.META_SERVER_INFO]["name"] == "selora-ai"


async def test_tools_list_and_call_are_complete_results(client: Any) -> None:
    resp = await _post(client, _body("tools/list"), _headers("tools/list"))
    result = (await resp.json())["result"]
    assert result["resultType"] == "complete"
    assert any(t["name"] == "selora_list_areas" for t in result["tools"])
    assert result["_meta"][modern.META_SERVER_INFO]["name"] == "selora-ai"

    resp = await _post(
        client,
        _body("tools/call", 2, name="selora_list_areas", arguments={}),
        _headers("tools/call", "selora_list_areas"),
    )
    assert resp.status == 200
    result = (await resp.json())["result"]
    assert result["resultType"] == "complete"
    assert result["content"][0]["type"] == "text"


async def test_a_modern_request_names_its_app(hass: HomeAssistant, client: Any) -> None:
    with patch("custom_components.selora_ai.mcp_server.clients.remember") as remember:
        await _post(client, _body("server/discover"), _headers("server/discover"))
    assert remember.call_args.args[3] == "claude-ai"


@pytest.mark.parametrize(
    ("headers", "field"),
    [
        (_headers("tools/list", version="2025-11-25"), "MCP-Protocol-Version"),
        (_headers("tools/call"), "Mcp-Method"),
        (
            {k: v for k, v in _headers("tools/list").items() if k != "MCP-Protocol-Version"},
            "MCP-Protocol-Version",
        ),
        ({k: v for k, v in _headers("tools/list").items() if k != "Mcp-Method"}, "Mcp-Method"),
    ],
)
async def test_headers_must_match_the_body(
    client: Any, headers: dict[str, str], field: str
) -> None:
    resp = await _post(client, _body("tools/list"), headers)
    assert resp.status == 400
    error = (await resp.json())["error"]
    assert error["code"] == modern.HEADER_MISMATCH
    assert field in error["message"]


async def test_a_tool_call_must_name_its_tool_in_a_header(client: Any) -> None:
    body = _body("tools/call", name="selora_list_areas", arguments={})
    for name in (None, "selora_delete_area"):
        resp = await _post(client, body, _headers("tools/call", name))
        assert resp.status == 400
        assert (await resp.json())["error"]["code"] == modern.HEADER_MISMATCH


async def test_a_base64_header_is_decoded_before_comparing(client: Any) -> None:
    encoded = base64.b64encode(b"selora_list_areas").decode()
    resp = await _post(
        client,
        _body("tools/call", name="selora_list_areas", arguments={}),
        _headers("tools/call", f"=?base64?{encoded}?="),
    )
    assert resp.status == 200


async def test_an_unknown_version_names_the_supported_ones(client: Any) -> None:
    resp = await _post(
        client,
        _body("tools/list", _meta=_meta("2099-01-01")),
        _headers("tools/list", version="2099-01-01"),
    )
    assert resp.status == 400
    error = (await resp.json())["error"]
    assert error["code"] == modern.UNSUPPORTED_PROTOCOL_VERSION
    assert error["data"] == {
        "supported": [MODERN, "2025-03-26"],
        "requested": "2099-01-01",
    }


async def test_capabilities_are_required(client: Any) -> None:
    meta = _meta()
    del meta[modern.META_CLIENT_CAPABILITIES]
    resp = await _post(client, _body("tools/list", _meta=meta), _headers("tools/list"))
    assert resp.status == 400
    assert (await resp.json())["error"]["code"] == -32602


@pytest.mark.parametrize("method", ["ping", "initialize", "resources/list"])
async def test_methods_outside_the_modern_era_are_not_found(client: Any, method: str) -> None:
    resp = await _post(client, _body(method), _headers(method))
    assert resp.status == 404
    assert (await resp.json())["error"]["code"] == -32601


async def test_the_initialize_era_is_unchanged(client: Any) -> None:
    legacy = {"Accept": "application/json, text/event-stream"}
    resp = await _post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "x"}},
        },
        legacy,
    )
    result = (await resp.json())["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert "resultType" not in result

    resp = await _post(client, {"jsonrpc": "2.0", "id": 2, "method": "ping"}, legacy)
    assert (await resp.json())["result"] == {}


async def test_a_rate_limited_modern_call_is_still_complete(client: Any) -> None:
    with patch.object(mcp_http, "_tool_call_limiter", mcp_http._RateLimiter(60, 0)):  # noqa: SLF001
        resp = await _post(
            client,
            _body("tools/call", name="selora_list_areas", arguments={}),
            _headers("tools/call", "selora_list_areas"),
        )
    result = (await resp.json())["result"]
    assert result["resultType"] == "complete"
    assert "Too many tool calls" in json.loads(result["content"][0]["text"])["error"]
