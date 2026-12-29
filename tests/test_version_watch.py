"""Edits made anywhere land in the version history, the same for both kinds.

Every case runs for automations and for scenes: they share the store and the
watcher, and the point is that neither behaves differently.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
import yaml

from custom_components.selora_ai.helpers import get_automation_store, get_scene_version_store
from custom_components.selora_ai.version_store import (
    ACTION_EDITED_OUTSIDE,
    ACTION_IMPORTED,
    VersionStore,
)
from custom_components.selora_ai import version_watch
from custom_components.selora_ai.version_watch import async_start_version_watch, scan_now


@dataclass(frozen=True)
class Kind:
    name: str
    filename: str
    store: Callable[[HomeAssistant], VersionStore]
    entry: Callable[[str, str], dict[str, Any]]
    # The same entry, edited in a way that changes how it behaves.
    edited: Callable[[dict[str, Any]], dict[str, Any]]


def _automation(entry_id: str, name: str) -> dict[str, Any]:
    return {
        "id": entry_id,
        "alias": name,
        "triggers": [{"trigger": "sun", "event": "sunset"}],
        "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.porch"}}],
    }


def _scene(entry_id: str, name: str) -> dict[str, Any]:
    return {
        "id": entry_id,
        "name": name,
        "entities": {"light.porch": {"state": "on", "brightness": 255}},
    }


AUTOMATION = Kind(
    "automation",
    "automations.yaml",
    get_automation_store,
    _automation,
    lambda e: {**e, "triggers": [{"trigger": "sun", "event": "sunrise"}]},
)
SCENE = Kind(
    "scene",
    "scenes.yaml",
    get_scene_version_store,
    _scene,
    lambda e: {**e, "entities": {"light.porch": {"state": "on", "brightness": 128}}},
)


@pytest.fixture(params=[AUTOMATION, SCENE], ids=lambda k: k.name)
def kind(request: pytest.FixtureRequest) -> Kind:
    return request.param


def _write(hass: HomeAssistant, kind: Kind, entries: list[dict[str, Any]]) -> None:
    path = Path(hass.config.config_dir) / kind.filename
    path.write_text(yaml.safe_dump(entries), encoding="utf-8")


async def _scan(hass: HomeAssistant, kind: Kind) -> int:
    return await scan_now(hass, kind.name)


async def _actions(hass: HomeAssistant, kind: Kind, subject_id: str) -> list[str]:
    return [e["action"] for e in await kind.store(hass).get_lineage(subject_id)]


async def test_every_entry_with_an_id_gets_a_first_version(hass: HomeAssistant, kind: Kind) -> None:
    _write(hass, kind, [kind.entry("1700", "Porch"), {"name": "no id", "alias": "no id"}])

    assert await _scan(hass, kind) == 1

    versions = await kind.store(hass).get_versions("1700")
    assert len(versions) == 1
    assert versions[0]["changes"] is None
    assert await _actions(hass, kind, "1700") == [ACTION_IMPORTED]


async def test_an_edit_made_elsewhere_becomes_a_version(hass: HomeAssistant, kind: Kind) -> None:
    entry = kind.entry("1700", "Porch")
    _write(hass, kind, [entry])
    await _scan(hass, kind)

    _write(hass, kind, [kind.edited(entry)])
    assert await _scan(hass, kind) == 1

    versions = await kind.store(hass).get_versions("1700")
    assert len(versions) == 2
    assert versions[-1]["changes"]
    assert versions[-1]["message"] == ""
    assert await _actions(hass, kind, "1700") == [ACTION_IMPORTED, ACTION_EDITED_OUTSIDE]


async def test_a_rescan_of_an_unchanged_file_adds_nothing(hass: HomeAssistant, kind: Kind) -> None:
    _write(hass, kind, [kind.entry("1700", "Porch")])
    await _scan(hass, kind)

    assert await _scan(hass, kind) == 0
    assert len(await kind.store(hass).get_versions("1700")) == 1


async def test_a_selora_write_saved_first_is_not_recorded_twice(
    hass: HomeAssistant, kind: Kind
) -> None:
    entry = kind.entry("1700", "Porch")
    store = kind.store(hass)
    await store.add_version("1700", "", entry, "Created in chat", "sess-1")
    _write(hass, kind, [entry])

    assert await _scan(hass, kind) == 0
    assert await _actions(hass, kind, "1700") == ["created"]


async def test_a_selora_write_seen_first_by_the_scan_takes_its_version_over(
    hass: HomeAssistant, kind: Kind
) -> None:
    """The scan can run between Selora's reload and its own save."""
    entry = kind.entry("1700", "Porch")
    _write(hass, kind, [entry])
    await _scan(hass, kind)
    store = kind.store(hass)
    edited = kind.edited(entry)
    _write(hass, kind, [edited])
    await _scan(hass, kind)

    await store.add_version("1700", "", edited, "Dimmed in chat", "sess-1")

    versions = await store.get_versions("1700")
    assert len(versions) == 2
    assert versions[-1]["message"] == "Dimmed in chat"
    assert versions[-1]["session_id"] == "sess-1"
    assert await _actions(hass, kind, "1700") == [ACTION_IMPORTED, "refined"]
    assert await store.get_session_subjects("sess-1") == ["1700"]


async def test_a_selora_create_seen_first_is_a_creation(hass: HomeAssistant, kind: Kind) -> None:
    entry = kind.entry("1700", "Porch")
    _write(hass, kind, [entry])
    await _scan(hass, kind)

    await kind.store(hass).add_version("1700", "", entry, "Created in chat", "sess-1")

    assert await _actions(hass, kind, "1700") == ["created"]


async def test_an_entry_deleted_elsewhere_keeps_its_history_for_a_restore(
    hass: HomeAssistant, kind: Kind
) -> None:
    entry = kind.entry("1700", "Porch")
    _write(hass, kind, [entry, kind.entry("1800", "Hall")])
    await _scan(hass, kind)
    store = kind.store(hass)

    _write(hass, kind, [kind.entry("1800", "Hall")])
    await _scan(hass, kind)
    assert await store.get_record("1700") is None
    assert await store.is_retired("1700")

    _write(hass, kind, [entry, kind.entry("1800", "Hall")])
    assert await _scan(hass, kind) == 0
    assert len(await store.get_versions("1700")) == 1
    assert not await store.is_retired("1700")


def _write_while_reading(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    kind: Kind,
    write: Callable[[], Coroutine[Any, Any, Any]],
) -> None:
    """Make the next scan read the file, then have Selora write before it goes on."""
    event = f"{kind.name}_reloaded"

    def _read(path: Path, original: Callable[[Path], list[Any]]) -> list[Any]:
        entries = original(path)
        asyncio.run_coroutine_threadsafe(write(), hass.loop).result()
        return entries

    monkeypatch.setattr(
        version_watch,
        "_FILES",
        tuple(
            replace(w, read=lambda path, w=w: _read(path, w.read)) if w.event == event else w
            for w in version_watch._FILES
        ),
    )


async def test_a_subject_created_while_the_scan_reads_is_not_retired(
    hass: HomeAssistant, kind: Kind, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(hass, kind, [kind.entry("1800", "Hall")])
    store = kind.store(hass)
    entry = kind.entry("1700", "Porch")
    _write_while_reading(
        hass, monkeypatch, kind, lambda: store.add_version("1700", "", entry, "Created", "s")
    )

    await _scan(hass, kind)

    assert await store.get_record("1700") is not None
    assert not await store.is_retired("1700")


async def test_a_subject_edited_while_the_scan_reads_keeps_the_edit(
    hass: HomeAssistant, kind: Kind, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = kind.entry("1700", "Porch")
    _write(hass, kind, [entry])
    await _scan(hass, kind)
    store = kind.store(hass)
    edited = kind.edited(entry)
    _write_while_reading(
        hass, monkeypatch, kind, lambda: store.add_version("1700", "", edited, "Dimmed", "s")
    )

    assert await _scan(hass, kind) == 0

    versions = await store.get_versions("1700")
    assert [v["message"] for v in versions] == ["", "Dimmed"]


async def test_a_numeric_id_has_a_history_only_where_it_can_be_restored(
    hass: HomeAssistant, kind: Kind
) -> None:
    """The automations reader makes the id text, as Home Assistant does; the
    scene writers find an entry by a text id only, so a version of a numeric one
    could never be restored."""
    entry = kind.entry("1700", "Porch")
    entry["id"] = 1700
    _write(hass, kind, [entry])

    restorable = kind is AUTOMATION
    assert await _scan(hass, kind) == int(restorable)
    assert (await kind.store(hass).get_record("1700") is not None) is restorable


async def test_a_missing_file_retires_nothing(hass: HomeAssistant, kind: Kind) -> None:
    _write(hass, kind, [kind.entry("1700", "Porch")])
    await _scan(hass, kind)

    (Path(hass.config.config_dir) / kind.filename).unlink()
    await _scan(hass, kind)

    assert await kind.store(hass).get_record("1700") is not None


async def test_switching_an_automation_on_is_not_an_edit(hass: HomeAssistant) -> None:
    entry = _automation("1700", "Porch")
    _write(hass, AUTOMATION, [entry])
    await _scan(hass, AUTOMATION)

    _write(hass, AUTOMATION, [{**entry, "initial_state": True}])

    assert await _scan(hass, AUTOMATION) == 0


async def test_a_reload_is_followed_by_a_scan(hass: HomeAssistant, kind: Kind) -> None:
    kind.store(hass)  # the integration's data, which a scan checks is still there
    stop = async_start_version_watch(hass)
    try:
        _write(hass, kind, [kind.entry("1700", "Porch")])
        hass.bus.async_fire(f"{kind.name}_reloaded")
        await hass.async_block_till_done(wait_background_tasks=True)

        assert len(await kind.store(hass).get_versions("1700")) == 1
    finally:
        stop()


async def test_each_save_of_a_burst_is_recorded(
    hass: HomeAssistant, kind: Kind, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reload while a scan reads asks for one more scan, which reads the next save."""
    entry = kind.entry("1700", "Porch")
    _write(hass, kind, [entry])
    await _scan(hass, kind)
    edited = kind.edited(entry)
    renamed = {**edited, "alias" if kind is AUTOMATION else "name": "Porch at night"}
    saves = [edited, renamed]

    async def _save_and_reload() -> None:
        if saves:
            _write(hass, kind, [saves.pop(0)])
            hass.bus.async_fire(f"{kind.name}_reloaded")

    _write_while_reading(hass, monkeypatch, kind, _save_and_reload)
    stop = async_start_version_watch(hass)
    try:
        hass.bus.async_fire(f"{kind.name}_reloaded")
        await hass.async_block_till_done(wait_background_tasks=True)
    finally:
        stop()

    assert await _actions(hass, kind, "1700") == [
        ACTION_IMPORTED,
        ACTION_EDITED_OUTSIDE,
        ACTION_EDITED_OUTSIDE,
    ]


async def test_stopping_cancels_the_startup_scan(hass: HomeAssistant, kind: Kind) -> None:
    stop = async_start_version_watch(hass)
    _write(hass, kind, [kind.entry("1700", "Porch")])

    stop()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert await kind.store(hass).get_record("1700") is None
