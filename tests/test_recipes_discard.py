"""Removing a downloaded recipe that was never installed (``recipes/discard``)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.recipes.pipeline import async_install, install_running
from custom_components.selora_ai.recipes.store import get_install_store
from custom_components.selora_ai.recipes.ws import async_register_recipe_websocket_commands

from .test_recipes_pipeline import _stage_bundle

SLUG = "packers-fan"


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client: Any) -> Any:
    await async_setup_component(hass, "websocket_api", {})
    async_register_recipe_websocket_commands(hass)
    return await hass_ws_client(hass)


async def _discard(client: Any, slug: str = SLUG) -> dict[str, Any]:
    await client.send_json({"id": 1, "type": "selora_ai/recipes/discard", "slug": slug})
    return await client.receive_json()


async def test_a_downloaded_recipe_is_removed_and_leaves_the_list(
    hass: HomeAssistant, client: Any
) -> None:
    bundle = _stage_bundle(hass, SLUG)

    reply = await _discard(client)

    assert reply["success"], reply
    assert reply["result"] == {"removed": True}
    assert not bundle.exists()
    await client.send_json({"id": 2, "type": "selora_ai/recipes/list"})
    listed = await client.receive_json()
    assert [r["slug"] for r in listed["result"]["available"]] == []


async def test_an_installed_recipe_keeps_its_bundle(hass: HomeAssistant, client: Any) -> None:
    # Its updates and Reconfigure run from the bundle: only Uninstall
    # takes it away, with the package and dashboard it wrote.
    bundle = _stage_bundle(hass, SLUG)
    await get_install_store(hass).async_record(
        SLUG, version="1.0.0", title="Packers Fan", package_path="", bindings={}, inputs={}
    )

    reply = await _discard(client)

    assert not reply["success"]
    assert reply["error"]["code"] == "installed"
    assert bundle.is_dir()


async def test_a_recipe_being_installed_keeps_its_bundle(hass: HomeAssistant, client: Any) -> None:
    # Its record is written only when the install finishes, so the store
    # alone would let another client delete the bundle mid-install.
    bundle = _stage_bundle(hass, SLUG)
    started = asyncio.Event()
    finish = asyncio.Event()

    async def _slow_run(*_args: Any, **_kwargs: Any) -> Any:
        started.set()
        await finish.wait()
        return MagicMock()

    with patch("custom_components.selora_ai.recipes.pipeline._run", _slow_run):
        install = hass.async_create_task(async_install(hass, slug=SLUG))
        await started.wait()
        assert install_running(hass, SLUG)

        reply = await _discard(client)

        finish.set()
        await install
    assert reply["error"]["code"] == "installing"
    assert bundle.is_dir()
    assert not install_running(hass, SLUG)


@pytest.mark.parametrize("slug", ["../keep", "other/../packers-fan", "."])
async def test_a_slug_names_one_bundle_and_nothing_else(
    hass: HomeAssistant, client: Any, slug: str
) -> None:
    # "other/../packers-fan" would skip the installed check, which reads
    # the store under the literal string, and resolve to the bundle.
    bundle = _stage_bundle(hass, SLUG)
    await get_install_store(hass).async_record(
        SLUG, version="1.0.0", title="Packers Fan", package_path="", bindings={}, inputs={}
    )
    outside = Path(hass.config.config_dir) / "keep"
    outside.mkdir()

    reply = await _discard(client, slug)

    assert reply["error"]["code"] == "invalid_format"
    assert bundle.is_dir()
    assert outside.is_dir()
