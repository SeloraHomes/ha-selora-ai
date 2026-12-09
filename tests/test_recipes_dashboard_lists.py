"""A dashboard recipe fed lists of the home's devices: ``${roles:<id>}``,
the ``scene`` / ``weather`` / ``alarm_control_panel`` role kinds, and a
recipe with no package. The fixture is shaped like Selora Signature."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
import yaml

from custom_components.selora_ai.recipes.dashboard import _substitute
from custom_components.selora_ai.recipes.manifest import ManifestError, load_manifest
from custom_components.selora_ai.recipes.packager import package_path
from custom_components.selora_ai.recipes.pipeline import async_install, async_uninstall
from custom_components.selora_ai.recipes.store import get_install_store

from .test_recipes_pipeline import TEST_RECIPE_FIXTURES, _stage_bundle

SLUG = "home-panel"
SELECTIONS = {
    "lights": ["light.ceiling", "light.desk"],
    "climate": [],
    "scenes": ["scene.movie"],
}


@pytest.fixture(autouse=True)
def _served() -> Iterator[None]:
    with patch(
        "custom_components.selora_ai.recipes.assets.async_register_static_path",
        return_value=True,
    ):
        yield


@pytest.fixture
async def home(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Two lights in rooms, a scene, an alarm panel and no weather."""
    hass.config.config_dir = str(tmp_path)
    assert await async_setup_component(hass, "lovelace", {"lovelace": {"mode": "storage"}})
    await hass.async_block_till_done()
    living = ar.async_get(hass).async_create("Living room")
    entities = er.async_get(hass)
    ceiling = entities.async_get_or_create(
        "light", "demo", "ceiling", suggested_object_id="ceiling"
    )
    entities.async_update_entity(ceiling.entity_id, area_id=living.id, name="Big light")
    entities.async_get_or_create("light", "demo", "desk", suggested_object_id="desk")
    hass.states.async_set("light.ceiling", "on", {"friendly_name": "Ceiling Lights"})
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk Strip"})
    hass.states.async_set("scene.movie", "unknown", {"friendly_name": "Movie"})
    hass.states.async_set("alarm_control_panel.house", "disarmed")
    return _stage_bundle(hass, SLUG)


async def _card(hass: HomeAssistant) -> dict[str, Any]:
    document = await hass.data[LOVELACE_DATA].dashboards[SLUG].async_load(False)
    return document["views"][0]["cards"][0]


# ── Install ────────────────────────────────────────────────────────


async def test_lists_carry_each_picked_entity_with_its_name_and_room(
    hass: HomeAssistant, home: Path
) -> None:
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list

    card = await _card(hass)
    assert card["lights"] == [
        # The name the homeowner gave it wins over the friendly name.
        {"entity": "light.ceiling", "name": "Big light", "room": "Living room"},
        {"entity": "light.desk", "name": "Desk Strip"},
    ]
    assert card["scenes"] == [{"entity": "scene.movie", "name": "Movie"}]
    # Nothing picked is an empty list, not a missing key.
    assert card["climate"] == []
    assert card["alarm"] == {"entity": "alarm_control_panel.house"}
    # No weather in this home: the key goes, so the card can leave it out.
    assert "weather" not in card
    assert card["home"] == "Home"


async def test_no_package_is_written(hass: HomeAssistant, home: Path) -> None:
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list

    assert not package_path(hass, SLUG).exists()
    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert record.package_path == ""
    assert record.owned_dashboard["url_path"] == SLUG

    removed = await async_uninstall(hass, SLUG)
    assert removed.ok, removed.punch_list
    assert SLUG not in hass.data[LOVELACE_DATA].dashboards


async def test_reconfigure_rewrites_the_lists(hass: HomeAssistant, home: Path) -> None:
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok

    fewer = {**SELECTIONS, "lights": ["light.desk"]}
    result = await async_install(hass, slug=SLUG, selections=fewer)
    assert result.ok, result.punch_list

    assert [item["entity"] for item in (await _card(hass))["lights"]] == ["light.desk"]


async def test_an_update_that_drops_its_package_removes_it(hass: HomeAssistant, home: Path) -> None:
    (home / "package").mkdir()
    (home / "package" / "helpers.yaml.j2").write_text(
        "input_boolean:\n  home_panel_night:\n    name: Night\n"
    )
    manifest = home / "manifest.yaml"
    original = manifest.read_text()
    manifest.write_text(original + "package_files:\n  - package/helpers.yaml.j2\n")
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    assert package_path(hass, SLUG).is_file()

    manifest.write_text(original.replace("version: 1.0.0", "version: 1.1.0"))
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list

    assert not package_path(hass, SLUG).exists()
    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert record.package_path == ""


# ── Placeholders ───────────────────────────────────────────────────


def test_a_placed_card_keeps_an_empty_value_for_an_unbound_role() -> None:
    """Dropping keys is for dashboards a recipe owns; a placed card keeps
    the behaviour its recipes were written against."""
    card = {"type": "entities", "entity": "${role:missing}", "rows": ["${role:missing}"]}
    assert _substitute(card, {}, {}) == {"type": "entities", "entity": "", "rows": [""]}


def test_an_unbound_role_drops_its_list_item_in_an_owned_dashboard() -> None:
    value = {"rows": ["${role:a}", "${role:b}", "fixed"]}
    assert _substitute(value, {"a": ["light.a"]}, {}, drop_unbound=True) == {
        "rows": ["light.a", "fixed"]
    }


# ── Manifest ───────────────────────────────────────────────────────


def _manifest_with(tmp_path: Path, edit: str, replacement: str) -> Path:
    bundle = tmp_path / SLUG
    bundle.mkdir()
    (bundle / "card").mkdir()
    (bundle / "card" / "home-panel-card.js").write_text("")
    text = (TEST_RECIPE_FIXTURES / SLUG / "manifest.yaml").read_text()
    assert edit in text
    (bundle / "manifest.yaml").write_text(text.replace(edit, replacement))
    return bundle


def test_the_fixture_loads_with_the_new_kinds_and_no_package() -> None:
    manifest = load_manifest(TEST_RECIPE_FIXTURES / SLUG)
    assert {r.kind for r in manifest.roles} >= {"scene", "weather", "alarm_control_panel"}
    assert manifest.package_files == ()


@pytest.mark.parametrize(
    ("edit", "replacement", "error"),
    [
        (
            "lights: ${roles:lights}",
            "lights: All ${roles:lights}",
            "must be the whole value",
        ),
        ("lights: ${roles:lights}", "lights: ${roles:lamps}", "names no role 'lamps'"),
        ("home: ${input:home_name}", "home: ${input:name}", "names no input 'name'"),
        ("tags: [dashboard]", "tags: [dashboard]\nbinding_mode: group", "binding_mode"),
    ],
)
def test_the_loader_refuses(tmp_path: Path, edit: str, replacement: str, error: str) -> None:
    with pytest.raises(ManifestError, match=error):
        load_manifest(_manifest_with(tmp_path, edit, replacement))


def test_a_placed_card_cannot_take_a_list(tmp_path: Path) -> None:
    bundle = tmp_path / "card-recipe"
    (bundle / "package").mkdir(parents=True)
    (bundle / "package" / "p.yaml.j2").write_text("input_boolean: {}\n")
    (bundle / "manifest.yaml").write_text(
        yaml.safe_dump(
            {
                "slug": "card-recipe",
                "version": "1.0.0",
                "roles": [{"id": "lights", "kind": "light", "min_count": 0}],
                "package_files": ["package/p.yaml.j2"],
                "dashboard": {"card": {"type": "entities", "entities": "${roles:lights}"}},
            }
        )
    )
    with pytest.raises(ManifestError, match="only supported in dashboard.views"):
        load_manifest(bundle)


def test_a_recipe_without_a_dashboard_still_needs_a_package(tmp_path: Path) -> None:
    bundle = tmp_path / "bare"
    bundle.mkdir()
    (bundle / "manifest.yaml").write_text("slug: bare\nversion: 1.0.0\n")
    with pytest.raises(ManifestError, match="package_files must list"):
        load_manifest(bundle)


async def test_a_retry_after_a_failed_reload_still_reloads(hass: HomeAssistant, home: Path) -> None:
    """Removing the old package and then failing to reload leaves Home
    Assistant on it: the retry finds no file but must reload anyway."""
    (home / "package").mkdir()
    (home / "package" / "helpers.yaml.j2").write_text(
        "input_boolean:\n  home_panel_night:\n    name: Night\n"
    )
    manifest = home / "manifest.yaml"
    original = manifest.read_text()
    manifest.write_text(original + "package_files:\n  - package/helpers.yaml.j2\n")
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok

    manifest.write_text(original.replace("version: 1.0.0", "version: 1.1.0"))
    reload = "custom_components.selora_ai.recipes.pipeline.async_reload_core_config"
    with patch(reload, side_effect=RuntimeError("busy")):
        failed = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert not failed.ok
    assert not package_path(hass, SLUG).exists()

    with patch(reload) as reloaded:
        result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list
    reloaded.assert_awaited_once()


async def test_a_package_the_recipe_did_not_write_stays(hass: HomeAssistant, home: Path) -> None:
    """``home_panel`` and ``home-panel`` share a package file: one recipe
    with no package must not delete the other's."""
    other = package_path(hass, "home_panel")
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text("# Generated by Selora AI — recipe 'home_panel' v1.0.0\ninput_boolean: {}\n")
    assert other == package_path(hass, SLUG)

    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list
    assert other.is_file()

    removed = await async_uninstall(hass, SLUG)
    assert removed.ok, removed.punch_list
    assert other.is_file()
    # Again, with no record left to say it wrote nothing.
    assert (await async_uninstall(hass, SLUG)).ok
    assert other.is_file()


async def test_a_retry_with_no_package_removes_a_failed_first_install_s(
    hass: HomeAssistant, home: Path
) -> None:
    """A first install whose reload failed records nothing, but its file
    names the recipe, so a retry that renders no package still removes it."""
    (home / "package").mkdir()
    (home / "package" / "helpers.yaml.j2").write_text(
        "input_boolean:\n  home_panel_night:\n    name: Night\n"
    )
    manifest = home / "manifest.yaml"
    original = manifest.read_text()
    manifest.write_text(original + "package_files:\n  - package/helpers.yaml.j2\n")
    reload = "custom_components.selora_ai.recipes.pipeline.async_reload_core_config"
    with patch(reload, side_effect=RuntimeError("busy")):
        assert not (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    assert package_path(hass, SLUG).is_file()
    assert await get_install_store(hass).async_get(SLUG) is None

    manifest.write_text(original)
    with patch(reload) as reloaded:
        result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list
    assert not package_path(hass, SLUG).exists()
    reloaded.assert_awaited_once()


async def test_no_package_change_means_no_reload(hass: HomeAssistant, home: Path) -> None:
    """A core reload restarts every automation in the home: a recipe that
    only writes its dashboard does not cause one."""
    reload = "custom_components.selora_ai.recipes.pipeline.async_reload_core_config"
    with patch(reload) as reloaded:
        result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
        assert result.ok, result.punch_list
        assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
        assert (await async_uninstall(hass, SLUG)).ok
    reloaded.assert_not_awaited()


async def test_an_unreadable_package_fails_the_uninstall(hass: HomeAssistant, home: Path) -> None:
    path = package_path(hass, SLUG)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe not utf-8")
    result = await async_uninstall(hass, SLUG)
    assert not result.ok
    assert [p.code for p in result.punch_list] == ["package_remove_failed"]
    assert path.is_file()


async def test_uninstall_reloads_a_recorded_package_already_removed(
    hass: HomeAssistant, home: Path
) -> None:
    """An update removed the package but its reload failed: the record
    still names it, so uninstall reloads though the file is gone."""
    (home / "package").mkdir()
    (home / "package" / "helpers.yaml.j2").write_text(
        "input_boolean:\n  home_panel_night:\n    name: Night\n"
    )
    manifest = home / "manifest.yaml"
    original = manifest.read_text()
    manifest.write_text(original + "package_files:\n  - package/helpers.yaml.j2\n")
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok

    manifest.write_text(original.replace("version: 1.0.0", "version: 1.1.0"))
    reload = "custom_components.selora_ai.recipes.pipeline.async_reload_core_config"
    with patch(reload, side_effect=RuntimeError("busy")):
        assert not (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    assert not package_path(hass, SLUG).exists()

    with patch(reload) as reloaded:
        assert (await async_uninstall(hass, SLUG)).ok
    reloaded.assert_awaited_once()
