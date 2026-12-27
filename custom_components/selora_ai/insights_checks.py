"""Deterministic Insights checks — the LLM-free "what to fix / improve" catalog.

Each check is a pure rule over HA state / registries / ``automations.yaml`` that
returns :class:`Finding`s with EXACT ground truth and a TEMPLATED message. No
model is involved, so a finding can never speculate about causation the way the
retired free-form audit did (it read an ``unknown`` sensor as "stuck in identify
mode").

Checks live in the ``CHECKS`` registry so the panel can show the whole
assessment — every check that ran, whether it's clear, and what it found.
``async_run_checks`` returns one :class:`CheckResult` per registered check.

To add a check: write ``_check_<name>(ctx) -> list[Finding]``, add a ``Check``
entry to ``CHECKS``, and cover it with a fixture-home test in
``tests/test_insights_checks.py`` — every deterministic check must be stable.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
import logging
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.components.update import UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.loader import IntegrationNotLoaded, async_get_loaded_integration
from homeassistant.setup import async_get_setup_timings
from homeassistant.util import dt as dt_util

from .automation_utils import (
    _collect_referenced_entity_ids,
    _find_unknown_entity_ids,
    _read_automations_yaml,
    _strip_legacy_selora_prefix,
    suggestion_content_fingerprint,
)
from .const import (
    DOMAIN,
    HEALTH_KIND_BATTERY_LOW,
    HEALTH_KIND_FLAPPING,
    HEALTH_KIND_INTEGRATION_ERROR,
    HEALTH_KIND_SILENT,
    HEALTH_KIND_UNAVAILABLE,
    HEALTH_OFFLINE_REMOVABLE_SECS,
    HEALTH_STANDBY_REPORT_SECS,
)
from .credential_expiry import WARN_BEFORE
from .credential_expiry import predict as predict_credential_expiries
from .device_removal import device_is_removable
from .entity_filter import resolve_ignored_entity_ids
from .frigate.analysis import (
    DETECT_ABOVE_720P,
    DETECT_STREAM_HEAVY,
    DETECT_STREAM_UNREADABLE,
    HIGH_CPU,
    NO_VIDEO,
    SKIPPING_FRAMES,
    STREAM_UNEVEN,
    CameraReports,
)
from .frigate.client import hub_managed_entity_ids
from .health_store import get_health_store
from .helpers import integration_error_detail, integration_error_title, is_auth_failure
from .loop_watchdog import STALL_UNCERTAINTY
from .repairs_manager import (
    async_open_repairs,
    failing_integration_domains,
    repair_entity_ids,
    repair_target_domain,
)
from .system_log_export import attribute_domain, export_logger, redact
from .system_log_export import records as system_log_records

if TYPE_CHECKING:
    from .types import (
        CameraReport,
        CheckResult,
        CredentialRecord,
        Finding,
        LoopStall,
        ScoreBreakdown,
        ScoreContribution,
        ScoreSection,
        TechnicalDetail,
    )

_LOGGER = logging.getLogger(__name__)

_SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
# Cap listed names/entities so a card stays readable and the payload bounded.
_MAX_LISTED = 6

# Deterministic = pure rules over HA state; model = needs the LLM (grounded on
# real data). Surfaced so the checklist can label AI-assisted checks.
KIND_DETERMINISTIC = "deterministic"
KIND_MODEL = "model"


@dataclass(frozen=True)
class _CheckContext:
    """Shared, pre-computed inputs handed to every check (built once per run)."""

    hass: HomeAssistant
    automations: list[dict[str, Any]]  # parsed automations.yaml
    id_to_entity: dict[str, str]  # automation config id -> live entity_id
    excluded: frozenset[str]  # entities muted via the Selora-exclude label
    signals: list[dict[str, Any]]  # active Layer-1 health signals
    cameras: CameraReports  # how Frigate analyses each camera
    # Open repairs with their rendered row; None when they couldn't be read.
    repairs: list[tuple[ir.IssueEntry, dict[str, Any]]] | None
    credentials: dict[str, CredentialRecord]  # each entry's sign-in history
    stalls: list[LoopStall]  # event-loop freezes, oldest first


@dataclass(frozen=True)
class Check:
    """A registered check: what it assesses + how to run it."""

    id: str
    title: str  # user-facing, e.g. "Duplicate automations"
    kind: str
    run: Callable[[_CheckContext], list[Finding]]


CHECKS: list[Check] = [
    # Device health (Layer 1 signals) — the most deterministic checks.
    Check("offline_devices", "Devices offline", KIND_DETERMINISTIC, lambda c: _check_offline(c)),
    Check(
        "standby_media",
        "Media devices off",
        KIND_DETERMINISTIC,
        lambda c: _check_standby_media(c),
    ),
    Check("low_batteries", "Low batteries", KIND_DETERMINISTIC, lambda c: _check_batteries(c)),
    Check(
        "integration_errors",
        "Integration errors",
        KIND_DETERMINISTIC,
        lambda c: _check_integration_errors(c),
    ),
    Check(
        "expiring_credentials",
        "Sign-ins expiring",
        KIND_DETERMINISTIC,
        lambda c: _check_expiring_credentials(c),
    ),
    Check(
        "unresponsive_sensors",
        "Unresponsive sensors",
        KIND_DETERMINISTIC,
        lambda c: _check_unresponsive(c),
    ),
    Check("unstable_devices", "Unstable devices", KIND_DETERMINISTIC, lambda c: _check_unstable(c)),
    Check(
        "loop_stalls",
        "Home Assistant freezes",
        KIND_DETERMINISTIC,
        lambda c: _check_loop_stalls(c),
    ),
    Check("slow_setups", "Slow to start", KIND_DETERMINISTIC, lambda c: _check_slow_setups(c)),
    Check("log_errors", "Errors in the log", KIND_DETERMINISTIC, lambda c: _check_log_errors(c)),
    # Automation & config hygiene.
    Check(
        "duplicate_automations",
        "Duplicate automations",
        KIND_DETERMINISTIC,
        lambda c: _check_duplicate_automations(c),
    ),
    Check(
        "broken_automations",
        "Automations with missing entities",
        KIND_DETERMINISTIC,
        lambda c: _check_broken_automations(c),
    ),
    Check("repairs", "Repairs", KIND_DETERMINISTIC, lambda c: _check_repairs(c)),
    Check(
        "camera_analysis",
        "Camera analysis",
        KIND_DETERMINISTIC,
        lambda c: _check_camera_analysis(c),
    ),
    Check(
        "updates_available",
        "Pending updates",
        KIND_DETERMINISTIC,
        lambda c: _check_updates_available(c),
    ),
]


# check_id → section title, for rolling the score breakdown up per section.
_CHECK_TITLES: dict[str, str] = {c.id: c.title for c in CHECKS}


async def async_run_checks(
    hass: HomeAssistant, cameras: CameraReports | None = None
) -> list[CheckResult]:
    """Run every registered check and return one CheckResult each (in registry
    order), so callers can show the full assessment — not just the findings.

    ``cameras`` is read by the caller, which also exports it; without it the
    camera check has nothing to assess.

    Deterministic checks are pure rules over HA state / registries /
    ``automations.yaml`` — no LLM — so results are stable given the same home.
    """
    excluded = resolve_ignored_entity_ids(hass)

    # automations.yaml is read once off-thread and shared by the automation
    # checks. Best-effort: an unreadable / split config just yields no
    # automation findings.
    path = Path(hass.config.config_dir) / "automations.yaml"
    try:
        automations = await hass.async_add_executor_job(
            partial(_read_automations_yaml, path, tolerant=True)
        )
    except Exception:  # noqa: BLE001 — automation checks are best-effort
        _LOGGER.debug("Could not read automations.yaml for checks", exc_info=True)
        automations = []
    # A hand-edited automations.yaml can contain non-mapping entries (a bare
    # string/number). Drop them here so the automation checks — which call
    # ``auto.get(...)`` — can't raise on one bad line and silently disable
    # duplicate/broken detection for the whole home.
    automations = [a for a in automations if isinstance(a, dict)]

    # Map an automation's config ``id`` to its live entity_id so findings can
    # link the actual automation card.
    id_to_entity = {
        str(st.attributes.get("id")): st.entity_id
        for st in hass.states.async_all("automation")
        if st.attributes.get("id")
    }

    # Active Layer-1 health signals feed the device-health checks.
    store = get_health_store(hass)
    signals = await store.get_active_signals() if store is not None else []
    credentials = await store.get_credentials() if store is not None else {}
    stalls = await store.get_loop_stalls() if store is not None else []

    # Read here because the checks are synchronous and the text needs the
    # integrations' translation catalogs.
    repairs: list[tuple[ir.IssueEntry, dict[str, Any]]] | None
    try:
        repairs = await async_open_repairs(hass)
    except Exception:  # noqa: BLE001 — the repairs check reports it as errored
        _LOGGER.debug("Could not read repairs for checks", exc_info=True)
        repairs = None

    ctx = _CheckContext(
        hass,
        automations,
        id_to_entity,
        excluded,
        signals,
        cameras or CameraReports(None),
        repairs,
        credentials,
        stalls,
    )

    results: list[CheckResult] = []
    for check in CHECKS:
        try:
            findings = check.run(ctx)
        except Exception:  # noqa: BLE001 — one check must not sink the whole run
            _LOGGER.exception("Insights check %s failed", check.id)
            # The check did NOT complete — mark it errored, never "clear".
            # Reporting a crashed check as clear would claim the condition was
            # assessed and healthy (and add no score penalty) when it wasn't.
            results.append(
                {
                    "check_id": check.id,
                    "title": check.title,
                    "kind": check.kind,
                    "status": "error",
                    "findings": [],
                }
            )
            continue
        findings.sort(key=lambda f: _SEVERITY_RANK.get(f.get("severity", "info"), 3))
        results.append(
            {
                "check_id": check.id,
                "title": check.title,
                "kind": check.kind,
                "status": "issues" if findings else "clear",
                "findings": findings,
            }
        )
    return results


def flatten_findings(results: list[CheckResult]) -> list[Finding]:
    """All findings across checks, most-severe first — for the card list."""
    findings = [f for r in results for f in r["findings"]]
    findings.sort(key=lambda f: _SEVERITY_RANK.get(f.get("severity", "info"), 3))
    return findings


# ── Health score ──────────────────────────────────────────────────────
# Deterministic 0-100 roll-up of the findings. Transparent, penalty-based: the
# score is fully explained by the checklist. Two families of penalty:
#
# 1. Per-device outages (offline / unstable / quiet / low-battery) scale with
#    the SHARE of the fleet affected — see ``_FLEET_FRACTION_CHECKS``. A home
#    with 33 of 119 devices down is unhealthy no matter how a "long tail" decay
#    would treat it, and the fraction is what makes the score MOVE as devices
#    recover. Without this the geometric decay below saturated the warning
#    penalty at 5/(1-0.6)=12.5 pts total, pinning any home with a handful of
#    dead devices at ~88 regardless of whether 5 or 50 were offline.
# 2. Everything else (integration errors, duplicate/broken automations, pending
#    updates) keeps a fixed-severity, diminishing-returns roll-up: a lone
#    critical is a fixed hit and a long tail of minor hygiene issues can't tank
#    the score.
_PENALTY = {"critical": 15, "warning": 5, "info": 1}
# Diminishing returns for non-fleet warnings/info: the Nth finding of a severity
# counts ``_PENALTY_DECAY**(N-1)`` of its base, so one more open warning barely
# swings the score. Criticals do NOT diminish — each is independently serious.
_PENALTY_DECAY = 0.6

# Per-device outage checks whose penalty scales with the fleet fraction. All
# emit ``warning`` findings collapsed to one-per-device, so the finding count is
# the affected-device count.
_FLEET_FRACTION_CHECKS = frozenset(
    {"offline_devices", "unresponsive_sensors", "unstable_devices", "low_batteries"}
)
# Checks listed for information only: their findings never move the score. A
# media device that is off or asleep is the home working as intended.
# An expiring sign-in still works: it is a warning, not lost health.
_UNSCORED_CHECKS = frozenset({"standby_media", "expiring_credentials"})
# Relative weight of one affected device inside the fleet fraction, by severity.
_DEVICE_SEVERITY_WEIGHT = {"critical": 3.0, "warning": 1.0, "info": 0.3}
# Max points the fleet fraction can subtract (approached as the whole fleet goes
# down). Penalty follows ``sqrt(fraction)``: steep at low fractions (a few dead
# devices already register) and flattening as the home goes dark — so 33/119
# offline lands a home in the D band and one dead device out of 119 costs ~7.
_MAX_DEVICE_PENALTY = 72.0
# Points one affected device (per unit of severity weight) costs on a small home.
# The sqrt curve is right for a large fleet but punishing for a small one: two
# offline devices out of five cost 72*sqrt(2/5) = 45.5, an F, more than any
# other row can take. So the fleet penalty is
#     min(72*sqrt(f), max(12*weight, 72*f))
# — about 12 points a device while the fleet is small (the sqrt curve takes over
# once weight * fleet >= (72/12)^2 = 36), but never less than the device's plain
# linear share of the 72 points, so a home that has gone wholly dark still loses
# all 72. Offline warning devices alone, fleet of 5: one -> 86 (B), two -> 71
# (C), three -> 57 (F); fleet of 10: 88 (B), 76 (C), 64 (D). Unchanged once
# weight * fleet >= 36, e.g. two devices on 18, or one on 36.
_MAX_POINTS_PER_DEVICE = 12.0


def _decayed_penalty(severities: Iterable[str]) -> float:
    """Fixed-severity roll-up with per-severity geometric diminishing returns.

    Criticals subtract their full weight each; warnings/info decay by
    ``_PENALTY_DECAY`` per additional finding of the same severity.
    """
    seen: dict[str, int] = {}
    penalty = 0.0
    for sev in severities:
        base = _PENALTY.get(sev, _PENALTY["info"])
        if sev == "critical":
            penalty += base
            continue
        n = seen.get(sev, 0)
        penalty += base * (_PENALTY_DECAY**n)
        seen[sev] = n + 1
    return penalty


def score_from_severities(severities: Iterable[str]) -> int:
    """0-100 health score from a flat severity list (fixed-severity roll-up).

    Used where no fleet context is available; :func:`score_from_findings` is the
    fleet-aware entry point used by the audit.
    """
    return max(0, round(100 - _decayed_penalty(severities)))


def _device_weight(sev: str) -> float:
    """Fleet-fraction weight of one affected device at ``sev``."""
    return _DEVICE_SEVERITY_WEIGHT.get(sev, _DEVICE_SEVERITY_WEIGHT["info"])


def _keep_worst_finding(acc: dict[str, Finding], key: str, f: Finding) -> None:
    """Record finding ``f`` under ``key``, keeping the most-severe seen so far so
    a device flagged by several checks collapses to one entry at its worst."""
    sev = f.get("severity", "info")
    prev = acc.get(key)
    if prev is None or _SEVERITY_RANK.get(sev, 3) < _SEVERITY_RANK.get(
        prev.get("severity", "info"), 3
    ):
        acc[key] = f


def _contribution(f: Finding, points: float, family: str) -> ScoreContribution:
    """One row of the score breakdown: how many points a finding subtracted.

    ``points`` is kept at FULL precision — it is summed per check in
    :func:`_roll_up_sections` and rounded only at the end. Rounding each share
    here makes the breakdown diverge from the score: 50 devices splitting a
    72-point fleet penalty round to 1.4 each → a 70-point section, and 2000
    devices round every 0.036 share to 0 → an empty breakdown despite a real
    penalty. A rounded copy is stamped on the finding (``score_points``) for any
    per-finding display; that direct link also lets the UI avoid reverse-matching
    contributions by target (several id-less findings share an empty target).
    """
    f["score_points"] = round(points, 1)
    target = f.get("device_id") or next(iter(f.get("entities") or ()), "") or ""
    return {
        "check_id": f.get("check_id", ""),
        "title": f.get("title") or f.get("check_id", ""),
        "target": target,
        "severity": f.get("severity", "info"),
        "points": points,
        "family": family,  # "fleet" | "other"
    }


def score_breakdown_from_findings(
    findings: Iterable[Finding],
    total_devices: int,
    active_device_ids: Collection[str] | None = None,
) -> ScoreBreakdown:
    """The 0-100 health score PLUS a transparent, per-finding decomposition of
    what pulled it down — so the panel can answer "why this score".

    Two penalty families, mirroring :func:`score_from_findings`:

    - **fleet** — per-device outages (``_FLEET_FRACTION_CHECKS``) subtract a
      penalty scaling with the ``sqrt`` of the share of the fleet affected. That
      share is non-linear, so each affected device's ``points`` is its
      proportional slice of the total fleet penalty (by severity weight).
    - **other** — integration errors, automation hygiene, and updates use the
      fixed-severity diminishing-returns roll-up; each finding's ``points`` is
      the marginal penalty it added in processing order.

    The same three population invariants as :func:`score_from_findings` apply
    (one device counts once at its worst severity; a finding for a device no
    longer in ``active_device_ids`` is scored standalone; registry-less entities
    score off the fraction).
    """
    fleet_devices: dict[str, Finding] = {}  # device_id -> worst-severity finding
    fleet_standalone: dict[str, Finding] = {}  # standalone key -> worst finding
    unkeyed: list[Finding] = []  # fleet findings with no device_id and no entity
    other: list[Finding] = []  # non-fleet findings (+ reclassified standalone)
    for f in findings:
        if f.get("check_id") in _UNSCORED_CHECKS:
            continue
        if f.get("check_id") not in _FLEET_FRACTION_CHECKS:
            other.append(f)
            continue
        device_id = f.get("device_id")
        if device_id:
            if active_device_ids is None or device_id in active_device_ids:
                _keep_worst_finding(fleet_devices, device_id, f)
            else:
                # Device dropped from the active fleet since the scan — it's not
                # in the denominator, so score it as a standalone finding rather
                # than a slice of a fleet it has left.
                _keep_worst_finding(fleet_standalone, f"dev:{device_id}", f)
            continue
        target = next(iter(f.get("entities") or ()), None)
        if target:
            _keep_worst_finding(fleet_standalone, f"ent:{target}", f)
        else:
            unkeyed.append(f)
    # Registry-less standalone entities score outside the fleet fraction (see
    # docstring) — one at its worst severity, via the diminishing-returns tail.
    other.extend(fleet_standalone.values())

    # Fleet penalty: sqrt of the affected share, then split proportionally by
    # each affected device's severity weight so the rows sum to the family total.
    fleet_findings = [*fleet_devices.values(), *unkeyed]
    device_weight = sum(_device_weight(f.get("severity", "info")) for f in fleet_findings)
    # Clamp: the weight can exceed the fleet (severity multipliers), and an
    # unknown/empty registry must never divide by zero.
    fraction = min(1.0, device_weight / max(total_devices, 1))
    device_penalty = min(
        _MAX_DEVICE_PENALTY * math.sqrt(fraction),
        max(_MAX_POINTS_PER_DEVICE * device_weight, _MAX_DEVICE_PENALTY * fraction),
    )
    contributions: list[ScoreContribution] = []
    if device_weight > 0:
        for f in fleet_findings:
            share = device_penalty * _device_weight(f.get("severity", "info")) / device_weight
            contributions.append(_contribution(f, share, "fleet"))

    # Other penalty: replay the diminishing-returns roll-up, attributing each
    # finding the marginal penalty it added (must match ``_decayed_penalty``).
    seen: dict[str, int] = {}
    other_penalty = 0.0
    for f in other:
        sev = f.get("severity", "info")
        base = _PENALTY.get(sev, _PENALTY["info"])
        if sev == "critical":
            inc = float(base)
        else:
            n = seen.get(sev, 0)
            inc = base * (_PENALTY_DECAY**n)
            seen[sev] = n + 1
        other_penalty += inc
        contributions.append(_contribution(f, inc, "other"))

    penalty = device_penalty + other_penalty
    # The combined penalty can exceed the 100 available points (e.g. seven
    # critical integration findings = 105). The score clamps at 0, so scale the
    # *reported* deductions down to the amount actually removed — otherwise the
    # breakdown "explains" a 0 score with >100 points of loss, which can never
    # reconcile. Scale the family totals, the per-finding contributions, and the
    # ``score_points`` stamped on each finding together so they stay consistent.
    if penalty > 100.0:
        scale = 100.0 / penalty
        device_penalty *= scale
        other_penalty *= scale
        for c in contributions:
            c["points"] *= scale  # keep full precision; rounded only for display
        for f in (*fleet_findings, *other):
            pts = f.get("score_points")
            if isinstance(pts, (int, float)):
                f["score_points"] = round(pts * scale, 1)
        penalty = 100.0
    score = max(0, round(100 - penalty))
    # Drop rows with no real impact, then biggest-first. Filter on the precise
    # value so a small-but-nonzero share (e.g. 0.036 across a huge fleet) is kept
    # and still counted in its section total.
    contributions = [c for c in contributions if c["points"] > 0]
    contributions.sort(key=lambda c: c["points"], reverse=True)
    # Roll up on precise values (sections sum then round once), then round the
    # per-finding rows for display — so section totals reconcile with the score.
    sections = _roll_up_sections(contributions)
    for c in contributions:
        c["points"] = round(c["points"], 1)
    return {
        "score": score,
        "device_penalty": round(device_penalty, 1),
        "other_penalty": round(other_penalty, 1),
        "fleet": {
            "affected": len(fleet_findings),
            "size": total_devices,
            "fraction": round(fraction, 3),
        },
        "sections": sections,
        "contributions": contributions,
    }


def _roll_up_sections(contributions: list[ScoreContribution]) -> list[ScoreSection]:
    """Fold per-finding contributions into one row per check section (mirroring
    the checklist), so "Devices offline: -30.3 (14)" replaces 14 identical rows.
    Biggest impact first."""
    by_check: dict[str, ScoreSection] = {}
    for c in contributions:
        check_id = c["check_id"]
        section = by_check.get(check_id)
        if section is None:
            by_check[check_id] = {
                "check_id": check_id,
                "title": _CHECK_TITLES.get(check_id, check_id),
                "points": c["points"],
                "count": 1,
                "family": c["family"],
            }
        else:
            # Accumulate at full precision; the running total is rounded once
            # below so many small shares don't each lose a fraction.
            section["points"] += c["points"]
            section["count"] += 1
    for section in by_check.values():
        section["points"] = round(section["points"], 1)
    return sorted(by_check.values(), key=lambda s: s["points"], reverse=True)


def score_from_findings(
    findings: Iterable[Finding],
    total_devices: int,
    active_device_ids: Collection[str] | None = None,
) -> int:
    """0-100 health score: 100 = nothing flagged. Thin wrapper over
    :func:`score_breakdown_from_findings` (which also explains the number)."""
    return score_breakdown_from_findings(findings, total_devices, active_device_ids)["score"]


def band_for(score: int) -> str:
    """Letter band for a 0-100 score (A best … F worst)."""
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


# ── Device-health checks (Layer 1 signals) ────────────────────────────


def _collapse_signals_by_device(
    ctx: _CheckContext, signals: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Group signals by device (so a Sonos with 5 dead entities is one row),
    resolving a display name. Signals with no device pass through individually.
    Returns dicts: {name, device_id, entities, area, severity}."""
    dev_reg = dr.async_get(ctx.hass)
    by_device: dict[str, dict[str, Any]] = {}
    groups: list[dict[str, Any]] = []
    for sig in signals:
        target = sig.get("target", "")
        if target and target in ctx.excluded:
            continue
        device_id = sig.get("device_id")
        if device_id:
            g = by_device.setdefault(
                device_id,
                {
                    "device_id": device_id,
                    "entities": [],
                    "area": sig.get("area_name", ""),
                    "severity": sig.get("severity", "info"),
                },
            )
            if target:
                g["entities"].append(target)
        else:
            groups.append(
                {
                    "name": _entity_friendly(ctx.hass, target),
                    "device_id": None,
                    "entities": [target] if target else [],
                    "area": sig.get("area_name", ""),
                    "severity": sig.get("severity", "info"),
                }
            )
    for device_id, g in by_device.items():
        dev = dev_reg.async_get(device_id)
        g["name"] = (dev.name_by_user or dev.name if dev else None) or (
            g["entities"][0] if g["entities"] else device_id
        )
        groups.append(g)
    return groups


def _primary_entities(hass: HomeAssistant, entity_ids: list[str]) -> list[str]:
    """Keep only a device's primary entities (``entity_category`` unset) — the
    functional ones (media_player, light, lock). When a device goes offline its
    config/diagnostic entities (bass, crossfade, tv-autoplay…) go unavailable
    too, but listing them is noise: one dead speaker is one problem, shown by
    its media_player. Falls back to all ids when none are primary.
    """
    ent_reg = er.async_get(hass)
    primary = [
        eid
        for eid in entity_ids
        if (entry := ent_reg.async_get(eid)) is not None and entry.entity_category is None
    ]
    return primary or entity_ids


def signal_offline_seconds(sig: dict[str, Any], now_ts: float | None = None) -> int:
    """How long this ``unavailable`` signal's target has been down, in seconds.

    Prefers the monitor's own ``unavailable_seconds`` — it anchors to the
    persisted ``first_seen`` so a restart doesn't reset the clock (see
    ``health_monitor._detect_unavailable``) — and falls back to the signal's
    ``first_seen`` age when a signal predates that evidence. Returns 0 when
    neither is usable, so callers read "not long enough" rather than crashing on
    a partial record.
    """
    evidence = sig.get("evidence") or {}
    secs = evidence.get("unavailable_seconds")
    if isinstance(secs, (int, float)) and secs > 0:
        return int(secs)
    first_seen = sig.get("first_seen")
    if isinstance(first_seen, str):
        with suppress(ValueError):
            age = (now_ts or dt_util.utcnow().timestamp()) - datetime.fromisoformat(
                first_seen
            ).timestamp()
            return int(max(0.0, age))
    return 0


def device_offline_seconds(signals: Iterable[dict[str, Any]], device_id: str) -> int:
    """How long the *whole* device has been unreachable (0 when it isn't).

    Bounded by the newest outage on the device, not the longest: the device only
    went dark when its last still-answering entity dropped, so the most recently
    started outage is when that happened.

    The longest overstates it, and not by a little. A primary entity can sit
    unavailable for weeks while the device works — an EV charger's charging
    sensors with nothing plugged in, a media player's source entity — and the
    monitor suppresses its signal for exactly that reason, until the whole device
    goes down. It then re-raises that signal anchored to the entity's own
    ``last_changed``, weeks back, because a reactivated episode has no prior
    active signal to anchor to. Taking the longest would read that as a
    weeks-long device outage the moment the device actually went down, and
    authorize deleting it minutes into a fault.

    Understating is the safe direction here: it delays an irreversible action
    rather than permitting one early. A newly-registered entity on an
    already-dead device does hold the number down until it too ages past the
    threshold — accepted, and rare, since integrations don't usually add entities
    to a device they can't reach.
    """
    return min(
        (
            signal_offline_seconds(sig)
            for sig in signals
            if sig.get("kind") == HEALTH_KIND_UNAVAILABLE and sig.get("device_id") == device_id
        ),
        default=0,
    )


def _format_offline_duration(secs: int) -> str:
    """Coarse English duration for the finding detail ("9 days", "36 hours")."""
    days = secs // 86400
    if days >= 1:
        return f"{days} day" if days == 1 else f"{days} days"
    hours = max(1, secs // 3600)
    return f"{hours} hour" if hours == 1 else f"{hours} hours"


def _is_standby_signal(sig: dict[str, Any]) -> bool:
    """An ``unavailable`` signal the monitor marked as a media device that is off
    or asleep (see ``health_monitor._is_standby_device``)."""
    return bool((sig.get("evidence") or {}).get("standby"))


def _check_offline(ctx: _CheckContext) -> list[Finding]:
    """Devices whose entities are unavailable (a genuine outage)."""
    sigs = [
        s
        for s in ctx.signals
        if s.get("kind") == HEALTH_KIND_UNAVAILABLE and not _is_standby_signal(s)
    ]
    return _offline_findings(ctx, sigs, standby=False)


def _check_standby_media(ctx: _CheckContext) -> list[Finding]:
    """Media devices (TVs, speakers) that have been off or asleep a whole day.

    Not an outage, so the finding is info, unscored and never announced. It is
    still listed, because an always-on speaker or amplifier that dropped off the
    network looks exactly like this, and still offers deletion once the device
    has been gone ``HEALTH_OFFLINE_REMOVABLE_SECS``.
    """
    sigs = [
        s for s in ctx.signals if s.get("kind") == HEALTH_KIND_UNAVAILABLE and _is_standby_signal(s)
    ]
    return [
        f
        for f in _offline_findings(ctx, sigs, standby=True)
        if f.get("offline_seconds", 0) >= HEALTH_STANDBY_REPORT_SECS
    ]


def _offline_findings(
    ctx: _CheckContext, sigs: list[dict[str, Any]], *, standby: bool
) -> list[Finding]:
    """One finding per unavailable device, for :func:`_check_offline` and
    :func:`_check_standby_media`. ``sigs`` holds only ``unavailable`` signals."""
    findings: list[Finding] = []
    now_ts = dt_util.utcnow().timestamp()
    ages = {s.get("target", ""): signal_offline_seconds(s, now_ts) for s in sigs}
    failing = _failing_entries(ctx)
    for g in _collapse_signals_by_device(ctx, sigs):
        # Down because its integration failed: the integration's card names
        # it, and "check its power" would send the owner to the wrong place.
        if _failed_integration_of(ctx, g, failing):
            continue
        area = f" ({g['area']})" if g["area"] else ""
        node_dead = _node_dead(sigs, g)
        # Same rule as the delete endpoint — the card must not claim a longer
        # outage than the one that would authorize the deletion it offers.
        if g["device_id"]:
            offline_secs = device_offline_seconds(sigs, g["device_id"])
        else:
            # No device to be wholly down; the entity's own outage is the outage.
            offline_secs = max((ages.get(eid, 0) for eid in g["entities"]), default=0)
        if standby:
            detail = (
                f"{g['name']}{area} is off or asleep. If it should stay on, "
                "check its power and network connection."
            )
        elif node_dead:
            # Its readings still look live, so "unavailable" would read as wrong.
            detail = (
                f"{g['name']}{area} has stopped answering its radio network — Home "
                "Assistant still shows the last values it sent. Check that it has power."
            )
        else:
            detail = (
                f"{g['name']}{area} is unavailable — check its power, battery, "
                "or network/hub connection."
            )
        # Long-gone device: say how long, and offer deletion. The duration is
        # what justifies the delete button, so the card has to state it. Never
        # for a dead node: Z-Wave refuses to delete a device whose node is still
        # in the controller, so the button could only fail.
        removable = (
            offline_secs >= HEALTH_OFFLINE_REMOVABLE_SECS
            and bool(g["device_id"])
            and not node_dead
            and device_is_removable(ctx.hass, g["device_id"])
        )
        if standby:
            detail += f" It's been off for {_format_offline_duration(offline_secs)}."
        elif offline_secs >= HEALTH_OFFLINE_REMOVABLE_SECS:
            detail += f" It's been offline for {_format_offline_duration(offline_secs)}."
            if node_dead:
                detail += " If it's gone for good, remove it from Z-Wave with Remove failed node."
        finding: Finding = {
            "check_id": "standby_media" if standby else "offline_devices",
            "severity": "info" if standby else (g["severity"] or "warning"),
            "category": "issue",
            "title": f"{g['name']} is off" if standby else f"{g['name']} is offline",
            "detail": detail,
            "entities": _primary_entities(ctx.hass, g["entities"])[:_MAX_LISTED],
            "action": "Check the device",
            "device_id": g["device_id"],
            "offline_seconds": offline_secs,
        }
        if removable:
            finding["removable"] = True
            # The delete confirmation names the device; the title is a templated
            # sentence, so carry the bare name rather than have the panel slice
            # " is offline" back off it.
            finding["device_name"] = g["name"]
        findings.append(finding)
    return findings


def _node_dead(sigs: list[dict[str, Any]], group: dict[str, Any]) -> bool:
    """True when the group's outage comes from its radio network reporting the
    node dead (``radio_liveness``) rather than from unavailable entities."""
    targets = set(group["entities"])
    return any(
        (s.get("evidence") or {}).get("node_dead") for s in sigs if s.get("target") in targets
    )


def _check_batteries(ctx: _CheckContext) -> list[Finding]:
    """Devices reporting a low battery. "Recharge" when the health monitor
    judged the battery rechargeable; otherwise "replace" — and still "or
    recharge", since a device it can't judge may be rechargeable too."""
    findings: list[Finding] = []
    sigs = [s for s in ctx.signals if s.get("kind") == HEALTH_KIND_BATTERY_LOW]
    rechargeable = {s.get("target") for s in sigs if (s.get("evidence") or {}).get("rechargeable")}
    for g in _collapse_signals_by_device(ctx, sigs):
        area = f" ({g['area']})" if g["area"] else ""
        if g["entities"] and all(e in rechargeable for e in g["entities"]):
            title = f"Recharge battery: {g['name']}"
            detail = (
                f"{g['name']}{area} battery is low — charge it soon to avoid a gap in coverage."
            )
            action = "Recharge the battery"
        else:
            title = f"Replace battery: {g['name']}"
            detail = (
                f"{g['name']}{area} battery is low — replace or recharge it soon "
                "to avoid a gap in coverage."
            )
            action = "Replace or recharge the battery"
        findings.append(
            {
                "check_id": "low_batteries",
                "severity": g["severity"] or "warning",
                "category": "fix",
                "title": title,
                "detail": detail,
                "entities": g["entities"][:_MAX_LISTED],
                "action": action,
                "device_id": g["device_id"],
            }
        )
    return findings


class CameraCheckError(Exception):
    """Frigate could not be read, so the cameras were not assessed."""


def _size(width: int | None, height: int | None) -> str:
    return f"{width}×{height}"


def _camera_sentences(report: CameraReport) -> dict[str, tuple[str, str]]:
    """Each issue's card title and its sentence of the detail."""
    name = report["name"]
    detect = report["detect"]
    source = next((s for s in report["streams"] if "detect" in s["roles"]), None)
    stats = report["stats"]
    analysed = _size(detect["width"], detect["height"])
    decoded = _size(source["width"], source["height"]) if source else ""
    return {
        DETECT_STREAM_UNREADABLE: (
            f"{name}'s analysis stream does not answer",
            "Selora Vision gets no picture from the stream it analyses for this "
            "camera. Check the camera is on the network and its stream is enabled.",
        ),
        NO_VIDEO: (
            f"{name} sends no video",
            "Selora Vision has received no frames from this camera for over 10 minutes.",
        ),
        SKIPPING_FRAMES: (
            f"{name} is falling behind",
            "Selora Vision is dropping "
            + (
                f"{skipped:g} frames a second"
                if (skipped := stats.get("skipped_fps")) is not None
                else "frames"
            )
            + " because the hub cannot keep up, so detections arrive late or are missed.",
        ),
        STREAM_UNEVEN: (
            f"{name}'s stream arrives unevenly",
            "Selora Vision is dropping "
            + (
                f"{skipped:g} frames a second"
                if (skipped := stats.get("skipped_fps")) is not None
                else "frames"
            )
            + ", and the hub is not the cause: the camera sends them in bursts, "
            "usually from a weak Wi-Fi signal or a high bitrate. Detections arrive "
            "late or are missed.",
        ),
        DETECT_ABOVE_720P: (
            f"{name} is analysed at {analysed}",
            f"Selora Vision analyses this camera at {analysed}, which takes much of "
            "the hub's power. 720p is enough to detect people and faces.",
        ),
        DETECT_STREAM_HEAVY: (
            f"{name} is analysed from a {decoded} stream",
            f"The stream analysed for this camera is {decoded}, and the hub decodes "
            "every frame of it in full. "
            + (
                # One stream for both: Frigate reads no substream to lower.
                "Selora Vision reads only the camera's main stream: analyse its "
                "substream instead, at 720p."
                if source and "record" in source["roles"]
                else "Lower the camera's substream to 720p in its own settings."
            ),
        ),
        HIGH_CPU: (
            f"{name} keeps the hub busy",
            "Analysing this camera has used "
            + (
                f"{cpu:.0f}% of a processor core"
                if (cpu := stats.get("detect_cpu")) is not None
                else "much of a processor core"
            )
            + " for over 10 minutes, usually from constant motion in "
            "view (trees, a street). A motion mask over those areas brings it down.",
        ),
    }


def _check_camera_analysis(ctx: _CheckContext) -> list[Finding]:
    """Frigate cameras analysed in a way that costs the hub, or not at all."""
    if ctx.cameras.error is not None:
        raise CameraCheckError(ctx.cameras.error)
    findings: list[Finding] = []
    for report in ctx.cameras.reports or []:
        if not report["issues"] or (
            report["entity_id"] is not None and report["entity_id"] in ctx.excluded
        ):
            continue
        sentences = _camera_sentences(report)
        title = sentences[report["issues"][0]][0]
        # Nothing in Selora Vision is set up wrong: the camera's network is.
        uneven = report["issues"] == [STREAM_UNEVEN]
        finding: Finding = {
            "check_id": "camera_analysis",
            "severity": "info" if uneven else "warning",
            "category": "fix",
            "title": title,
            "detail": " ".join(sentences[issue][1] for issue in report["issues"]),
            "entities": [report["entity_id"]] if report["entity_id"] else [],
            "action": "Check the camera's Wi-Fi signal and bitrate"
            if uneven
            else "Check the camera's Selora Vision settings",
        }
        if report["device_id"]:
            finding["device_id"] = report["device_id"]
        findings.append(finding)
    return findings


def _failing_entries(ctx: _CheckContext) -> dict[str, str]:
    """Config entry id → domain, for every entry an integration-error signal
    names (failed setup, or a login HA asked to redo)."""
    failing: dict[str, str] = {}
    for sig in ctx.signals:
        if sig.get("kind") != HEALTH_KIND_INTEGRATION_ERROR:
            continue
        for entry_id in (sig.get("evidence") or {}).get("entry_ids") or []:
            failing[entry_id] = sig.get("target", "")
    return failing


def _failed_integration_of(
    ctx: _CheckContext, group: dict[str, Any], failing: dict[str, str]
) -> str | None:
    """The failing integration that alone holds an offline group's device, if
    any. A device shared with a working integration is still its own problem."""
    if not failing:
        return None
    if group["device_id"]:
        dev = dr.async_get(ctx.hass).async_get(group["device_id"])
        entry_ids = set(dev.config_entries) if dev else set()
    else:
        ent_reg = er.async_get(ctx.hass)
        entry_ids = {
            entry.config_entry_id
            for eid in group["entities"]
            if (entry := ent_reg.async_get(eid)) is not None and entry.config_entry_id
        }
    if not entry_ids or not entry_ids <= failing.keys():
        return None
    return failing[min(entry_ids)]


def _check_expiring_credentials(ctx: _CheckContext) -> list[Finding]:
    """Working integrations whose sign-in is due to expire soon.

    The date is the token's own (a JWT ``exp``) or an estimate from how long
    the entry's sign-in lasted before (``credential_expiry``). Once it has
    expired, the integration errors check reports it instead.
    """
    now = dt_util.utcnow()
    findings: list[Finding] = []
    for exp in predict_credential_expiries(ctx.hass, ctx.credentials, now):
        if now < exp.warn_from():
            continue
        # An estimate that has passed with the sign-in still working was
        # early; stop warning after a grace period rather than forever.
        if exp.lifetime is not None and now > exp.expires_at + WARN_BEFORE:
            continue
        local = dt_util.as_local(exp.expires_at)
        day = f"{local:%b} {local.day}"
        days = max(0, math.ceil((exp.expires_at - now).total_seconds() / 86400))
        when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
        if exp.exact:
            detail = f"{exp.title}'s sign-in expires on {day} ({when})."
        elif now >= exp.expires_at:
            detail = f"{exp.title}'s sign-in is likely to expire any day now."
        else:
            detail = (
                f"{exp.title}'s sign-in is likely to expire around {day} ({when}), "
                "judging by how long it lasted before."
            )
        findings.append(
            {
                "check_id": "expiring_credentials",
                "severity": "warning",
                "category": "fix",
                "title": f"{exp.title} needs you to sign in again soon",
                "detail": f"{detail} Sign in again before then so its devices keep working.",
                "entities": [],
                "action": "Sign in again",
                "link": f"/config/integrations/integration/{exp.domain}"
                f"#config_entry={exp.entry_id}",
                "link_label": "Open in Settings",
                "ask_ai": False,
            }
        )
    return findings


def _integration_error_action(evidence: dict[str, Any]) -> str:
    """What the integration error card asks the owner to do; its detail
    (``integration_error_detail``) explains why, in the same order."""
    if evidence.get("restart_required"):
        return "Restart Home Assistant"
    if evidence.get("migration_failed"):
        return "Update the integration, or remove and add it back"
    if is_auth_failure(evidence):
        return "Sign in again in Settings → Devices & Services"
    return "Open Settings → Devices & Services"


def _check_integration_errors(ctx: _CheckContext) -> list[Finding]:
    """Integrations in an error/retry state or with an active repair issue."""
    findings: list[Finding] = []
    failing = _failing_entries(ctx)
    # Devices down only because their integration failed — standby or not,
    # since a dead integration makes a TV look asleep too.
    down: dict[str, list[dict[str, Any]]] = {}
    unavailable = [s for s in ctx.signals if s.get("kind") == HEALTH_KIND_UNAVAILABLE]
    for g in _collapse_signals_by_device(ctx, unavailable):
        if domain := _failed_integration_of(ctx, g, failing):
            down.setdefault(domain, []).append(g)
    for sig in ctx.signals:
        if sig.get("kind") != HEALTH_KIND_INTEGRATION_ERROR:
            continue
        domain = sig.get("target", "")
        evidence = sig.get("evidence") or {}
        groups = sorted(down.get(domain, []), key=lambda g: g["name"].casefold())
        # Lead with the concrete failure HA recorded (connection error, repair
        # issue text) so the card — and the exported insight — say WHAT went
        # wrong. Shared with the primary insight renderer so both surfaces agree.
        detail = integration_error_detail(domain, evidence, [g["name"] for g in groups])
        repairs = [
            (issue, row)
            for issue, row in ctx.repairs or []
            if repair_target_domain(issue) == domain
        ]
        # The repair the monitor read the failure from is already the lead;
        # the others are named so the Repairs page and this card agree.
        others = [
            row["title"]
            for issue, row in repairs
            if not (
                evidence.get("source") == "repair_issue"
                and evidence.get("issue_id") == issue.issue_id
            )
        ]
        if others:
            detail += f" Home Assistant also lists it under Repairs: {_join(others)}."
        finding: Finding = {
            "check_id": "integration_errors",
            "severity": sig.get("severity", "critical"),
            "category": "issue",
            "title": integration_error_title(domain, evidence),
            "detail": detail,
            "entities": [eid for g in groups for eid in _primary_entities(ctx.hass, g["entities"])][
                :_MAX_LISTED
            ],
            "action": _integration_error_action(evidence),
            "link": f"/config/integrations/integration/{domain}",
            "link_label": "Open in Settings",
        }
        if repairs:
            finding["repairs"] = [
                {"domain": issue.domain, "issue_id": issue.issue_id} for issue, _row in repairs
            ]
        findings.append(finding)
    return findings


# Freezes are judged over this window, so a card clears a day after the last.
LOOP_STALL_WINDOW = timedelta(hours=24)
# One freeze this long is worth a card on its own; shorter ones need company.
_LOOP_STALL_LONG_SECS = 5.0
_LOOP_STALL_REPEATS = 3
# Long enough to drop remote access and the app's connection.
_LOOP_STALL_CRITICAL_SECS = 10.0


def _integration_name(hass: HomeAssistant, domain: str) -> str:
    with suppress(IntegrationNotLoaded):
        return async_get_loaded_integration(hass, domain).name
    return domain


def _stall_counts(stalls: list[LoopStall]) -> str:
    longest = max(s.get("seconds", 0.0) for s in stalls)
    times = "once" if len(stalls) == 1 else f"{len(stalls)} times"
    return f"{times} in the last 24 hours, for up to {longest:.0f} seconds"


def _check_loop_stalls(ctx: _CheckContext) -> list[Finding]:
    """Integrations that froze Home Assistant's event loop (``loop_watchdog``).

    One card per integration named by the stack samples. Freezes nobody could
    be named for (the first one, before sampling starts) get a card of their
    own only while no integration has one."""
    since = dt_util.utcnow() - LOOP_STALL_WINDOW
    by_domain: dict[str | None, list[LoopStall]] = defaultdict(list)
    for stall in ctx.stalls:
        at = dt_util.parse_datetime(stall.get("at", ""))
        if at is not None and at >= since:
            by_domain[stall.get("domain")].append(stall)
    effect = (
        "While it is frozen, the app, dashboards, automations, voice and remote "
        "access stop responding."
    )
    findings: list[Finding] = []
    for domain, stalls in sorted(by_domain.items(), key=lambda kv: kv[0] or ""):
        if domain is None or not _stalls_matter(stalls):
            continue
        name = _integration_name(ctx.hass, domain)
        custom = any(s.get("custom") for s in stalls)
        advice = (
            "It is a custom integration: check for an update, report it to its author, "
            "or uninstall it if you can do without it."
            if custom
            else "Check for an update, or disable it until it is fixed."
        )
        findings.append(
            {
                "check_id": "loop_stalls",
                "severity": _stall_severity(stalls),
                "category": "issue",
                "title": f"{name} is freezing Home Assistant",
                "detail": f"{name} froze Home Assistant {_stall_counts(stalls)}. {effect} {advice}",
                "entities": [],
                "action": f"Update, reconfigure or disable {name}",
                "link": f"/config/integrations/integration/{domain}",
                "link_label": "Open in Settings",
                "technical": _stall_technical(domain, custom, stalls),
            }
        )
    unnamed = by_domain.get(None, [])
    if not findings and _stalls_matter(unnamed):
        findings.append(
            {
                "check_id": "loop_stalls",
                "severity": _stall_severity(unnamed),
                "category": "issue",
                "title": "Home Assistant keeps freezing",
                "detail": f"Home Assistant froze {_stall_counts(unnamed)}. {effect} "
                "Selora is watching for the next one to find which integration causes it.",
                "entities": [],
                "action": None,
                "ask_ai": False,
                "technical": _stall_technical(None, False, unnamed),
            }
        )
    return findings


def _stall_technical(
    domain: str | None, custom: bool, stalls: list[LoopStall]
) -> list[TechnicalDetail]:
    """What a developer needs to find the blocking call: the integration, the
    frame its code was in, and the call that was waiting."""
    rows: list[TechnicalDetail] = []
    if domain:
        kind = "custom integration" if custom else "built-in integration"
        rows.append({"label": "Integration", "value": f"{domain} ({kind})", "code": True})
    wheres = Counter(s["where"] for s in stalls if s.get("where"))
    if wheres:
        rows.append({"label": "Code running", "value": wheres.most_common(1)[0][0], "code": True})
    blocked = Counter(s["blocked_in"] for s in stalls if s.get("blocked_in"))
    if blocked and (waiting := blocked.most_common(1)[0][0]) not in wheres:
        rows.append({"label": "Waiting in", "value": waiting, "code": True})
    longest = max(s.get("seconds", 0.0) for s in stalls)
    rows.append({"label": "Freezes in 24 h", "value": f"{len(stalls)}, longest {longest:.1f} s"})
    rows.append({"label": "Last freeze", "value": stalls[-1].get("at", ""), "time": True})
    return rows


# Home Assistant itself warns about a setup past 10 s; a card needs a delay the
# owner would notice on every restart.
_SLOW_SETUP_SECS = 30.0
# Two minutes of a restart spent on one integration, near the 5 minutes after
# which Home Assistant stops waiting for it.
_VERY_SLOW_SETUP_SECS = 120.0


def _check_slow_setups(ctx: _CheckContext) -> list[Finding]:
    """Integrations that took long to start at the last restart.

    The times are the ones Home Assistant's own Health dialog shows: measured
    once while it boots, with the time spent waiting on other integrations
    taken out (on cores before 2026.12, waits are included), and kept until
    the next restart. Home Assistant isn't started until every integration has
    finished, so a slow one can hold up every restart. Integrations start in
    parallel, so its time is not what it adds to the restart.

    Only integrations set up from a config entry: they are the ones an owner
    added and can update, reconfigure or remove. One that failed to start has
    an integration error card, which says more.
    """
    timings = async_get_setup_timings(ctx.hass)
    failing = failing_integration_domains(ctx.signals)
    domains = {
        entry.domain
        for entry in ctx.hass.config_entries.async_entries()
        if entry.domain != DOMAIN and not entry.disabled_by
    }
    findings: list[Finding] = []
    for domain in sorted(domains - failing):
        seconds = timings.get(domain)
        if seconds is None or seconds < _SLOW_SETUP_SECS:
            continue
        name = _integration_name(ctx.hass, domain)
        custom = _is_custom_integration(ctx.hass, domain)
        advice = (
            "It is a custom integration: check for an update, or report it to its author."
            if custom
            else "It is usually waiting on a device or online service that answers slowly: "
            "check that it is reachable, and look for an update."
        )
        findings.append(
            {
                "check_id": "slow_setups",
                "severity": "warning" if seconds >= _VERY_SLOW_SETUP_SECS else "info",
                "category": "improvement",
                "title": f"{name} is slow to start",
                "detail": f"{name} took {seconds:.0f} seconds to start when Home Assistant last "
                "restarted. Home Assistant isn't fully started until it finishes, so it can "
                f"hold up every restart. {advice}",
                "entities": [],
                "action": f"Update or reconfigure {name}",
                "link": f"/config/integrations/integration/{domain}",
                "link_label": "Open in Settings",
                "technical": [
                    {
                        "label": "Integration",
                        "value": f"{domain} ({'custom' if custom else 'built-in'} integration)",
                        "code": True,
                    },
                    {"label": "Start time", "value": f"{seconds:.1f} s"},
                ],
            }
        )
    return findings


def _is_custom_integration(hass: HomeAssistant, domain: str) -> bool:
    with suppress(IntegrationNotLoaded):
        return not async_get_loaded_integration(hass, domain).is_built_in
    return False


# An integration's errors are worth a card once they repeat and are still
# happening: one error at boot, or a burst last week, is not.
_LOG_ERRORS_MIN = 10
_LOG_ERRORS_WINDOW = timedelta(hours=24)
# Errors at this rate are usually a reconnect loop, which also loads the hub.
_LOG_ERRORS_FREQUENT = 100
_LOG_ERROR_LEVELS = frozenset({"ERROR", "CRITICAL"})


def _check_log_errors(ctx: _CheckContext) -> list[Finding]:
    """Integrations that keep logging errors, from Home Assistant's own
    ``system_log`` (Settings → System → Logs), as its Health dialog counts them.

    Errors only: warnings are mostly deprecations and slow updates. Third-party
    libraries are attributed through the manifests' ``loggers``, as in the
    export. Only integrations the owner added, since the card sends them to
    its settings; one that is failing has an integration error card, and its
    errors are that failure. Advice, never pushed: the log holds what happened
    since Home Assistant started, with no way to tell a fixed fault from one
    still breaking something.
    """
    raw = system_log_records(ctx.hass)
    if not raw:
        return []
    domains = {
        entry.domain
        for entry in ctx.hass.config_entries.async_entries()
        if entry.domain != DOMAIN and not entry.disabled_by
    } - failing_integration_domains(ctx.signals)
    loggers = _integration_loggers(ctx.hass)
    by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in raw:
        if str(record.get("level") or "").upper() not in _LOG_ERROR_LEVELS:
            continue
        domain = attribute_domain(str(record.get("name") or ""), loggers)
        if domain in domains:
            by_domain[domain].append(record)
    since = (dt_util.utcnow() - _LOG_ERRORS_WINDOW).timestamp()
    findings: list[Finding] = []
    for domain, entries in sorted(by_domain.items()):
        count = sum(_record_count(r) for r in entries)
        last = max(_record_time(r) for r in entries)
        if count < _LOG_ERRORS_MIN or last < since:
            continue
        name = _integration_name(ctx.hass, domain)
        top = max(entries, key=_record_count)
        ago = _format_ago(int(dt_util.utcnow().timestamp() - last))
        findings.append(
            {
                "check_id": "log_errors",
                "severity": "warning" if count >= _LOG_ERRORS_FREQUENT else "info",
                "category": "improvement",
                "title": f"{name} keeps logging errors",
                "detail": f"{name} has logged {count} errors since Home Assistant started, "
                f"the latest {ago}. Something it does keeps failing, often a device or "
                "service it can't reach; it may be working only in part.",
                "entities": [],
                "action": f"Look at {name}'s errors in Settings → System → Logs",
                "link": "/config/logs",
                "link_label": "Open in Settings",
                "technical": _log_technical(domain, top, count, last, loggers),
            }
        )
    return findings


def _integration_loggers(hass: HomeAssistant) -> dict[str, list[str]]:
    """Each loaded integration's manifest ``loggers``."""
    loggers: dict[str, list[str]] = {}
    for domain in {c for c in hass.config.components if "." not in c}:
        with suppress(IntegrationNotLoaded):
            if found := async_get_loaded_integration(hass, domain).loggers:
                loggers[domain] = list(found)
    return loggers


def _record_count(record: dict[str, Any]) -> int:
    count = record.get("count")
    return count if isinstance(count, int) else 1


def _record_time(record: dict[str, Any]) -> float:
    at = record.get("timestamp")
    return float(at) if isinstance(at, (int, float)) else 0.0


def _format_ago(secs: int) -> str:
    """Coarse English "… ago" for a time within the last day."""
    if secs < 120:
        return "just now"
    if secs < 3600:
        return f"{secs // 60} minutes ago"
    hours = secs // 3600
    return "an hour ago" if hours == 1 else f"{hours} hours ago"


def _log_technical(
    domain: str,
    top: dict[str, Any],
    count: int,
    last: float,
    loggers: dict[str, list[str]],
) -> list[TechnicalDetail]:
    """The most repeated error, redacted as the export sends it: the card's
    technical details go to the AI with Ask."""
    rows: list[TechnicalDetail] = [{"label": "Integration", "value": domain, "code": True}]
    messages = [m for m in (redact(str(m)) for m in top.get("message") or []) if m]
    if messages:
        rows.append({"label": "Most repeated", "value": messages[0], "code": True})
    if logger := top.get("name"):
        # Logger names can carry a host or a device id, like the messages.
        rows.append({"label": "Logger", "value": export_logger(str(logger), loggers), "code": True})
    rows.append({"label": "Errors since start", "value": str(count)})
    rows.append(
        {
            "label": "Last error",
            "value": datetime.fromtimestamp(last, dt_util.UTC).isoformat(),
            "time": True,
        }
    )
    return rows


def _could_last(stall: LoopStall, secs: float) -> bool:
    """A recorded duration is within ``STALL_UNCERTAINTY`` of the real one, so
    a 10 s freeze recorded as 9.8 s still counts as 10 s."""
    return stall.get("seconds", 0.0) + STALL_UNCERTAINTY >= secs


def _stalls_matter(stalls: list[LoopStall]) -> bool:
    return any(_could_last(s, _LOOP_STALL_LONG_SECS) for s in stalls) or (
        sum(_could_last(s, 1.0) for s in stalls) >= _LOOP_STALL_REPEATS
    )


def _stall_severity(stalls: list[LoopStall]) -> str:
    critical = any(_could_last(s, _LOOP_STALL_CRITICAL_SECS) for s in stalls)
    return "critical" if critical else "warning"


def _check_unresponsive(ctx: _CheckContext) -> list[Finding]:
    """Entities whose update cadence has lapsed (available but gone quiet)."""
    findings: list[Finding] = []
    sigs = [s for s in ctx.signals if s.get("kind") == HEALTH_KIND_SILENT]
    for g in _collapse_signals_by_device(ctx, sigs):
        area = f" ({g['area']})" if g["area"] else ""
        findings.append(
            {
                "check_id": "unresponsive_sensors",
                "severity": g["severity"] or "warning",
                "category": "issue",
                "title": f"{g['name']} has gone quiet",
                "detail": (
                    f"{g['name']}{area} hasn't reported in far longer than its usual "
                    "interval — it may be stuck or losing connection."
                ),
                "entities": g["entities"][:_MAX_LISTED],
                "action": "Check the device",
                "device_id": g["device_id"],
            }
        )
    return findings


def _check_unstable(ctx: _CheckContext) -> list[Finding]:
    """Devices flapping between available and unavailable (weak signal / range)."""
    findings: list[Finding] = []
    sigs = [s for s in ctx.signals if s.get("kind") == HEALTH_KIND_FLAPPING]
    for g in _collapse_signals_by_device(ctx, sigs):
        area = f" ({g['area']})" if g["area"] else ""
        findings.append(
            {
                "check_id": "unstable_devices",
                "severity": g["severity"] or "warning",
                "category": "issue",
                "title": f"{g['name']} is unstable",
                "detail": (
                    f"{g['name']}{area} keeps dropping in and out — usually a weak "
                    "signal or range issue rather than a dead device."
                ),
                "entities": g["entities"][:_MAX_LISTED],
                "action": "Improve signal/range or move the device",
                "device_id": g["device_id"],
            }
        )
    return findings


def _entity_friendly(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id) if entity_id else None
    return (state.attributes.get("friendly_name") if state else None) or entity_id or "device"


# ── Checks ────────────────────────────────────────────────────────────


def _check_duplicate_automations(ctx: _CheckContext) -> list[Finding]:
    """Likely-duplicate automations, by two deterministic signals:

    1. Same friendly name (read off the state machine — the strongest
       real-world signal and reliable even without automations.yaml).
    2. Identical trigger+condition+action fingerprint (byte-identical copies
       that may carry different names).

    Both are flagged as *possible* duplicates for the user to review. Semantic
    near-duplicates (same intent, different wording) need the model — that's a
    separate model-backed check.
    """
    excluded = ctx.excluded
    findings: list[Finding] = []
    reported: set[str] = set()  # casefolded names already in a finding

    def _emit(entries: list[tuple[str, str | None]], reason: str) -> None:
        # Keep id-less YAML entries (eid=None) so differently-named,
        # byte-identical manual automations still count as duplicates; only drop
        # entries explicitly muted via the exclude label.
        kept = [(name, eid) for (name, eid) in entries if not (eid and eid in excluded)]
        if len(kept) < 2:
            return
        # Dedup by name (the one key common to the state-machine and YAML passes)
        # so the same set isn't reported twice; id-less entries have no eid to
        # key on. Skip only when every member is already in a finding.
        name_keys = {name.casefold() for name, _ in kept}
        if name_keys <= reported:
            return
        reported.update(name_keys)
        ids = [eid for _, eid in kept if eid]  # only the resolvable entity links
        names = [name for name, _ in kept]
        findings.append(
            {
                "check_id": "duplicate_automations",
                "severity": "warning",
                "category": "fix",
                "title": f"Possible duplicate automations: {names[0]}",
                "detail": (
                    f"{len(kept)} automations {reason} ({_join(names)}). "
                    "Review them and delete the extras."
                ),
                "entities": ids[:_MAX_LISTED],
                "action": "Review and delete the duplicates",
            }
        )

    # 1) Same friendly name (off the state machine).
    by_name: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    for st in ctx.hass.states.async_all("automation"):
        name = _strip_legacy_selora_prefix(str(st.attributes.get("friendly_name") or "")).strip()
        if name:
            by_name[name.casefold()].append((name, st.entity_id))
    for entries in by_name.values():
        if len(entries) >= 2:
            _emit(entries, "share the same name")

    # 2) Identical trigger+condition+action fingerprint (from automations.yaml).
    by_fp: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
    for auto in ctx.automations:
        try:
            fp = suggestion_content_fingerprint(auto)
        except (TypeError, ValueError):
            continue
        by_fp[fp].append((_automation_name(auto), ctx.id_to_entity.get(str(auto.get("id")))))
    for entries in by_fp.values():
        if len(entries) >= 2:
            _emit(entries, "have identical triggers and actions")

    return findings


def _check_broken_automations(ctx: _CheckContext) -> list[Finding]:
    """Automations referencing entity_ids that no longer exist (neither a live
    state nor a registry entry) — they can silently fail."""
    findings: list[Finding] = []
    for auto in ctx.automations:
        entity_id = ctx.id_to_entity.get(str(auto.get("id")))
        if entity_id and entity_id in ctx.excluded:
            continue
        refs = _collect_referenced_entity_ids(auto)
        if not refs:
            continue
        missing = _find_unknown_entity_ids(ctx.hass, refs)
        if not missing:
            continue
        name = _automation_name(auto)
        noun = "entity" if len(missing) == 1 else "entities"
        findings.append(
            {
                "check_id": "broken_automations",
                "severity": "warning",
                "category": "issue",
                "title": f"Automation references missing entities: {name}",
                "detail": (
                    f"'{name}' references {len(missing)} {noun} that no longer exist "
                    f"({_join(missing)}); it may silently fail."
                ),
                "entities": [entity_id] if entity_id else [],
                "action": "Update or remove the automation",
            }
        )
    return findings


# The Supervisor's devices whose update restarts Home Assistant: Core, and
# the operating system it runs on (``hassio/entity.py``).
_RESTARTING_UPDATES = frozenset({("hassio", "core"), ("hassio", "OS")})


def _restarts_home_assistant(hass: HomeAssistant, entity_id: str) -> bool:
    entry = er.async_get(hass).async_get(entity_id)
    device = dr.async_get(hass).async_get(entry.device_id) if entry and entry.device_id else None
    return bool(device and device.identifiers & _RESTARTING_UPDATES)


def _check_updates_available(ctx: _CheckContext) -> list[Finding]:
    """Devices/add-ons/HA components with a pending update (``update`` entity on).

    One finding per update entity, so the section count is the number of
    pending updates and Ignore mutes just that one. The score cost stays
    bounded: info findings share the diminishing-returns roll-up, which can
    never subtract more than ``_PENALTY["info"] / (1 - _PENALTY_DECAY)``.
    The hub's own Frigate is left out: Selora OS updates it, not the home.
    """
    findings: list[Finding] = []
    skip = ctx.excluded | hub_managed_entity_ids(ctx.hass)
    for st in ctx.hass.states.async_all("update"):
        if st.state != "on" or st.entity_id in skip:
            continue
        name = st.attributes.get("friendly_name") or st.entity_id
        installed = st.attributes.get("installed_version")
        latest = st.attributes.get("latest_version")
        versions = f" ({installed} → {latest})" if installed and latest else ""
        finding: Finding = {
            "check_id": "updates_available",
            "severity": "info",
            "category": "improvement",
            "title": f"Update available: {name}",
            "detail": f"A newer version of {name} is available{versions}.",
            "entities": [st.entity_id],
            "action": "Review and install the update",
            # Nothing to troubleshoot: the card installs it, and HA's updates
            # page has the release notes.
            "ask_ai": False,
            "link": "/config/updates",
        }
        # Only an entity that can install offers the button: some only report
        # that a version exists (a firmware flashed by hand, a demo).
        features = int(st.attributes.get("supported_features") or 0)
        if features & UpdateEntityFeature.INSTALL:
            finding["update_entity"] = st.entity_id
            if _restarts_home_assistant(ctx.hass, st.entity_id):
                # The panel's connection drops as it installs: a restart,
                # not a failure.
                finding["restarts_home_assistant"] = True
        findings.append(finding)
    return findings


# HA repair severity -> finding severity. A repair is HA asking the owner to
# act, but most are about data or configuration, not something broken now.
_REPAIR_SEVERITY = {"critical": "critical", "error": "warning", "warning": "info"}


class _RepairsUnreadable(Exception):
    """The issue registry or its texts could not be read this run."""


def _check_repairs(ctx: _CheckContext) -> list[Finding]:
    """Open Home Assistant repairs (Settings → Repairs), one finding each.

    Every severity, so a ``warning`` repair (a sensor's unit changed under its
    statistics, a deprecation) shows up too. A repair about an integration
    that is failing belongs to that integration's card, as its devices do:
    the owner sees the problem once and the score counts it once.
    Ignored repairs are not open; Ignore on the card ignores it in HA too.
    """
    if ctx.repairs is None:
        raise _RepairsUnreadable
    failing = failing_integration_domains(ctx.signals)
    findings: list[Finding] = []
    for issue, row in ctx.repairs:
        if repair_target_domain(issue) in failing:
            continue
        entities = repair_entity_ids(ctx.hass, issue)
        if entities and all(e in ctx.excluded for e in entities):
            continue
        findings.append(
            {
                "check_id": "repairs",
                "severity": _REPAIR_SEVERITY.get(row["severity"] or "", "info"),
                "category": "fix",
                "title": row["title"],
                "detail": row.get("description", ""),
                "entities": entities[:_MAX_LISTED],
                "action": "Fix it in Settings → Repairs"
                if row["fixable"]
                else "Review it in Settings → Repairs",
                "link": "/config/repairs",
                "link_label": "Open Repairs",
                "repair": {"domain": issue.domain, "issue_id": issue.issue_id},
            }
        )
    return findings


# ── Helpers ───────────────────────────────────────────────────────────


def _automation_name(auto: dict[str, Any]) -> str:
    """Human name for an automation config: its alias (Selora prefix stripped),
    falling back to its id."""
    alias = _strip_legacy_selora_prefix(str(auto.get("alias") or "").strip())
    return alias or str(auto.get("id") or "automation")


def _join(items: list[str]) -> str:
    """Comma-join, capped at ``_MAX_LISTED`` with a '+N more' suffix."""
    shown = items[:_MAX_LISTED]
    text = ", ".join(shown)
    extra = len(items) - len(shown)
    if extra > 0:
        text += f", +{extra} more"
    return text
