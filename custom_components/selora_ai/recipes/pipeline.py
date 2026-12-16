"""End-to-end install / uninstall orchestrator.

Walks the six stages described in :mod:`selora_ai.recipes.__init__` —
load → resolve → validate inputs / prereqs → render → install → reload.
Every stage produces an artifact for the next, and any stage that fails
short-circuits the rest with a structured punch list of what went wrong.

The pipeline runs without an LLM in the loop. Everything is data-in /
artifact-out; the same call shape works for a wizard click, a CI dry
run, or a Connect remote preview against a snapshot of the customer's
home.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant import config as conf_util
from homeassistant.exceptions import HomeAssistantError
import yaml

from .assets import (
    async_abandon_assets,
    async_install_assets,
    async_remove_assets,
    async_retire_assets,
)
from .dashboard import (
    SKIP_TARGET,
    async_insert_card,
    async_remove_cards,
    cards_fully_removed,
)
from .loader import async_load_bundle, async_remove_bundle
from .manifest import ManifestError
from .marketplace import async_integration_state, async_remove_repositories
from .marketplace import get_claims as get_marketplace_claims
from .owned_dashboard import (
    async_remove_owned_dashboard,
    async_target_conflict,
    async_write_owned_dashboard,
)
from .packager import (
    PackagerError,
    async_reload_core_config,
    ensure_packages_include,
    package_path,
    remove_package,
    write_package,
    written_by,
)
from .renderer import RenderedPackage, RenderError, render_package
from .resolver import resolve
from .resolvers import ResolverError, async_apply_auto_inputs
from .resources import async_remove_resource, record_claims
from .store import get_install_store
from .validator import (
    InputReport,
    IntegrationReport,
    check_integrations,
    validate_inputs,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .store import InstallRecord

_LOGGER = logging.getLogger(__name__)


# ── Punch list ──────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class PunchItem:
    """One actionable item the user needs to address before the install
    can proceed (or to understand what went wrong if it already failed).

    ``stage`` lets the wizard group items by the pipeline stage that
    produced them, so the UI can show a clear "stuck at: role resolution"
    section.

    ``identity`` carries device-pairing hints for waiting-on bindings
    (manufacturer, model, integration, vendor id). The wizard renders
    these as a device-identity card so the field tech knows exactly
    what to pair on D-Day.
    """

    stage: str
    code: str
    message: str
    # Optional field hint (input id, role id, integration domain) the UI
    # can use to attach the item to the specific control that failed.
    target: str | None = None
    # Populated only for ``code == "binding_pending"`` items. ``None``
    # otherwise so the serialiser drops it.
    identity: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class PipelineResult:
    """Aggregated outcome of one pipeline run.

    ``ok`` reflects whether every stage finished without halting; when
    False, ``punch_list`` carries at least one entry. ``record`` is set
    only when the install completed and was persisted; ``preview``
    surfaces a render so the UI can show what will be (or just was)
    written.
    """

    ok: bool
    stage_reached: str
    punch_list: tuple[PunchItem, ...] = ()
    preview: RenderedPackage | None = None
    record: InstallRecord | None = None
    # Snapshot of the resolved bindings for the wizard's review screen.
    # ``bindings`` is the SELECTED subset that will reach the renderer.
    # ``candidates`` is every entity that matched the role filter — the
    # wizard renders these as the togglable list for ``selection:
    # required`` roles. ``selection_modes`` lets the wizard tell which
    # roles need user input vs. are bound automatically.
    bindings: dict[str, list[str]] = field(default_factory=dict)
    candidates: dict[str, list[str]] = field(default_factory=dict)
    selection_modes: dict[str, str] = field(default_factory=dict)
    # ``pinned`` is the entity_ids the manifest pre-bound that DID
    # resolve to a real, filter-matching entity. The wizard renders
    # these as locked chips so the user knows they can't be toggled
    # off without editing the manifest.
    pinned: dict[str, list[str]] = field(default_factory=dict)
    # CI-style pipeline view: one item per step in the install. Each
    # carries id/stage/title/status/kind/payload. The wizard renders
    # the three Prepare/Configure/Apply columns straight from this
    # list and never has to re-derive "is this role still pending?".
    # Populated by ``_run`` via ``derive_items`` from this same
    # result + the live manifest.
    items: list[dict[str, Any]] = field(default_factory=list)


# ── Public entry points ─────────────────────────────────────────────


STAGES = (
    "definition",
    "resolve",
    "validate",
    "render",
    "install",
    "reload",
    "complete",
)


# {slug: installs running}, read by ``install_running``.
_DATA_INSTALLING = "selora_ai_recipes_installing"


async def async_preview(
    hass: HomeAssistant,
    *,
    slug: str,
    inputs: dict[str, Any] | None = None,
    selections: dict[str, list[str]] | None = None,
) -> PipelineResult:
    """Run every stage up to and including render, but DON'T touch
    disk. The result's ``preview`` carries the rendered package the
    install would write. Used by the wizard's "Review" screen.

    ``selections`` is the per-role pick for any role declared with
    ``selection: required`` in the manifest. Auto-selection roles
    ignore it and take every candidate.
    """
    return await _run(hass, slug=slug, inputs=inputs, selections=selections, write=False)


async def async_install(
    hass: HomeAssistant,
    *,
    slug: str,
    inputs: dict[str, Any] | None = None,
    selections: dict[str, list[str]] | None = None,
    dashboard_target: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> PipelineResult:
    """Run the full pipeline through to disk + reload. Writes the
    package, updates configuration.yaml if needed, reloads HA core
    config, and persists the install record.

    ``dashboard_target`` overrides where the recipe's optional card is
    inserted: a dashboard ``url_path``, ``None`` to use the manifest's
    declared target, or the ``"__skip__"`` sentinel to skip insertion
    entirely (the user chose "don't add a card"). Ignored when the
    recipe declares no ``dashboard:`` block.

    ``on_event`` is an optional sync callback the pipeline invokes as
    each Apply-stage step starts and finishes. Each call gets a dict
    of shape ``{"type": "apply", "step": "<id>", "status": "<state>",
    "detail": "..."}`` where ``step`` ∈ ``render|write|reload|verify``
    and ``status`` ∈ ``running|ok|failed|skipped``. Used by the
    streaming WS command so the wizard board can flip items live.
    Failures are caught and dropped so a broken subscriber can't
    take the install down with it.
    """
    running: dict[str, int] = hass.data.setdefault(_DATA_INSTALLING, {})
    running[slug] = running.get(slug, 0) + 1
    try:
        return await _run(
            hass,
            slug=slug,
            inputs=inputs,
            selections=selections,
            dashboard_target=dashboard_target,
            write=True,
            on_event=on_event,
        )
    finally:
        running[slug] -= 1
        if not running[slug]:
            del running[slug]


def install_running(hass: HomeAssistant, slug: str) -> bool:
    """Whether an install of ``slug`` is under way: its bundle is in use,
    and the record that says so is not written until it finishes."""
    return slug in hass.data.get(_DATA_INSTALLING, {})


async def async_uninstall(
    hass: HomeAssistant,
    slug: str,
    *,
    remove_entries: list[str] | None = None,
) -> PipelineResult:
    """Remove the package file + install record, then reload core
    config. Idempotent: uninstalling something that isn't installed
    succeeds with ``ok=True`` and no record.

    ``remove_entries`` is an optional list of HA config_entry ids to
    delete after the package is gone. Caller (usually the uninstall
    WS) populates this with entries the recipe owns (via the install
    record's ``integrations_installed`` map) when the homeowner ticks
    "also remove this integration" in the uninstall modal. Failures
    on individual entries don't abort — the package removal already
    succeeded, dangling entries are a soft failure surfaced via the
    punch list.
    """
    store = get_install_store(hass)
    record = await store.async_get(slug)
    try:
        # Either may be missing — that's fine, we want this idempotent.
        removed_package = await hass.async_add_executor_job(
            partial(remove_package, hass, slug, recorded=bool(record and record.package_path))
        )
    except PackagerError as exc:
        return PipelineResult(
            ok=False,
            stage_reached="install",
            punch_list=(
                PunchItem(
                    stage="install",
                    code="package_remove_failed",
                    message=str(exc),
                ),
            ),
        )
    await store.async_remove(slug)

    # Delete the staged bundle directory so the uninstalled recipe stops
    # showing in the panel's "Installed recipes" list (and doesn't bloat the
    # filesystem). Best-effort — it's re-stageable from the catalog, so a
    # failure here never blocks the uninstall.
    try:
        await async_remove_bundle(hass, slug)
    except Exception as exc:  # noqa: BLE001 — bundle cleanup must not abort uninstall
        _LOGGER.warning("Recipe %s: bundle directory cleanup failed: %s", slug, exc)

    # Pull any dashboard card this recipe dropped. Scans storage-mode
    # dashboards by the slug tag, so it's correct even if the install
    # record is missing (idempotent uninstall). Best-effort — never
    # blocks package removal.
    cards_removed = True
    try:
        await async_remove_cards(hass, slug)
        # It swallows per-dashboard failures to keep uninstall going, so
        # ask whether the sweep was actually complete.
        cards_removed = cards_fully_removed(hass, slug)
    except Exception as exc:  # noqa: BLE001 — card cleanup must not abort uninstall
        cards_removed = False
        _LOGGER.warning("Recipe %s: dashboard card cleanup failed: %s", slug, exc)

    # And the card's JavaScript, when this recipe is what downloaded it.
    # The record carries the URL because the bundle (and its manifest) is
    # already gone by now. A resource the homeowner installed themselves
    # has a different URL base and is left alone.
    # Skipped when the cards couldn't be removed: pulling the module out
    # from under a card still on the dashboard turns it into the red
    # "custom element doesn't exist" box. Leaving an orphaned file is the
    # quieter failure, and the homeowner can remove the card by hand.
    #
    # The record is already gone by then, so nothing retries this later:
    # the file and its registration stay until someone removes the
    # resource in Settings. Tracking orphans across restarts would need a
    # store of its own, which is a lot of machinery for the case where a
    # dashboard is unreadable at exactly the moment a recipe is removed.
    claims = record_claims(record.dashboard_card) if record else []
    if claims and cards_removed:
        try:
            # Two recipes can pin the same card, in which case both records
            # claim it and it stays until the last of them goes. This
            # record is already deleted, so what remains is genuinely other
            # recipes.
            spoken_for: set[str] = set()
            for other in await store.async_list():
                spoken_for.update(record_claims(other.dashboard_card))
            for url in claims:
                if url in spoken_for:
                    _LOGGER.debug(
                        "Recipe %s: leaving card resource %s, another recipe owns it",
                        slug,
                        url,
                    )
                    continue
                await async_remove_resource(hass, url)
        except Exception as exc:  # noqa: BLE001 — never abort uninstall
            _LOGGER.warning("Recipe %s: card resource cleanup failed: %s", slug, exc)

    entry_punch: list[PunchItem] = []

    # The dashboard this recipe created goes first, then the files its card
    # loads: deregistering the card under a dashboard still showing it would
    # paint the missing-element box until the page reloads.
    if record and record.owned_dashboard:
        problem = await async_remove_owned_dashboard(hass, record.owned_dashboard)
        if problem:
            entry_punch.append(
                PunchItem(stage="install", code="dashboard_remove_failed", message=problem)
            )
    if record and record.assets:
        await async_remove_assets(hass, slug, record.assets)

    # Remove the user-selected integration entries. We do this BEFORE
    # the core reload so HA processes the removals as part of the
    # same reload cycle.
    removed_domains: set[str] = set()
    for entry_id in remove_entries or []:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            # Already gone — skip without complaining.
            continue
        try:
            await hass.config_entries.async_remove(entry_id)
        except Exception as exc:  # noqa: BLE001 — surface verbatim
            entry_punch.append(
                PunchItem(
                    stage="install",
                    code="integration_remove_failed",
                    message=(f"Couldn't remove {entry.domain} ({entry.title}): {exc}"),
                    target=entry.domain,
                )
            )
        else:
            removed_domains.add(entry.domain)

    # An integration this recipe downloaded goes with the entry it set up:
    # one tick in the uninstall modal, and never the files of an
    # integration the homeowner downloaded or set up themselves. Another
    # installed recipe that downloaded the same repository keeps it, and so
    # does a domain with an entry left (the Marketplace refuses those too).
    downloaded = record.marketplace_installed if record else {}
    if removed_domains and downloaded:
        spoken_for_repos = {
            repository
            for other in await store.async_list()
            for repository in other.marketplace_installed.values()
        }
        repositories = [
            repository
            for domain, repository in downloaded.items()
            if domain in removed_domains
            and repository not in spoken_for_repos
            and not hass.config_entries.async_entries(domain)
        ]
        entry_punch.extend(
            PunchItem(stage="install", code="marketplace_remove_failed", message=message)
            for message in await async_remove_repositories(hass, repositories)
        )

    # The package/record/bundle are already gone, so a reload failure here
    # doesn't un-remove anything — but surface it so the UI doesn't claim a
    # clean uninstall while HA is still running the old config. A reload
    # restarts every automation in the home, so a recipe whose only result
    # was its dashboard causes none. A recorded package reloads even with
    # its file gone: an update's failed reload may have left it running.
    if removed_package or removed_domains or (record and record.package_path):
        try:
            await async_reload_core_config(hass)
        except PackagerError as exc:
            entry_punch.append(
                PunchItem(
                    stage="reload",
                    code="reload_failed",
                    message=str(exc),
                )
            )
    return PipelineResult(
        ok=not entry_punch,
        stage_reached="complete",
        punch_list=tuple(entry_punch),
        record=record,
    )


# ── Internal: shared install/preview flow ──────────────────────────


# Core's ``frontend.DATA_THEMES``: the themes it loaded, by name. Copied, not
# imported: core moves its frontend internals between releases.
_DATA_THEMES = "frontend_themes"


def _package_theme_names(contents: Any) -> set[str]:
    themes = ((contents or {}).get("frontend") or {}).get("themes")
    return {str(name) for name in themes} if isinstance(themes, dict) else set()


async def _async_taken_theme_names(
    hass: HomeAssistant,
    slug: str,
    rendered: RenderedPackage,
    prior_record: InstallRecord | None,
) -> list[str]:
    """The themes this package adds whose name Home Assistant already has
    from elsewhere: the user's own, or another recipe's.

    Core merges a package's theme into a same-named one variable by
    variable, stops at the first both define and logs it: the user's theme
    is changed, the recipe's never appears, and the install would read as
    done. Both the themes loaded and those of the configuration the install
    will reload count: a theme added to YAML but not reloaded yet is taken
    too. The themes this recipe's own package already holds are its to
    replace.
    """
    names = _package_theme_names(rendered.contents)
    if not names:
        return []
    loaded = hass.data.get(_DATA_THEMES)
    existing = {str(name) for name in loaded} if isinstance(loaded, dict) else set()
    try:
        # What reload_core_config will read, packages merged.
        configured = await conf_util.async_hass_config_yaml(hass)
    except HomeAssistantError:
        configured = {}
    existing |= _package_theme_names(configured if isinstance(configured, dict) else {})
    taken = names & existing
    if not taken:
        return []
    path = (
        Path(prior_record.package_path)
        if prior_record and prior_record.package_path
        else package_path(hass, slug)
    )

    def _own() -> set[str]:
        if not path.is_file() or not written_by(path, slug):
            return set()
        try:
            return _package_theme_names(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (OSError, yaml.YAMLError):
            return set()

    return sorted(taken - await hass.async_add_executor_job(_own))


def _safe_emit(
    on_event: Callable[[dict[str, Any]], None] | None,
    payload: dict[str, Any],
) -> None:
    """Fire ``on_event`` and swallow anything it throws. The pipeline
    must never fail because the subscriber died — the install carries
    on regardless of whether anyone's listening.
    """
    if on_event is None:
        return
    try:
        on_event(payload)
    except Exception:  # noqa: BLE001 — subscriber-side errors are not our problem
        _LOGGER.debug("on_event subscriber raised; ignoring", exc_info=True)


async def _run(
    hass: HomeAssistant,
    *,
    slug: str,
    inputs: dict[str, Any] | None,
    selections: dict[str, list[str]] | None,
    write: bool,
    dashboard_target: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> PipelineResult:
    """Common path for preview and install. ``write=True`` flips the
    "actually touch disk" switch.
    """
    # ── Stage 1: definition ────────────────────────────────────
    try:
        bundle = await async_load_bundle(hass, slug)
    except ManifestError as exc:
        return PipelineResult(
            ok=False,
            stage_reached="definition",
            punch_list=(
                PunchItem(
                    stage="definition",
                    code="manifest_error",
                    message=str(exc),
                ),
            ),
        )

    # ── Stage 2: role resolution ───────────────────────────────
    resolution = resolve(bundle.manifest, hass, selections=selections)
    # Snapshot the wizard-facing role state once; every PipelineResult
    # built from here on includes it so the UI can refresh its toggle
    # set + selection-mode hints on every preview / install round-trip.
    selection_modes = {r.id: r.selection for r in bundle.manifest.roles}
    if not resolution.ok:
        punch_items: list[PunchItem] = []
        for fail in resolution.failures():
            # Each pending binding becomes its own punch entry with
            # the full device identity attached. Lets the wizard
            # render an "install this device" card per pin without
            # cross-referencing the resolution report separately.
            for pb in fail.pending:
                punch_items.append(
                    PunchItem(
                        stage="resolve",
                        code="binding_pending",
                        message=(f"waiting on {pb.binding.entity_id} for role {pb.role_id!r}"),
                        target=pb.role_id,
                        identity={
                            "entity_id": pb.binding.entity_id,
                            "device_class": pb.binding.device_class,
                            "manufacturer": pb.binding.manufacturer,
                            "model": pb.binding.model,
                            "integration": pb.binding.integration,
                            "identifier": pb.binding.identifier,
                            "note": pb.binding.note,
                        },
                    )
                )
            # Only emit a generic role_unmet item when there are no
            # pending pins (otherwise the per-pin items already cover
            # the failure shape).
            if not fail.pending:
                punch_items.append(
                    PunchItem(
                        stage="resolve",
                        code="role_unmet",
                        message=fail.reason,
                        target=fail.role.id,
                    )
                )
        return PipelineResult(
            ok=False,
            stage_reached="resolve",
            punch_list=tuple(punch_items),
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )

    # ── Stage 3a: run auto-resolvers ───────────────────────────
    # Inputs flagged with ``resolver:`` get their value computed
    # before validation (typically from hass.config + an external API
    # call). Resolver outputs override anything the user sent for
    # the same id — auto-resolved fields are hidden in the wizard.
    auto_inputs: dict[str, Any] = dict(inputs or {})
    try:
        await async_apply_auto_inputs(
            hass,
            bundle.manifest,
            auto_inputs,
            # Roles resolved at stage 2, so a resolver answering "which
            # device did they pick?" (the Samsung TV MAC) reads the
            # binding rather than guessing from HA state.
            bindings=resolution.bindings,
        )
    except ResolverError as exc:
        return PipelineResult(
            ok=False,
            stage_reached="validate",
            punch_list=(
                PunchItem(
                    stage="validate",
                    code="auto_input_failed",
                    message=str(exc),
                ),
            ),
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )

    # ── Stage 3b: validate inputs + integration prereqs ────────
    input_report: InputReport = validate_inputs(bundle.manifest, auto_inputs)
    integration_report: IntegrationReport = check_integrations(bundle.manifest, hass)
    if not input_report.ok or not integration_report.ok:
        punch: list[PunchItem] = []
        for issue in input_report.issues:
            punch.append(
                PunchItem(
                    stage="validate",
                    code="input_invalid",
                    message=issue.reason,
                    target=issue.input_id,
                )
            )
        for issue in integration_report.issues:
            punch.append(
                PunchItem(
                    stage="validate",
                    code="integration_missing",
                    message=issue.reason,
                    target=issue.domain,
                )
            )
        return PipelineResult(
            ok=False,
            stage_reached="validate",
            punch_list=tuple(punch),
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )

    # ── Stage 3c: the dashboard this recipe owns ───────────────
    # Checked on preview too, so the wizard says it before Install: the
    # recipe only ever writes a dashboard it created.
    prior_record = await get_install_store(hass).async_get(slug)
    owned_spec = bundle.manifest.owned_dashboard
    if owned_spec is not None:
        conflict = await async_target_conflict(
            hass, owned_spec, prior_record.owned_dashboard if prior_record else None
        )
        if conflict:
            return PipelineResult(
                ok=False,
                stage_reached="validate",
                punch_list=(
                    PunchItem(
                        stage="validate",
                        code="dashboard_taken",
                        message=conflict,
                        target=owned_spec.url_path,
                    ),
                ),
                bindings=resolution.bindings,
                candidates=resolution.candidates,
                pinned=resolution.pinned,
                selection_modes=selection_modes,
            )

    # ── Stage 4: render package ────────────────────────────────
    if write:
        _safe_emit(on_event, {"type": "apply", "step": "render", "status": "running"})
    try:
        rendered = render_package(
            bundle=bundle,
            resolution=resolution,
            inputs=input_report.values or {},
        )
    except RenderError as exc:
        if write:
            _safe_emit(
                on_event,
                {
                    "type": "apply",
                    "step": "render",
                    "status": "failed",
                    "detail": str(exc),
                },
            )
        return PipelineResult(
            ok=False,
            stage_reached="render",
            punch_list=(
                PunchItem(
                    stage="render",
                    code="render_failed",
                    message=str(exc),
                ),
            ),
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )

    # Checked on preview too, so the wizard says it before Install.
    taken = await _async_taken_theme_names(hass, slug, rendered, prior_record)
    if taken:
        if write:
            _safe_emit(
                on_event,
                {"type": "apply", "step": "render", "status": "failed", "detail": taken[0]},
            )
        return PipelineResult(
            ok=False,
            stage_reached="render",
            punch_list=tuple(
                PunchItem(
                    stage="render",
                    code="theme_taken",
                    message=(
                        f"A theme named {name!r} already exists in Home Assistant. "
                        "Rename or remove it before installing this recipe."
                    ),
                    target=name,
                )
                for name in taken
            ),
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )

    if not write:
        return PipelineResult(
            ok=True,
            stage_reached="render",
            preview=rendered,
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )

    _safe_emit(on_event, {"type": "apply", "step": "render", "status": "ok"})

    # ── Stage 4b: assets ───────────────────────────────────────
    # Before the package is written, so a failure here leaves no package
    # behind it. The previous version's keep serving until the install is
    # recorded (retired below); a failure before that abandons this one's.
    assets_record: dict[str, Any] = {}
    prior_assets = prior_record.assets if prior_record else {}
    if bundle.manifest.assets or prior_assets:
        _safe_emit(on_event, {"type": "apply", "step": "assets", "status": "running"})
        assets = await async_install_assets(hass, bundle, prior_assets or None)
        if not assets.ok:
            _safe_emit(
                on_event,
                {"type": "apply", "step": "assets", "status": "failed", "detail": assets.message},
            )
            return PipelineResult(
                ok=False,
                stage_reached="install",
                punch_list=(
                    PunchItem(stage="install", code="assets_failed", message=assets.message),
                ),
                bindings=resolution.bindings,
                candidates=resolution.candidates,
                pinned=resolution.pinned,
                selection_modes=selection_modes,
                preview=rendered,
            )
        assets_record = assets.record
        _safe_emit(on_event, {"type": "apply", "step": "assets", "status": "ok"})

    # ── Stage 5: install (disk write) ──────────────────────────
    # A recipe with nothing in its package (a dashboard it owns is its
    # whole result) writes none, and takes away the package an earlier
    # attempt of it wrote. Only that one: two slugs differing by '-' and
    # '_' share a package file, which may be another recipe's. Core config
    # is reloaded only when a package changed.
    target: Path | None = None
    removed_package = False
    if rendered.contents:
        _safe_emit(on_event, {"type": "apply", "step": "write", "status": "running"})
        try:
            # configuration.yaml include first: if the include is missing
            # AND we manage to write the package, HA wouldn't load it on
            # reload. Doing the include first means a half-failure leaves
            # the home in a state HA understands.
            await hass.async_add_executor_job(ensure_packages_include, hass)
            target = await hass.async_add_executor_job(
                write_package, hass, slug, rendered.yaml_text
            )
        except PackagerError as exc:
            await async_abandon_assets(hass, slug, assets_record, prior_assets or None)
            _safe_emit(
                on_event,
                {
                    "type": "apply",
                    "step": "write",
                    "status": "failed",
                    "detail": str(exc),
                },
            )
            return PipelineResult(
                ok=False,
                stage_reached="install",
                punch_list=(
                    PunchItem(
                        stage="install",
                        code="package_write_failed",
                        message=str(exc),
                    ),
                ),
                bindings=resolution.bindings,
                candidates=resolution.candidates,
                pinned=resolution.pinned,
                selection_modes=selection_modes,
                preview=rendered,
            )

        _safe_emit(
            on_event,
            {
                "type": "apply",
                "step": "write",
                "status": "ok",
                "detail": str(target),
            },
        )
    else:
        _safe_emit(on_event, {"type": "apply", "step": "write", "status": "running"})
        try:
            # The record vouches for the file; failing that, its header
            # (a first install whose reload failed recorded nothing).
            removed_package = await hass.async_add_executor_job(
                partial(
                    remove_package,
                    hass,
                    slug,
                    recorded=bool(prior_record and prior_record.package_path),
                )
            )
        except PackagerError as exc:
            await async_abandon_assets(hass, slug, assets_record, prior_assets or None)
            _safe_emit(
                on_event,
                {"type": "apply", "step": "write", "status": "failed", "detail": str(exc)},
            )
            return PipelineResult(
                ok=False,
                stage_reached="install",
                punch_list=(
                    PunchItem(stage="install", code="package_remove_failed", message=str(exc)),
                ),
                bindings=resolution.bindings,
                candidates=resolution.candidates,
                pinned=resolution.pinned,
                selection_modes=selection_modes,
                preview=rendered,
            )
        _safe_emit(
            on_event,
            {
                "type": "apply",
                "step": "write",
                "status": "ok" if removed_package else "skipped",
            },
        )

    # ── Stage 6: reload ────────────────────────────────────────
    # A core reload restarts every automation and script in the home, so it
    # runs only when a package changed: in this attempt, or in one the last
    # successful install's record still has a package for (a retry after a
    # failed reload finds no file left, while Home Assistant still runs it).
    package_changed = (
        target is not None or removed_package or bool(prior_record and prior_record.package_path)
    )
    if not package_changed:
        _safe_emit(on_event, {"type": "apply", "step": "reload", "status": "skipped"})
    else:
        _safe_emit(on_event, {"type": "apply", "step": "reload", "status": "running"})
        try:
            await async_reload_core_config(hass)
        except Exception as exc:  # noqa: BLE001 — HA service call can fail in many shapes
            _safe_emit(
                on_event,
                {
                    "type": "apply",
                    "step": "reload",
                    "status": "failed",
                    "detail": str(exc),
                },
            )
            # The package change IS on disk. The reload failure is a signal but not
            # a rollback trigger — the user can reload manually. Surface as
            # a non-fatal advisory in the punch list.
            _LOGGER.warning("Reload of core config failed: %s", exc)
            # Nothing is recorded and the dashboard still draws the previous
            # version's card: this version's assets go, that one's stay.
            await async_abandon_assets(hass, slug, assets_record, prior_assets or None)
            return PipelineResult(
                ok=False,
                stage_reached="reload",
                punch_list=(
                    PunchItem(
                        stage="reload",
                        code="reload_failed",
                        message=(
                            f"{f'package written to {target}' if target else 'old package removed'}"
                            f" but HA reload failed: {exc}. Reload Home Assistant from "
                            "Settings to activate."
                        ),
                    ),
                ),
                bindings=resolution.bindings,
                candidates=resolution.candidates,
                pinned=resolution.pinned,
                selection_modes=selection_modes,
                preview=rendered,
            )

        _safe_emit(on_event, {"type": "apply", "step": "reload", "status": "ok"})

    # ── Stage 6b: dashboard card (optional, non-fatal) ─────────
    # Deterministic Lovelace insertion — the recipe's "add the toggle to
    # your dashboard" step. The package is already live, so a failure
    # here (YAML-mode dashboard, etc.) is a soft advisory, never a
    # rollback. Runs after reload so any helper the card points at has
    # materialised in the state machine.
    dashboard_card: dict[str, Any] = {}
    if bundle.manifest.dashboard is not None and dashboard_target != SKIP_TARGET:
        # User's picker choice (a url_path) overrides the manifest's
        # declared target; ``None`` keeps the manifest default.
        spec = bundle.manifest.dashboard
        if dashboard_target is not None:
            spec = replace(spec, target=dashboard_target)
        _safe_emit(on_event, {"type": "apply", "step": "dashboard", "status": "running"})
        insert = await async_insert_card(
            hass,
            slug=slug,
            spec=spec,
            bindings=resolution.bindings,
            inputs=input_report.values or {},
        )
        dashboard_card = {
            "ok": insert.ok,
            "reason": insert.reason,
            "target": insert.target,
            "view": insert.view,
            "message": insert.message,
        }
        if insert.resource_urls is not None:
            # Read back by uninstall to deregister the card resources this
            # install is responsible for; empty when the recipe declared
            # none, or the home already had the card from elsewhere.
            # Absent means the attempt settled nothing, and the record
            # keeps the claims it already had.
            dashboard_card["resource_urls"] = list(insert.resource_urls)
        _safe_emit(
            on_event,
            {
                "type": "apply",
                "step": "dashboard",
                # Not ok → "skipped", not "failed": the install succeeded,
                # the card is just a fall-back-to-manual advisory.
                "status": "ok" if insert.ok else "skipped",
                "detail": insert.message,
            },
        )

    # ── Stage 6c: the dashboard this recipe owns ───────────────
    # Written whole on every install, update and Reconfigure. The package
    # is live by now, so a failure still records the install (uninstall
    # must be able to clean it up) and reports it.
    prior_owned = prior_record.owned_dashboard if prior_record else {}
    owned_record: dict[str, Any] = {}
    owned_failure = ""
    if owned_spec is not None:
        _safe_emit(on_event, {"type": "apply", "step": "dashboard", "status": "running"})
        owned = await async_write_owned_dashboard(
            hass,
            owned_spec,
            slug=slug,
            bindings=resolution.bindings,
            inputs=input_report.values or {},
            prior=prior_owned or None,
        )
        if owned.ok:
            owned_record = owned.record
            _safe_emit(on_event, {"type": "apply", "step": "dashboard", "status": "ok"})
        else:
            owned_failure = owned.message
            owned_record = dict(prior_owned)
            _safe_emit(
                on_event,
                {"type": "apply", "step": "dashboard", "status": "failed", "detail": owned.message},
            )
    elif prior_owned:
        # This version no longer ships a dashboard: the one it owned goes.
        problem = await async_remove_owned_dashboard(hass, prior_owned)
        if problem:
            owned_failure = problem
            owned_record = dict(prior_owned)

    # ── Persist record + done ──────────────────────────────────
    _safe_emit(on_event, {"type": "apply", "step": "verify", "status": "running"})
    # Pull any integrations the auto_setup WS created during the
    # wizard's Match step. Stored under hass.data by slug; drained
    # here so re-installing doesn't leak stale ownership claims.
    owned_map: dict[str, dict[str, str]] = hass.data.get("selora_ai", {}).get(
        "_auto_setup_owned", {}
    )
    store = get_install_store(hass)
    prior = await store.async_get(slug)
    # A reinstall or an update usually sets nothing up, since the
    # integration is already there, so the previous record's claims carry
    # forward: dropping them would stop uninstall offering to remove an
    # entry this recipe created. Only claims on entries that still exist
    # survive; one the homeowner deleted since is nothing to offer.
    integrations_installed = {
        domain: entry_id
        for domain, entry_id in (prior.integrations_installed if prior else {}).items()
        if hass.config_entries.async_get_entry(entry_id) is not None
    }
    integrations_installed.update(owned_map.pop(slug, {}))
    # Marketplace downloads, by the same rule: the previous record's carry
    # forward while their files are still there, and what this run's
    # wizard downloaded joins them. The pending claims are cleared only
    # after the record holding them is saved.
    claims = get_marketplace_claims(hass)
    marketplace_installed = {
        domain: repository
        for domain, repository in (prior.marketplace_installed if prior else {}).items()
        if await async_integration_state(hass, domain) != "not_downloaded"
    }
    marketplace_installed.update(await claims.async_get(slug))
    if not dashboard_card:
        # No insertion this run — the homeowner skipped the dashboard step,
        # or the recipe has no card. Whatever the previous install placed
        # is still on the dashboard, and its resource is still registered,
        # so carry the record forward. Dropping it would strand a resource
        # nobody can attribute to a recipe any more.
        dashboard_card = dict(prior.dashboard_card or {}) if prior else {}
    record = await store.async_record(
        slug=slug,
        version=bundle.manifest.version,
        title=bundle.manifest.title,
        package_path=str(target) if target else "",
        bindings=resolution.bindings,
        inputs=input_report.values or {},
        integrations_installed=integrations_installed,
        marketplace_installed=marketplace_installed,
        dashboard_card=dashboard_card,
        assets=assets_record,
        owned_dashboard=owned_record,
    )
    await async_retire_assets(hass, slug, prior_assets or None, assets_record)
    await claims.async_clear(slug)
    if owned_failure:
        _safe_emit(on_event, {"type": "apply", "step": "verify", "status": "failed"})
        return PipelineResult(
            ok=False,
            stage_reached="install",
            punch_list=(
                PunchItem(stage="install", code="dashboard_failed", message=owned_failure),
            ),
            preview=rendered,
            record=record,
            bindings=resolution.bindings,
            candidates=resolution.candidates,
            pinned=resolution.pinned,
            selection_modes=selection_modes,
        )
    _safe_emit(on_event, {"type": "apply", "step": "verify", "status": "ok"})
    return PipelineResult(
        ok=True,
        stage_reached="complete",
        preview=rendered,
        record=record,
        bindings=resolution.bindings,
        candidates=resolution.candidates,
        pinned=resolution.pinned,
        selection_modes=selection_modes,
    )
