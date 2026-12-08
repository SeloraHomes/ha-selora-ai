"""Whether this home can install a recipe now, for the Recipes grid.

Each card says "Ready to install" or what is missing before anyone opens
it. The answer comes from the same matcher the wizard uses
(``resolver._entity_satisfies_role``) and the same integration test as
the install (``validator.check_integrations``), so a card never promises
what the wizard then refuses. Only required roles count: an optional
role never blocks an install.

Catalog roles are untrusted data. One that does not parse leaves the
recipe without a readiness answer rather than failing the catalog.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Literal, TypedDict

from ..const import KNOWN_INTEGRATIONS
from .manifest import ManifestError, RoleSpec, _coerce_role
from .resolver import _entity_satisfies_role

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


class ReadinessNeed(TypedDict):
    """One thing the recipe needs: a device role or an integration."""

    kind: Literal["device", "integration"]
    label: str
    count: int
    met: bool


class Readiness(TypedDict):
    ready: bool
    needs: list[ReadinessNeed]


def _role_label(role: RoleSpec) -> str:
    return role.title or role.id.replace("_", " ")


def _loaded_domains(hass: HomeAssistant) -> set[str]:
    loaded = {entry.domain for entry in hass.config_entries.async_entries()}
    return loaded | set(hass.config.components)


def readiness(
    hass: HomeAssistant,
    roles: list[RoleSpec],
    integrations: list[str],
) -> Readiness:
    """What ``roles`` and ``integrations`` need, met or not, unmet first."""
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    ent_reg = er.async_get(hass)
    needs: list[ReadinessNeed] = []
    loaded = _loaded_domains(hass)
    for domain in dict.fromkeys(integrations):
        info = KNOWN_INTEGRATIONS.get(domain)
        needs.append(
            {
                "kind": "integration",
                "label": info.name if info else domain,
                "count": 0,
                "met": domain in loaded,
            }
        )
    for role in roles:
        if role.min_count < 1:
            continue
        count = sum(
            1
            for state in hass.states.async_all(role.kind)
            if _entity_satisfies_role(role, state, ent_reg)
        )
        needs.append(
            {
                "kind": "device",
                "label": _role_label(role),
                "count": count,
                "met": count >= role.min_count,
            }
        )
    needs.sort(key=lambda need: need["met"])
    return {"ready": all(need["met"] for need in needs), "needs": needs}


def catalog_readiness(hass: HomeAssistant, entry: dict[str, Any]) -> Readiness | None:
    """:func:`readiness` for a catalog entry, or None when its roles
    don't parse."""
    try:
        roles = [_coerce_role(raw) for raw in entry.get("roles") or []]
    except (ManifestError, re.error):
        return None
    # Same two forms the manifest takes: a bare domain, or a mapping.
    domains = [
        domain
        for item in entry.get("integrations") or []
        if (
            domain := (
                item.strip()
                if isinstance(item, str)
                else str(item.get("domain") or "").strip()
                if isinstance(item, dict)
                else ""
            )
        )
    ]
    try:
        return readiness(hass, roles, domains)
    except re.error:
        return None
