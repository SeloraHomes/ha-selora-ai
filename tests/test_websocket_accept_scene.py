"""Tests for what accept_scene reports back about the write it performed.

Accepting a refinement rewrites the scene the session already saved — a rename
asked for in chat is exactly that — so the panel needs to know which of create
and update happened before it tells the user.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.conversation_store import ConversationStore
from custom_components.selora_ai.websocket.scenes import _handle_websocket_accept_scene

_accept = _handle_websocket_accept_scene.__wrapped__

SESSION_ID = "session-1"
SCENE_ID = "selora_ai_scene_abcd1234"
SCENE_YAML = "name: Movie Night\nentities:\n  light.lounge:\n    state: 'on'\n"


async def _read_scenes(hass: Any) -> list[dict[str, Any]]:
    from custom_components.selora_ai.scene_utils import _read_scenes_yaml

    return await hass.async_add_executor_job(
        _read_scenes_yaml, Path(hass.config.config_dir) / "scenes.yaml"
    )


async def _write_scenes(hass: Any, entries: list[dict[str, Any]]) -> None:
    from custom_components.selora_ai.scene_utils import _write_scenes_yaml

    await hass.async_add_executor_job(
        _write_scenes_yaml, Path(hass.config.config_dir) / "scenes.yaml", entries
    )


def _proposal(name: str) -> dict[str, Any]:
    return {"name": name, "entities": {"light.lounge": {"state": "on"}}}


async def _setup(hass: Any, *, refine: bool) -> ConversationStore:
    """A session holding a saved scene and a fresh proposal after it."""
    hass.states.async_set("light.lounge", "on")
    await _write_scenes(
        hass,
        [
            {
                "id": SCENE_ID,
                "name": "[Selora AI] Movie Night",
                "entities": {"light.lounge": {"state": "on"}},
            }
        ],
    )

    async def _reload(call: Any) -> None:
        # Stand in for HA loading the file: every entry in it gets an entity,
        # which is what async_create_scene verifies before reporting success.
        for entry in await _read_scenes(hass):
            hass.states.async_set(f"scene.{entry['id']}", "scening", {"id": entry["id"]})

    hass.services.async_register("scene", "reload", _reload)

    store = ConversationStore(hass)
    hass.data.setdefault(DOMAIN, {})["_conv_store"] = store
    await store.append_message(
        SESSION_ID,
        "assistant",
        "Saved.",
        scene=_proposal("Movie Night"),
        scene_yaml=SCENE_YAML,
        scene_id=SCENE_ID,
        scene_status="saved",
    )
    await store.append_message(
        SESSION_ID,
        "assistant",
        "Here it is.",
        scene=_proposal("Film Night"),
        scene_yaml=SCENE_YAML,
        scene_status="pending",
        refine_scene_id=SCENE_ID if refine else None,
    )
    return store


async def _invoke(hass: Any) -> MagicMock:
    connection = MagicMock()
    with patch(
        "custom_components.selora_ai.websocket.scenes._require_admin",
        return_value=True,
    ):
        await _accept(
            hass,
            connection,
            {
                "id": 1,
                "type": "selora_ai/accept_scene",
                "session_id": SESSION_ID,
                "message_index": 1,
            },
        )
    return connection


@pytest.mark.asyncio
async def test_accepting_a_refinement_reports_a_replacement(hass: Any) -> None:
    """The commonest refinement is a rename, and it is not a new scene."""
    await _setup(hass, refine=True)

    connection = await _invoke(hass)

    connection.send_error.assert_not_called()
    assert connection.send_result.call_args.args[1]["replaced"] is True
    # An edit is the whole request: replayed, it would run as a command.
    assert connection.send_result.call_args.args[1]["resumes"] is False
    # One scene, under the new name — not a second one beside it.
    scenes = await _read_scenes(hass)
    assert [s["name"] for s in scenes] == ["Film Night"]


@pytest.mark.asyncio
async def test_accepting_a_fresh_proposal_reports_a_creation(hass: Any) -> None:
    """Nothing was refined, so the panel keeps the created wording."""
    await _setup(hass, refine=False)

    connection = await _invoke(hass)

    connection.send_error.assert_not_called()
    assert connection.send_result.call_args.args[1]["replaced"] is False
    assert connection.send_result.call_args.args[1]["resumes"] is True
    assert len(await _read_scenes(hass)) == 2


HA_SCENE_ID = "1703012345678"


async def _setup_ha_scene(hass: Any, *, refine_id: str, tie: str = "loaded") -> ConversationStore:
    """A scene Home Assistant's editor wrote, and a proposal that refines it.

    *tie* is how the session came to be about the scene: ``loaded`` from the
    Scenes tab, ``named`` by the user, or ``none``.
    """
    hass.states.async_set("light.lounge", "on")
    hass.states.async_set("light.table", "on")
    await _write_scenes(
        hass,
        [
            {
                "id": HA_SCENE_ID,
                "name": "Living room ON",
                "icon": "mdi:sofa",
                "entities": {"light.lounge": {"state": "on", "brightness": 128}},
                "metadata": {"light.lounge": {"entity_only": True}},
            }
        ],
    )

    async def _reload(call: Any) -> None:
        for entry in await _read_scenes(hass):
            hass.states.async_set(f"scene.{entry['id']}", "scening", {"id": entry["id"]})

    hass.services.async_register("scene", "reload", _reload)

    store = ConversationStore(hass)
    hass.data.setdefault(DOMAIN, {})["_conv_store"] = store
    if tie == "loaded":
        await store.append_message(
            SESSION_ID,
            "assistant",
            "Loaded.",
            scene=_proposal("Living room ON"),
            scene_yaml=SCENE_YAML,
            scene_status="refining",
            refine_scene_id=HA_SCENE_ID,
        )
    elif tie == "named":
        await store.append_message(SESSION_ID, "user", "Add the table to living room on")
    else:
        await store.append_message(SESSION_ID, "user", "Add the table to my scene")
    await store.append_message(
        SESSION_ID,
        "assistant",
        "Added the table.",
        scene={
            "name": "Living room ON",
            "entities": {
                "light.lounge": {"state": "on", "brightness": 128},
                "light.table": {"state": "on", "brightness": 18},
            },
        },
        scene_yaml=SCENE_YAML,
        scene_status="pending",
        refine_scene_id=refine_id,
    )
    return store


@pytest.mark.asyncio
@pytest.mark.parametrize("refine_id", [HA_SCENE_ID, "Living room ON"])
async def test_accepting_a_refined_home_assistant_scene_changes_it_in_place(
    hass: Any, refine_id: str
) -> None:
    """A scene from HA's editor is changed where it is, not refused or duplicated.

    The model names it by its name when it never saw the id, which is how the
    refusal reached users.
    """
    store = await _setup_ha_scene(hass, refine_id=refine_id)

    connection = await _invoke(hass)

    connection.send_error.assert_not_called()
    result = connection.send_result.call_args.args[1]
    assert result["replaced"] is True
    assert result["resumes"] is False
    assert result["scene_id"] == HA_SCENE_ID
    scenes = await _read_scenes(hass)
    assert len(scenes) == 1
    scene = scenes[0]
    assert scene["id"] == HA_SCENE_ID
    assert set(scene["entities"]) == {"light.lounge", "light.table"}
    # What HA's editor stored beside the states survives the edit.
    assert scene["icon"] == "mdi:sofa"
    assert scene["metadata"] == {"light.lounge": {"entity_only": True}}
    session = await store.get_session(SESSION_ID)
    assert session["messages"][1]["scene_status"] == "saved"
    assert session["messages"][1]["scene_id"] == HA_SCENE_ID


@pytest.mark.asyncio
async def test_a_refinement_naming_no_scene_in_the_file_is_refused(hass: Any) -> None:
    """Nothing to change in place: an error, and the card stays acceptable."""
    store = await _setup_ha_scene(hass, refine_id="Kitchen dim")

    connection = await _invoke(hass)

    connection.send_result.assert_not_called()
    assert connection.send_error.call_args.args[1] == "create_failed"
    assert len(await _read_scenes(hass)) == 1
    session = await store.get_session(SESSION_ID)
    assert session["messages"][1]["scene_status"] == "pending"


@pytest.mark.asyncio
async def test_preview_of_a_home_assistant_scene_refinement_shows_the_change(
    hass: Any,
) -> None:
    """The card's diff answers the question accept answers: this scene, in place."""
    from custom_components.selora_ai.websocket.scenes import (
        _handle_websocket_preview_scene_write,
    )

    await _setup_ha_scene(hass, refine_id="Living room ON")
    connection = MagicMock()
    with patch(
        "custom_components.selora_ai.websocket.scenes._require_admin",
        return_value=True,
    ):
        await _handle_websocket_preview_scene_write.__wrapped__(
            hass,
            connection,
            {
                "id": 1,
                "type": "selora_ai/preview_scene_write",
                "session_id": SESSION_ID,
                "message_index": 1,
            },
        )

    connection.send_error.assert_not_called()
    result = connection.send_result.call_args.args[1]
    assert "light.table" not in result["current_yaml"]
    assert "light.table" in result["proposed_yaml"]
    assert "mdi:sofa" in result["proposed_yaml"]
    assert HA_SCENE_ID in result["proposed_yaml"]


def test_a_short_scene_name_is_named_only_when_quoted() -> None:
    """A scene called "On" is not what "turn on the lights" is about."""
    from custom_components.selora_ai.websocket.scenes import _session_owns_ha_scene

    entry = {"id": "1700000000001", "name": "On"}
    proposal: dict[str, Any] = {}

    def owns(text: str) -> bool:
        return _session_owns_ha_scene(None, [{"role": "user", "content": text}], proposal, entry)

    assert not owns("turn on the lights")
    assert not owns("set it to 17000000000012 lux")
    assert owns("refine 1700000000001")
    assert owns('add the lamp to "On"')
    long_entry = {"id": "1700000000002", "name": "Living room ON"}
    assert _session_owns_ha_scene(
        None, [{"role": "user", "content": "dim LIVING ROOM on a bit"}], proposal, long_entry
    )
    assert not _session_owns_ha_scene(
        None, [{"role": "user", "content": "the living room only"}], proposal, long_entry
    )


@pytest.mark.asyncio
async def test_loading_a_home_assistant_scene_records_it_as_the_refine_target(
    hass: Any,
) -> None:
    """The refining card names the scene its proposals replace."""
    from custom_components.selora_ai.websocket.scenes import (
        _handle_websocket_load_scene_to_session,
    )

    store = await _setup_ha_scene(hass, refine_id=HA_SCENE_ID)
    connection = MagicMock()
    connection.user.id = "user-1"
    with patch(
        "custom_components.selora_ai.websocket.scenes._require_admin",
        return_value=True,
    ):
        await _handle_websocket_load_scene_to_session.__wrapped__(
            hass,
            connection,
            {"id": 1, "type": "selora_ai/load_scene_to_session", "scene_id": HA_SCENE_ID},
        )

    session_id = connection.send_result.call_args.args[1]["session_id"]
    loaded = (await store.get_session(session_id))["messages"][-1]
    assert loaded["refine_scene_id"] == HA_SCENE_ID
    # Still not recorded as a scene Selora saved.
    assert "scene_id" not in loaded


@pytest.mark.asyncio
async def test_a_home_assistant_scene_the_user_named_can_be_refined(hass: Any) -> None:
    """Asked for in chat, without the Scenes tab: the user's words tie it."""
    await _setup_ha_scene(hass, refine_id="Living room ON", tie="named")

    connection = await _invoke(hass)

    connection.send_error.assert_not_called()
    assert connection.send_result.call_args.args[1]["scene_id"] == HA_SCENE_ID


@pytest.mark.asyncio
async def test_a_home_assistant_scene_the_session_never_touched_is_not_overwritten(
    hass: Any,
) -> None:
    """The target is the model's word; a scene the conversation is not about is refused."""
    store = await _setup_ha_scene(hass, refine_id=HA_SCENE_ID, tie="none")

    connection = await _invoke(hass)

    connection.send_result.assert_not_called()
    assert connection.send_error.call_args.args[1] == "create_failed"
    scenes = await _read_scenes(hass)
    assert set(scenes[0]["entities"]) == {"light.lounge"}
    session = await store.get_session(SESSION_ID)
    assert session["messages"][1]["scene_status"] == "pending"


@pytest.mark.asyncio
async def test_an_incomplete_home_assistant_scene_proposal_is_not_saved(hass: Any) -> None:
    """A missing field is not "leave it": the card stays acceptable, the scene untouched."""
    store = await _setup_ha_scene(hass, refine_id=HA_SCENE_ID)
    session = await store.get_session(SESSION_ID)
    session["messages"][1]["scene"].pop("entities")

    connection = await _invoke(hass)

    connection.send_result.assert_not_called()
    assert connection.send_error.call_args.args[1] == "create_failed"
    assert session["messages"][1]["scene_status"] == "pending"
    assert set((await _read_scenes(hass))[0]["entities"]) == {"light.lounge"}


@pytest.mark.asyncio
async def test_a_home_assistant_scene_named_by_its_entity_id_is_changed_in_place(
    hass: Any,
) -> None:
    """``get_scene`` hands the model the entity_id, and the model hands it back."""
    from homeassistant.helpers import entity_registry as er

    er.async_get(hass).async_get_or_create(
        "scene",
        "homeassistant",
        HA_SCENE_ID,
        suggested_object_id="living_room_on",
        original_name="Living room ON",
    )
    await _setup_ha_scene(hass, refine_id="scene.living_room_on")

    connection = await _invoke(hass)

    connection.send_error.assert_not_called()
    assert connection.send_result.call_args.args[1]["scene_id"] == HA_SCENE_ID
    scenes = await _read_scenes(hass)
    assert len(scenes) == 1
    assert set(scenes[0]["entities"]) == {"light.lounge", "light.table"}
