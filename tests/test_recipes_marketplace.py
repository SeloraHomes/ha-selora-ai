"""Recipes that download an integration from the Home Assistant Marketplace.

The Marketplace is the fake of ``test_hacs_bridge`` (the real command
schemas, registered with Home Assistant's real decorators), as HACS unless a
test says it is core's Marketplace; its download writes the integration's
files, as a real one does. The recipe is the
leak-lockdown fixture with Team Tracker added as a Marketplace integration.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai.recipes.loader import async_load_bundle
from custom_components.selora_ai.recipes.manifest import (
    IntegrationSpec,
    ManifestError,
    load_manifest,
)
from custom_components.selora_ai.recipes.marketplace import (
    MarketplaceError,
    async_download,
    async_integration_state,
    get_claims,
)
from custom_components.selora_ai.recipes.pipeline import (
    PipelineResult,
    async_install,
    async_uninstall,
)
from custom_components.selora_ai.recipes.store import get_install_store
from custom_components.selora_ai.recipes.ws import (
    _result_payload_async,
    async_register_recipe_websocket_commands,
)

from .test_hacs_bridge import FakeHacs
from .test_recipes_pipeline import _LEAK_FULL_SELECTION, _seed_leak_home, _stage_bundle

SLUG = "leak-lockdown"
DOMAIN = "teamtracker"
REPOSITORY = "vasqued2/ha-teamtracker"
PINNED = "v0.15.2"

_MARKETPLACE_INTEGRATION = f"""integrations:
  - domain: {DOMAIN}
    title: Team Tracker
    marketplace:
      repository: {REPOSITORY}
      version: {PINNED}
"""


def _teamtracker(**overrides: Any) -> dict[str, Any]:
    return {
        "id": "400",
        "full_name": REPOSITORY,
        "name": "Team Tracker",
        "category": "integration",
        "domain": DOMAIN,
        "installed": False,
        "available_version": "v0.16.0",
        "stars": 300,
        **overrides,
    }


def _integration_manifest(hass: HomeAssistant, domain: str = DOMAIN) -> Path:
    return Path(hass.config.path("custom_components", domain, "manifest.json"))


def _write_integration(hass: HomeAssistant, domain: str = DOMAIN) -> None:
    path = _integration_manifest(hass, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"domain": domain, "name": domain, "version": "1.0.0"}))


@pytest.fixture
def bundle_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    hass.config.config_dir = str(tmp_path)
    staged = _stage_bundle(hass, SLUG)
    manifest = staged / "manifest.yaml"
    manifest.write_text(
        manifest.read_text().replace("integrations: []\n", _MARKETPLACE_INTEGRATION)
    )
    return staged


@pytest.fixture
def market(hass: HomeAssistant) -> FakeHacs:
    return FakeHacs(
        hass,
        repos=[_teamtracker()],
        on_download=lambda _msg: _write_integration(hass),
    )


async def _spec(hass: HomeAssistant) -> IntegrationSpec:
    bundle = await async_load_bundle(hass, SLUG)
    return next(i for i in bundle.manifest.integrations if i.domain == DOMAIN)


# ── Manifest ────────────────────────────────────────────────────────


def _manifest_with(tmp_path: Path, marketplace: str) -> Path:
    root = tmp_path / "bundle"
    (root / "package").mkdir(parents=True)
    (root / "package" / "p.yaml.j2").write_text("input_boolean: {}\n")
    (root / "manifest.yaml").write_text(
        "slug: x\nversion: 1.0.0\ntitle: X\npackage_files: [package/p.yaml.j2]\n"
        f"integrations:\n  - domain: {DOMAIN}\n    marketplace: {marketplace}\n"
    )
    return root


def test_manifest_requires_a_pinned_release(tmp_path: Path) -> None:
    """An integration is Python inside Home Assistant: a recipe is reviewed
    against one release of it, never whatever is newest on the day."""
    root = _manifest_with(tmp_path, f"{{repository: {REPOSITORY}}}")
    with pytest.raises(ManifestError, match="version is required"):
        load_manifest(root)


def test_manifest_requires_owner_and_repo(tmp_path: Path) -> None:
    root = _manifest_with(tmp_path, f"{{repository: ha-teamtracker, version: {PINNED}}}")
    with pytest.raises(ManifestError, match="owner/repo"):
        load_manifest(root)


def test_manifest_reads_the_marketplace_pin(tmp_path: Path) -> None:
    root = _manifest_with(tmp_path, f"{{repository: {REPOSITORY}, version: {PINNED}}}")
    spec = load_manifest(root).integrations[0]
    assert spec.marketplace is not None
    assert (spec.marketplace.repository, spec.marketplace.version) == (REPOSITORY, PINNED)


# ── States ──────────────────────────────────────────────────────────


async def test_states_follow_the_disk_and_the_loader(hass: HomeAssistant, tmp_path: Path) -> None:
    """Home Assistant reads custom integrations once per process, so files
    written after start are on disk but unknown until a restart."""
    hass.config.config_dir = str(tmp_path)
    assert await async_integration_state(hass, DOMAIN) == "not_downloaded"

    _write_integration(hass)
    assert await async_integration_state(hass, DOMAIN) == "needs_restart"

    # Built into Home Assistant: nothing to download or restart for.
    assert await async_integration_state(hass, "sun") == "available"


# ── Download ────────────────────────────────────────────────────────


async def test_download_installs_the_pinned_release_and_claims_it(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    state = await async_download(hass, SLUG, await _spec(hass))

    assert state == "needs_restart"
    assert market.sent("hacs/repository/download") == [
        {"id": 1, "type": "hacs/repository/download", "repository": "400", "version": PINNED}
    ]
    assert await get_claims(hass).async_get(SLUG) == {DOMAIN: REPOSITORY}


async def test_download_runs_without_the_confirmation_setting(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    """The wizard's button is the person's confirmation: the download must
    not come back asking for one it can never get."""
    from unittest.mock import patch

    from custom_components.selora_ai.command_policy_options import CommandPolicyOptions

    with patch(
        "custom_components.selora_ai.command_policy_options.resolve_command_policy_options",
        return_value=CommandPolicyOptions(approval_required=True),
    ):
        state = await async_download(hass, SLUG, await _spec(hass))

    assert state == "needs_restart"
    assert market.sent("hacs/repository/download")


async def test_download_leaves_an_integration_already_on_disk(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    _write_integration(hass)

    assert await async_download(hass, SLUG, await _spec(hass)) == "needs_restart"
    assert market.sent("hacs/repository/download") == []
    assert await get_claims(hass).async_get(SLUG) == {}


@pytest.mark.parametrize(
    ("repo", "message"),
    [
        (_teamtracker(category="plugin"), "is not an integration"),
        (_teamtracker(domain="other_thing"), "provides the other_thing integration"),
        (_teamtracker(installed=True), "Reinstall it from the Marketplace"),
    ],
)
async def test_download_refuses_a_repository_that_is_not_the_one_named(
    hass: HomeAssistant, bundle_dir: Path, repo: dict[str, Any], message: str
) -> None:
    """A recipe names a repository AND a domain; installing a repository
    that turns out to be something else would put unrelated Python inside
    Home Assistant. One the homeowner installed is theirs, even broken."""
    market = FakeHacs(hass, repos=[repo])

    with pytest.raises(MarketplaceError, match=message):
        await async_download(hass, SLUG, await _spec(hass))
    assert market.sent("hacs/repository/download") == []
    assert await get_claims(hass).async_get(SLUG) == {}


async def test_download_without_the_marketplace_says_so(
    hass: HomeAssistant, bundle_dir: Path
) -> None:
    with pytest.raises(MarketplaceError, match="Neither the Marketplace nor HACS"):
        await async_download(hass, SLUG, await _spec(hass))


async def test_failed_download_claims_nothing(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    market.fail_download = "GitHub rate limit"

    with pytest.raises(MarketplaceError, match="GitHub rate limit"):
        await async_download(hass, SLUG, await _spec(hass))
    assert await get_claims(hass).async_get(SLUG) == {}


# ── The wizard's row ───────────────────────────────────────────────


async def _row(hass: HomeAssistant) -> dict[str, Any]:
    bundle = await async_load_bundle(hass, SLUG)
    payload = await _result_payload_async(
        hass, PipelineResult(ok=False, stage_reached="validate"), bundle.manifest
    )
    return next(it for it in payload["items"] if it["id"] == f"configure/integration:{DOMAIN}")


async def test_row_carries_the_marketplace_state(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    row = await _row(hass)
    assert row["status"] == "needs_input"
    assert row["detail"] == "Not installed"
    assert row["payload"]["marketplace"] == {
        "repository": REPOSITORY,
        "version": PINNED,
        "state": "not_downloaded",
    }

    _write_integration(hass)
    row = await _row(hass)
    assert row["detail"] == "Restart needed"
    assert row["payload"]["marketplace"]["state"] == "needs_restart"


async def test_row_waiting_on_the_marketplace_is_never_deferred(
    hass: HomeAssistant, bundle_dir: Path
) -> None:
    """An auto_setup row normally trails the picks; one still to download
    cannot be set up at all, and the restart it needs would lose the picks."""
    manifest = bundle_dir / "manifest.yaml"
    manifest.write_text(
        manifest.read_text().replace(
            "      version: v0.15.2\n",
            "      version: v0.15.2\n    auto_setup: {values: {league_id: NFL}}\n",
        )
    )
    row = await _row(hass)
    assert row["payload"]["auto_setup"] is True
    assert row["payload"]["deferred"] is False


# ── Install and uninstall ──────────────────────────────────────────


async def _install_after_download(hass: HomeAssistant) -> None:
    await async_download(hass, SLUG, await _spec(hass))
    # After the restart, the homeowner sets it up.
    MockConfigEntry(domain=DOMAIN, entry_id="tt_entry").add_to_hass(hass)
    _seed_leak_home(hass)
    result = await async_install(hass, slug=SLUG, selections=_LEAK_FULL_SELECTION)
    assert result.ok, result.punch_list


async def test_install_moves_the_claim_onto_the_record(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    await _install_after_download(hass)

    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert record.marketplace_installed == {DOMAIN: REPOSITORY}
    assert await get_claims(hass).async_get(SLUG) == {}

    # A reinstall downloads nothing, and keeps the claim.
    result = await async_install(hass, slug=SLUG, selections=_LEAK_FULL_SELECTION)
    assert result.ok
    record = await get_install_store(hass).async_get(SLUG)
    assert record is not None
    assert record.marketplace_installed == {DOMAIN: REPOSITORY}


async def test_uninstall_removes_the_download_with_its_entry(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    await _install_after_download(hass)
    # Uninstall offers entries the recipe set up; this one was by auto_setup.
    store = get_install_store(hass)
    record = await store.async_get(SLUG)
    assert record is not None
    await store.async_record(
        SLUG,
        version=record.version,
        title=record.title,
        package_path=record.package_path,
        bindings=record.bindings,
        inputs=record.inputs,
        integrations_installed={DOMAIN: "tt_entry"},
        marketplace_installed=record.marketplace_installed,
    )
    market.repos[0]["installed"] = True

    result = await async_uninstall(hass, SLUG, remove_entries=["tt_entry"])

    assert result.ok, result.punch_list
    assert market.sent("hacs/repository/remove") == [
        {"id": 1, "type": "hacs/repository/remove", "repository": "400"}
    ]


async def test_uninstall_keeps_the_download_while_another_entry_uses_it(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    """A second entry (the homeowner following another team) runs the same
    code: its files stay, and the Marketplace would refuse anyway."""
    await _install_after_download(hass)
    store = get_install_store(hass)
    record = await store.async_get(SLUG)
    assert record is not None
    await store.async_record(
        SLUG,
        version=record.version,
        title=record.title,
        package_path=record.package_path,
        bindings=record.bindings,
        inputs=record.inputs,
        integrations_installed={DOMAIN: "tt_entry"},
        marketplace_installed=record.marketplace_installed,
    )
    MockConfigEntry(domain=DOMAIN, entry_id="theirs").add_to_hass(hass)
    market.repos[0]["installed"] = True

    result = await async_uninstall(hass, SLUG, remove_entries=["tt_entry"])

    assert result.ok, result.punch_list
    assert market.sent("hacs/repository/remove") == []


async def test_uninstall_keeps_the_download_when_its_entry_stays(
    hass: HomeAssistant, bundle_dir: Path, market: FakeHacs
) -> None:
    await _install_after_download(hass)
    market.repos[0]["installed"] = True

    result = await async_uninstall(hass, SLUG)

    assert result.ok
    assert market.sent("hacs/repository/remove") == []


# ── Websocket ──────────────────────────────────────────────────────


async def test_websocket_download(
    hass: HomeAssistant, hass_ws_client: Any, bundle_dir: Path, market: FakeHacs
) -> None:
    await async_setup_component(hass, "websocket_api", {})
    async_register_recipe_websocket_commands(hass)
    client = await hass_ws_client(hass)

    await client.send_json(
        {"id": 1, "type": "selora_ai/recipes/marketplace_download", "slug": SLUG, "domain": DOMAIN}
    )
    reply = await client.receive_json()
    assert reply["success"], reply
    assert reply["result"] == {"state": "needs_restart"}

    # A domain the recipe does not download is refused.
    await client.send_json(
        {"id": 2, "type": "selora_ai/recipes/marketplace_download", "slug": SLUG, "domain": "sun"}
    )
    reply = await client.receive_json()
    assert reply["error"]["code"] == "not_supported"


async def test_websocket_download_from_core_marketplace_runs_as_the_person(
    hass: HomeAssistant, hass_ws_client: Any, bundle_dir: Path
) -> None:
    """Core's Marketplace installs only for someone who accepted its
    first-run warning. The wizard never accepts it for them: it says so, and
    the same button works once they have."""
    market = FakeHacs(
        hass,
        repos=[_teamtracker()],
        on_download=lambda _msg: _write_integration(hass),
        backend="marketplace",
    )
    await async_setup_component(hass, "websocket_api", {})
    async_register_recipe_websocket_commands(hass)
    client = await hass_ws_client(hass)
    request = {"type": "selora_ai/recipes/marketplace_download", "slug": SLUG, "domain": DOMAIN}

    await client.send_json({"id": 1, **request})
    reply = await client.receive_json()
    assert reply["error"]["code"] == "marketplace_warning"
    assert await get_claims(hass).async_get(SLUG) == {}

    person = market.users[-1]
    assert person != "selora_ai_mcp"
    market.accepted.add(person)
    await client.send_json({"id": 2, **request})
    reply = await client.receive_json()
    assert reply["success"], reply
    assert market.sent("marketplace/repository/install")[-1]["version"] == PINNED
    assert await get_claims(hass).async_get(SLUG) == {DOMAIN: REPOSITORY}
