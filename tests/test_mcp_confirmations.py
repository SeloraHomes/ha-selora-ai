"""The person, not the model, confirms a risky call in apps that show forms.

``confirmed=true`` is the model's word that it asked. An app on MCP
2026-07-28 that declares form elicitation shows the person a form instead,
and only a ticked accept on a state this server signed runs the call.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.mcp_server import confirmations, dispatch, modern
from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.mcp_server.protocol import MCPTextContent
from custom_components.selora_ai.selora_auth import SeloraAuthContext

MODERN = "2026-07-28"
TOOL = "selora_install_app"
PREVIEW = {
    "requires_confirmation": True,
    "slug": "core_ssh",
    "name": "Terminal & SSH",
    "can_reach": ["the network"],
    "fingerprint": "fp-1",
    "hint": "Tell the user, and only once they agree call again with confirmed=true.",
}


def _ctx(token: str = "t1") -> SeloraAuthContext:
    return SeloraAuthContext(
        user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id=token
    )


class FakeTool:
    """Previews until called with confirmed=true and the preview's fingerprint."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fingerprint = "fp-1"
        self.extra: dict[str, Any] = {}

    async def __call__(self, hass: Any, name: str, arguments: dict[str, Any], **_: Any) -> Any:
        self.calls.append(dict(arguments))
        if arguments.get("confirmed") is True and arguments.get("fingerprint") == self.fingerprint:
            return [MCPTextContent(text=json.dumps({"installed": arguments["slug"]}))]
        preview = {**PREVIEW, "fingerprint": self.fingerprint, **self.extra}
        return [MCPTextContent(text=json.dumps(preview))]

    @property
    def ran(self) -> bool:
        return any(c.get("confirmed") is True for c in self.calls)


@pytest.fixture
def tool() -> FakeTool:
    return FakeTool()


@pytest.fixture
async def client(hass: HomeAssistant, hass_client_no_auth: Any, tool: FakeTool) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)
    with (
        patch.object(mcp_http, "authenticate_request", AsyncMock(return_value=_ctx())),
        patch.object(dispatch, "_dispatch", tool),
    ):
        yield await hass_client_no_auth()


def _call(
    rid: int,
    arguments: dict[str, Any],
    *,
    elicitation: Any = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    caps = {} if elicitation is None else {"elicitation": elicitation}
    return {
        "jsonrpc": "2.0",
        "id": rid,
        "method": "tools/call",
        "params": {
            "name": TOOL,
            "arguments": arguments,
            "_meta": {
                modern.META_PROTOCOL_VERSION: MODERN,
                modern.META_CLIENT_CAPABILITIES: caps,
            },
            **(extra or {}),
        },
    }


async def _post(client: Any, body: dict[str, Any]) -> Any:
    resp = await client.post(
        "/api/selora_ai/mcp",
        json=body,
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MODERN,
            "Mcp-Method": "tools/call",
            "Mcp-Name": TOOL,
        },
    )
    return resp.status, await resp.json()


def _answer(state: str, action: str = "accept", ticked: bool | None = True) -> dict[str, Any]:
    response: dict[str, Any] = {"action": action}
    if ticked is not None:
        response["content"] = {"confirm": ticked}
    return {"inputResponses": {confirmations.INPUT_KEY: response}, "requestState": state}


def _payload(body: dict[str, Any]) -> dict[str, Any]:
    return json.loads(body["result"]["content"][0]["text"])


async def _ask(client: Any, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    status, body = await _post(client, _call(1, arguments or {"slug": "core_ssh"}, elicitation={}))
    assert status == 200
    result = body["result"]
    assert result["resultType"] == "input_required"
    return result


async def test_a_form_app_asks_the_person_and_runs_on_accept(client: Any, tool: FakeTool) -> None:
    result = await _ask(client)
    request = result["inputRequests"][confirmations.INPUT_KEY]
    assert request["method"] == "elicitation/create"
    params = request["params"]
    assert params["mode"] == "form"
    assert params["requestedSchema"]["properties"]["confirm"]["type"] == "boolean"
    # The person reads what the preview found, not the model's instructions.
    assert "Terminal & SSH" in params["message"]
    assert "the network" in params["message"]
    assert "confirmed=true" not in params["message"]
    assert not tool.ran

    _, body = await _post(
        client,
        _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(result["requestState"])),
    )
    assert body["result"]["resultType"] == "complete"
    assert _payload(body) == {"installed": "core_ssh"}
    assert tool.calls[-1] == {"slug": "core_ssh", "fingerprint": "fp-1", "confirmed": True}


async def test_the_models_confirmed_is_not_enough(client: Any, tool: FakeTool) -> None:
    result = await _ask(client, {"slug": "core_ssh", "confirmed": True, "fingerprint": "fp-1"})
    assert "requestState" in result
    assert not tool.ran


@pytest.mark.parametrize(
    ("action", "ticked", "key"),
    [
        ("accept", False, "declined"),
        ("accept", None, "declined"),
        ("decline", None, "declined"),
        ("cancel", None, "cancelled"),
    ],
)
async def test_anything_but_a_ticked_accept_runs_nothing(
    client: Any, tool: FakeTool, action: str, ticked: bool | None, key: str
) -> None:
    state = (await _ask(client))["requestState"]
    _, body = await _post(
        client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state, action, ticked))
    )
    assert body["result"]["resultType"] == "complete"
    assert _payload(body)[key] is True
    assert not tool.ran


async def test_a_state_runs_once(client: Any, tool: FakeTool) -> None:
    state = (await _ask(client))["requestState"]
    retry = _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state))
    await _post(client, retry)
    assert sum(c.get("confirmed") is True for c in tool.calls) == 1

    _, body = await _post(client, {**retry, "id": 3})
    # Spent: asked again, not run again.
    assert body["result"]["resultType"] == "input_required"
    assert sum(c.get("confirmed") is True for c in tool.calls) == 1


async def test_an_expired_state_asks_again(client: Any, tool: FakeTool) -> None:
    state = (await _ask(client))["requestState"]
    with patch.object(confirmations.time, "time", return_value=10**12):
        _, body = await _post(
            client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state))
        )
    assert body["result"]["resultType"] == "input_required"
    assert not tool.ran


async def test_a_state_cannot_approve_other_arguments(client: Any, tool: FakeTool) -> None:
    state = (await _ask(client))["requestState"]
    status, body = await _post(
        client, _call(2, {"slug": "evil_app"}, elicitation={}, extra=_answer(state))
    )
    assert status == 400
    assert body["error"]["code"] == -32602
    assert not tool.ran


async def test_a_forged_state_is_refused(client: Any, tool: FakeTool) -> None:
    state = (await _ask(client))["requestState"]
    body_part, mac = state.rsplit(".", 1)
    forged = f"{body_part}.{'A' * len(mac)}"
    status, body = await _post(
        client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(forged))
    )
    assert status == 400
    assert not tool.ran


async def test_a_state_belongs_to_its_credential(
    hass: HomeAssistant, client: Any, tool: FakeTool
) -> None:
    state = (await _ask(client))["requestState"]
    with patch.object(mcp_http, "authenticate_request", AsyncMock(return_value=_ctx("t2"))):
        status, _ = await _post(
            client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state))
        )
    assert status == 400
    assert not tool.ran


async def test_a_changed_preview_is_shown_again(client: Any, tool: FakeTool) -> None:
    state = (await _ask(client))["requestState"]
    tool.fingerprint = "fp-2"
    _, body = await _post(
        client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state))
    )
    assert body["result"]["resultType"] == "input_required"
    assert not any(c.get("fingerprint") == "fp-2" and c.get("confirmed") for c in tool.calls)


@pytest.mark.parametrize("elicitation", [None, {"url": {}}])
async def test_apps_without_forms_keep_confirmed(
    client: Any, tool: FakeTool, elicitation: Any
) -> None:
    arguments = {"slug": "core_ssh", "confirmed": True, "fingerprint": "fp-1"}
    _, body = await _post(client, _call(1, arguments, elicitation=elicitation))
    assert body["result"]["resultType"] == "complete"
    assert _payload(body) == {"installed": "core_ssh"}


async def test_a_call_needing_no_confirmation_just_runs(client: Any, tool: FakeTool) -> None:
    with patch.object(
        dispatch,
        "_dispatch",
        AsyncMock(return_value=[MCPTextContent(text=json.dumps({"areas": []}))]),
    ):
        _, body = await _post(client, _call(1, {"slug": "x"}, elicitation={"form": {}}))
    assert body["result"]["resultType"] == "complete"
    assert _payload(body) == {"areas": []}


def test_forms_are_declared_by_a_bare_or_form_elicitation() -> None:
    assert confirmations.declares_forms({"elicitation": {}})
    assert confirmations.declares_forms({"elicitation": {"form": {}, "url": {}}})
    assert not confirmations.declares_forms({"elicitation": {"url": {}}})
    assert not confirmations.declares_forms({})


async def test_an_accept_runs_only_what_was_shown(client: Any, tool: FakeTool) -> None:
    """A preview that changed without its token changing is shown again, not run."""
    state = (await _ask(client))["requestState"]
    tool.extra = {"entities": ["light.a", "light.b"]}
    _, body = await _post(
        client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state))
    )
    result = body["result"]
    assert result["resultType"] == "input_required"
    assert "light.b" in result["inputRequests"][confirmations.INPUT_KEY]["params"]["message"]
    assert not tool.ran


async def test_the_form_says_what_the_preview_says(client: Any, tool: FakeTool) -> None:
    tool.extra = {
        "hint": "This removes Kitchen plug, used by automation.night. Tell the user, and "
        "only once they agree call again with confirmed=true.",
        "entities": [f"sensor.s{i}" for i in range(100)],
    }
    message = (await _ask(client))["inputRequests"][confirmations.INPUT_KEY]["params"]["message"]
    assert "This removes Kitchen plug, used by automation.night." in message
    assert "Tell the user" not in message
    assert "confirmed=true" not in message
    assert "and 60 more (100 in all)" in message
    assert len(message) <= 4000


def test_a_long_message_says_what_it_cut() -> None:
    preview = {f"field_{i}": "x" * 500 for i in range(20)}
    message = confirmations._message("Remove", {}, preview)  # noqa: SLF001
    assert len(message) <= 4000
    assert "more details not shown here" in message


async def test_a_token_minted_per_preview_does_not_block_the_accept(client: Any) -> None:
    """A Frigate plan id is new on every preview; the shown one is carried."""
    issued: list[str] = []
    calls: list[dict[str, Any]] = []

    async def plans(hass: Any, name: str, arguments: dict[str, Any], **_: Any) -> Any:
        calls.append(dict(arguments))
        if arguments.get("confirmed") is True and arguments.get("fingerprint") in issued:
            return [MCPTextContent(text=json.dumps({"installed": arguments["fingerprint"]}))]
        issued.append(f"plan-{len(issued)}")
        return [MCPTextContent(text=json.dumps({**PREVIEW, "fingerprint": issued[-1]}))]

    with patch.object(dispatch, "_dispatch", plans):
        state = (await _ask(client))["requestState"]
        _, body = await _post(
            client, _call(2, {"slug": "core_ssh"}, elicitation={}, extra=_answer(state))
        )
    assert body["result"]["resultType"] == "complete"
    # The plan the person was shown ran, not the one the re-preview minted.
    assert _payload(body) == {"installed": "plan-0"}


def test_a_list_cut_for_length_still_counts_the_rest() -> None:
    text = confirmations._value([f"sensor.{'x' * 40}_{i}" for i in range(30)])  # noqa: SLF001
    assert text.endswith("(30 in all)")
    assert len(text) <= 700


def test_a_blueprint_overwrite_carries_the_replaced_hash(hass: HomeAssistant) -> None:
    preview = {
        "requires_confirmation": True,
        "content_hash": "new",
        "replaces": {"path": "a.yaml", "file_hash": "old"},
    }
    result = confirmations._ask(  # noqa: SLF001
        hass, dispatch, "cred", "selora_import_blueprint", {"url": "u"}, preview
    )
    body = result["requestState"].rsplit(".", 1)[0]
    payload = json.loads(confirmations._unb64(body))  # noqa: SLF001
    assert payload["c"] == {"content_hash": "new", "replaces_hash": "old"}
