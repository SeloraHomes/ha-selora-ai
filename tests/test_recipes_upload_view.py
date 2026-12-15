"""The recipe archive upload endpoint, which every panel drop posts to.

The panel takes a recipe archive dropped on the chat composer, the chat
pane, the Recipes and Dashboards pages or the install card, and sends it
here: whatever the panel lets through, these are the checks that hold.
"""

from __future__ import annotations

import io
from pathlib import Path
import tarfile
from typing import Any
import zipfile

import aiohttp
from homeassistant.setup import async_setup_component
import pytest

from custom_components.selora_ai.recipes import const as recipe_const
from custom_components.selora_ai.recipes.upload_view import (
    UPLOAD_PATH,
    async_register_recipe_upload_view,
)

FIXTURES = Path(__file__).parent / "recipe_fixtures"


def _bundle_tar(slug: str = "leak-lockdown") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(FIXTURES / slug, arcname=slug)
    return buf.getvalue()


def _tar_with(*members: tarfile.TarInfo, data: bytes = b"") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for info in members:
            tar.addfile(info, io.BytesIO(data) if info.isfile() else None)
    return buf.getvalue()


def _form(payload: bytes, filename: str) -> aiohttp.FormData:
    form = aiohttp.FormData()
    form.add_field("file", payload, filename=filename)
    return form


@pytest.fixture
async def upload(hass: Any, hass_client: Any, tmp_path: Path) -> Any:
    hass.config.config_dir = str(tmp_path)
    assert await async_setup_component(hass, "http", {})
    async_register_recipe_upload_view(hass)
    client = await hass_client()

    async def _post(payload: bytes, filename: str = "recipe.tar.gz") -> Any:
        return await client.post(UPLOAD_PATH, data=_form(payload, filename))

    return _post


def _uploads_dir(tmp_path: Path) -> Path:
    return tmp_path / recipe_const.RECIPE_BUNDLE_DIR / "_uploads"


async def test_upload_stages_bundle_and_leaves_no_temp_files(upload: Any, tmp_path: Path) -> None:
    resp = await upload(_bundle_tar())

    assert resp.status == 200
    body = await resp.json()
    assert body["slug"] == "leak-lockdown"
    assert (tmp_path / recipe_const.RECIPE_BUNDLE_DIR / "leak-lockdown" / "manifest.yaml").is_file()
    # Neither the archive nor its extraction directory outlives the request.
    assert list(_uploads_dir(tmp_path).iterdir()) == []


async def test_upload_does_not_write_under_the_client_file_name(
    upload: Any, tmp_path: Path
) -> None:
    """The client names nothing on disk: a hostile name stays a label."""
    resp = await upload(_bundle_tar(), filename="../../escape.tar.gz")

    assert resp.status == 200
    assert not (tmp_path / "escape.tar.gz").exists()
    assert not (tmp_path.parent / "escape.tar.gz").exists()


async def test_upload_refuses_a_non_archive_name(upload: Any) -> None:
    resp = await upload(_bundle_tar(), filename="recipe.exe")
    assert resp.status == 400


async def test_upload_refuses_traversal(upload: Any, tmp_path: Path) -> None:
    info = tarfile.TarInfo(name="../../escape.txt")
    info.size = 5
    resp = await upload(_tar_with(info, data=b"pwned"))

    assert resp.status == 400
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / recipe_const.RECIPE_BUNDLE_DIR / "escape.txt").exists()


@pytest.mark.parametrize("link_type", [tarfile.SYMTYPE, tarfile.LNKTYPE])
async def test_upload_refuses_links(upload: Any, link_type: bytes) -> None:
    info = tarfile.TarInfo(name="bundle/secrets")
    info.type = link_type
    info.linkname = "/config/.storage/auth"
    resp = await upload(_tar_with(info))

    assert resp.status == 400
    assert "link" in (await resp.json())["message"]


async def test_upload_refuses_a_zip_symlink(upload: Any) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("bundle/secrets")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/config/.storage/auth")
    resp = await upload(buf.getvalue(), filename="recipe.zip")

    assert resp.status == 400
    assert "symlink" in (await resp.json())["message"]


async def test_upload_refuses_too_many_files(upload: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr("custom_components.selora_ai.recipes.archive.RECIPE_ARCHIVE_MAX_FILES", 3)
    members = []
    for i in range(4):
        info = tarfile.TarInfo(name=f"bundle/f{i}.txt")
        info.size = 1
        members.append(info)
    resp = await upload(_tar_with(*members, data=b"x"))

    assert resp.status == 400
    assert "too many files" in (await resp.json())["message"]


async def test_upload_refuses_an_extraction_bomb(upload: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(
        "custom_components.selora_ai.recipes.archive.RECIPE_ARCHIVE_MAX_EXTRACTED_BYTES", 1024
    )
    info = tarfile.TarInfo(name="bundle/zeros.bin")
    info.size = 4096
    resp = await upload(_tar_with(info, data=b"\0" * 4096))

    assert resp.status == 400
    assert "too large extracted" in (await resp.json())["message"]


async def test_upload_refuses_bytes_that_are_not_an_archive(upload: Any) -> None:
    resp = await upload(b"#!/bin/sh\nrm -rf /\n")
    assert resp.status == 400
    assert "magic bytes" in (await resp.json())["message"]


async def test_upload_requires_an_admin(
    hass: Any, hass_client: Any, hass_read_only_access_token: str, tmp_path: Path
) -> None:
    hass.config.config_dir = str(tmp_path)
    assert await async_setup_component(hass, "http", {})
    async_register_recipe_upload_view(hass)
    client = await hass_client(hass_read_only_access_token)

    resp = await client.post(UPLOAD_PATH, data=_form(_bundle_tar(), "recipe.tar.gz"))

    assert resp.status == 403
    assert not (tmp_path / recipe_const.RECIPE_BUNDLE_DIR / "leak-lockdown").exists()
