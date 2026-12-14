"""Tests for dropping the legacy ``[Selora AI]`` prefix from scene names.

Selora scenes used to be written to scenes.yaml as ``[Selora AI] <name>``;
they now carry the Selora AI label instead. The one-time cleanup renames the
old ones in place against the real scene platform, since what it must keep is
the entity_id and what it must check is the name Home Assistant now serves.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from custom_components.selora_ai.const import DOMAIN, SELORA_AI_LABEL_ID
from custom_components.selora_ai.scene_utils import (
    _read_scenes_yaml,
    _write_scenes_yaml,
    async_migrate_scene_name_prefix,
)

OURS = "selora_ai_scene_abcd1234"
OURS_CLEAN = "selora_ai_scene_ef567890"
THEIRS = "1712345678901"


def _scenes_path(hass: Any) -> Path:
    return Path(hass.config.config_dir) / "scenes.yaml"


async def _read(hass: Any) -> dict[str, str]:
    entries = await hass.async_add_executor_job(_read_scenes_yaml, _scenes_path(hass))
    return {e["id"]: e["name"] for e in entries}


async def _setup(hass: Any, entries: list[dict[str, Any]]) -> None:
    """Load the real scene platform from a scenes.yaml include, as a hub does."""
    from homeassistant.setup import async_setup_component

    hass.data.setdefault(DOMAIN, {})
    hass.states.async_set("light.lounge", "off")
    await hass.async_add_executor_job(_write_scenes_yaml, _scenes_path(hass), entries)
    Path(hass.config.config_dir, "configuration.yaml").write_text(
        "scene: !include scenes.yaml\n", encoding="utf-8"
    )
    assert await async_setup_component(hass, "scene", {"scene": entries})
    await hass.async_block_till_done()


def _scene(scene_id: str, name: str) -> dict[str, Any]:
    return {"id": scene_id, "name": name, "entities": {"light.lounge": "on"}}


def _entity(hass: Any, scene_id: str) -> Any:
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("scene", "homeassistant", scene_id)
    assert entity_id is not None
    return registry.async_get(entity_id)


@pytest.mark.asyncio
async def test_drops_the_prefix_from_selora_scenes_only(hass: Any) -> None:
    """Ours lose it; a scene Home Assistant's editor wrote is never touched."""
    await _setup(
        hass,
        [
            _scene(OURS, "[Selora AI] Movie Night"),
            _scene(OURS_CLEAN, "Reading"),
            _scene(THEIRS, "[Selora AI] Not ours"),
        ],
    )
    before = _entity(hass, OURS).entity_id

    renamed = await async_migrate_scene_name_prefix(hass)
    await hass.async_block_till_done()

    assert renamed == 1
    assert await _read(hass) == {
        OURS: "Movie Night",
        OURS_CLEAN: "Reading",
        THEIRS: "[Selora AI] Not ours",
    }
    entry = _entity(hass, OURS)
    assert entry.original_name == "Movie Night"
    # The YAML id is the unique_id: what activates the scene keeps working.
    assert entry.entity_id == before


@pytest.mark.asyncio
async def test_labels_the_scenes_it_renames(hass: Any) -> None:
    """The label takes over from the prefix as the visible mark."""
    await _setup(hass, [_scene(OURS, "[Selora AI] Movie Night")])

    await async_migrate_scene_name_prefix(hass)
    await hass.async_block_till_done()

    assert SELORA_AI_LABEL_ID in _entity(hass, OURS).labels


@pytest.mark.asyncio
async def test_a_second_run_changes_nothing(hass: Any) -> None:
    """It runs on every start, so once done it must only read."""
    await _setup(hass, [_scene(OURS, "[Selora AI] Movie Night")])
    assert await async_migrate_scene_name_prefix(hass) == 1
    await hass.async_block_till_done()
    mtime = _scenes_path(hass).stat().st_mtime_ns

    assert await async_migrate_scene_name_prefix(hass) == 0
    assert _scenes_path(hass).stat().st_mtime_ns == mtime


@pytest.mark.asyncio
async def test_a_reload_that_serves_the_old_names_is_rolled_back(hass: Any) -> None:
    """scene.reload can succeed without reading the file: leave it as it was."""
    await _setup(hass, [_scene(OURS, "[Selora AI] Movie Night")])

    async def _noop_reload(call: Any) -> None:
        return None

    hass.services.async_register("scene", "reload", _noop_reload)

    assert await async_migrate_scene_name_prefix(hass) == 0
    assert await _read(hass) == {OURS: "[Selora AI] Movie Night"}


@pytest.mark.asyncio
async def test_no_scenes_file_is_nothing_to_do(hass: Any) -> None:
    """A hub that never had a scene has no file, and gets none."""
    hass.data.setdefault(DOMAIN, {})

    assert await async_migrate_scene_name_prefix(hass) == 0
    assert not _scenes_path(hass).exists()


@pytest.mark.asyncio
async def test_a_new_scene_is_written_without_the_prefix_and_labelled(hass: Any) -> None:
    """What the cleanup does to old scenes is how a new one is written."""
    from custom_components.selora_ai.scene_utils import async_create_scene

    await _setup(hass, [_scene(OURS_CLEAN, "Reading")])

    result = await async_create_scene(
        hass, {"name": "Movie Night", "entities": {"light.lounge": {"state": "on"}}}
    )
    await hass.async_block_till_done()

    assert (await _read(hass))[result["scene_id"]] == "Movie Night"
    entry = _entity(hass, result["scene_id"])
    assert entry.original_name == "Movie Night"
    assert SELORA_AI_LABEL_ID in entry.labels


@pytest.mark.asyncio
async def test_any_reload_failure_is_rolled_back(hass: Any) -> None:
    """A reload handler can raise outside Home Assistant's error types."""
    await _setup(hass, [_scene(OURS, "[Selora AI] Movie Night")])

    async def _broken_reload(call: Any) -> None:
        raise RuntimeError("scenes.yaml rejected")

    hass.services.async_register("scene", "reload", _broken_reload)

    assert await async_migrate_scene_name_prefix(hass) == 0
    assert await _read(hass) == {OURS: "[Selora AI] Movie Night"}


@pytest.mark.asyncio
async def test_labels_a_selora_scene_whose_name_was_already_clean(hass: Any) -> None:
    """Renamed before the cleanup ran, or a label that failed to attach."""
    await _setup(hass, [_scene(OURS_CLEAN, "Reading"), _scene(THEIRS, "Theirs")])

    assert await async_migrate_scene_name_prefix(hass) == 0

    assert SELORA_AI_LABEL_ID in _entity(hass, OURS_CLEAN).labels
    assert SELORA_AI_LABEL_ID not in _entity(hass, THEIRS).labels


@pytest.mark.asyncio
async def test_a_scene_sharing_the_name_is_not_taken_for_the_new_one(hass: Any) -> None:
    """With no prefix, a failed load must not be "found" as a namesake."""
    from custom_components.selora_ai.scene_utils import SceneCreateError, async_create_scene

    await _setup(hass, [_scene(THEIRS, "Movie Night")])

    async def _noop_reload(call: Any) -> None:
        return None

    hass.services.async_register("scene", "reload", _noop_reload)

    with pytest.raises(SceneCreateError):
        await async_create_scene(
            hass, {"name": "Movie Night", "entities": {"light.lounge": {"state": "on"}}}
        )
    assert await _read(hass) == {THEIRS: "Movie Night"}
    assert SELORA_AI_LABEL_ID not in _entity(hass, THEIRS).labels


@pytest.mark.asyncio
async def test_a_disabled_scene_does_not_block_the_others(hass: Any) -> None:
    """A disabled scene is not loaded, so its old name cannot be checked."""
    from homeassistant.helpers import entity_registry as er

    await _setup(
        hass,
        [_scene(OURS, "[Selora AI] Movie Night"), _scene(OURS_CLEAN, "[Selora AI] Reading")],
    )
    er.async_get(hass).async_update_entity(
        _entity(hass, OURS_CLEAN).entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()

    assert await async_migrate_scene_name_prefix(hass) == 2
    assert await _read(hass) == {OURS: "Movie Night", OURS_CLEAN: "Reading"}
