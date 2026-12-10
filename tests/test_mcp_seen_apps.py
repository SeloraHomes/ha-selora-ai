"""The AI apps the Health tab offers beside "Ask Selora AI"."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai.const import DOMAIN, MCP_SEEN_APPS_STORE_KEY
from custom_components.selora_ai.mcp_server.clients import SeenApps, recent_apps
from custom_components.selora_ai.mcp_server.dispatch import _jsonrpc_dispatch
from custom_components.selora_ai.selora_auth import SeloraAuthContext
from custom_components.selora_ai.websocket.insights import _handle_list_insights


@pytest.fixture
async def seen(hass: HomeAssistant) -> SeenApps:
    apps = SeenApps(hass)
    await apps.async_load()
    hass.data.setdefault(DOMAIN, {})["mcp_seen_apps"] = apps
    return apps


def _login(session_id: int | None = None) -> SeloraAuthContext:
    return SeloraAuthContext(
        user_id="user:2",
        email=None,
        is_admin=True,
        auth_type="selora_jwt",
        session_id=session_id,
    )


async def _initialize(hass: HomeAssistant, client: str, session_id: int | None = None) -> None:
    await _jsonrpc_dispatch(
        hass,
        "initialize",
        {"clientInfo": {"name": client, "version": "1.0"}},
        _login(session_id),
        user_agent="agent/1.0",
    )
    await hass.async_block_till_done()


async def test_an_app_that_connects_is_offered_by_its_known_name(
    hass: HomeAssistant, seen: SeenApps, freezer: FrozenDateTimeFactory
) -> None:
    await _initialize(hass, "openai-mcp")
    freezer.tick(timedelta(minutes=5))
    await _initialize(hass, "claude-ai")

    assert [a["name"] for a in recent_apps(hass)] == ["Claude", "ChatGPT"]


async def test_the_apps_survive_a_restart(
    hass: HomeAssistant, seen: SeenApps, hass_storage: dict[str, Any]
) -> None:
    """An app introduces itself only when it opens a chat; Health is often opened first."""
    await _initialize(hass, "claude-ai")
    assert hass_storage[MCP_SEEN_APPS_STORE_KEY]["data"]["apps"].keys() == {"Claude"}

    reloaded = SeenApps(hass)
    await reloaded.async_load()
    assert [a["name"] for a in reloaded.recent()] == ["Claude"]


async def test_an_installers_support_session_is_not_the_households_app(
    hass: HomeAssistant, seen: SeenApps
) -> None:
    await _initialize(hass, "claude-ai", session_id=7)

    assert recent_apps(hass) == []


async def test_an_app_unused_for_a_month_is_no_longer_offered(
    hass: HomeAssistant, seen: SeenApps, freezer: FrozenDateTimeFactory
) -> None:
    await _initialize(hass, "openai-mcp")
    freezer.tick(timedelta(days=20))
    await _initialize(hass, "cursor")
    freezer.tick(timedelta(days=11))

    assert [a["name"] for a in recent_apps(hass)] == ["Cursor"]


async def test_a_chat_a_minute_writes_the_file_once_a_day(
    hass: HomeAssistant,
    seen: SeenApps,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2026-12-09T08:00:00+00:00")
    await _initialize(hass, "claude-ai")
    first = hass_storage[MCP_SEEN_APPS_STORE_KEY]["data"]["apps"]["Claude"]

    freezer.tick(timedelta(hours=3))
    await _initialize(hass, "claude-ai")
    assert hass_storage[MCP_SEEN_APPS_STORE_KEY]["data"]["apps"]["Claude"] == first

    freezer.tick(timedelta(days=1))
    await _initialize(hass, "claude-ai")
    assert hass_storage[MCP_SEEN_APPS_STORE_KEY]["data"]["apps"]["Claude"] != first


async def test_an_app_used_all_day_stays_ahead_of_one_used_this_morning(
    hass: HomeAssistant, seen: SeenApps, freezer: FrozenDateTimeFactory
) -> None:
    """Health offers only the two most recent apps; same-day use must count."""
    freezer.move_to("2026-12-09T08:00:00+00:00")
    await _initialize(hass, "claude-ai")
    freezer.tick(timedelta(hours=1))
    await _initialize(hass, "openai-mcp")
    freezer.tick(timedelta(hours=1))
    await _initialize(hass, "cursor")
    freezer.tick(timedelta(hours=1))
    await _initialize(hass, "claude-ai")

    assert [a["name"] for a in recent_apps(hass)][:2] == ["Claude", "Cursor"]


async def test_the_health_tab_lists_the_apps(hass: HomeAssistant, seen: SeenApps) -> None:
    """Even with Health turned off: the list carries what the panel needs to offer them."""
    await _initialize(hass, "claude-ai")
    connection = MagicMock()
    connection.user.is_admin = True

    await _handle_list_insights.__wrapped__(
        hass, connection, {"id": 1, "type": "selora_ai/insights/list"}
    )

    payload = connection.send_result.call_args[0][1]
    assert [a["name"] for a in payload["agents"]] == ["Claude"]


async def test_codex_is_named_codex_not_chatgpt(hass: HomeAssistant, seen: SeenApps) -> None:
    await _initialize(hass, "codex-mcp-client")

    assert [a["name"] for a in recent_apps(hass)] == ["Codex"]


async def test_grok_is_named_grok(hass: HomeAssistant, seen: SeenApps) -> None:
    await _initialize(hass, "grok-mcp-client")

    assert [a["name"] for a in recent_apps(hass)] == ["Grok"]


async def test_an_app_stored_under_its_raw_name_shows_as_people_know_it(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    """Saved before the app was known: the panel still says "Codex", once."""
    freezer.move_to("2026-12-09T12:00:00+00:00")
    hass_storage[MCP_SEEN_APPS_STORE_KEY] = {
        "version": 1,
        "key": MCP_SEEN_APPS_STORE_KEY,
        "data": {
            "apps": {
                "codex-mcp-client": "2026-12-08T10:00:00+00:00",
                "Codex": "2026-12-09T10:00:00+00:00",
            }
        },
    }
    apps = SeenApps(hass)
    await apps.async_load()

    assert apps.recent() == [{"name": "Codex", "last_seen": "2026-12-09T10:00:00+00:00"}]
