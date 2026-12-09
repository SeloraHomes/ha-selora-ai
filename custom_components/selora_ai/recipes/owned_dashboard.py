"""Dashboards a recipe creates and owns (``dashboard`` with ``views``).

A dashboard recipe's result is a whole Lovelace dashboard, not a card on
someone else's. The recipe:

- **creates it** at its ``url_path`` through ``async_create_dashboard``,
  the same validation and seeding the chat and MCP use;
- **writes the whole document** — the manifest's views with their
  placeholders resolved, ``${roles:<id>}`` included — on install, update
  and Reconfigure alike;
- **deletes it** on uninstall.

It never writes into a dashboard it did not create: a ``url_path`` taken
by any other dashboard halts the install at validate, naming it. What
the recipe wrote is hashed on the record, so a later write can tell the
homeowner that their own edits are about to be replaced.

The recipe path is admin-only (every recipe websocket command checks), so
the calls run with ``CALLER_IS_ADMIN`` set: an admin-only dashboard is
otherwise hidden from the caller that just created it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
import logging
from typing import TYPE_CHECKING, Any

from ..helpers import CALLER_IS_ADMIN, DASHBOARD_LOCK
from .dashboard import _substitute, device_ids_for_bindings

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .manifest import OwnedDashboardSpec

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OwnedDashboardResult:
    """``record`` is what the install record keeps: ``{"url_path": str,
    "marker": str, "hash": str, "display": {...}}``."""

    ok: bool
    message: str = ""
    record: dict[str, Any] = field(default_factory=dict)


@contextmanager
def _as_admin() -> Iterator[None]:
    token = CALLER_IS_ADMIN.set(True)
    try:
        yield
    finally:
        CALLER_IS_ADMIN.reset(token)


def document_hash(document: dict[str, Any]) -> str:
    """A stable digest of a Lovelace document, key order aside."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


# The key the recipe writes into its dashboard's document, valued with its
# slug: what proves the dashboard at its URL is still the one it made.
MARKER_KEY = "selora_recipe"


def build_document(
    spec: OwnedDashboardSpec,
    bindings: dict[str, list[str]],
    inputs: dict[str, Any],
    devices: dict[str, str] | None = None,
    entities: dict[str, list[dict[str, str]]] | None = None,
    *,
    slug: str = "",
) -> dict[str, Any]:
    """The document the recipe writes. Pure.

    ``entities`` feeds ``${roles:<id>}`` (see :func:`entity_items_for_bindings`).
    A whole ``${role:<id>}`` with nothing bound drops the key holding it,
    so the card can leave out what the home does not have.
    """
    document: dict[str, Any] = {
        "views": [
            _substitute(view, bindings, inputs, devices, entities, drop_unbound=True)
            for view in spec.views
        ]
    }
    if slug:
        document[MARKER_KEY] = slug
    return document


def entity_items_for_bindings(
    hass: HomeAssistant, bindings: dict[str, list[str]]
) -> dict[str, list[dict[str, str]]]:
    """One ``{entity, name, room}`` per bound entity, by role, in the
    order the homeowner picked them: what ``${roles:<id>}`` expands to.

    ``name`` is the name the homeowner gave the entity in Home Assistant,
    else its friendly name, else its id: the label they already know it
    by. ``room`` is the entity's area, else its device's, and is left out
    when it has neither. Both are read at write time, so a rename shows
    on the dashboard at the next update or Reconfigure.
    """
    from homeassistant.helpers import (  # noqa: PLC0415
        area_registry as ar,
    )
    from homeassistant.helpers import (
        entity_registry as er,
    )

    from ..registry_manager import _entity_display_area  # noqa: PLC0415

    entity_registry = er.async_get(hass)
    area_registry = ar.async_get(hass)
    out: dict[str, list[dict[str, str]]] = {}
    for role, entity_ids in bindings.items():
        items: list[dict[str, str]] = []
        for entity_id in entity_ids:
            entry = entity_registry.async_get(entity_id)
            state = hass.states.get(entity_id)
            friendly = state.attributes.get("friendly_name") if state else None
            item = {
                "entity": entity_id,
                "name": str((entry.name if entry else None) or friendly or entity_id),
            }
            area_id = _entity_display_area(hass, entry) if entry else None
            area = area_registry.async_get_area(area_id) if area_id else None
            if area is not None:
                item["room"] = area.name
            items.append(item)
        out[role] = items
    return out


def _existing_url_paths(hass: HomeAssistant) -> set[str] | None:
    from ..dashboard_manager import _dashboards_collection  # noqa: PLC0415

    collection = _dashboards_collection(hass)
    if collection is None:
        return None
    return {str(item.get("url_path", "")) for item in collection.data.values()}


async def _stored_document(hass: HomeAssistant, url_path: str) -> dict[str, Any] | None:
    """The document stored at ``url_path``, or ``None`` when it has none."""
    from homeassistant.components.lovelace.const import ConfigNotFound  # noqa: PLC0415

    from ..dashboard_manager import _lovelace_dashboard  # noqa: PLC0415

    with _as_admin():
        config, error = _lovelace_dashboard(hass, url_path)
        if error or config is None:
            return None
        try:
            stored = await config.async_load(False)
        except ConfigNotFound:
            return None
    return stored if isinstance(stored, dict) else None


async def _owns(hass: HomeAssistant, prior: dict[str, Any] | None, url_path: str) -> bool:
    """Whether the dashboard now at ``url_path`` is the one the recipe made.

    The URL alone is not proof, and neither is Home Assistant's id for a
    dashboard, which is its URL: a homeowner who deleted the recipe's
    dashboard and made their own at the same URL would see theirs
    overwritten, or deleted on uninstall. The recipe's document carries
    ``MARKER_KEY`` (kept when the homeowner edits it in Home Assistant);
    one made in its place does not. A record with no marker trusts its URL.
    """
    if not prior or prior.get("url_path") != url_path:
        return False
    marker = prior.get("marker")
    if not marker:
        return True
    stored = await _stored_document(hass, url_path)
    return stored is not None and stored.get(MARKER_KEY) == marker


async def async_target_conflict(
    hass: HomeAssistant, spec: OwnedDashboardSpec, prior: dict[str, Any] | None
) -> str | None:
    """Why the recipe may not write its dashboard, or ``None``."""
    moved_from = (prior or {}).get("url_path")
    if moved_from and moved_from != spec.url_path:
        # Moving would mean deleting the old dashboard, maybe with the
        # homeowner's edits, on an update they did not expect to do that.
        return (
            f"This version moves its dashboard from /{moved_from} to /{spec.url_path}. "
            "A recipe's dashboard keeps its address: uninstall the recipe and install "
            "it again to move it."
        )
    taken = _existing_url_paths(hass)
    if taken is None:
        return (
            "Home Assistant's dashboard list is not available, so the recipe cannot "
            "create its dashboard."
        )
    if spec.url_path in taken and not await _owns(hass, prior, spec.url_path):
        return (
            f"A dashboard already lives at /{spec.url_path}. This recipe only writes a "
            "dashboard it created: rename or delete that one in Settings → Dashboards, "
            "then install again."
        )
    return None


async def async_write_owned_dashboard(
    hass: HomeAssistant,
    spec: OwnedDashboardSpec,
    *,
    slug: str,
    bindings: dict[str, list[str]],
    inputs: dict[str, Any],
    prior: dict[str, Any] | None,
) -> OwnedDashboardResult:
    """Create the dashboard when it isn't there, then write its document."""
    from ..dashboard_manager import (  # noqa: PLC0415
        _writable_dashboard,
        async_create_dashboard,
    )

    conflict = await async_target_conflict(hass, spec, prior)
    if conflict:
        return OwnedDashboardResult(ok=False, message=conflict)

    url_path = spec.url_path
    with _as_admin():
        if url_path not in (_existing_url_paths(hass) or set()):
            created = await async_create_dashboard(
                hass,
                title=spec.title,
                url_path=url_path,
                icon=spec.icon or None,
                require_admin=spec.require_admin,
                show_in_sidebar=spec.show_in_sidebar,
            )
            if "error" in created:
                return OwnedDashboardResult(ok=False, message=str(created["error"]))
            url_path = str(created.get("url_path") or url_path)

        config, error = _writable_dashboard(hass, url_path)
        if error or config is None:
            return OwnedDashboardResult(
                ok=False, message=error or f"/{url_path} cannot be written."
            )
        document = build_document(
            spec,
            bindings,
            inputs,
            device_ids_for_bindings(hass, bindings),
            entity_items_for_bindings(hass, bindings),
            slug=slug,
        )
        async with DASHBOARD_LOCK:
            await config.async_save(document)
    _LOGGER.info("Recipe dashboard written at /%s", url_path)
    return OwnedDashboardResult(
        ok=True,
        record={
            "url_path": url_path,
            "marker": slug,
            "hash": document_hash(document),
            "display": display_settings(spec),
        },
    )


def display_settings(spec: OwnedDashboardSpec) -> dict[str, Any]:
    """What the dashboard helper applies in the browser (``dashboard_display``)."""
    return {
        "fullscreen": spec.fullscreen,
        "keep_awake": spec.keep_awake,
        "return_after": spec.return_after,
        "fonts": list(spec.fonts),
    }


async def async_dashboard_edited(hass: HomeAssistant, record: dict[str, Any]) -> bool:
    """Whether the stored document differs from what the recipe wrote: the
    homeowner edited it, and the next write replaces their changes."""
    url_path, written = record.get("url_path"), record.get("hash")
    if not url_path or not written:
        return False
    stored = await _stored_document(hass, str(url_path))
    return stored is not None and document_hash(stored) != written


async def async_remove_owned_dashboard(hass: HomeAssistant, record: dict[str, Any]) -> str | None:
    """Delete the dashboard the recipe created. Returns why not, if not."""
    from ..dashboard_manager import async_delete_dashboard  # noqa: PLC0415

    url_path = str(record.get("url_path") or "")
    if not url_path or url_path not in (_existing_url_paths(hass) or set()):
        return None
    if not await _owns(hass, record, url_path):
        # Someone else's dashboard now lives there: it is theirs to keep.
        _LOGGER.info("Recipe dashboard /%s was replaced by another; leaving it", url_path)
        return None
    with _as_admin():
        result = await async_delete_dashboard(hass, url_path)
    if "error" in result:
        return f"Couldn't delete the dashboard at /{url_path}: {result['error']}"
    return None
