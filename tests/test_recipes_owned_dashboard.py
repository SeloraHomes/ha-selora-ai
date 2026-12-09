"""Dashboard recipes: assets from the archive and a dashboard the recipe owns.

Driven through the real pipeline with the Packers Fan fixture against a
real Lovelace (storage mode: its dashboards and resources collections).
Only the static path is stubbed, since tests run without an HTTP server.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from pathlib import Path
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components import websocket_api
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import CLIENT_ID, MockConfigEntry
import voluptuous as vol
import yaml

from custom_components.selora_ai import dashboard_display, dashboard_manager
from custom_components.selora_ai.fonts import DASHBOARD_FONTS, FONTS_DIR
from custom_components.selora_ai.helpers import caller_scope
from custom_components.selora_ai.recipes.manifest import (
    PREVIEW_MAX_BYTES,
    ManifestError,
    load_manifest,
)
from custom_components.selora_ai.recipes.owned_dashboard import async_dashboard_edited
from custom_components.selora_ai.recipes.packager import PackagerError
from custom_components.selora_ai.recipes.pipeline import (
    async_install,
    async_preview,
    async_uninstall,
)
from custom_components.selora_ai.recipes.store import get_install_store
from custom_components.selora_ai.recipes.ws import (
    async_register_recipe_websocket_commands,
    step_input,
)

from .test_recipes_pipeline import TEST_RECIPE_FIXTURES, _stage_bundle

SLUG = "packers-fan"
TEAM = "sensor.nfl_green_bay_packers"
SELECTIONS = {
    "celebration_lights": ["light.kitchen", "light.porch"],
    "speaker": ["media_player.dining_room"],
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
    """A home with Team Tracker set up and following the Packers."""
    hass.config.config_dir = str(tmp_path)
    assert await async_setup_component(hass, "lovelace", {"lovelace": {"mode": "storage"}})
    await hass.async_block_till_done()
    MockConfigEntry(domain="teamtracker", title="NFL - Green Bay Packers").add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor", "teamtracker", "gb", suggested_object_id="nfl_green_bay_packers"
    )
    hass.states.async_set(TEAM, "PRE", {"team_score": 0})
    for light in SELECTIONS["celebration_lights"]:
        hass.states.async_set(light, "off")
    hass.states.async_set("media_player.dining_room", "idle")
    return _stage_bundle(hass, SLUG)


def _resource_dir(hass: HomeAssistant) -> Path:
    return Path(hass.config.path("selora_ai_resources", SLUG))


async def _resources(hass: HomeAssistant) -> dict[str, str]:
    resources = hass.data[LOVELACE_DATA].resources
    await resources.async_get_info()
    return {item["url"]: item["type"] for item in resources.async_items()}


async def _document(hass: HomeAssistant, url_path: str = SLUG) -> dict[str, Any]:
    return await hass.data[LOVELACE_DATA].dashboards[url_path].async_load(False)


def _url_paths(hass: HomeAssistant) -> set[str]:
    collection = dashboard_manager._dashboards_collection(hass)
    return {item["url_path"] for item in collection.data.values()}


def _bump(bundle: Path, version: str) -> None:
    manifest = bundle / "manifest.yaml"
    manifest.write_text(manifest.read_text().replace("version: 1.0.0", f"version: {version}"))


# ── Install ────────────────────────────────────────────────────────


async def test_install_serves_the_card_and_writes_the_dashboard(
    hass: HomeAssistant, home: Path
) -> None:
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list

    served = _resource_dir(hass) / "1.0.0" / "card"
    assert (served / "packers-fan-card.js").is_file()
    assert (served / "fonts" / "fonts.css").is_file()
    assert await _resources(hass) == {
        "/selora_ai_resources/packers-fan/1.0.0/card/packers-fan-card.js": "module",
        # @font-face rules must reach the document, not a shadow root.
        "/selora_ai_resources/packers-fan/1.0.0/card/fonts/fonts.css": "css",
    }

    assert SLUG in _url_paths(hass)
    document = await _document(hass)
    card = document["views"][0]["cards"][0]
    assert card == {
        "type": "custom:packers-fan-card",
        "entity": TEAM,
        "touchdown_mode": "input_boolean.packers_touchdown_mode",
        "touchdown_script": "script.packers_touchdown",
    }

    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert record.owned_dashboard["url_path"] == SLUG
    assert record.assets["version"] == "1.0.0"
    assert not await async_dashboard_edited(hass, record.owned_dashboard)


async def test_package_follows_the_picks(hass: HomeAssistant, home: Path) -> None:
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list
    package = yaml.safe_load(Path(result.record.package_path).read_text())

    automation = package["automation"][0]
    assert automation["triggers"][0]["entity_id"] == TEAM
    assert "initial_state" not in automation
    # The touchdown condition ends in ``{% endraw %}`` at the end of a
    # line: its newline survives, so ``actions`` stays its own key.
    assert len(automation["conditions"]) == 2
    assert automation["actions"] == [{"action": "script.packers_touchdown"}]
    snapshot = package["script"]["packers_touchdown"]["sequence"][0]
    assert snapshot["data"]["snapshot_entities"] == SELECTIONS["celebration_lights"]


async def test_a_dashboard_the_recipe_did_not_create_is_never_written(
    hass: HomeAssistant, home: Path
) -> None:
    with caller_scope(True):
        await dashboard_manager.async_create_dashboard(hass, title="Packers Fan", url_path=SLUG)

    preview = await async_preview(hass, slug=SLUG, selections=SELECTIONS)

    assert not preview.ok
    assert [p.code for p in preview.punch_list] == ["dashboard_taken"]
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert not result.ok
    assert not (_resource_dir(hass)).exists()


# ── Update ─────────────────────────────────────────────────────────


async def test_update_moves_the_files_and_rewrites_the_dashboard(
    hass: HomeAssistant, home: Path
) -> None:
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok

    # The homeowner edits the dashboard.
    storage = hass.data[LOVELACE_DATA].dashboards[SLUG]
    edited = await _document(hass)
    edited["views"][0]["title"] = "Mine"
    await storage.async_save(edited)
    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert await async_dashboard_edited(hass, record.owned_dashboard)

    _bump(home, "1.1.0")
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert result.ok, result.punch_list

    # A new URL per version, so no browser keeps the old card.
    assert set(await _resources(hass)) == {
        "/selora_ai_resources/packers-fan/1.1.0/card/packers-fan-card.js",
        "/selora_ai_resources/packers-fan/1.1.0/card/fonts/fonts.css",
    }
    assert not (_resource_dir(hass) / "1.0.0").exists()
    assert (_resource_dir(hass) / "1.1.0" / "card" / "packers-fan-card.js").is_file()

    # The whole document is the recipe's again.
    assert (await _document(hass))["views"][0]["title"] == "Lambeau"
    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert not await async_dashboard_edited(hass, record.owned_dashboard)


async def test_a_failed_update_keeps_the_card_the_dashboard_draws(
    hass: HomeAssistant, home: Path
) -> None:
    """The dashboard is rewritten only after the package: an update that
    fails before then must not take the old card's files with it."""
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    before = await _resources(hass)

    _bump(home, "1.1.0")
    with patch(
        "custom_components.selora_ai.recipes.pipeline.write_package",
        side_effect=PackagerError("disk full"),
    ):
        result = await async_install(hass, slug=SLUG, selections=SELECTIONS)

    assert not result.ok
    assert await _resources(hass) == before
    assert (_resource_dir(hass) / "1.0.0" / "card" / "packers-fan-card.js").is_file()
    assert not (_resource_dir(hass) / "1.1.0").exists()


async def test_a_failed_registration_keeps_the_live_card(hass: HomeAssistant, home: Path) -> None:
    """Reconfigure re-registers a resource someone removed; when that fails,
    the card the dashboard already draws stays registered."""
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    resources = hass.data[LOVELACE_DATA].resources
    card = "/selora_ai_resources/packers-fan/1.0.0/card/packers-fan-card.js"
    (fonts,) = [i for i in resources.async_items() if i["url"].endswith("fonts.css")]
    await resources.async_delete_item(fonts["id"])

    with patch.object(type(resources), "async_create_item", side_effect=ValueError("bad")):
        result = await async_install(hass, slug=SLUG, selections=SELECTIONS)

    assert not result.ok
    assert await _resources(hass) == {card: "module"}


async def test_an_update_never_moves_the_dashboard(hass: HomeAssistant, home: Path) -> None:
    """Moving would delete the old dashboard, edits and all, on an update:
    the homeowner uninstalls and installs again instead."""
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok

    _bump(home, "1.1.0")
    manifest = home / "manifest.yaml"
    manifest.write_text(manifest.read_text().replace("url_path: packers-fan", "url_path: go-pack"))
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)

    assert not result.ok
    assert "keeps its address" in result.punch_list[0].message
    assert _url_paths(hass) >= {SLUG}
    assert "go-pack" not in _url_paths(hass)


async def test_an_address_home_assistant_rewrites_is_not_a_move(
    hass: HomeAssistant, home: Path
) -> None:
    """Home Assistant creates /packers-fan for "packers_fan"; the next update
    asks for the same address, so it goes ahead."""
    manifest = home / "manifest.yaml"
    manifest.write_text(
        manifest.read_text().replace("url_path: packers-fan", "url_path: packers_fan")
    )
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    assert SLUG in _url_paths(hass)

    _bump(home, "1.1.0")
    result = await async_install(hass, slug=SLUG, selections=SELECTIONS)

    assert result.ok, result.punch_list


async def test_a_dashboard_made_in_its_place_is_never_the_recipes(
    hass: HomeAssistant, home: Path
) -> None:
    """The homeowner deleted the recipe's dashboard and made their own at
    the same URL: the URL alone does not make it the recipe's."""
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    with caller_scope(True):
        await dashboard_manager.async_delete_dashboard(hass, SLUG)
        await dashboard_manager.async_create_dashboard(hass, title="Mine", url_path=SLUG)

    reconfigure = await async_install(hass, slug=SLUG, selections=SELECTIONS)
    assert not reconfigure.ok
    assert "already lives at /packers-fan" in reconfigure.punch_list[0].message

    assert (await async_uninstall(hass, SLUG)).ok
    assert SLUG in _url_paths(hass)


# ── Uninstall ──────────────────────────────────────────────────────


async def test_uninstall_removes_the_dashboard_and_the_files(
    hass: HomeAssistant, home: Path
) -> None:
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok

    result = await async_uninstall(hass, SLUG)

    assert result.ok, result.punch_list
    assert SLUG not in _url_paths(hass)
    assert await _resources(hass) == {}
    assert not _resource_dir(hass).exists()


# ── Manifest ───────────────────────────────────────────────────────


def _dashboard(views: list[Any] | None = None, **settings: Any) -> str:
    """A whole dashboard (``dashboard`` with ``views``) with these settings."""
    dashboard = {"url_path": "x-y", "title": "X", **settings, "views": views or [{}]}
    return yaml.safe_dump({"dashboard": dashboard})


def _bundle_with(tmp_path: Path, extra: str) -> Path:
    root = tmp_path / "bundle"
    (root / "package").mkdir(parents=True)
    (root / "package" / "p.yaml.j2").write_text("input_boolean: {}\n")
    (root / "card").mkdir()
    (root / "card" / "card.js").write_text("")
    (root / "manifest.yaml").write_text(
        "slug: x\nversion: 1.0.0\ntitle: X\npackage_files: [package/p.yaml.j2]\n" + extra
    )
    return root


@pytest.mark.parametrize(
    ("asked", "url_path"), [("packers_fan", "packers-fan"), ("Packers-Fan", "packers-fan")]
)
def test_a_dashboard_address_is_home_assistants_slug(
    tmp_path: Path, asked: str, url_path: str
) -> None:
    manifest = load_manifest(_bundle_with(tmp_path, _dashboard(url_path=asked)))
    assert manifest.owned_dashboard is not None
    assert manifest.owned_dashboard.url_path == url_path


def test_a_dashboard_address_with_nothing_usable_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match="url_path is required"):
        load_manifest(_bundle_with(tmp_path, _dashboard(url_path="!!!")))


def test_the_fixture_manifest_loads() -> None:
    manifest = load_manifest(TEST_RECIPE_FIXTURES / SLUG)
    assert manifest.owned_dashboard is not None
    assert manifest.owned_dashboard.url_path == SLUG
    assert manifest.dashboard is None
    assert manifest.owned_dashboard.preview == "card/preview.png"
    assert [(a.path, a.resource) for a in manifest.assets] == [
        ("card/packers-fan-card.js", "module"),
        ("card/fonts/fonts.css", "css"),
        ("card/fonts", None),
    ]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ("assets: [../secrets.yaml]\n", "'..' are refused"),
        ("assets: [card/missing.js]\n", "not found"),
        ("assets: [{path: card/card.js, resource: css}]\n", "must be a .css file"),
        ("assets: [{path: card, resource: module}]\n", "must be a .js or .mjs file"),
        ("assets: [{path: card/card.js, resource: html}]\n", "'module' or 'css'"),
        (_dashboard(card={"type": "button"}), "exclusive"),
        ("dashboard: {url_path: x-y, title: X, views: []}\n", "at least one view"),
        (_dashboard(preview="../outside.png"), "'..' are refused"),
        (_dashboard(preview="card/missing.png"), "not found"),
        (_dashboard(preview="card/card.js"), "PNG, JPEG or WebP"),
        # A shared helper's setting beside the views is not silently ignored.
        (_dashboard(fullscreen=True), "dashboard: unknown fullscreen"),
        (_dashboard(uses={"kiosk": True}), "dashboard.uses: unknown kiosk"),
        (_dashboard(uses={"fonts": ["comic-sans"]}), "unknown comic-sans"),
        (_dashboard(uses={"fullscreen": "yes"}), "true or false"),
        (_dashboard(uses={"return_after": 5}), "needs fullscreen"),
        (_dashboard(uses={"fullscreen": True, "return_after": -1}), "0 to 1440"),
        (
            _dashboard(uses={"fullscreen": True, "return_after": "5"}),
            "whole number of minutes",
        ),
    ],
)
def test_manifest_refuses(tmp_path: Path, extra: str, message: str) -> None:
    with pytest.raises(ManifestError, match=message):
        load_manifest(_bundle_with(tmp_path, extra))


def test_an_svg_preview_is_refused(tmp_path: Path) -> None:
    """An SVG can carry script; the preview is a picture, nothing more."""
    root = _bundle_with(tmp_path, _dashboard(preview="card/preview.svg"))
    (root / "card" / "preview.svg").write_text("<svg/>")
    with pytest.raises(ManifestError, match="PNG, JPEG or WebP"):
        load_manifest(root)


def test_a_preview_too_large_to_send_inline_is_refused(tmp_path: Path) -> None:
    root = _bundle_with(tmp_path, _dashboard(preview="card/preview.png"))
    (root / "card" / "preview.png").write_bytes(b"\0" * (PREVIEW_MAX_BYTES + 1))
    with pytest.raises(ManifestError, match="larger than"):
        load_manifest(root)


async def test_a_wall_tablet_learns_how_the_dashboard_shows(
    hass: HomeAssistant, hass_ws_client: Any, home: Path
) -> None:
    """The dashboard helper asks as whoever is signed in: a wall tablet
    is rarely an administrator."""
    assert (await async_install(hass, slug=SLUG, selections=SELECTIONS)).ok
    await async_setup_component(hass, "websocket_api", {})
    websocket_api.async_register_command(hass, dashboard_display._ws_display)
    tablet = await hass.auth.async_create_user("Kitchen tablet")
    token = await hass.auth.async_create_refresh_token(tablet, CLIENT_ID)
    client = await hass_ws_client(hass, hass.auth.async_create_access_token(token))

    await client.send_json({"id": 1, "type": "selora_ai/dashboards/display", "language": "fr"})
    reply = await client.receive_json()

    assert reply["success"], reply
    result = reply["result"]
    assert result["dashboards"] == {
        SLUG: {
            "fullscreen": True,
            "keep_awake": True,
            "return_after": 5,
            "fonts": ["barlow-condensed", "bebas-neue"],
            # For the link back to the recipe.
            "slug": SLUG,
            "title": "Packers Fan",
        }
    }
    assert result["fonts_url"] == "/api/selora_ai/fonts"
    # The helper's words, in the person's language.
    assert result["strings"]["dashboard_helper_full_screen"] == "Plein écran"

    assert (await async_uninstall(hass, SLUG)).ok
    await client.send_json({"id": 2, "type": "selora_ai/dashboards/display"})
    assert (await client.receive_json())["result"]["dashboards"] == {}


def test_the_helper_speaks_any_language_it_has_and_english_otherwise() -> None:
    assert (
        dashboard_display.helper_strings("pt-BR")["dashboard_helper_full_screen"] == "Ecrã inteiro"
    )
    english = dashboard_display.helper_strings("xx")
    assert english["dashboard_helper_full_screen"] == "Full screen"
    # A language code never names another file.
    assert dashboard_display.helper_strings("../strings") == english
    assert all(english[key] for key in dashboard_display.HELPER_STRINGS)


async def test_the_helper_is_added_to_every_page(hass: HomeAssistant, tmp_path: Path) -> None:
    helper = tmp_path / "selora-dashboards.js"
    helper.write_text("")
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with (
        patch.object(dashboard_display, "HELPER_FILE", helper),
        patch("homeassistant.components.frontend.add_extra_js_url") as add,
    ):
        await dashboard_display.async_setup_dashboard_display(hass)

    served = hass.http.async_register_static_paths.call_args.args[0][0]
    assert (served.url_path, served.path) == ("/api/selora_ai/selora-dashboards.js", str(helper))
    # The served file is not content-hashed: its URL carries its mtime.
    assert add.call_args.args[1] == f"{served.url_path}?v={int(helper.stat().st_mtime)}"


def test_every_dashboard_font_has_its_stylesheet() -> None:
    for font in DASHBOARD_FONTS:
        css = (FONTS_DIR / f"{font}.css").read_text()
        urls = re.findall(r'url\("([^"]+)"\)', css)
        assert urls, font
        for url in urls:
            assert (FONTS_DIR / url).is_file(), url


async def test_the_wizard_gets_the_preview_before_the_install(
    hass: HomeAssistant, hass_ws_client: Any, home: Path
) -> None:
    await async_setup_component(hass, "websocket_api", {})
    async_register_recipe_websocket_commands(hass)
    client = await hass_ws_client(hass)

    await client.send_json({"id": 1, "type": "selora_ai/recipes/get", "slug": SLUG})
    reply = await client.receive_json()

    assert reply["success"], reply
    media, _, data = reply["result"]["preview"].partition(",")
    assert media == "data:image/png;base64"
    assert base64.b64decode(data) == (home / "card" / "preview.png").read_bytes()


def test_a_version_that_cannot_name_a_directory_is_refused(tmp_path: Path) -> None:
    root = _bundle_with(tmp_path, "assets: [card/card.js]\n")
    manifest = root / "manifest.yaml"
    manifest.write_text(manifest.read_text().replace("1.0.0", "1/../../x"))
    with pytest.raises(ManifestError, match="names the directory"):
        load_manifest(root)


# ── auto_setup across a multi-step flow ────────────────────────────


def test_each_flow_step_gets_only_the_fields_it_asks_for() -> None:
    """Team Tracker asks for the sport, then the league, then the team:
    HA refuses a step's input that carries the other steps' answers."""
    values = {"sport_key": "football", "league_id": "NFL", "team_id": "GB"}
    league_step = {"data_schema": vol.Schema({vol.Required("league_id"): str})}

    assert step_input(league_step, values) == {"league_id": "NFL"}
    assert step_input({"data_schema": None}, values) == values
