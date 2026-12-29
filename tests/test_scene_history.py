"""Selora's own scene writes, restores and deletes in the scene's history.

What the watcher records for edits made elsewhere is ``test_version_watch``;
this is the version each Selora write adds itself, with its chat session, and
the restore and delete that keep the history going.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai.helpers import get_scene_version_store
from custom_components.selora_ai.scene_utils import (
    _read_scenes_yaml,
    _write_scenes_yaml,
    async_create_scene,
    async_edit_scene_yaml,
    async_remove_scene_yaml,
)
from custom_components.selora_ai.trash import (
    async_delete_forever,
    async_restore,
    get_trash_store,
)
from custom_components.selora_ai.websocket.scenes import (
    _handle_websocket_restore_scene_version,
)

_restore_version = _handle_websocket_restore_scene_version.__wrapped__

HA_SCENE_ID = "1700000000001"


def _path(hass: HomeAssistant) -> Path:
    return Path(hass.config.config_dir) / "scenes.yaml"


async def _read(hass: HomeAssistant) -> list[dict[str, Any]]:
    return await hass.async_add_executor_job(_read_scenes_yaml, _path(hass))


@pytest.fixture(autouse=True)
async def home(hass: HomeAssistant) -> None:
    hass.states.async_set("light.lounge", "on")
    hass.states.async_set("light.table", "on")
    await hass.async_add_executor_job(
        _write_scenes_yaml,
        _path(hass),
        [
            {
                "id": HA_SCENE_ID,
                "name": "Living room",
                "icon": "mdi:sofa",
                "entities": {"light.lounge": {"state": "on", "brightness": 128}},
            }
        ],
    )

    async def _reload(call: Any) -> None:
        # Stand in for HA loading the file: every entry in it gets an entity.
        for entry in await _read(hass):
            hass.states.async_set(f"scene.{entry['id']}", "scening", {"id": entry["id"]})

    hass.services.async_register("scene", "reload", _reload)


async def _call_restore(hass: HomeAssistant, scene_id: str, version_id: str) -> MagicMock:
    connection = MagicMock()
    with patch(
        "custom_components.selora_ai.websocket.scenes._require_admin",
        return_value=True,
    ):
        await _restore_version(
            hass,
            connection,
            {
                "id": 1,
                "type": "selora_ai/restore_scene_version",
                "scene_id": scene_id,
                "version_id": version_id,
            },
        )
    return connection


async def test_a_created_scene_starts_its_history_under_its_chat(hass: HomeAssistant) -> None:
    result = await async_create_scene(
        hass,
        {"name": "Film night", "entities": {"light.lounge": {"state": "off"}}},
        session_id="sess-1",
    )

    (version,) = await get_scene_version_store(hass).get_versions(result["scene_id"])
    assert version["session_id"] == "sess-1"
    assert version["action"] == "created"
    assert version["data"]["entities"] == {"light.lounge": {"state": "off"}}
    assert "name: Film night" in version["yaml"]


async def test_an_edit_records_what_it_changed(hass: HomeAssistant) -> None:
    store = get_scene_version_store(hass)
    await store.async_observe(HA_SCENE_ID, (await _read(hass))[0])

    await async_edit_scene_yaml(
        hass,
        HA_SCENE_ID,
        entities={
            "light.lounge": {"state": "on", "brightness": 128},
            "light.table": {"state": "on"},
        },
        session_id="sess-2",
    )

    versions = await store.get_versions(HA_SCENE_ID)
    assert len(versions) == 2
    assert versions[-1]["session_id"] == "sess-2"
    assert [(c["kind"], c.get("entity")) for c in versions[-1]["changes"]] == [
        ("item_added", "light.table")
    ]
    # The whole entry is kept, so a restore can bring the icon back too.
    assert versions[-1]["data"]["icon"] == "mdi:sofa"


async def test_an_edit_of_a_scene_no_scan_has_seen_starts_from_what_it_was(
    hass: HomeAssistant,
) -> None:
    """Selora's edit is not the scene's creation."""
    await async_edit_scene_yaml(hass, HA_SCENE_ID, name="Lounge", session_id="sess-2")

    store = get_scene_version_store(hass)
    assert [e["action"] for e in await store.get_lineage(HA_SCENE_ID)] == [
        "imported",
        "refined",
    ]
    names = [v["data"]["name"] for v in await store.get_versions(HA_SCENE_ID)]
    assert names == ["Living room", "Lounge"]


async def test_an_edit_made_elsewhere_since_the_last_scan_is_kept(hass: HomeAssistant) -> None:
    store = get_scene_version_store(hass)
    entry = (await _read(hass))[0]
    await store.async_observe(HA_SCENE_ID, entry)
    await hass.async_add_executor_job(_write_scenes_yaml, _path(hass), [{**entry, "name": "Den"}])

    await async_edit_scene_yaml(hass, HA_SCENE_ID, name="Lounge")

    names = [v["data"]["name"] for v in await store.get_versions(HA_SCENE_ID)]
    assert names == ["Living room", "Den", "Lounge"]


async def test_restoring_a_version_puts_the_scene_back_as_it_was(hass: HomeAssistant) -> None:
    store = get_scene_version_store(hass)
    await store.async_observe(HA_SCENE_ID, (await _read(hass))[0])
    first = (await store.get_versions(HA_SCENE_ID))[0]["version_id"]
    await async_edit_scene_yaml(
        hass,
        HA_SCENE_ID,
        name="Lounge",
        entities={"light.table": {"state": "on"}},
        clear_icon=True,
    )

    connection = await _call_restore(hass, HA_SCENE_ID, first)

    connection.send_error.assert_not_called()
    (scene,) = await _read(hass)
    assert scene["name"] == "Living room"
    assert scene["icon"] == "mdi:sofa"
    assert scene["entities"] == {"light.lounge": {"state": "on", "brightness": 128}}
    versions = await store.get_versions(HA_SCENE_ID)
    assert len(versions) == 3
    assert versions[-1]["action"] == "restored"


async def test_restoring_an_unknown_version_is_refused(hass: HomeAssistant) -> None:
    connection = await _call_restore(hass, HA_SCENE_ID, "nope")

    assert connection.send_error.call_args.args[1] == "not_found"


async def test_a_deleted_scene_gets_its_history_back_from_recently_deleted(
    hass: HomeAssistant,
) -> None:
    store = get_scene_version_store(hass)
    await store.async_observe(HA_SCENE_ID, (await _read(hass))[0])

    assert await async_remove_scene_yaml(hass, HA_SCENE_ID, trash=True)
    assert await store.get_record(HA_SCENE_ID) is None
    assert await store.is_retired(HA_SCENE_ID)

    (item,) = await get_trash_store(hass).async_list()
    await async_restore(hass, item["trash_id"])

    versions = await store.get_versions(HA_SCENE_ID)
    assert len(versions) == 2
    assert versions[-1]["action"] == "restored"


async def test_deleting_a_scene_forever_drops_its_history(hass: HomeAssistant) -> None:
    store = get_scene_version_store(hass)
    await store.async_observe(HA_SCENE_ID, (await _read(hass))[0])
    await async_remove_scene_yaml(hass, HA_SCENE_ID, trash=True)
    (item,) = await get_trash_store(hass).async_list()

    assert await async_delete_forever(hass, item["trash_id"])

    assert not await store.is_retired(HA_SCENE_ID)
