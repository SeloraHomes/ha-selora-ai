"""Integrations a recipe downloads from the Home Assistant Marketplace.

A recipe can name where an integration it needs comes from
(``integrations[].marketplace``). The wizard then walks the homeowner
through three states instead of sending them off to find it:

- ``not_downloaded`` — no such integration on disk: offer the download.
- ``needs_restart`` — its files are in ``custom_components/<domain>/``
  but Home Assistant has not loaded them. HA reads the custom
  integrations once per process (``loader.async_get_custom_components``),
  so only a restart brings it in.
- ``available`` — Home Assistant knows it; setting it up is the ordinary
  integration step (``auto_setup`` or its config flow).

These run before devices are picked: a role scoped to the integration
has nothing to match until it is set up, and the restart in between would
lose anything picked before it.

The download goes through ``hacs_bridge`` (the Marketplace's own
websocket commands). The wizard's button is the confirmation it asks for:
only an admin reaches it, and the row says the code runs inside Home
Assistant. A repository the Marketplace already lists as installed is the
homeowner's, never re-downloaded, upgraded or claimed.

What the recipe downloaded is claimed for uninstall in a store of its own,
since the install record is only written once the install finishes, and a
restart comes in between. The pipeline moves the claims onto the record.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from homeassistant.helpers.storage import Store
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .. import hacs_bridge

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .manifest import IntegrationSpec, Manifest

_LOGGER = logging.getLogger(__name__)

MarketplaceState = Literal["available", "needs_restart", "not_downloaded"]

_CLAIMS_STORE_KEY: Final = "selora_ai_recipe_marketplace_claims"
_CLAIMS_STORE_VERSION: Final = 1
_HASS_DATA_KEY: Final = "_selora_ai_recipe_marketplace_claims"


class MarketplaceError(Exception):
    """The download was refused or failed. The message is shown as is;
    ``code`` is the Marketplace's own, e.g. ``hacs_bridge.WARNING_NOT_ACCEPTED``."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


async def async_integration_state(hass: HomeAssistant, domain: str) -> MarketplaceState:
    """Where ``domain`` stands between the Marketplace and Home Assistant."""
    try:
        await async_get_integration(hass, domain)
    except IntegrationNotFound:
        pass
    else:
        return "available"
    manifest = Path(hass.config.path("custom_components", domain, "manifest.json"))
    on_disk = await hass.async_add_executor_job(manifest.is_file)
    return "needs_restart" if on_disk else "not_downloaded"


async def async_marketplace_states(
    hass: HomeAssistant, manifest: Manifest
) -> dict[str, MarketplaceState]:
    """The state of every integration this recipe can download, by domain."""
    return {
        spec.domain: await async_integration_state(hass, spec.domain)
        for spec in manifest.integrations
        if spec.marketplace is not None
    }


async def async_download(
    hass: HomeAssistant, slug: str, spec: IntegrationSpec, *, user_id: str | None = None
) -> MarketplaceState:
    """Download ``spec``'s integration at its pinned release, for ``slug``,
    as ``user_id`` (the person who pressed the button).

    Idempotent: an integration already on disk is left as it is and its
    state returned. Raises :class:`MarketplaceError` when the Marketplace is
    missing, the repository is not the integration the recipe names, or the
    download fails.
    """
    pinned = spec.marketplace
    if pinned is None:
        raise MarketplaceError(f"{spec.title or spec.domain} does not come from the Marketplace.")
    state = await async_integration_state(hass, spec.domain)
    if state != "not_downloaded":
        return state
    try:
        repo = await hacs_bridge.async_find_repository(hass, pinned.repository)
    except hacs_bridge.HacsError as exc:
        raise MarketplaceError(str(exc), exc.code) from exc
    # The recipe names a repository and a domain; installing a repository
    # that turns out to be something else would put unrelated Python inside
    # Home Assistant on the recipe's word.
    if repo["category"] != "integration":
        raise MarketplaceError(
            f"{repo['full_name']} is not an integration in the Marketplace "
            f"({repo['category'] or 'unknown category'})."
        )
    if repo["domain"] and repo["domain"] != spec.domain:
        raise MarketplaceError(
            f"{repo['full_name']} provides the {repo['domain']} integration, not {spec.domain}."
        )
    if repo["installed"]:
        # Listed as installed, yet not on disk: the homeowner's install,
        # broken. Repairing it is theirs to decide, not the recipe's.
        raise MarketplaceError(
            f"The Marketplace lists {repo['full_name']} as installed, but Home Assistant "
            "cannot find it. Reinstall it from the Marketplace."
        )
    result = await hacs_bridge.async_download(
        hass, repo["id"], pinned.version, confirmed=True, user_id=user_id
    )
    if result.get("error"):
        raise MarketplaceError(str(result["error"]), result.get("code"))
    await get_claims(hass).async_add(slug, spec.domain, repo["full_name"] or pinned.repository)
    _LOGGER.info(
        "Recipe %s: downloaded %s %s from the Marketplace",
        slug,
        repo["full_name"],
        pinned.version,
    )
    return await async_integration_state(hass, spec.domain)


async def async_remove_repositories(hass: HomeAssistant, repositories: list[str]) -> list[str]:
    """Remove each repository's files. Returns one message per failure."""
    failures: list[str] = []
    for repository in repositories:
        # The recipe's own downloads, on an uninstall the person asked for.
        result = await hacs_bridge.async_remove(hass, repository, confirmed=True)
        if result.get("error"):
            failures.append(f"Couldn't remove {repository} from the Marketplace: {result['error']}")
    return failures


class MarketplaceClaims:
    """What each recipe downloaded and has not yet put on its install record.

    ``{slug: {domain: "owner/repo"}}``. Persisted, because a restart comes
    between the download and the install.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, dict[str, str]]] = Store(
            hass, version=_CLAIMS_STORE_VERSION, key=_CLAIMS_STORE_KEY
        )
        self._data: dict[str, dict[str, str]] | None = None
        self._mutex = asyncio.Lock()

    async def _loaded(self) -> dict[str, dict[str, str]]:
        if self._data is None:
            raw: Any = await self._store.async_load()
            self._data = raw if isinstance(raw, dict) else {}
        return self._data

    async def async_add(self, slug: str, domain: str, repository: str) -> None:
        async with self._mutex:
            data = await self._loaded()
            data.setdefault(slug, {})[domain] = repository
            await self._store.async_save(data)

    async def async_get(self, slug: str) -> dict[str, str]:
        async with self._mutex:
            return dict((await self._loaded()).get(slug) or {})

    async def async_clear(self, slug: str) -> None:
        async with self._mutex:
            data = await self._loaded()
            if data.pop(slug, None) is not None:
                await self._store.async_save(data)


def get_claims(hass: HomeAssistant) -> MarketplaceClaims:
    claims = hass.data.get(_HASS_DATA_KEY)
    if not isinstance(claims, MarketplaceClaims):
        claims = hass.data[_HASS_DATA_KEY] = MarketplaceClaims(hass)
    return claims
