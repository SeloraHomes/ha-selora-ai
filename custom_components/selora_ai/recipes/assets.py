"""Files a recipe ships in its archive, served by Home Assistant.

A recipe that brings its own card carries the card's JavaScript, what it
vendors, its fonts and images in the ``.tar.gz``. ``manifest.assets``
names them; this installs them under
``<config>/selora_ai_resources/<slug>/<version>/``, served at
``/selora_ai_resources/<slug>/<version>/`` by the static path the
downloaded card resources already use, and registers the entries marked
``resource: module`` / ``resource: css`` with Lovelace.

- **The version is in the URL.** Browsers cache module URLs hard and the
  static path sends cache headers, so a recipe update must change the
  URL, not the bytes behind it. An update registers the new version's
  URLs beside the old ones, and only once the install is recorded
  deregisters the old ones and deletes their directory: a failed update
  removes the new version's instead, so the dashboard it did not rewrite
  keeps its card.
- **A whole directory per recipe.** Uninstall deregisters what the record
  lists and removes ``<slug>/``. Nothing here goes through
  ``resources.async_remove_resource``, which deletes by basename at the
  root of the directory, for downloaded card bundles.
- **Installed before the package is written.** A failure here leaves no
  package behind it, and nothing of its own either: the files of a
  version that failed to register are removed again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import shutil
from typing import TYPE_CHECKING, Any

from .resources import (
    RESOURCE_DIR,
    RESOURCE_URL_BASE,
    _lovelace_resources,
    _registered_items,
    async_register_static_path,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .loader import Bundle

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AssetsResult:
    """Outcome of installing a recipe's assets.

    ``record`` is what the install record keeps, ``{"version": str,
    "resources": [{"url": str, "type": str}]}`` — the account uninstall
    and the next update work from.
    """

    ok: bool
    message: str = ""
    record: dict[str, Any] = field(default_factory=dict)


def _recipe_dir(hass: HomeAssistant, slug: str) -> Path:
    return Path(hass.config.path(RESOURCE_DIR)) / slug


def asset_url(slug: str, version: str, path: str) -> str:
    """The URL a browser loads an asset from."""
    return f"{RESOURCE_URL_BASE}/{slug}/{version}/{path}"


def _copy(bundle_root: Path, dest: Path, paths: list[str]) -> None:
    """Copy each bundle path into ``dest``, replacing what a previous
    install of the same version left."""
    if dest.exists():
        shutil.rmtree(dest)
    for rel in paths:
        src = bundle_root / rel
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            # Links are copied as links and never followed: the archive
            # intake refuses them, and nothing here should read outside
            # the bundle on a link's word.
            shutil.copytree(src, target, symlinks=True, dirs_exist_ok=True)
        else:
            shutil.copy2(src, target)


async def _registered(hass: HomeAssistant) -> tuple[Any, dict[str, str]] | None:
    """Lovelace's resource collection and ``{bare url: item id}``, or
    ``None`` when it cannot be read or written (YAML-mode resources)."""
    resources = _lovelace_resources(hass)
    if resources is None or not hasattr(resources, "async_create_item"):
        return None
    try:
        items = await _registered_items(resources)
    except Exception:  # noqa: BLE001 — HA raises several types here
        _LOGGER.debug("Could not read Lovelace resources", exc_info=True)
        return None
    return resources, {str(i.get("url", "")).split("?")[0]: str(i.get("id")) for i in items}


async def _deregister(hass: HomeAssistant, urls: list[str]) -> None:
    """Remove our registrations of ``urls``. Best-effort: only URLs under
    our own base are touched."""
    ours = [u for u in urls if u.startswith(f"{RESOURCE_URL_BASE}/")]
    if not ours:
        return
    found = await _registered(hass)
    if found is None:
        return
    resources, registered = found
    for url in ours:
        item_id = registered.get(url)
        if item_id is None:
            continue
        try:
            await resources.async_delete_item(item_id)
        except Exception:  # noqa: BLE001 — never fail an install or uninstall on this
            _LOGGER.debug("Could not deregister %s", url, exc_info=True)


async def async_install_assets(
    hass: HomeAssistant, bundle: Bundle, prior: dict[str, Any] | None
) -> AssetsResult:
    """Serve ``bundle``'s assets and register its resources, beside what
    ``prior`` (the record's ``assets`` from the last install) still serves.

    The previous version stays until the install is recorded: then
    :func:`async_retire_assets` removes it, and on a later failure
    :func:`async_abandon_assets` removes this one instead. Otherwise a
    failed update would leave the installed dashboard pointing at files
    that are gone.
    """
    manifest = bundle.manifest
    slug, version = manifest.slug, manifest.version
    if not manifest.assets:
        return AssetsResult(ok=True)

    dest = _recipe_dir(hass, slug) / version
    try:
        await hass.async_add_executor_job(
            _copy, bundle.root, dest, [a.path for a in manifest.assets]
        )
    except OSError as exc:
        return AssetsResult(ok=False, message=f"Could not copy the recipe's files: {exc}")

    if not await async_register_static_path(hass):
        return AssetsResult(ok=False, message="Home Assistant could not serve the recipe's files.")

    wanted = [
        {"url": asset_url(slug, version, a.path), "type": a.resource}
        for a in manifest.assets
        if a.resource is not None
    ]
    if wanted:
        found = await _registered(hass)
        if found is None:
            return AssetsResult(
                ok=False,
                message=(
                    "Dashboard resources are managed in YAML on this Home Assistant, so the "
                    "recipe cannot register its card. Add these resources by hand: "
                    + ", ".join(f"{r['url']} ({r['type']})" for r in wanted)
                ),
            )
        resources, registered = found
        created: list[str] = []
        for resource in wanted:
            if resource["url"] in registered:
                continue
            try:
                await resources.async_create_item(
                    {"res_type": resource["type"], "url": resource["url"]}
                )
            except Exception as exc:  # noqa: BLE001 — HA raises several types here
                # Only what this call added: a resource already registered
                # is the live install's, and its dashboard still needs it.
                await _deregister(hass, created)
                if not prior or prior.get("version") != version:
                    await hass.async_add_executor_job(
                        lambda: shutil.rmtree(dest, ignore_errors=True)
                    )
                return AssetsResult(
                    ok=False, message=f"Could not register {resource['url']}: {exc}"
                )
            created.append(resource["url"])

    return AssetsResult(ok=True, record={"version": version, "resources": wanted})


async def _drop(
    hass: HomeAssistant, slug: str, gone: dict[str, Any], kept: dict[str, Any] | None
) -> None:
    """Deregister what ``gone`` registered and ``kept`` does not, and
    delete ``gone``'s version directory unless ``kept`` is that version."""
    keep_urls = {r.get("url") for r in (kept or {}).get("resources") or []}
    await _deregister(
        hass,
        [
            str(r.get("url", ""))
            for r in gone.get("resources") or []
            if r.get("url") not in keep_urls
        ],
    )
    version = str(gone.get("version") or "")
    if version and version != str((kept or {}).get("version") or ""):
        directory = _recipe_dir(hass, slug) / version
        await hass.async_add_executor_job(lambda: shutil.rmtree(directory, ignore_errors=True))


async def async_retire_assets(
    hass: HomeAssistant, slug: str, prior: dict[str, Any] | None, current: dict[str, Any]
) -> None:
    """Once the install is recorded: remove what the previous version
    served and this one does not."""
    if prior:
        await _drop(hass, slug, prior, current)


async def async_abandon_assets(
    hass: HomeAssistant, slug: str, current: dict[str, Any], prior: dict[str, Any] | None
) -> None:
    """The install failed after its assets: remove this version's, and
    leave the previous version serving the dashboard it still draws."""
    if current:
        await _drop(hass, slug, current, prior)


async def async_remove_assets(hass: HomeAssistant, slug: str, record: dict[str, Any]) -> None:
    """Deregister a recipe's resources and delete its files. Best-effort."""
    await _deregister(hass, [str(r.get("url", "")) for r in record.get("resources") or []])
    directory = _recipe_dir(hass, slug)
    try:
        await hass.async_add_executor_job(lambda: shutil.rmtree(directory, ignore_errors=True))
    except OSError:
        _LOGGER.debug("Could not delete %s", directory, exc_info=True)
