"""Home roster builder — the complete "what's running, what's not" inventory.

Walks HA's registries + state machine to produce a full device-plane roster
(integrations / devices / entities / automations / scripts / scenes) with
current state and availability. Shipped in the export envelope (schema v2) so
the Selora OS host and Connect can render the whole home, not just the
exception signals.

This is the user's own home going to their own account (keyed by
installation_id), so it carries identities + state — distinct from the
anonymous, counts-only PostHog telemetry. Attribute exposure stays limited to
what the roster fields need (name/state/availability/area), never the raw
attribute bag. Devices also carry hardware identity (serial number, MAC-style
connections, Matter vendor/product ID) so Connect can match a pairing code saved
before the device joined HA; those only go to the export file, never to a log.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    issue_registry as ir,
)

from .const import (
    AUTOMATION_ID_PREFIX,
    INSIGHTS_ROSTER_MAX_ENTITIES,
    TRANSIENT_INTEGRATIONS,
)
from .helpers import device_config_entry_ids, device_entries, device_primary_config_entry
from .matter_node import entry_matter_client
from .radio_liveness import dead_radio_devices
from .repairs_manager import repair_entity_ids, repair_target_domain
from .system_log_export import redact
from .update_manager import _version as _update_version

if TYPE_CHECKING:
    from .types import (
        HomeRoster,
        RosterApp,
        RosterAutomation,
        RosterDevice,
        RosterEntity,
        RosterIntegration,
        RosterMatterIds,
        RosterRepair,
        RosterScene,
        RosterScript,
    )

_LOGGER = logging.getLogger(__name__)

# Only the literal ``unavailable`` state counts as offline. ``unknown`` is a
# valid no-value state (TTS/notify services, sun-derived sensors, sensors
# awaiting a first reading) — reporting it as unavailable is a false positive.
_UNAVAILABLE_STATES = frozenset({"unavailable"})
_FAILED_ENTRY_STATES = frozenset(
    {
        ConfigEntryState.SETUP_ERROR,
        ConfigEntryState.SETUP_RETRY,
        ConfigEntryState.MIGRATION_ERROR,
        ConfigEntryState.FAILED_UNLOAD,
    }
)
_SELORA_ALIAS_PREFIX = "[Selora AI]"
_MATTER_DOMAIN = "matter"

# The Supervisor's own stores. They are identified by slug rather than by the
# absence of a URL, because they DO carry one — the export contract still says
# a consumer renders them by name only.
_BUILTIN_STORE_SLUGS = frozenset({"core", "local"})


def _available(state: str) -> bool:
    return state.casefold() not in _UNAVAILABLE_STATES


def _strip_url_credentials(url: str) -> str:
    """Remove embedded userinfo (``user:pass@``) from a URL before export.

    Some integrations set ``configuration_url`` to a device admin page carrying
    basic-auth creds (``http://admin:token@192.168.1.5/``); those must not leave
    the box. Preserves scheme/host/port (incl. IPv6) and path; returns the input
    unchanged when there's nothing to strip or it can't be parsed.
    """
    if not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if "@" not in parts.netloc:
        return url
    netloc = parts.netloc.rsplit("@", 1)[1]  # keep only the host[:port] part
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _repository_url(repo: dict[str, Any]) -> str:
    """Resolve a store's linkable URL from its ``get_store`` row.

    The built-in stores are answered first and always with "". The export
    contract says ``repository_url`` is ``""`` for ``core`` and ``local`` so a
    consumer renders them by name only, and the Supervisor does populate a
    ``url`` on those rows (``core`` points at the add-ons repo) — so selecting
    ``url`` before checking the slug published a link the contract promises is
    absent. Guarding only the ``source`` fallback was not enough: that key is
    the literal "core"/"local" for these stores, which is why it never leaked
    and why the ``url`` branch went unnoticed.

    For everything else it prefers ``url`` (the ``url:`` key of the store's
    ``repository.yaml``, which is what the Supervisor panel lists) and falls
    back to ``source``, the git URL the store was added with, taken only when it
    parses as http(s). Credentials are stripped: a private store is added with
    them embedded in ``source``.
    """
    if str(repo.get("slug") or "") in _BUILTIN_STORE_SLUGS:
        return ""

    url = str(repo.get("url") or "")
    if not url:
        source = str(repo.get("source") or "")
        with suppress(ValueError):
            if urlsplit(source).scheme in ("http", "https"):
                url = source
    return _strip_url_credentials(url)


def _iso_or_none(value: object) -> str | None:
    """Normalize a ``last_triggered`` attribute to an ISO-8601 string.

    HA supplies this as a ``datetime``; ``json.dumps(default=str)`` would
    render it space-separated ("2026-01-01 06:00:00+00:00"), violating the
    envelope schema's ``date-time`` format. Emit ``.isoformat()`` (with the
    ``T`` separator) instead. Already-string values pass through; anything
    else becomes None.
    """
    if isinstance(value, datetime):
        return value.isoformat()
    return value if isinstance(value, str) else None


def _registry_created_at(created_at: datetime) -> str | None:
    """Return when HA registered the device, or None when it never recorded it.

    The device registry gained ``created_at`` in 2024.8, and its migration
    stamped every device that already existed with the Unix epoch. A 1970 date
    is therefore "unknown", not a registration time.
    """
    if created_at.timestamp() <= 0:
        return None
    return created_at.isoformat()


def _matter_ids_by_identifier(hass: HomeAssistant) -> dict[str, RosterMatterIds]:
    """Map each Matter node's HA device identifier to its vendor and product ID.

    The values come from the node's Basic Information cluster (endpoint 0) as
    the Matter server reports it — the same pair the onboarding payload of an
    ``MT:`` QR code carries. The registry has no vendor ID and keeps the
    product ID only as a model string, so it can't be used instead.

    Only the node's own device is keyed. A device bridged behind a Matter
    bridge gets an endpoint-suffixed identifier and no entry: it has no pairing
    code of its own, and the node's IDs belong to the bridge.

    Empty when Matter isn't loaded or the server isn't connected yet.

    Nothing from ``homeassistant.components.matter`` is imported: that would
    make Matter a manifest dependency, and HA installs a dependency's Matter
    client on every hub, failing our setup wherever that install fails. The
    identifier format is persisted in every hub's device registry, so core
    can't change it without a migration.
    """
    client = _matter_client(hass)
    if client is None:
        return {}
    try:
        server_info = client.server_info
        nodes = client.get_nodes()
        fabric_id = server_info.compressed_fabric_id if server_info else None
    except AttributeError:
        _LOGGER.debug("Matter client has an unexpected shape; roster matter IDs stay null")
        return {}
    if not isinstance(fabric_id, int):
        return {}

    ids: dict[str, RosterMatterIds] = {}
    for node in nodes:
        try:
            info = node.device_info
            node_id = node.node_id
        except (KeyError, AttributeError):  # not interviewed yet: no endpoint 0
            continue
        vendor_id = getattr(info, "vendorID", None)
        product_id = getattr(info, "productID", None)
        if not all(isinstance(v, int) for v in (vendor_id, product_id, node_id)):
            continue
        # matter.helpers.get_device_id for a node's own (non-bridged) device.
        identifier = f"deviceid_{fabric_id:016X}-{node_id:016X}-MatterNodeDevice"
        ids[identifier] = {"vendor_id": vendor_id, "product_id": product_id}
    return ids


def _matter_client(hass: HomeAssistant) -> Any:
    """Return the first loaded Matter entry's server client, or None."""
    for entry in hass.config_entries.async_entries(_MATTER_DOMAIN):
        if (client := entry_matter_client(hass, entry)) is not None:
            return client
    return None


def _device_matter_ids(
    identifiers: set[tuple[str, str]], matter_ids: dict[str, RosterMatterIds]
) -> RosterMatterIds | None:
    # Indexed, not unpacked: some integrations register 3-tuple identifiers,
    # which the registry stores as-is despite its 2-tuple annotation.
    for ident in identifiers:
        if ident[0] == _MATTER_DOMAIN and ident[1] in matter_ids:
            return matter_ids[ident[1]]
    return None


def _add_update_versions(row: RosterEntity, attrs: Mapping[str, Any]) -> None:
    """Give an ``update`` entity's row its installed and available versions.

    Only update rows carry them: the roster is capped by entity count but can
    still run to tens of MiB, so no field goes on every entity. A version HA
    doesn't report, blank included, is None, never "". Each value is made a
    string first because the sanitizer reads a falsy one as "", which would
    lose a numeric version 0.
    """
    installed, latest = attrs.get("installed_version"), attrs.get("latest_version")
    row["installed_version"] = (
        _update_version(None if installed is None else str(installed)) or None
    )
    row["latest_version"] = _update_version(None if latest is None else str(latest)) or None


def _roster_repair(
    hass: HomeAssistant, issue: ir.IssueEntry, row: dict[str, Any], failing_domains: set[str]
) -> RosterRepair:
    # The text is filled from outside data (a host, a device name), so it is
    # redacted like an entry's failure reason.
    target = repair_target_domain(issue)
    return {
        "domain": issue.domain,
        "issue_domain": target,
        "integration_failing": target in failing_domains,
        "issue_id": issue.issue_id,
        "severity": row["severity"] or "",
        "title": redact(row["title"]),
        "description": redact(row.get("description", "")),
        "fixable": row["fixable"],
        "learn_more_url": _strip_url_credentials(row.get("learn_more_url", "")),
        "breaks_in_ha_version": issue.breaks_in_ha_version or "",
        "created": _iso_or_none(issue.created),
        "entities": repair_entity_ids(hass, issue),
    }


def build_home_roster(
    hass: HomeAssistant,
    custom_domains: set[str] | None = None,
    integration_names: dict[str, str] | None = None,
    integration_urls: dict[str, str] | None = None,
    integration_versions: dict[str, str] | None = None,
    apps: list[dict[str, Any]] | None = None,
    app_repositories: dict[str, dict[str, Any]] | None = None,
    repairs: list[tuple[ir.IssueEntry, dict[str, Any]]] | None = None,
    failing_domains: set[str] | None = None,
) -> HomeRoster:
    """Build the full home roster. Must run on the event loop (registry reads).

    ``repairs`` is ``repairs_manager.async_open_repairs`` read in English by the
    async caller, since rendering a repair's text needs translation catalogs.
    Absent → no ``repairs`` key (an empty list would read as "none open");
    ``has_issue`` still reads the registry.
    ``failing_domains`` are the integrations with an integration error signal;
    a repair about one is marked ``integration_failing``, because the health
    check tells it on that integration's card and not as a repair of its own.

    ``custom_domains`` (set of custom-component domains), ``integration_names``
    (domain -> manifest name), ``integration_urls`` (domain -> manifest
    documentation URL) and ``integration_versions`` (domain -> manifest version)
    are resolved by the async caller and threaded in because this builder is
    synchronous — see ``insights_export.publish``. Absent → ``custom`` defaults
    False, ``name`` falls back to the config-entry title, and ``url`` /
    ``version`` default to "".

    ``apps`` is the raw Supervisor app (add-on) list from ``get_apps_list`` —
    only populated on supervised installs, ``None``/empty otherwise. It's
    normalized into ``RosterApp`` rows here.

    ``app_repositories`` maps a store slug to its ``get_store`` row (``name`` /
    ``url`` / ``source`` / ``maintainer``), used to resolve which store each app
    came from. Absent → the repository fields default to "".
    """
    custom_domains = custom_domains or set()
    integration_names = integration_names or {}
    integration_urls = integration_urls or {}
    integration_versions = integration_versions or {}
    app_repositories = app_repositories or {}
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    area_reg = ar.async_get(hass)
    issue_reg = ir.async_get(hass)

    def area_name(area_id: str | None) -> str:
        if not area_id:
            return ""
        area = area_reg.async_get_area(area_id)
        return area.name if area else ""

    # entry_id -> (domain, title, state) for integration rows + device mapping.
    entry_meta: dict[str, tuple[str, str, str]] = {}
    entry_reasons: dict[str, str] = {}
    for entry in hass.config_entries.async_entries():
        entry_meta[entry.entry_id] = (
            entry.domain,
            entry.title,
            entry.state.name.lower(),
        )
        # Why an entry failed is what lets a failure be told apart from the
        # next one without a shell on the hub. It is free text from the
        # integration, so it goes through the same redaction as the system log.
        if entry.state in _FAILED_ENTRY_STATES and entry.reason:
            entry_reasons[entry.entry_id] = redact(str(entry.reason))
    # Attribute a repair to the integration it AFFECTS, not the one that raised
    # it: HA stores the affected domain in ``issue_domain`` and the creator in
    # ``domain``. Skip issues the user dismissed (active but dismissed_version
    # set) so an ignored repair isn't exported as an active problem — matches
    # the health monitor's handling.
    issue_domains = {
        (i.issue_domain or i.domain)
        for i in issue_reg.issues.values()
        if i.active and i.dismissed_version is None
    }

    # ── Entities (also feeds per-device + per-integration rollups) ──────
    entities: list[RosterEntity] = []
    ent_count_by_entry: dict[str, int] = defaultdict(int)
    ent_count_by_device: dict[str, int] = defaultdict(int)
    unavail_by_device: dict[str, int] = defaultdict(int)
    disabled_by_device: dict[str, int] = defaultdict(int)
    unavailable_total = 0  # enabled, visible entities with no usable state
    disabled_total = 0
    truncated = False
    # A dead node's entities hold the last values it sent, so they would read
    # as available and the device would count no unavailable entity
    # (``radio_liveness``).
    dead_devices = dead_radio_devices(hass, ent_reg)

    for ent in ent_reg.entities.values():
        if ent.config_entry_id:
            ent_count_by_entry[ent.config_entry_id] += 1
        if ent.device_id:
            ent_count_by_device[ent.device_id] += 1

        disabled = ent.disabled_by is not None
        hidden = ent.hidden_by is not None
        state_obj = hass.states.get(ent.entity_id)
        if disabled:
            state_str = "disabled"
            available = False
        elif state_obj is None:
            state_str = "unavailable"
            available = False
        else:
            state_str = state_obj.state
            available = _available(state_str) and ent.device_id not in dead_devices

        # Device-health rollups. "unavailable" means genuinely broken — an
        # ENABLED, visible entity with no usable state. Disabled entities are
        # intentionally off (not broken; counted separately as disabled), and
        # hidden ones aren't user-facing. Without this split a device whose
        # entities are disabled on purpose (e.g. NWS: 12 of 13 disabled) would
        # read as "12 unavailable" / unhealthy when it's actually fine.
        if disabled:
            disabled_total += 1
            if ent.device_id:
                disabled_by_device[ent.device_id] += 1
        elif not available and not hidden:
            unavailable_total += 1
            if ent.device_id:
                unavail_by_device[ent.device_id] += 1

        area = ent.area_id or (
            dev_reg.async_get(ent.device_id).area_id
            if ent.device_id and dev_reg.async_get(ent.device_id)
            else None
        )
        friendly = (
            (state_obj.attributes.get("friendly_name") if state_obj else None)
            or ent.name
            or ent.original_name
            or ent.entity_id
        )
        if len(entities) < INSIGHTS_ROSTER_MAX_ENTITIES:
            row: RosterEntity = {
                "entity_id": ent.entity_id,
                "name": friendly,
                "domain": ent.domain,
                "device_class": ent.device_class or ent.original_device_class or "",
                "area": area_name(area),
                "state": state_str,
                "available": available,
                "last_changed": (state_obj.last_changed.isoformat() if state_obj else None),
                "disabled": disabled,
                "hidden": hidden,
                "device_id": ent.device_id,
            }
            if ent.domain == "update" and state_obj is not None:
                _add_update_versions(row, state_obj.attributes)
            entities.append(row)
        else:
            truncated = True

    # State-only entities: HA entities without a unique_id live in the state
    # machine but have NO entity-registry entry (common for legacy YAML and some
    # custom integrations). Iterating only the registry would silently drop them
    # from the "full-home" roster and its availability totals — merge them in.
    for state_obj in hass.states.async_all():
        if state_obj.entity_id in ent_reg.entities:
            continue  # already emitted from the registry pass above
        attrs = state_obj.attributes
        available = _available(state_obj.state)
        # Registry-less means enabled and user-facing (no disabled/hidden flag),
        # so an unusable state is genuinely broken.
        if not available:
            unavailable_total += 1
        if len(entities) < INSIGHTS_ROSTER_MAX_ENTITIES:
            row = {
                "entity_id": state_obj.entity_id,
                "name": attrs.get("friendly_name") or state_obj.entity_id,
                "domain": state_obj.domain,
                "device_class": attrs.get("device_class") or "",
                "area": "",
                "state": state_obj.state,
                "available": available,
                "last_changed": state_obj.last_changed.isoformat(),
                "disabled": False,
                "hidden": False,
                "device_id": None,
            }
            if state_obj.domain == "update":
                _add_update_versions(row, attrs)
            entities.append(row)
        else:
            truncated = True

    if truncated:
        _LOGGER.warning(
            "Home roster truncated at %d entities (install exceeds the cap)",
            INSIGHTS_ROSTER_MAX_ENTITIES,
        )

    # ── Devices ────────────────────────────────────────────────────────
    devices: list[RosterDevice] = []
    dev_count_by_entry: dict[str, int] = defaultdict(int)
    matter_ids = _matter_ids_by_identifier(hass)
    for dev in device_entries(dev_reg):
        entry_ids = device_config_entry_ids(dev)
        primary_entry = device_primary_config_entry(dev)
        integration = entry_meta.get(primary_entry, ("", "", ""))[0] if primary_entry else ""
        for entry_id in entry_ids:
            dev_count_by_entry[entry_id] += 1
        # Transient only when EVERY associated integration is transient — a real
        # device merged with a BLE integration (shared entry) must not be hidden.
        # Derived from all config entries, not just the primary/arbitrary one, so
        # the flag is deterministic regardless of registry iteration order.
        entry_domains = {entry_meta[e][0] for e in entry_ids if e in entry_meta}
        transient = bool(entry_domains) and entry_domains <= TRANSIENT_INTEGRATIONS
        devices.append(
            {
                "id": dev.id,
                "name": dev.name_by_user or dev.name or "",
                "manufacturer": dev.manufacturer or "",
                "model": dev.model or "",
                "area": area_name(dev.area_id),
                "integration": integration,
                "disabled": dev.disabled_by is not None,
                "entities": ent_count_by_device.get(dev.id, 0),
                "unavailable_entities": unavail_by_device.get(dev.id, 0),
                "disabled_entities": disabled_by_device.get(dev.id, 0),
                "url": _strip_url_credentials(dev.configuration_url or ""),
                "transient": transient,
                "serial_number": dev.serial_number or None,
                "created_at": _registry_created_at(dev.created_at),
                "matter": _device_matter_ids(dev.identifiers, matter_ids),
                "connections": sorted([kind, value] for kind, value in dev.connections),
            }
        )

    # ── Integrations ───────────────────────────────────────────────────
    integrations: list[RosterIntegration] = []
    for entry_id, (domain, title, state) in entry_meta.items():
        integrations.append(
            {
                "domain": domain,
                "name": integration_names.get(domain, ""),
                "title": title,
                "state": state,
                "devices": dev_count_by_entry.get(entry_id, 0),
                "entities": ent_count_by_entry.get(entry_id, 0),
                "has_issue": domain in issue_domains,
                "custom": domain in custom_domains,
                "url": _strip_url_credentials(integration_urls.get(domain, "")),
                "version": integration_versions.get(domain, ""),
                "reason": entry_reasons.get(entry_id, ""),
            }
        )

    # ── Apps (Supervisor add-ons) ──────────────────────────────────────
    # Only present on supervised installs; the raw list is threaded in from the
    # async caller (get_apps_list). Normalize to RosterApp — the Supervisor
    # already reports installed vs latest version + update availability, so
    # consumers get app versions without a separate query.
    roster_apps: list[RosterApp] = []
    for app in apps or []:
        repo = app_repositories.get(str(app.get("repository") or "")) or {}
        roster_apps.append(
            {
                "slug": str(app.get("slug", "")),
                "name": str(app.get("name", "")),
                "version": str(app.get("version") or ""),
                "version_latest": str(app.get("version_latest") or ""),
                "update_available": bool(app.get("update_available", False)),
                "state": str(app.get("state") or ""),
                "url": _strip_url_credentials(str(app.get("url") or "")),
                "repository_name": str(repo.get("name") or ""),
                "repository_url": _repository_url(repo),
                "repository_maintainer": str(repo.get("maintainer") or ""),
            }
        )

    # ── Automations / scripts / scenes ─────────────────────────────────
    automations: list[RosterAutomation] = []
    for st in hass.states.async_all("automation"):
        attrs = st.attributes
        alias = attrs.get("friendly_name") or st.entity_id
        selora = str(attrs.get("id", "")).startswith(AUTOMATION_ID_PREFIX) or str(alias).startswith(
            _SELORA_ALIAS_PREFIX
        )
        automations.append(
            {
                "entity_id": st.entity_id,
                "name": alias,
                "enabled": st.state == "on",
                "selora": selora,
                "last_triggered": _iso_or_none(attrs.get("last_triggered")),
            }
        )

    scripts: list[RosterScript] = []
    for st in hass.states.async_all("script"):
        scripts.append(
            {
                "entity_id": st.entity_id,
                "name": st.attributes.get("friendly_name") or st.entity_id,
                "state": st.state,
                "last_triggered": _iso_or_none(st.attributes.get("last_triggered")),
            }
        )

    scenes: list[RosterScene] = []
    for st in hass.states.async_all("scene"):
        scenes.append(
            {
                "entity_id": st.entity_id,
                "name": st.attributes.get("friendly_name") or st.entity_id,
            }
        )

    roster: HomeRoster = {
        "integrations": integrations,
        "apps": roster_apps,
        "devices": devices,
        "entities": entities,
        "automations": automations,
        "scripts": scripts,
        "scenes": scenes,
        "truncated": truncated,
        "unavailable_total": unavailable_total,
        "disabled_total": disabled_total,
    }
    if repairs is not None:
        roster["repairs"] = [
            _roster_repair(hass, issue, row, failing_domains or set()) for issue, row in repairs
        ]
    return roster
