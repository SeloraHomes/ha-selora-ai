"""The three risky tools that used to skip the preview → confirmed step.

``selora_set_config_yaml`` wrote on its own token, which the agent sends back
itself; ``selora_delete_file`` and ``selora_hacs_remove`` ran at once. Each now
needs ``confirmed=true``, so an app with forms asks the person and phone
approval covers them. These drive the real handlers through the endpoint.
"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai import config_yaml
from custom_components.selora_ai.mcp_approvals import category_of
from custom_components.selora_ai.mcp_server import confirmations, modern
from custom_components.selora_ai.mcp_server import http as mcp_http
from custom_components.selora_ai.selora_auth import SeloraAuthContext

MODERN = "2026-07-28"
URL = "/api/selora_ai/mcp"
CONFIG = "default_config:\n"
EDIT = {"yaml_path": "utility_meter", "action": "add", "content": "pool: {}\n"}


@pytest.fixture
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    hass.config.config_dir = str(tmp_path)
    for folder in ("www", "themes", "custom_templates", "dashboards"):
        (tmp_path / folder).mkdir()
    (tmp_path / "configuration.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "themes" / "old.yaml").write_text("Old: {}\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
async def client(hass: HomeAssistant, hass_client_no_auth: Any, config_dir: Path) -> Any:
    await async_setup_component(hass, "http", {})
    mcp_http.register_mcp_server(hass)
    ctx = SeloraAuthContext(
        user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id="t1"
    )
    with (
        patch.object(mcp_http, "authenticate_request", AsyncMock(return_value=ctx)),
        patch.object(config_yaml, "_config_errors", return_value=Counter()),
    ):
        yield await hass_client_no_auth()


async def _legacy(client: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    resp = await client.post(URL, json=body, headers={"Accept": "application/json"})
    return json.loads((await resp.json())["result"]["content"][0]["text"])


async def _form(
    client: Any, name: str, arguments: dict[str, Any], extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": name,
            "arguments": arguments,
            "_meta": {
                modern.META_PROTOCOL_VERSION: MODERN,
                modern.META_CLIENT_CAPABILITIES: {"elicitation": {}},
            },
            **(extra or {}),
        },
    }
    headers = {
        "Accept": "application/json",
        "MCP-Protocol-Version": MODERN,
        "Mcp-Method": "tools/call",
        "Mcp-Name": name,
    }
    return (await (await client.post(URL, json=body, headers=headers)).json())["result"]


def _accept(asked: dict[str, Any]) -> dict[str, Any]:
    return {
        "requestState": asked["requestState"],
        "inputResponses": {
            confirmations.INPUT_KEY: {"action": "accept", "content": {"confirm": True}}
        },
    }


def _form_text(asked: dict[str, Any]) -> str:
    return asked["inputRequests"][confirmations.INPUT_KEY]["params"]["message"]


# ── Configuration YAML ──────────────────────────────────────────────────────


async def test_the_token_alone_no_longer_writes(client: Any, config_dir: Path) -> None:
    """The agent holds the token it is sent; the token is no one's yes."""
    preview = await _legacy(client, "selora_set_config_yaml", EDIT)
    again = await _legacy(
        client, "selora_set_config_yaml", {**EDIT, "confirm_token": preview["confirm_token"]}
    )

    assert again["requires_confirmation"] is True
    assert "confirm_token_mismatch" not in again
    assert (config_dir / "configuration.yaml").read_text() == CONFIG

    done = await _legacy(
        client,
        "selora_set_config_yaml",
        {**EDIT, "confirm_token": preview["confirm_token"], "confirmed": True},
    )
    assert done["written"] is True


async def test_with_confirmations_off_the_token_still_writes(client: Any, config_dir: Path) -> None:
    preview = await _legacy(client, "selora_set_config_yaml", EDIT)
    relaxed = MagicMock(approval_required=False)
    with patch(
        "custom_components.selora_ai.command_policy_options.resolve_command_policy_options",
        return_value=relaxed,
    ):
        done = await _legacy(
            client, "selora_set_config_yaml", {**EDIT, "confirm_token": preview["confirm_token"]}
        )
    assert done["written"] is True


async def test_in_a_form_app_a_held_token_still_asks_the_person(
    client: Any, config_dir: Path
) -> None:
    """The gap: a token from an earlier preview used to write with no form."""
    preview = await _legacy(client, "selora_set_config_yaml", EDIT)
    arguments = {**EDIT, "confirm_token": preview["confirm_token"], "confirmed": True}
    asked = await _form(client, "selora_set_config_yaml", arguments)

    assert asked["resultType"] == "input_required"
    assert (config_dir / "configuration.yaml").read_text() == CONFIG
    text = _form_text(asked)
    assert "+utility_meter:" in text
    assert "confirm_token" not in text and "confirmed=true" not in text

    done = await _form(client, "selora_set_config_yaml", arguments, _accept(asked))
    assert json.loads(done["content"][0]["text"])["written"] is True
    assert "utility_meter" in (config_dir / "configuration.yaml").read_text()


async def test_a_diff_too_long_for_the_form_is_not_offered(client: Any, config_dir: Path) -> None:
    """The person would be agreeing to lines they cannot see."""
    long_edit = {
        **EDIT,
        "content": "".join(f"meter_{i}:\n  source: sensor.s{i}\n" for i in range(200)),
    }
    refused = await _form(client, "selora_set_config_yaml", long_edit)

    assert refused["resultType"] == "complete"
    assert "smaller edits" in json.loads(refused["content"][0]["text"])["error"]
    assert (config_dir / "configuration.yaml").read_text() == CONFIG


def test_a_diff_that_fits_is_shown_whole() -> None:
    preview = {"requires_confirmation": True, "diff": "\n".join(f"+line {i}" for i in range(30))}
    text = confirmations._message("Set config YAML", {"content": "x"}, preview)  # noqa: SLF001

    assert "+line 29" in text
    assert "content" not in text
    assert not confirmations._too_long_to_agree("Set config YAML", {}, preview)  # noqa: SLF001
    assert confirmations._too_long_to_agree(  # noqa: SLF001
        "Set config YAML", {}, {**preview, "diff_truncated": True}
    )


# ── Files ───────────────────────────────────────────────────────────────────


async def test_deleting_a_file_asks_first_and_says_what_goes(client: Any, config_dir: Path) -> None:
    asked = await _legacy(client, "selora_delete_file", {"file": "themes/old.yaml"})

    assert asked["requires_confirmation"] is True
    assert asked["size_bytes"] == len("Old: {}\n") and asked["lines"] == 1
    assert (config_dir / "themes" / "old.yaml").exists()

    unbound = await _legacy(
        client, "selora_delete_file", {"file": "themes/old.yaml", "confirmed": True}
    )
    assert unbound["requires_confirmation"] is True
    assert (config_dir / "themes" / "old.yaml").exists()

    done = await _legacy(
        client,
        "selora_delete_file",
        {"file": "themes/old.yaml", "confirmed": True, "fingerprint": asked["fingerprint"]},
    )
    assert done["deleted"] is True
    assert not (config_dir / "themes" / "old.yaml").exists()


async def test_a_file_edited_after_it_was_shown_is_kept(client: Any, config_dir: Path) -> None:
    asked = await _legacy(client, "selora_delete_file", {"file": "themes/old.yaml"})
    (config_dir / "themes" / "old.yaml").write_text("New: {}\n", encoding="utf-8")

    kept = await _legacy(
        client,
        "selora_delete_file",
        {"file": "themes/old.yaml", "confirmed": True, "fingerprint": asked["fingerprint"]},
    )

    assert "changed since it was shown" in kept["error"]
    assert (config_dir / "themes" / "old.yaml").read_text() == "New: {}\n"


async def test_a_form_does_not_delete_what_changed_after_it_was_shown(
    client: Any, config_dir: Path
) -> None:
    """Same size, same line count: only the fingerprint tells them apart."""
    arguments = {"file": "themes/old.yaml"}
    asked = await _form(client, "selora_delete_file", arguments)
    (config_dir / "themes" / "old.yaml").write_text("New: {}\n", encoding="utf-8")

    await _form(client, "selora_delete_file", arguments, _accept(asked))

    assert (config_dir / "themes" / "old.yaml").read_text() == "New: {}\n"


async def test_a_preview_of_a_missing_file_is_an_error(client: Any) -> None:
    missing = await _legacy(client, "selora_delete_file", {"file": "themes/none.yaml"})
    assert "does not exist" in missing["error"]


async def test_a_form_deletes_only_after_the_person_accepts(client: Any, config_dir: Path) -> None:
    arguments = {"file": "themes/old.yaml", "confirmed": True}
    asked = await _form(client, "selora_delete_file", arguments)

    assert asked["resultType"] == "input_required"
    assert (config_dir / "themes" / "old.yaml").exists()

    await _form(client, "selora_delete_file", arguments, _accept(asked))
    assert not (config_dir / "themes" / "old.yaml").exists()


# ── Phone approval ──────────────────────────────────────────────────────────


def test_both_removals_are_in_the_removal_kind(hass: HomeAssistant) -> None:
    assert category_of(hass, "selora_delete_file", {}) == "removal"
    assert category_of(hass, "selora_hacs_remove", {}) == "removal"
