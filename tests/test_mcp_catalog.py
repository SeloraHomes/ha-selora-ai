"""The compact tool catalog: ``?tools=compact`` lists a few tools plus search.

The proxies are unwrapped where the request comes in, so everything that
judges a call (timeout, admission, phone approval, the form) sees the tool it
carries; these tests drive the real endpoint to hold that.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.mcp_approvals import ApprovalManager
from custom_components.selora_ai.mcp_server import catalog, dispatch, modern
from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.mcp_server.access import is_read_tool
from custom_components.selora_ai.mcp_server.definitions import _TOOL_DEFINITIONS
from custom_components.selora_ai.mcp_server.protocol import MCPTextContent
from custom_components.selora_ai.selora_auth import SeloraAuthContext

URL = "/api/selora_ai/mcp"
REMOVE = "selora_remove_device"
ACCEPT = {"Accept": "application/json, text/event-stream"}


def _ctx(*, admin: bool = True) -> SeloraAuthContext:
    return SeloraAuthContext(
        user_id="u1", email=None, is_admin=admin, auth_type="mcp_token", token_id="t1"
    )


class Recorder:
    """Stands in for the tool handlers: previews until confirmed, records each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, hass: Any, name: str, arguments: dict[str, Any], **_: Any) -> Any:
        self.calls.append((name, dict(arguments)))
        if name == REMOVE and arguments.get("confirmed") is not True:
            preview = {"requires_confirmation": True, "device": {"name": "Kitchen plug"}}
            return [MCPTextContent(text=json.dumps(preview))]
        return [MCPTextContent(text=json.dumps({"ran": name}))]


@pytest.fixture
def auth() -> dict[str, SeloraAuthContext]:
    return {"ctx": _ctx()}


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
async def client(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    auth: dict[str, SeloraAuthContext],
    recorder: Recorder,
) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)

    async def _authenticate(*_: Any, **__: Any) -> SeloraAuthContext:
        return auth["ctx"]

    with (
        patch.object(mcp_http, "authenticate_request", _authenticate),
        patch.object(dispatch, "_dispatch", recorder),
    ):
        yield await hass_client_no_auth()


async def _rpc(
    client: Any, method: str, params: dict[str, Any] | None = None, *, compact: bool = True
) -> dict[str, Any]:
    url = f"{URL}?tools=compact" if compact else URL
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return (await (await client.post(url, json=body, headers=ACCEPT)).json())["result"]


def _text(result: dict[str, Any]) -> dict[str, Any]:
    return json.loads(result["content"][0]["text"])


async def _call(client: Any, name: str, arguments: Any, **kw: Any) -> dict[str, Any]:
    return await _rpc(client, "tools/call", {"name": name, "arguments": arguments}, **kw)


# ── Listing ─────────────────────────────────────────────────────────────────


async def test_compact_lists_the_pinned_tools_search_and_proxies(client: Any) -> None:
    compact = [t["name"] for t in (await _rpc(client, "tools/list"))["tools"]]
    assert compact == [
        *(t.name for t in _TOOL_DEFINITIONS if t.name in catalog.PINNED),
        catalog.TOOL_SEARCH_TOOLS,
        catalog.TOOL_CALL_READ,
        catalog.TOOL_CALL_WRITE,
        catalog.TOOL_CALL_DELETE,
    ]
    full = [t["name"] for t in (await _rpc(client, "tools/list", compact=False))["tools"]]
    assert len(full) > 100
    assert not set(full) & {catalog.TOOL_SEARCH_TOOLS, catalog.TOOL_CALL_READ}


async def test_a_read_only_credential_gets_no_change_proxies(
    client: Any, auth: dict[str, SeloraAuthContext]
) -> None:
    auth["ctx"] = _ctx(admin=False)
    names = {t["name"] for t in (await _rpc(client, "tools/list"))["tools"]}
    assert catalog.TOOL_CALL_READ in names
    assert not names & {catalog.TOOL_CALL_WRITE, catalog.TOOL_CALL_DELETE}
    assert "selora_execute_command" not in names
    assert "selora_search_entities" in names


async def test_the_proxies_say_what_they_do_to_the_home(client: Any) -> None:
    tools = {t["name"]: t for t in (await _rpc(client, "tools/list"))["tools"]}
    assert tools[catalog.TOOL_CALL_READ]["annotations"]["readOnlyHint"] is True
    assert tools[catalog.TOOL_SEARCH_TOOLS]["annotations"]["readOnlyHint"] is True
    for name in (catalog.TOOL_CALL_WRITE, catalog.TOOL_CALL_DELETE):
        assert tools[name]["annotations"]["readOnlyHint"] is False
        assert tools[name]["annotations"]["destructiveHint"] is True


async def test_initialize_tells_a_compact_client_to_search(client: Any) -> None:
    assert "instructions" in await _rpc(client, "initialize", {"clientInfo": {"name": "x"}})
    plain = await _rpc(client, "initialize", {"clientInfo": {"name": "x"}}, compact=False)
    assert "instructions" not in plain


async def test_the_modern_era_lists_the_compact_catalog(client: Any) -> None:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": {
            "_meta": {
                modern.META_PROTOCOL_VERSION: "2026-07-28",
                modern.META_CLIENT_CAPABILITIES: {},
            }
        },
    }
    headers = {**ACCEPT, "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"}
    resp = await client.post(f"{URL}?tools=compact", json=body, headers=headers)
    result = (await resp.json())["result"]
    assert result["resultType"] == "complete"
    assert catalog.TOOL_SEARCH_TOOLS in {t["name"] for t in result["tools"]}
    assert len(result["tools"]) < 15


# ── Search ──────────────────────────────────────────────────────────────────


async def test_search_finds_a_tool_and_says_how_to_run_it(client: Any) -> None:
    found = _text(await _call(client, catalog.TOOL_SEARCH_TOOLS, {"query": "create a scene"}))
    top = found["matches"][0]
    assert top["name"] == "selora_create_scene"
    assert top["call_with"] == catalog.TOOL_CALL_WRITE
    assert "entities" in top["params"]
    assert "inputSchema" not in top


async def test_naming_tools_gives_their_full_schema(client: Any) -> None:
    found = _text(
        await _call(
            client,
            catalog.TOOL_SEARCH_TOOLS,
            {"tools": ["selora_list_areas", "selora_search_entities", "selora_nope"]},
        )
    )
    by_name = {t["name"]: t for t in found["tools"]}
    assert by_name["selora_list_areas"]["call_with"] == catalog.TOOL_CALL_READ
    assert by_name["selora_search_entities"]["call_with"] == "selora_search_entities"
    assert "inputSchema" in by_name["selora_list_areas"]
    assert found["unknown"] == ["selora_nope"]


async def test_search_never_offers_a_tool_the_credential_cannot_use(
    client: Any, auth: dict[str, SeloraAuthContext]
) -> None:
    auth["ctx"] = _ctx(admin=False)
    found = _text(
        await _call(client, catalog.TOOL_SEARCH_TOOLS, {"query": "remove a device", "limit": 10})
    )
    assert all(is_read_tool(m["name"]) for m in found["matches"])
    named = _text(await _call(client, catalog.TOOL_SEARCH_TOOLS, {"tools": [REMOVE]}))
    assert named["tools"] == [] and named["unknown"] == [REMOVE]


async def test_search_without_words_says_what_it_needs(client: Any) -> None:
    assert "error" in _text(await _call(client, catalog.TOOL_SEARCH_TOOLS, {"query": "  "}))


@pytest.mark.parametrize(
    ("query", "tool"),
    [
        ("create a scene", "selora_create_scene"),
        ("move a dashboard card", "selora_move_dashboard_card"),
        ("delete a label", "selora_delete_label"),
        ("install a HACS card", "selora_hacs_install"),
        ("restart home assistant", "selora_restart_home_assistant"),
        ("rename a device", "selora_update_device"),
        ("history of a sensor", "selora_get_entity_history"),
        ("add a helper toggle", "selora_create_helper"),
        ("write a file in www", "selora_write_file"),
        ("energy dashboard settings", "selora_get_energy_prefs"),
        ("turn off the kitchen light", "selora_execute_command"),
    ],
)
def test_search_ranks_the_tool_a_person_means_near_the_top(query: str, tool: str) -> None:
    hits = [t.name for t in catalog.search(query, list(_TOOL_DEFINITIONS), 3)]
    assert tool in hits, hits


# ── Proxies ─────────────────────────────────────────────────────────────────


async def test_a_proxy_runs_the_tool_it_carries(client: Any, recorder: Recorder) -> None:
    result = await _call(
        client,
        catalog.TOOL_CALL_READ,
        {"name": "selora_list_areas", "arguments": {"floor_id": "f1"}},
    )
    assert _text(result) == {"ran": "selora_list_areas"}
    assert recorder.calls == [("selora_list_areas", {"floor_id": "f1"})]


async def test_arguments_sent_as_a_json_string_still_run(client: Any, recorder: Recorder) -> None:
    await _call(
        client,
        catalog.TOOL_CALL_WRITE,
        {"name": "selora_create_area", "arguments": json.dumps({"name": "Attic"})},
    )
    assert recorder.calls == [("selora_create_area", {"name": "Attic"})]


@pytest.mark.parametrize(
    ("proxy", "envelope", "said"),
    [
        (catalog.TOOL_CALL_READ, {"name": REMOVE, "arguments": {}}, catalog.TOOL_CALL_DELETE),
        (catalog.TOOL_CALL_WRITE, {"name": REMOVE}, catalog.TOOL_CALL_DELETE),
        (catalog.TOOL_CALL_DELETE, {"name": "selora_create_area"}, catalog.TOOL_CALL_WRITE),
        (catalog.TOOL_CALL_READ, {"name": catalog.TOOL_CALL_READ}, "called directly"),
        (catalog.TOOL_CALL_READ, {"arguments": {}}, "needs `name`"),
        (catalog.TOOL_CALL_READ, {"name": "selora_list_areas", "arguments": "[1]"}, "object"),
        (catalog.TOOL_CALL_READ, "selora_list_areas", "object"),
    ],
)
async def test_a_proxy_refuses_what_it_cannot_run(
    client: Any, recorder: Recorder, proxy: str, envelope: Any, said: str
) -> None:
    result = await _call(client, proxy, envelope)
    assert result["isError"] is True
    assert said in _text(result)["error"]
    assert recorder.calls == []


@pytest.mark.parametrize("name", [["x"], {"a": 1}, 3])
async def test_a_malformed_tool_name_is_not_a_server_error(client: Any, name: Any) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name}}
    resp = await client.post(f"{URL}?tools=compact", json=body, headers=ACCEPT)
    assert resp.status == 200


async def test_a_proxy_is_no_way_around_a_read_only_credential(
    client: Any, auth: dict[str, SeloraAuthContext], recorder: Recorder
) -> None:
    auth["ctx"] = _ctx(admin=False)
    result = await _call(client, catalog.TOOL_CALL_DELETE, {"name": REMOVE})
    assert "may not use" in _text(result)["error"]
    assert recorder.calls == []


async def test_the_timeout_is_the_carried_tools(client: Any) -> None:
    seen: list[Any] = []

    def _timeout(method: Any, params: Any) -> float:
        seen.append(params.get("name"))
        return 30.0

    with patch.object(mcp_http, "request_timeout", _timeout):
        await _call(client, catalog.TOOL_CALL_WRITE, {"name": "selora_hacs_install"})
    assert seen == ["selora_hacs_install"]


async def test_phone_approval_holds_a_call_made_through_a_proxy(
    hass: HomeAssistant, client: Any, recorder: Recorder
) -> None:
    approvals = ApprovalManager(hass)
    await approvals.async_load()
    hass.data.setdefault(DOMAIN, {})["mcp_approvals"] = approvals
    await approvals.async_set_enabled(["removal"])
    with patch("custom_components.selora_ai.mcp_approvals.async_push_all", AsyncMock()):
        held = _text(
            await _call(
                client,
                catalog.TOOL_CALL_DELETE,
                {"name": REMOVE, "arguments": {"device_id": "d1", "confirmed": True}},
            )
        )
    assert held["requires_phone_approval"] is True
    assert recorder.calls == []
    await approvals.async_unload()


async def test_a_form_through_a_proxy_runs_what_it_showed(client: Any, recorder: Recorder) -> None:
    """The form's signed state names the carried tool, and the retry unwraps the same."""
    envelope = {"name": REMOVE, "arguments": {"device_id": "d1"}}
    meta = {
        modern.META_PROTOCOL_VERSION: "2026-07-28",
        modern.META_CLIENT_CAPABILITIES: {"elicitation": {}},
    }
    headers = {
        **ACCEPT,
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "tools/call",
        "Mcp-Name": catalog.TOOL_CALL_DELETE,
    }

    async def _post(extra: dict[str, Any]) -> dict[str, Any]:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": catalog.TOOL_CALL_DELETE,
                "arguments": envelope,
                "_meta": meta,
                **extra,
            },
        }
        resp = await client.post(f"{URL}?tools=compact", json=body, headers=headers)
        return (await resp.json())["result"]

    asked = await _post({})
    assert asked["resultType"] == "input_required"
    (key,) = asked["inputRequests"]
    done = await _post(
        {
            "requestState": asked["requestState"],
            "inputResponses": {key: {"action": "accept", "content": {"confirm": True}}},
        }
    )
    assert done["resultType"] == "complete"
    assert (REMOVE, {"device_id": "d1", "confirmed": True}) in recorder.calls


# ── Lanes ───────────────────────────────────────────────────────────────────


def test_every_tool_has_one_proxy_and_removals_have_their_own() -> None:
    for tool in _TOOL_DEFINITIONS:
        lane = catalog.lane(tool.name)
        if is_read_tool(tool.name):
            assert lane == "read", tool.name
        elif "_delete_" in tool.name or "_remove_" in tool.name or tool.name.endswith("_remove"):
            assert lane == "delete", tool.name
        else:
            assert lane == "write", tool.name
    assert all(name in {t.name for t in _TOOL_DEFINITIONS} for name in catalog.PINNED)


def test_the_compact_catalog_is_a_small_fraction_of_the_full_one() -> None:
    full = json.dumps([dispatch._listed(t) for t in _TOOL_DEFINITIONS])  # noqa: SLF001
    compact = json.dumps(catalog.compact_listing(_TOOL_DEFINITIONS, dispatch._listed))  # noqa: SLF001
    assert len(compact) * 8 < len(full)
