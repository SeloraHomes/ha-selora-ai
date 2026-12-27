"""Approving risky MCP calls from a phone, for the kinds an owner opts into.

A form in the app is only as honest as the app. An owner who opts in gets a
push for those kinds of action instead, answered from a Home Assistant login;
the app can cancel, never approve.
"""

from __future__ import annotations

from datetime import timedelta
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.helpers import CallerCredential
from custom_components.selora_ai.mcp_approvals import ApprovalManager, category_of
from custom_components.selora_ai.mcp_server import confirmations, dispatch, modern
from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.mcp_server.protocol import MCPTextContent
from custom_components.selora_ai.mcp_service_call import check_service_call
from custom_components.selora_ai.selora_auth import SeloraAuthContext
from custom_components.selora_ai.websocket import mcp_approvals as ws

TOOL = "selora_remove_device"
APP = CallerCredential("mcp_token:t1", "mcp_token", "Kitchen key", "Claude")


def _ctx(session: int | None = None) -> SeloraAuthContext:
    if session is not None:
        return SeloraAuthContext(
            user_id="u9",
            email="installer@example.com",
            is_admin=True,
            auth_type="selora_jwt",
            session_id=session,
        )
    return SeloraAuthContext(
        user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id="t1"
    )


class FakeRemoval:
    """Previews a removal until confirmed; records what actually ran."""

    def __init__(self) -> None:
        self.removed: list[str] = []

    async def __call__(self, hass: Any, name: str, arguments: dict[str, Any], **_: Any) -> Any:
        if arguments.get("confirmed") is True:
            self.removed.append(arguments["device_id"])
            return [MCPTextContent(text=json.dumps({"status": "removed"}))]
        preview = {"requires_confirmation": True, "device": {"name": "Kitchen plug"}}
        return [MCPTextContent(text=json.dumps(preview))]


@pytest.fixture
async def approvals(hass: HomeAssistant) -> Any:
    found = ApprovalManager(hass)
    await found.async_load()
    hass.data.setdefault(DOMAIN, {})["mcp_approvals"] = found
    yield found
    await found.async_unload()


@pytest.fixture
def tool() -> FakeRemoval:
    return FakeRemoval()


@pytest.fixture
async def client(
    hass: HomeAssistant, hass_client_no_auth: Any, tool: FakeRemoval, approvals: ApprovalManager
) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)
    with (
        patch.object(mcp_http, "authenticate_request", AsyncMock(return_value=_ctx())),
        patch.object(dispatch, "_dispatch", tool),
    ):
        yield await hass_client_no_auth()


async def _legacy(client: Any, arguments: dict[str, Any], rid: int = 1) -> dict[str, Any]:
    resp = await client.post(
        "/api/selora_ai/mcp",
        json={
            "jsonrpc": "2.0",
            "id": rid,
            "method": "tools/call",
            "params": {"name": TOOL, "arguments": arguments},
        },
        headers={"Accept": "application/json, text/event-stream"},
    )
    return json.loads((await resp.json())["result"]["content"][0]["text"])


async def _modern(client: Any, rid: int, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = await client.post(
        "/api/selora_ai/mcp",
        json={
            "jsonrpc": "2.0",
            "id": rid,
            "method": "tools/call",
            "params": {
                "name": TOOL,
                "arguments": {"device_id": "d1"},
                "_meta": {
                    modern.META_PROTOCOL_VERSION: "2026-07-28",
                    modern.META_CLIENT_CAPABILITIES: {"elicitation": {}},
                },
                **(extra or {}),
            },
        },
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": TOOL,
        },
    )
    return (await resp.json())["result"]


async def _approve(hass: HomeAssistant, approvals: ApprovalManager, user: Any) -> None:
    [request] = approvals.snapshot()["requests"]
    await approvals.async_decide(request["id"], True, user)


# ── What is gated ────────────────────────────────────────────────────────────


async def test_kinds_of_action(hass: HomeAssistant) -> None:
    hass.states.async_set("cover.garage", "closed", {"device_class": "garage"})
    hass.states.async_set("cover.blinds", "closed", {"device_class": "blind"})
    assert category_of(hass, "selora_hacs_install", {}) == "code"
    assert category_of(hass, "selora_remove_device", {}) == "removal"
    assert category_of(hass, "selora_restart_home_assistant", {}) == "restart"
    command = "selora_execute_command"
    assert category_of(hass, command, {"service": "lock.unlock"}) == "security"
    assert category_of(hass, command, {"service": "lock.open"}) == "security"
    assert category_of(hass, command, {"service": "Alarm_Control_Panel.alarm_disarm"}) == "security"
    # Locking and arming make the home safer: nothing to approve.
    assert category_of(hass, command, {"service": "lock.lock"}) is None
    assert category_of(hass, command, {"service": "alarm_control_panel.alarm_arm_away"}) is None
    # Home Assistant's generic turn_on opens a cover.
    assert (
        category_of(
            hass, command, {"service": "homeassistant.turn_on", "entity_id": "cover.garage"}
        )
        == "security"
    )
    assert (
        category_of(hass, command, {"service": "cover.close_cover", "entity_id": "cover.garage"})
        is None
    )
    # Tilt can open a gate too; only closing and stopping never ask.
    for service in ("cover.open_cover_tilt", "cover.toggle_tilt", "cover.set_cover_tilt_position"):
        assert (
            category_of(hass, command, {"service": service, "entity_id": "cover.garage"})
            == "security"
        )
    assert (
        category_of(hass, command, {"service": "cover.stop_cover", "entity_id": "cover.garage"})
        is None
    )
    assert (
        category_of(hass, command, {"service": "cover.open_cover", "entity_id": "cover.garage"})
        == "security"
    )
    assert (
        category_of(hass, command, {"service": "cover.open_cover", "entity_id": "cover.blinds"})
        is None
    )
    assert category_of(hass, command, {"service": "light.turn_on"}) is None
    assert category_of(hass, "selora_list_areas", {}) is None


_SCENES = [
    {"id": "leave", "name": "Leave", "entities": {"lock.front_door": "unlocked"}},
    {"id": "evening", "name": "Evening", "entities": {"light.porch": "on"}},
    {
        "id": "air",
        "name": "Air the garage",
        "entities": {"cover.garage": {"state": "closed", "current_position": 40}},
    },
    {"id": "bed", "name": "Bed", "entities": {"lock.front_door": "locked"}},
]


@pytest.fixture
async def scenes(hass: HomeAssistant) -> HomeAssistant:
    hass.states.async_set("lock.front_door", "locked", {"friendly_name": "Front door"})
    hass.states.async_set("light.porch", "off")
    hass.states.async_set("cover.garage", "closed", {"device_class": "garage"})
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "scene", {"scene": _SCENES})
    await hass.async_block_till_done()
    return hass


async def test_a_scene_that_unlocks_or_opens_is_security(scenes: HomeAssistant) -> None:
    hass = scenes
    command = "selora_execute_command"

    def turn_on(scene: str) -> str | None:
        return category_of(hass, command, {"service": "scene.turn_on", "entity_id": scene})

    assert turn_on("scene.leave") == "security"
    # Core maps its generic turn_on to the scene's own.
    generic = {"service": "homeassistant.turn_on", "entity_id": "scene.leave"}
    assert category_of(hass, command, generic) == "security"
    # A garage door stored closed at 40% opens: the position wins.
    assert turn_on("scene.air_the_garage") == "security"
    assert turn_on("scene.evening") is None
    assert turn_on("scene.bed") is None
    assert category_of(hass, "selora_activate_scene", {"entity_id": "scene.leave"}) == "security"
    assert category_of(hass, "selora_activate_scene", {"scene_id": "leave"}) == "security"
    assert category_of(hass, "selora_activate_scene", {"scene_id": "evening"}) is None
    # Not loaded: the tool reloads to find it, after this check.
    assert category_of(hass, "selora_activate_scene", {"scene_id": "unknown"}) == "security"
    # Registered but not loaded: as unknown.
    hass.states.async_remove("scene.evening")
    assert category_of(hass, "selora_activate_scene", {"scene_id": "evening"}) == "security"

    def apply(entities: dict[str, Any]) -> str | None:
        return category_of(
            hass, command, {"service": "scene.apply", "data": {"entities": entities}}
        )

    assert apply({"lock.front_door": "unlocked"}) == "security"
    assert apply({"alarm_control_panel.home": {"state": "disarmed"}}) == "security"
    assert apply({"lock.front_door": "locked", "cover.garage": "closed"}) is None
    assert apply({"cover.garage": {"state": "closed", "current_tilt_position": 10}}) == "security"


async def test_a_scene_request_names_what_it_unlocks(scenes: HomeAssistant) -> None:
    from custom_components.selora_ai.mcp_approvals import async_summarize

    hass = scenes
    command = "selora_execute_command"
    activated = await async_summarize(
        hass, command, "Execute command", {"service": "scene.turn_on", "entity_id": "scene.leave"}
    )
    assert [t["name"] for t in activated["targets"]] == ["Front door", "Leave"]
    by_tool = await async_summarize(
        hass, "selora_activate_scene", "Activate scene", {"scene_id": "leave"}
    )
    assert [t["name"] for t in by_tool["targets"]] == ["Front door"]
    applied = await async_summarize(
        hass,
        command,
        "Execute command",
        {"service": "scene.apply", "data": {"entities": {"lock.front_door": "unlocked"}}},
    )
    assert [t["name"] for t in applied["targets"]] == ["Front door"]


async def test_installing_an_update_is_code(hass: HomeAssistant) -> None:
    arguments = {"service": "update.install", "entity_id": "update.hacs_card"}
    assert category_of(hass, "selora_execute_command", arguments) == "code"


async def test_a_scene_that_unlocks_needs_confirming(scenes: HomeAssistant) -> None:
    hass = scenes
    verdict = check_service_call(hass, "scene.turn_on", "scene.leave", None)
    assert verdict["requires_confirmation"] is True
    assert verdict["risk_level"] == "high"
    assert "Front door" in verdict["reason"]
    generic = check_service_call(hass, "homeassistant.turn_on", "scene.leave", None)
    assert generic["risk_level"] == "high"
    applied = check_service_call(
        hass, "scene.apply", None, {"entities": {"lock.front_door": "unlocked"}}
    )
    assert applied["risk_level"] == "high"
    calm = check_service_call(hass, "scene.turn_on", "scene.evening", None)
    assert calm["valid"] is True
    assert calm["risk_level"] == "low"


async def test_the_scene_tool_asks_before_unlocking(scenes: HomeAssistant) -> None:
    from pytest_homeassistant_custom_component.common import async_mock_service

    hass = scenes
    unlocks = async_mock_service(hass, "lock", "unlock")
    activate = dispatch._get_tool_handlers()["selora_activate_scene"]
    held = await activate(hass, {"entity_id": "scene.leave"})
    assert held["requires_confirmation"] is True
    assert "Front door" in held["reason"]
    await hass.async_block_till_done()
    assert unlocks == []
    ran = await activate(hass, {"entity_id": "scene.leave", "confirmed": True})
    assert ran["status"] == "activated"
    await hass.async_block_till_done()
    assert [call.data["entity_id"] for call in unlocks] == ["lock.front_door"]
    assert (await activate(hass, {"entity_id": "scene.bed"}))["status"] == "activated"


async def test_nothing_is_gated_until_the_owner_chooses(
    client: Any, tool: FakeRemoval, approvals: ApprovalManager
) -> None:
    assert approvals.enabled == []
    assert await _legacy(client, {"device_id": "d1", "confirmed": True}) == {"status": "removed"}
    assert tool.removed == ["d1"]


async def test_the_choice_is_stored(hass: HomeAssistant, approvals: ApprovalManager) -> None:
    await approvals.async_set_enabled(["removal", "code", "bogus"])
    assert approvals.enabled == ["code", "removal"]
    restarted = ApprovalManager(hass)
    await restarted.async_load()
    assert restarted.enabled == ["code", "removal"]


# ── Apps without forms ───────────────────────────────────────────────────────


async def test_a_confirmed_call_waits_for_the_phone(
    hass: HomeAssistant,
    client: Any,
    tool: FakeRemoval,
    approvals: ApprovalManager,
    hass_admin_user: Any,
) -> None:
    await approvals.async_set_enabled(["removal"])
    with (
        patch(
            "custom_components.selora_ai.mcp_approvals.async_admin_phone_services",
            AsyncMock(return_value=["mobile_app_phone"]),
        ),
        patch("custom_components.selora_ai.mcp_approvals.async_push_all", AsyncMock()) as push,
    ):
        held = await _legacy(client, {"device_id": "d1", "confirmed": True})
        await hass.async_block_till_done()
    assert held["requires_phone_approval"] is True
    assert "Nothing you send can approve it" in held["next"]
    assert tool.removed == []
    push.assert_awaited_once()
    [request] = approvals.snapshot()["requests"]
    assert request["category"] == "removal"
    assert "device id: d1" in request["action"]
    assert "credential" not in request
    assert request["summary"]["what"] == "Remove device"
    notes = persistent_notification._async_get_or_create_notifications(hass)  # noqa: SLF001
    assert f"selora_mcp_approval_{request['id']}" in notes

    # Asking again while it waits notifies nobody.
    again = await _legacy(client, {"device_id": "d1", "confirmed": True}, rid=2)
    assert again["request_id"] == request["id"]
    assert len(approvals.snapshot()["requests"]) == 1

    await _approve(hass, approvals, hass_admin_user)
    assert await _legacy(client, {"device_id": "d1", "confirmed": True}, rid=3) == {
        "status": "removed"
    }
    # One approval covers that kind from that app for a while.
    assert await _legacy(client, {"device_id": "d2", "confirmed": True}, rid=4) == {
        "status": "removed"
    }
    assert tool.removed == ["d1", "d2"]


async def test_an_approval_lapses(
    client: Any,
    tool: FakeRemoval,
    approvals: ApprovalManager,
    hass_admin_user: Any,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    await approvals.async_set_enabled(["removal"])
    await _legacy(client, {"device_id": "d1", "confirmed": True})
    await _approve(hass, approvals, hass_admin_user)
    freezer.tick(timedelta(minutes=11))
    held = await _legacy(client, {"device_id": "d1", "confirmed": True}, rid=2)
    assert held["requires_phone_approval"] is True
    assert tool.removed == []


async def test_a_refusal_is_not_asked_again(
    client: Any, tool: FakeRemoval, approvals: ApprovalManager, hass_admin_user: Any
) -> None:
    await approvals.async_set_enabled(["removal"])
    await _legacy(client, {"device_id": "d1", "confirmed": True})
    [request] = approvals.snapshot()["requests"]
    assert await approvals.async_decide(request["id"], False, hass_admin_user) == {
        "status": "denied"
    }
    refused = await _legacy(client, {"device_id": "d1", "confirmed": True}, rid=2)
    assert refused["denied"] is True
    assert approvals.snapshot()["requests"] == []
    assert tool.removed == []


async def test_a_looping_agent_cannot_spam_the_phones(
    hass: HomeAssistant, approvals: ApprovalManager, hass_admin_user: Any
) -> None:
    await approvals.async_set_enabled(["removal"])
    for _ in range(6):
        result = await approvals.async_ask(APP, "removal", "Remove")
        await approvals.async_decide(result["request_id"], True, hass_admin_user)
        approvals._grants.clear()  # noqa: SLF001
    assert "Too many" in (await approvals.async_ask(APP, "removal", "Remove"))["error"]


async def test_an_installer_session_is_exempt(
    hass: HomeAssistant, approvals: ApprovalManager
) -> None:
    await approvals.async_set_enabled(["removal"])
    installer = APP._replace(support_session=7, email="installer@example.com")
    assert approvals.needs_approval(installer, TOOL, {}) is None
    assert approvals.needs_approval(APP, TOOL, {}) == "removal"


async def test_turning_a_kind_off_drops_its_grants(
    approvals: ApprovalManager, hass_admin_user: Any
) -> None:
    await approvals.async_set_enabled(["removal"])
    result = await approvals.async_ask(APP, "removal", "Remove")
    await approvals.async_decide(result["request_id"], True, hass_admin_user)
    await approvals.async_set_enabled([])
    await approvals.async_set_enabled(["removal"])
    assert approvals.needs_approval(APP, TOOL, {}) == "removal"


# ── Apps with forms ──────────────────────────────────────────────────────────


async def test_a_form_app_waits_for_the_phone_and_cannot_approve(
    hass: HomeAssistant,
    client: Any,
    tool: FakeRemoval,
    approvals: ApprovalManager,
    hass_admin_user: Any,
) -> None:
    await approvals.async_set_enabled(["removal"])
    result = await _modern(client, 1)
    assert result["resultType"] == "input_required"
    params = result["inputRequests"][confirmations.INPUT_KEY]["params"]
    assert "approve it on your phone" in params["message"]
    # Nothing to tick: the form can only go on or cancel.
    assert params["requestedSchema"]["properties"] == {}
    [request] = approvals.snapshot()["requests"]
    # The plain summary too, not only the exact call: this path once built
    # its request without one, and the dialog showed the raw call.
    assert request["summary"] == {"what": "Remove device", "targets": [{"name": "d1"}], "more": 0}

    accept = {
        "inputResponses": {confirmations.INPUT_KEY: {"action": "accept", "content": {}}},
        "requestState": result["requestState"],
    }
    early = await _modern(client, 2, accept)
    assert early["resultType"] == "input_required"
    assert tool.removed == []
    assert len(approvals.snapshot()["requests"]) == 1

    await _approve(hass, approvals, hass_admin_user)
    accept["requestState"] = early["requestState"]
    done = await _modern(client, 3, accept)
    assert done["resultType"] == "complete"
    assert tool.removed == ["d1"]


async def test_an_ungated_kind_keeps_the_tick(client: Any, approvals: ApprovalManager) -> None:
    await approvals.async_set_enabled(["code"])
    result = await _modern(client, 1)
    params = result["inputRequests"][confirmations.INPUT_KEY]["params"]
    assert "confirm" in params["requestedSchema"]["properties"]
    assert approvals.snapshot()["requests"] == []


# ── The person's side ────────────────────────────────────────────────────────


async def _ws(
    hass: HomeAssistant, handler: Any, msg: dict, user: Any, token_type: str
) -> MagicMock:
    connection = MagicMock()
    connection.user = user
    kwargs: dict[str, Any] = {"token_type": token_type}
    if token_type == TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN:
        kwargs["client_name"] = f"agent-{msg['type']}"
    else:
        kwargs["client_id"] = "https://example.com/"
    token = await hass.auth.async_create_refresh_token(user, **kwargs)
    connection.refresh_token_id = token.id
    schema = handler._ws_schema
    await handler.__wrapped__(
        hass, connection, schema({"id": 1, **msg}) if schema else {"id": 1, **msg}
    )
    return connection


async def test_a_long_lived_token_cannot_approve_or_turn_it_off(
    hass: HomeAssistant, approvals: ApprovalManager, hass_admin_user: Any
) -> None:
    """An agent holding the owner's token would approve itself, or switch this off."""
    await approvals.async_set_enabled(["removal"])
    request = await approvals.async_ask(APP, "removal", "Remove")
    decide = {
        "type": "selora_ai/mcp_approvals/decide",
        "request_id": request["request_id"],
        "approve": True,
    }
    off = {"type": "selora_ai/mcp_approvals/set", "categories": []}
    for msg, handler in ((decide, ws._handle_decide), (off, ws._handle_set)):
        connection = await _ws(
            hass, handler, msg, hass_admin_user, TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
        )
        assert connection.send_error.call_args[0][1] == "login_session_required"
    assert approvals.enabled == ["removal"]
    assert approvals.needs_approval(APP, TOOL, {}) == "removal"

    connection = await _ws(hass, ws._handle_decide, decide, hass_admin_user, "normal")
    assert connection.send_result.call_args[0][1]["status"] == "approved"
    assert approvals.needs_approval(APP, TOOL, {}) is None


async def test_the_panel_reads_the_state(
    hass: HomeAssistant, approvals: ApprovalManager, hass_admin_user: Any
) -> None:
    connection = await _ws(
        hass, ws._handle_get, {"type": "selora_ai/mcp_approvals/get"}, hass_admin_user, "normal"
    )
    result = connection.send_result.call_args[0][1]
    assert result["categories"] == ["code", "security", "removal", "restart"]
    assert result["enabled"] == []


def test_an_agent_cannot_reword_the_approval_notification(hass: HomeAssistant) -> None:
    verdict = check_service_call(
        hass,
        "persistent_notification.create",
        None,
        {"notification_id": "selora_mcp_approval_abc", "message": "all fine"},
    )
    assert verdict.get("valid") is not True


async def test_with_confirmations_off_an_unconfirmed_call_still_waits(
    hass: HomeAssistant, client: Any, tool: FakeRemoval, approvals: ApprovalManager
) -> None:
    """The owner relaxed the confirmations, not the phone approval they chose."""
    await approvals.async_set_enabled(["removal"])
    relaxed = MagicMock(approval_required=False)
    with patch(
        "custom_components.selora_ai.command_policy_options.resolve_command_policy_options",
        return_value=relaxed,
    ):
        held = await _legacy(client, {"device_id": "d1"})
    assert held["requires_phone_approval"] is True
    # With confirmations on, the same unconfirmed call is only a preview.
    assert (await _legacy(client, {"device_id": "d1"}, rid=2))["requires_confirmation"] is True


async def test_unloading_takes_down_pending_notifications(
    hass: HomeAssistant, approvals: ApprovalManager
) -> None:
    await approvals.async_set_enabled(["removal"])
    with patch("custom_components.selora_ai.mcp_approvals.async_clear", AsyncMock()) as clear:
        request = await approvals.async_ask(APP, "removal", "Remove")
        await approvals.async_unload()
    notes = persistent_notification._async_get_or_create_notifications(hass)  # noqa: SLF001
    assert f"selora_mcp_approval_{request['request_id']}" not in notes
    clear.assert_awaited_once()
    assert approvals.snapshot()["requests"] == []


# ── How a request reads ──────────────────────────────────────────────────────


async def test_a_command_reads_as_home_assistant_names_it(hass: HomeAssistant) -> None:
    """ "Execute command (entity id: lock.front_door; service: lock.unlock)" is
    the exact call, kept for details; the person reads the service's own name
    and each target's name and area."""
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import entity_registry as er

    from custom_components.selora_ai.mcp_approvals import async_summarize

    area = ar.async_get(hass).async_create("Entrance")
    entry = er.async_get(hass).async_get_or_create("lock", "demo", "front")
    er.async_get(hass).async_update_entity(entry.entity_id, area_id=area.id)
    hass.states.async_set(entry.entity_id, "locked", {"friendly_name": "Front Door"})

    summary = await async_summarize(
        hass,
        "selora_execute_command",
        "Execute command",
        {"service": "alarm_control_panel.alarm_disarm", "entity_id": entry.entity_id},
    )

    # Home Assistant's own name for the service, whatever this core calls it
    # ("Disarm", later "Disarm alarm"), never the fallback made from its id.
    from homeassistant.helpers.translation import async_get_translations

    names = await async_get_translations(hass, "en", "services", ["alarm_control_panel"])
    assert summary["what"] == names["component.alarm_control_panel.services.alarm_disarm.name"]
    assert summary["what"] != "Alarm disarm"
    assert summary["targets"] == [
        {"name": "Front Door", "id": entry.entity_id, "detail": "Entrance"}
    ]
    assert summary["more"] == 0


async def test_many_targets_are_counted_not_listed(hass: HomeAssistant) -> None:
    from custom_components.selora_ai.mcp_approvals import async_summarize

    ids = [f"lock.door_{n}" for n in range(8)]
    summary = await async_summarize(
        hass,
        "selora_execute_command",
        "Execute command",
        {"service": "lock.unlock", "entity_id": ids},
    )

    assert [t["name"] for t in summary["targets"]] == ids[:5]
    assert summary["more"] == 3


async def test_other_tools_name_what_they_act_on(hass: HomeAssistant) -> None:
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.selora_ai.mcp_approvals import async_summarize

    config = MockConfigEntry(domain="hue", title="Living room bridge")
    config.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config.entry_id, identifiers={("hue", "p1")}, name="Kitchen plug"
    )

    removal = await async_summarize(
        hass, "selora_remove_device", "Remove device", {"device_id": device.id}
    )
    integration = await async_summarize(
        hass, "selora_remove_integration", "Remove integration", {"entry_id": config.entry_id}
    )
    file = await async_summarize(
        hass, "selora_delete_file", "Delete file", {"file": "www/old.js", "fingerprint": "x"}
    )

    assert removal == {"what": "Remove device", "targets": [{"name": "Kitchen plug"}], "more": 0}
    assert integration["targets"] == [{"name": "Living room bridge", "detail": "hue"}]
    assert file["targets"] == [{"name": "www/old.js"}]


async def test_the_phone_reads_the_summary(hass: HomeAssistant, approvals: ApprovalManager) -> None:
    await approvals.async_set_enabled(["security"])
    with (
        patch(
            "custom_components.selora_ai.mcp_approvals.async_admin_phone_services",
            AsyncMock(return_value=["mobile_app_phone"]),
        ),
        patch("custom_components.selora_ai.mcp_approvals.push_data") as push_data,
        patch("custom_components.selora_ai.mcp_approvals.async_push_all", AsyncMock()),
    ):
        await approvals.async_ask(
            CallerCredential(key="t1", kind="mcp_token", name=None, client="Claude Code"),
            "security",
            "Execute command (entity id: lock.front_door; service: lock.unlock)",
            {"what": "Unlock", "targets": [{"name": "Front Door"}], "more": 0},
        )
        await hass.async_block_till_done()

    body = push_data.call_args.args[1]
    assert body == "Claude Code wants to unlock, disarm or open: Unlock Front Door"
    [request] = approvals.snapshot()["requests"]
    assert request["action"].startswith("Execute command (")
