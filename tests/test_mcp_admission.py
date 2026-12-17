"""How many MCP tool calls each app may run at once, and how often.

Every remote app reaches the hub through one tunnel, so a per-IP limit of 30
requests a minute was one budget for the whole home, spent by a single agent
building a dashboard, and answered with an HTTP 429 the model could not read.
Limits are now per credential and per app, and a refusal is a tool result.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.helpers import CallerCredential
from custom_components.selora_ai.mcp_server import access, definitions, dispatch
from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.mcp_server.admission import (
    READS_PER_APP,
    Admission,
    Busy,
)
from custom_components.selora_ai.selora_auth import SeloraAuthContext


def _app(client: str | None, key: str = "mcp_token:t1") -> CallerCredential:
    return CallerCredential(key, "mcp_token", "Kitchen key", client)


async def _hold(
    adm: Admission, cred: CallerCredential, *, write: bool, release: asyncio.Event
) -> None:
    async with adm.slot(cred, "selora_tool", write=write):
        await release.wait()


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


# ── Lanes ────────────────────────────────────────────────────────────────────


async def test_an_app_runs_one_change_at_a_time() -> None:
    adm = Admission(wait=0.05)
    release = asyncio.Event()
    first = asyncio.create_task(_hold(adm, _app("Claude"), write=True, release=release))
    await _settle()

    with pytest.raises(Busy) as busy:
        async with adm.slot(_app("Claude"), "selora_update_dashboard_card", write=True):
            pass
    assert "Claude already has" in str(busy.value)
    assert busy.value.retry_after >= 1

    # Its reads still run beside the change.
    async with adm.slot(_app("Claude"), "selora_get_dashboard", write=False):
        pass

    release.set()
    await first
    async with adm.slot(_app("Claude"), "selora_update_dashboard_card", write=True):
        pass


async def test_a_queued_change_runs_when_the_first_returns() -> None:
    adm = Admission(wait=5)
    release = asyncio.Event()
    first = asyncio.create_task(_hold(adm, _app("Claude"), write=True, release=release))
    await _settle()

    ran: list[str] = []

    async def second() -> None:
        async with adm.slot(_app("Claude"), "selora_tool", write=True):
            ran.append("second")

    queued = asyncio.create_task(second())
    await _settle()
    assert ran == []
    release.set()
    await asyncio.gather(first, queued)
    assert ran == ["second"]


async def test_one_app_cannot_starve_another() -> None:
    adm = Admission(wait=0.05)
    release = asyncio.Event()
    busy_app = [
        asyncio.create_task(_hold(adm, _app("Cursor"), write=False, release=release))
        for _ in range(READS_PER_APP)
    ]
    await _settle()

    with pytest.raises(Busy):
        async with adm.slot(_app("Cursor"), "selora_tool", write=False):
            pass
    # Same credential, another app: its own lane.
    async with adm.slot(_app("ChatGPT"), "selora_tool", write=False):
        pass
    # Another credential altogether.
    async with adm.slot(_app("Cursor", key="ha_token:u:r"), "selora_tool", write=True):
        pass

    release.set()
    await asyncio.gather(*busy_app)


async def test_the_shared_cap_bounds_every_app_together() -> None:
    adm = Admission(global_slots=2, wait=0.05)
    release = asyncio.Event()
    holders = [
        asyncio.create_task(_hold(adm, _app(name), write=True, release=release))
        for name in ("A", "B")
    ]
    await _settle()

    with pytest.raises(Busy) as busy:
        async with adm.slot(_app("C"), "selora_tool", write=False):
            pass
    # C has nothing running: the refusal must not tell it to wait on itself.
    assert "busy with other apps" in str(busy.value)
    assert "C already has" not in str(busy.value)

    release.set()
    await asyncio.gather(*holders)
    async with adm.slot(_app("C"), "selora_tool", write=False):
        pass


async def test_a_refused_call_gives_its_lane_slot_back() -> None:
    """Timing out while waiting on the shared cap must not keep the app's slot."""
    adm = Admission(global_slots=1, wait=0.05)
    release = asyncio.Event()
    other = asyncio.create_task(_hold(adm, _app("Other"), write=True, release=release))
    await _settle()

    with pytest.raises(Busy):
        async with adm.slot(_app("Claude"), "selora_tool", write=True):
            pass
    release.set()
    await other
    async with adm.slot(_app("Claude"), "selora_tool", write=True):
        pass
    assert adm._lanes == {}  # noqa: SLF001


# ── Which tools are changes ──────────────────────────────────────────────────


def test_admin_reads_are_admin_tools() -> None:
    assert access._ADMIN_READ_TOOLS <= access._ADMIN_TOOLS  # noqa: SLF001


@pytest.mark.parametrize("prefix", ["get_", "list_", "find_", "search_", "read_", "check_"])
def test_a_tool_named_as_a_read_is_one(prefix: str) -> None:
    """A new admin read left out of _ADMIN_READ_TOOLS would queue as a change."""
    for tool in definitions._TOOL_DEFINITIONS:  # noqa: SLF001
        if tool.name.removeprefix("selora_").startswith(prefix):
            assert access.is_read_tool(tool.name), tool.name


def test_an_unknown_tool_counts_as_a_change() -> None:
    assert not access.is_read_tool("selora_not_a_tool")


# ── Through the dispatcher ───────────────────────────────────────────────────


def _ctx() -> SeloraAuthContext:
    return SeloraAuthContext(
        user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id="t1"
    )


async def test_a_busy_app_gets_a_tool_error(hass: HomeAssistant) -> None:
    adm = Admission(wait=0.05)
    handler = AsyncMock(return_value={"ok": True})
    release = asyncio.Event()
    cred = CallerCredential("mcp_token:t1", "mcp_token", "Kitchen key", None)
    holder = asyncio.create_task(_hold(adm, cred, write=True, release=release))
    await _settle()

    with (
        patch.object(dispatch, "admission", return_value=adm),
        patch.object(dispatch, "_get_tool_handlers", return_value={"selora_set_script": handler}),
    ):
        content = await dispatch._dispatch(  # noqa: SLF001
            hass, "selora_set_script", {}, auth_ctx=_ctx()
        )
    release.set()
    await holder

    payload = json.loads(content[0].text)
    assert "This app already has" in payload["error"]
    assert payload["retry_after"] >= 1
    handler.assert_not_awaited()


async def test_waiting_for_a_slot_does_not_eat_the_tools_own_budget(hass: HomeAssistant) -> None:
    """A YAML edit that queued must still get its whole timeout to roll back."""
    adm = Admission(wait=5)
    release = asyncio.Event()
    cred = CallerCredential("mcp_token:t1", "mcp_token", "Kitchen key", None)
    holder = asyncio.create_task(_hold(adm, cred, write=True, release=release))
    await _settle()

    async def tool(_hass: HomeAssistant, _args: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0.2)
        return {"ok": True}

    async def run() -> list[Any]:
        async with asyncio.timeout(0.3) as deadline:
            return await dispatch._dispatch(  # noqa: SLF001
                hass, "selora_set_script", {}, auth_ctx=_ctx(), deadline=deadline
            )

    with (
        patch.object(dispatch, "admission", return_value=adm),
        patch.object(dispatch, "_get_tool_handlers", return_value={"selora_set_script": tool}),
    ):
        call = asyncio.create_task(run())
        await asyncio.sleep(0.2)  # queued for 0.2 of its 0.3s
        release.set()
        content = await call
    await holder
    assert json.loads(content[0].text) == {"ok": True}


# ── Over HTTP ────────────────────────────────────────────────────────────────


@pytest.fixture
async def mcp_client(hass: HomeAssistant, hass_client_no_auth: Any) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)
    with (
        patch.object(mcp_http, "authenticate_request", AsyncMock(return_value=_ctx())),
        patch.object(
            mcp_http,
            "_mcp_flood_limiter",
            mcp_http._RateLimiter(60, mcp_http._RATE_LIMIT_MCP_FLOOD),
        ),  # noqa: SLF001
        patch.object(mcp_http, "_tool_call_limiter", mcp_http._RateLimiter(60, 2)),  # noqa: SLF001
        patch.object(mcp_http, "_jsonrpc_dispatch", AsyncMock(return_value={"content": []})),
    ):
        yield await hass_client_no_auth()


def _rpc(method: str, rid: int) -> dict[str, Any]:
    params = {"name": "selora_list_areas", "arguments": {}} if method == "tools/call" else {}
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}


async def _post(client: Any, body: dict[str, Any]) -> Any:
    return await client.post(
        "/api/selora_ai/mcp",
        json=body,
        headers={"Accept": "application/json, text/event-stream"},
    )


async def test_one_tunnel_address_carries_more_than_thirty_requests(mcp_client: Any) -> None:
    for rid in range(40):
        resp = await _post(mcp_client, _rpc("tools/list", rid))
        assert resp.status == 200


async def test_a_credential_over_its_budget_reads_a_tool_error(mcp_client: Any) -> None:
    for rid in range(2):
        assert (await _post(mcp_client, _rpc("tools/call", rid))).status == 200

    resp = await _post(mcp_client, _rpc("tools/call", 9))
    assert resp.status == 200
    body = await resp.json()
    payload = json.loads(body["result"]["content"][0]["text"])
    assert "Too many tool calls" in payload["error"]
    assert 1 <= payload["retry_after"] <= 60
    # Listing tools is not a tool call, and still answers.
    assert (await _post(mcp_client, _rpc("tools/list", 10))).status == 200


def test_retry_after_is_zero_under_the_limit() -> None:
    limiter = mcp_http._RateLimiter(60, 2)  # noqa: SLF001
    assert limiter.retry_after("k") == 0
    limiter.is_allowed("k")
    assert limiter.retry_after("k") == 0
    limiter.is_allowed("k")
    assert 59 <= limiter.retry_after("k") <= 60
