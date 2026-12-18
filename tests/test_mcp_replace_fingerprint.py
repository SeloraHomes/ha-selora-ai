"""A replace over MCP lands only on the automation, scene or script it read.

Each read hands out a fingerprint and each whole replacement takes it back as
``expected_fingerprint``. Without it, an app that read an automation, then
wrote its edited copy after the user (or another app) changed it, overwrote
that change with the stale rest of its copy. With it, the write is refused and
the file is left as the other edit made it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
import yaml

from custom_components.selora_ai import automation_utils
from custom_components.selora_ai.mcp_server import dispatch as mcp_dispatch
from custom_components.selora_ai.mcp_server.definitions import _TOOL_DEFINITIONS
from custom_components.selora_ai.mcp_server.names import (
    TOOL_CREATE_AUTOMATION,
    TOOL_GET_AUTOMATION,
    TOOL_GET_SCENE,
    TOOL_GET_SCRIPT,
    TOOL_SET_SCRIPT,
    TOOL_UPDATE_SCENE,
)
from custom_components.selora_ai.tool_registry import TOOL_MAP

_USER_AUTOMATION = {
    "id": "morning_routine",
    "alias": "Morning Routine",
    "trigger": [{"platform": "time", "at": "06:30:00"}],
    "action": [{"service": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
}
_REVISED = (
    "alias: Morning Routine\n"
    "trigger:\n- platform: time\n  at: '07:15:00'\n"
    "action:\n- service: light.turn_on\n  target:\n    entity_id: light.kitchen\n"
)
_EDITOR_SCENE = {
    "id": "1712345678901",
    "name": "Evening",
    "entities": {"input_boolean.porch": {"state": "on"}},
}


async def _mcp(hass: HomeAssistant, tool: str, **arguments: Any) -> dict[str, Any]:
    return await mcp_dispatch._get_tool_handlers()[tool](hass, arguments)


def _automations_path(hass: HomeAssistant) -> Path:
    return Path(hass.config.config_dir) / "automations.yaml"


def _write_automations(hass: HomeAssistant, entries: list[dict[str, Any]]) -> None:
    _automations_path(hass).write_text(yaml.safe_dump(entries), encoding="utf-8")


def _automations(hass: HomeAssistant) -> list[dict[str, Any]]:
    return yaml.safe_load(_automations_path(hass).read_text(encoding="utf-8"))


@pytest.fixture
def home(hass: HomeAssistant) -> HomeAssistant:
    hass.states.async_set("light.kitchen", "off")
    hass.services.async_register("automation", "reload", lambda call: None)
    return hass


# ── Automations ──────────────────────────────────────────────────────────────


async def test_a_replacement_with_the_fingerprint_it_read_is_written(
    home: HomeAssistant,
) -> None:
    _write_automations(home, [_USER_AUTOMATION])
    read = await _mcp(home, TOOL_GET_AUTOMATION, automation_id="morning_routine")

    result = await _mcp(
        home,
        TOOL_CREATE_AUTOMATION,
        yaml=_REVISED,
        automation_id="morning_routine",
        expected_fingerprint=read["fingerprint"],
    )

    assert result["status"] == "updated", result
    assert _automations(home)[0]["trigger"][0]["at"] == "07:15:00"


async def test_a_change_made_since_the_read_is_not_overwritten(home: HomeAssistant) -> None:
    _write_automations(home, [_USER_AUTOMATION])
    read = await _mcp(home, TOOL_GET_AUTOMATION, automation_id="morning_routine")
    edited = {**_USER_AUTOMATION, "description": "Edited in Home Assistant"}
    _write_automations(home, [edited])

    result = await _mcp(
        home,
        TOOL_CREATE_AUTOMATION,
        yaml=_REVISED,
        automation_id="morning_routine",
        expected_fingerprint=read["fingerprint"],
    )

    assert result["conflict"] is True
    assert "selora_get_automation" in result["error"]
    assert _automations(home) == [edited]


async def test_an_edit_landing_after_the_tool_read_is_caught_under_the_lock(
    home: HomeAssistant,
) -> None:
    """The handler's own read is only a fast refusal: an edit can land between
    it and the write, and the write must still find it."""
    _write_automations(home, [_USER_AUTOMATION])
    read = await _mcp(home, TOOL_GET_AUTOMATION, automation_id="morning_routine")
    edited = {**_USER_AUTOMATION, "description": "Edited meanwhile"}
    validate = automation_utils._home_assistant_validation_error

    async def _edit_then_validate(*args: Any, **kwargs: Any) -> str | None:
        # Runs after the handler's check and before the lock is taken.
        _write_automations(home, [edited])
        return await validate(*args, **kwargs)

    with patch.object(automation_utils, "_home_assistant_validation_error", _edit_then_validate):
        result = await _mcp(
            home,
            TOOL_CREATE_AUTOMATION,
            yaml=_REVISED,
            automation_id="morning_routine",
            expected_fingerprint=read["fingerprint"],
        )

    assert result["conflict"] is True
    assert _automations(home) == [edited]


async def test_a_selora_automation_is_guarded_the_same_way(home: HomeAssistant) -> None:
    _write_automations(home, [])
    created = await _mcp(home, TOOL_CREATE_AUTOMATION, yaml=_REVISED)
    automation_id = created["automation_id"]
    read = await _mcp(home, TOOL_GET_AUTOMATION, automation_id=automation_id)
    (stored,) = _automations(home)
    _write_automations(home, [{**stored, "description": "Edited in Home Assistant"}])

    result = await _mcp(
        home,
        TOOL_CREATE_AUTOMATION,
        yaml=_REVISED.replace("07:15:00", "08:00:00"),
        automation_id=automation_id,
        expected_fingerprint=read["fingerprint"],
    )

    assert result["conflict"] is True
    assert _automations(home)[0]["description"] == "Edited in Home Assistant"


async def test_a_selora_automation_edited_after_the_tool_read_is_caught_under_the_lock(
    home: HomeAssistant,
) -> None:
    _write_automations(home, [])
    created = await _mcp(home, TOOL_CREATE_AUTOMATION, yaml=_REVISED)
    automation_id = created["automation_id"]
    read = await _mcp(home, TOOL_GET_AUTOMATION, automation_id=automation_id)
    (stored,) = _automations(home)
    edited = {**stored, "description": "Edited meanwhile"}
    prepare = automation_utils.prepare_write_payload

    async def _edit_then_prepare(*args: Any, **kwargs: Any) -> Any:
        _write_automations(home, [edited])
        return await prepare(*args, **kwargs)

    with patch.object(automation_utils, "prepare_write_payload", _edit_then_prepare):
        result = await _mcp(
            home,
            TOOL_CREATE_AUTOMATION,
            yaml=_REVISED.replace("07:15:00", "08:00:00"),
            automation_id=automation_id,
            expected_fingerprint=read["fingerprint"],
        )

    assert result["conflict"] is True
    assert _automations(home) == [edited]


async def test_a_fingerprint_without_an_automation_id_creates_nothing(
    home: HomeAssistant,
) -> None:
    _write_automations(home, [])

    result = await _mcp(home, TOOL_CREATE_AUTOMATION, yaml=_REVISED, expected_fingerprint="abc")

    assert "automation_id" in result["error"]
    assert _automations(home) == []


async def test_a_replacement_without_a_fingerprint_still_works(home: HomeAssistant) -> None:
    """Optional, so a client that never reads one is not locked out."""
    _write_automations(home, [_USER_AUTOMATION])

    result = await _mcp(
        home, TOOL_CREATE_AUTOMATION, yaml=_REVISED, automation_id="morning_routine"
    )

    assert result["status"] == "updated", result


# ── Scenes ───────────────────────────────────────────────────────────────────


@pytest.fixture
async def scenes(hass: HomeAssistant) -> HomeAssistant:
    Path(hass.config.path("scenes.yaml")).write_text(yaml.safe_dump([_EDITOR_SCENE]))
    Path(hass.config.path("configuration.yaml")).write_text("scene: !include scenes.yaml\n")
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"porch": {}, "garden": {}}}
    )
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "scene", {"scene": [_EDITOR_SCENE]})
    await hass.async_block_till_done()
    return hass


def _scenes(hass: HomeAssistant) -> list[dict[str, Any]]:
    return yaml.safe_load(Path(hass.config.path("scenes.yaml")).read_text())


async def test_a_scene_update_with_its_fingerprint_is_written(scenes: HomeAssistant) -> None:
    read = await _mcp(scenes, TOOL_GET_SCENE, entity_id="scene.evening")

    result = await _mcp(
        scenes,
        TOOL_UPDATE_SCENE,
        scene_id=_EDITOR_SCENE["id"],
        entities={"input_boolean.garden": {"state": "on"}},
        expected_fingerprint=read["fingerprint"],
    )

    assert result["status"] == "updated", result
    assert _scenes(scenes)[0]["entities"] == {"input_boolean.garden": {"state": "on"}}


async def test_a_scene_changed_since_the_read_is_not_overwritten(scenes: HomeAssistant) -> None:
    read = await _mcp(scenes, TOOL_GET_SCENE, entity_id="scene.evening")
    edited = {**_EDITOR_SCENE, "icon": "mdi:weather-sunset"}
    Path(scenes.config.path("scenes.yaml")).write_text(yaml.safe_dump([edited]))

    result = await _mcp(
        scenes,
        TOOL_UPDATE_SCENE,
        scene_id=_EDITOR_SCENE["id"],
        entities={"input_boolean.garden": {"state": "on"}},
        expected_fingerprint=read["fingerprint"],
    )

    assert result["conflict"] is True
    assert "selora_get_scene" in result["error"]
    assert _scenes(scenes) == [edited]


# ── Scripts ──────────────────────────────────────────────────────────────────

_SEQUENCE = [{"event": "greeted"}]


@pytest.fixture
async def scripts(hass: HomeAssistant) -> HomeAssistant:
    Path(hass.config.path("scripts.yaml")).write_text(
        yaml.safe_dump({"greeter": {"alias": "Greeter", "sequence": _SEQUENCE}})
    )
    Path(hass.config.path("configuration.yaml")).write_text("script: !include scripts.yaml\n")
    assert await async_setup_component(hass, "script", {"script": {}})
    await hass.async_block_till_done()
    return hass


def _scripts(hass: HomeAssistant) -> dict[str, Any]:
    return yaml.safe_load(Path(hass.config.path("scripts.yaml")).read_text())


async def test_a_script_changed_since_get_script_is_not_overwritten(
    scripts: HomeAssistant,
) -> None:
    read = await _mcp(scripts, TOOL_GET_SCRIPT, script="greeter")
    edited = {"greeter": {"alias": "Greeter", "sequence": [{"event": "waved"}]}}
    Path(scripts.config.path("scripts.yaml")).write_text(yaml.safe_dump(edited))

    result = await _mcp(
        scripts,
        TOOL_SET_SCRIPT,
        object_id="greeter",
        alias="Greeter",
        sequence=[{"event": "hugged"}],
        expected_fingerprint=read["fingerprint"],
    )

    assert "changed" in result["error"]
    assert _scripts(scripts) == edited


async def test_a_script_deleted_since_the_read_is_not_made_again(
    scripts: HomeAssistant,
) -> None:
    read = await _mcp(scripts, TOOL_GET_SCRIPT, script="greeter")
    Path(scripts.config.path("scripts.yaml")).write_text("{}\n")

    result = await _mcp(
        scripts,
        TOOL_SET_SCRIPT,
        object_id="greeter",
        alias="Greeter",
        sequence=_SEQUENCE,
        expected_fingerprint=read["fingerprint"],
    )

    assert "no longer exists" in result["error"]
    assert not _scripts(scripts)


async def test_a_script_replacement_with_its_fingerprint_is_written(
    scripts: HomeAssistant,
) -> None:
    read = await _mcp(scripts, TOOL_GET_SCRIPT, script="greeter")

    result = await _mcp(
        scripts,
        TOOL_SET_SCRIPT,
        object_id="greeter",
        alias="Greeter",
        sequence=[{"event": "hugged"}],
        expected_fingerprint=read["fingerprint"],
    )

    assert "error" not in result, result
    assert _scripts(scripts)["greeter"]["sequence"] == [{"event": "hugged"}]


# ── Schemas ──────────────────────────────────────────────────────────────────


def test_every_replace_tool_advertises_the_fingerprint_over_mcp() -> None:
    schemas = {tool.name: tool.inputSchema["properties"] for tool in _TOOL_DEFINITIONS}

    for name in (TOOL_CREATE_AUTOMATION, TOOL_UPDATE_SCENE, TOOL_SET_SCRIPT):
        assert "expected_fingerprint" in schemas[name], name


def test_chat_set_script_does_not_carry_it() -> None:
    """Chat's confirmation card captures and passes the fingerprint itself."""
    assert "expected_fingerprint" not in {p.name for p in TOOL_MAP["set_script"].params}


# ── The hash itself ──────────────────────────────────────────────────────────


def test_mixed_key_types_do_not_break_a_read() -> None:
    """YAML allows {1: a, on: b}; sorting int against str keys would raise."""
    from custom_components.selora_ai.helpers import config_fingerprint  # noqa: PLC0415
    from custom_components.selora_ai.script_manager import script_fingerprint  # noqa: PLC0415

    mixed = {"data": {1: "one", "on": True}}

    assert config_fingerprint(mixed) != config_fingerprint({"data": {"1": "one", "on": True}})
    assert script_fingerprint(mixed)


def test_an_ordinary_script_keeps_the_hash_a_chat_card_holds() -> None:
    """Cards open across an upgrade carry the old hash; string keys keep it."""
    import hashlib  # noqa: PLC0415
    import json  # noqa: PLC0415

    from custom_components.selora_ai.script_manager import script_fingerprint  # noqa: PLC0415

    config = {"alias": "Greeter", "sequence": _SEQUENCE}
    before = hashlib.sha256(
        json.dumps(config, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()

    assert script_fingerprint(config) == before


async def test_get_automation_reads_one_with_mixed_keys(home: HomeAssistant) -> None:
    entry = {**_USER_AUTOMATION, "variables": {"levels": {1: "low", "high": 2}}}
    _write_automations(home, [entry])

    read = await _mcp(home, TOOL_GET_AUTOMATION, automation_id="morning_routine")

    assert read["fingerprint"], read


def test_a_tagged_key_cannot_collide_with_one_written_as_text() -> None:
    from custom_components.selora_ai.helpers import config_fingerprint  # noqa: PLC0415

    base = {1: "a", "int:1": "b"}

    assert config_fingerprint(base) != config_fingerprint({1: "a", "int:1": "changed"})
    assert config_fingerprint(base) != config_fingerprint({1: "changed", "int:1": "b"})


def test_a_date_and_the_same_date_quoted_hash_apart() -> None:
    import datetime  # noqa: PLC0415

    from custom_components.selora_ai.helpers import config_fingerprint  # noqa: PLC0415

    assert config_fingerprint({"on": datetime.date(2026, 1, 1)}) != config_fingerprint(
        {"on": "2026-01-01"}
    )
