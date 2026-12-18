"""MCP tool annotations: what each tool does to the home, for the client.

Without them a client assumes the spec's worst case for every tool and
confirms each read. With them, a change marked read-only would run unasked,
so these tests hold the hints to the same read/change split the call limits
use.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai.mcp_server import access, annotations, definitions, dispatch
from custom_components.selora_ai.selora_auth import SeloraAuthContext

_NAMES = {t.name for t in definitions._TOOL_DEFINITIONS}  # noqa: SLF001
_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


async def _listed(hass: HomeAssistant) -> list[dict]:
    ctx = SeloraAuthContext(
        user_id="u1", email=None, is_admin=True, auth_type="mcp_token", token_id="t1"
    )
    result = await dispatch._jsonrpc_dispatch(hass, "tools/list", {}, ctx)  # noqa: SLF001
    return result["tools"]


async def test_every_listed_tool_carries_every_hint_and_a_title(hass: HomeAssistant) -> None:
    tools = await _listed(hass)
    assert tools
    for tool in tools:
        hints = tool["annotations"]
        for hint in _HINTS:
            assert isinstance(hints[hint], bool), (tool["name"], hint)
        assert tool["title"] == hints["title"]
        assert tool["title"] and not tool["title"].startswith("selora")


def test_read_only_is_exactly_the_read_split() -> None:
    """The same split decides the per-app change lane, so they can't disagree."""
    for name in _NAMES:
        hints = annotations.tool_annotations(name)
        assert hints["readOnlyHint"] is access.is_read_tool(name), name
        if hints["readOnlyHint"]:
            assert hints["destructiveHint"] is False, name
            assert hints["idempotentHint"] is True, name


@pytest.mark.parametrize(
    "listed", [annotations.ADDITIVE_TOOLS, annotations.IDEMPOTENT_CHANGES], ids=["add", "idem"]
)
def test_change_lists_name_only_existing_changes(listed: frozenset[str]) -> None:
    assert listed <= _NAMES
    assert not {n for n in listed if access.is_read_tool(n)}


def test_open_world_names_existing_tools() -> None:
    assert annotations.OPEN_WORLD_TOOLS <= _NAMES


def test_nothing_that_deletes_or_replaces_is_additive() -> None:
    for name in annotations.ADDITIVE_TOOLS:
        verb = name.removeprefix("selora_").split("_")[0]
        assert verb not in {"delete", "remove", "update", "set", "write", "move"}, name
    for name in (
        "selora_create_automation",  # replaces one given an id
        "selora_insert_dashboard_card",  # a repeated tag replaces its card
        "selora_import_blueprint",  # overwrite
        "selora_execute_command",
        "selora_restart_home_assistant",
    ):
        assert annotations.tool_annotations(name)["destructiveHint"] is True, name


def test_a_change_by_index_is_not_idempotent() -> None:
    """Repeating 'remove card 2' removes the card that moved into place."""
    for name in (
        "selora_remove_dashboard_card",
        "selora_remove_dashboard_view",
        "selora_update_dashboard_card",
        "selora_update_dashboard_view",
    ):
        assert annotations.tool_annotations(name)["idempotentHint"] is False


def test_a_tool_unknown_to_the_lists_gets_the_safe_hints() -> None:
    hints = annotations.tool_annotations("selora_frobnicate_home")
    assert hints["readOnlyHint"] is False
    assert hints["destructiveHint"] is True
    assert hints["idempotentHint"] is False


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("selora_get_config_yaml", "Get config YAML"),
        ("selora_hacs_install", "HACS install"),
        ("selora_list_automations", "List automations"),
    ],
)
def test_titles_read_as_words(name: str, title: str) -> None:
    assert annotations.tool_title(name) == title
