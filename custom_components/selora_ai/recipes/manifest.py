"""Recipe manifest schema + loader.

A manifest describes everything the pipeline needs to know about a
recipe BEFORE looking at the user's home:

- identity (slug, version, title, description, author)
- the roles the recipe needs filled (entity selectors)
- the inputs it expects the user to supply
- the integrations it depends on (informational; checked at validate time)
- which template files inside ``package/`` to render

Manifests are pure data — no behaviour, no Jinja, no logic. The recipe
author opens a YAML file, fills it in, and the pipeline takes it from
there. Strict validation runs once at load time so a malformed bundle
fails on disk parse, not three stages into the pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Literal

import yaml

from ..fonts import DASHBOARD_FONTS
from .version_gate import _release_tuple

# ── Errors ──────────────────────────────────────────────────────────


class ManifestError(Exception):
    """Raised when a manifest fails to load, parse, or validate.

    The exception message is treated as user-visible — keep it short and
    actionable. The pipeline surfaces these as the "Recipe definition"
    stage's failure entries in the punch list.
    """


# What a card or a recipe's dashboard may name in its values, substituted
# at install (``dashboard._substitute``): ``${role:<id>}`` the first bound
# entity, ``${roles:<id>}`` all of them, ``${device:<id>}`` the first one's
# device, ``${input:<id>}`` an input's value.
PLACEHOLDER_RE = re.compile(r"\$\{(role|roles|device|input):([a-zA-Z0-9_]+)\}")


# ── Role spec ───────────────────────────────────────────────────────


_ROLE_COUNT_MIN = 0
_ROLE_COUNT_MAX = 256  # belt-and-braces; no real recipe needs more

_VALID_KINDS: frozenset[str] = frozenset(
    {
        "binary_sensor",
        "sensor",
        "light",
        "switch",
        "cover",
        "lock",
        "media_player",
        "climate",
        "fan",
        "vacuum",
        "camera",
        "siren",
        "input_boolean",
        "input_number",
        "input_text",
        "input_select",
        "person",
        "device_tracker",
        "zone",
        # ``event`` entities are stateless trigger sources (buttons,
        # doorbells, appliance faults), not queryable devices — their
        # state is the last-fired timestamp and the payload rides in the
        # ``event_type`` attribute. A role of this kind is only useful
        # when the package consumes it as an automation trigger; templates
        # that read ``.state`` get a timestamp, not a value.
        "event",
        # ``notify`` entities are message targets (a Companion app phone
        # since core 2026.5). ``notify.send_message`` carries only a title
        # and a message, so recipes that need a tap action or a tag pair
        # the role with the ``mobile_app_notify_actions`` resolver.
        "notify",
        # What a dashboard recipe shows besides devices: the home's own
        # scenes to activate, its weather and its alarm panel.
        "scene",
        "weather",
        "alarm_control_panel",
    }
)


@dataclass(frozen=True, slots=True)
class RoleSpec:
    """Declarative description of one role the recipe needs to bind.

    Resolution is matchmaking, not negotiation: a role either resolves
    to a concrete list of entity_ids (between ``min_count`` and
    ``max_count``) or the pipeline halts and the user sees a "need more
    of X" punch-list item. There's no LLM in the loop deciding what's
    "close enough."

    Attributes:
        id: Stable identifier the templates reference (e.g.
            ``leak_sensors``). Must be a python-identifier shape so it
            plays nicely with Jinja.
        kind: HA domain the entity must belong to (``binary_sensor``,
            ``light``, ``cover``, ...). ``event`` is accepted for
            stateless trigger sources (buttons, appliance faults); such a
            role must be consumed as an automation trigger, since its
            state is only the last-fired timestamp.
        device_class: Optional HA device_class filter (e.g. ``moisture``,
            ``window``). Many domains overload entities — without this
            a ``binary_sensor`` role would match doorbells, leaks, and
            motion alike.
        integration: Optional integration (platform) filter, e.g.
            ``lg_thinq``. When set, only entities owned by that
            integration in the registry match. Use it for
            device-specific recipes where ``kind`` + ``device_class``
            is still too broad — an LG fridge door and a stick-on
            contact sensor both register as ``binary_sensor`` /
            ``door``, but only the fridge's is provided by
            ``lg_thinq``. Entities with no registry entry (so no known
            platform) never match a role that sets this.
        match: Optional case-insensitive regex, tested against both the
            entity_id and the friendly name. When set, only entities
            matching it qualify. Use it to pin a role to one entity
            among an integration's many of the same domain — e.g. an
            LG fridge exposes several ``sensor`` entities (water
            filter, fresh-air filter, ...), and ``water[ _]filter$``
            narrows to just the water-filter status. Matching name OR
            entity_id keeps it working if the homeowner renamed one.
        features: Optional list of capability strings the matched
            entity must support. Currently supports ``color`` (light
            must advertise an HS / RGB / RGBW / RGBWW colour mode).
        min_count / max_count: Inclusive bounds on how many entities
            must match. ``min_count=0`` makes the role optional; if
            nothing matches the pipeline doesn't fail, the templates
            just see an empty list. ``max_count`` of ``None`` means no
            upper bound — take everything that matches.
        description: Plain-prose explainer for the role. Shown under
            the role title in the wizard's right rail.
        title: Human-readable label for the role, e.g. ``"Leak
            sensor"`` instead of the python-identifier ``leak_sensors``.
            Falls back to humanised ``id`` (underscores → spaces,
            title-case) when omitted so authors aren't forced to
            duplicate the id.
        selection: ``"auto"`` (default) — every matched entity binds
            without asking. ``"required"`` — the wizard surfaces the
            candidates as toggles and the user must pick which to
            include. Use ``"required"`` when "all matches" is too
            broad an assumption (e.g. "bedroom lights" shouldn't grab
            every light in the home); use ``"auto"`` for the
            "all-of-them" cases (every moisture sensor, every cover).
    """

    id: str
    kind: str
    device_class: str | None = None
    integration: str | None = None
    match: str | None = None
    features: tuple[str, ...] = ()
    min_count: int = 1
    max_count: int | None = None
    description: str = ""
    title: str = ""
    selection: Literal["auto", "required"] = "auto"

    def validate(self) -> None:
        """Reject obviously-wrong specs at load time. Run once per role
        during manifest parse — we'd rather error on disk than render a
        garbage package.
        """
        if not self.id.isidentifier():
            raise ManifestError(
                f"role.id {self.id!r} must be a Python-identifier (letters, digits, underscore; not starting with a digit)"
            )
        if self.kind not in _VALID_KINDS:
            raise ManifestError(
                f"role {self.id!r}: unknown kind {self.kind!r} "
                f"(expected one of: {', '.join(sorted(_VALID_KINDS))})"
            )
        # HA integration/platform domains are lowercase [a-z0-9_] strings
        # that may start with a digit (e.g. 17track, 3_day_blinds) but
        # always carry at least one letter. Reject uppercase, punctuation,
        # and purely-numeric values the registry-platform match can't hit.
        if self.integration is not None and not re.fullmatch(
            r"[a-z0-9_]*[a-z][a-z0-9_]*", self.integration
        ):
            raise ManifestError(
                f"role {self.id!r}: integration {self.integration!r} must be a lowercase "
                "domain-shaped string (e.g. 'lg_thinq')"
            )
        # ``match`` must be a compilable regex — catch a bad pattern on disk
        # rather than throwing deep in the resolver's candidate scan.
        if self.match is not None:
            try:
                re.compile(self.match)
            except re.error as exc:
                raise ManifestError(
                    f"role {self.id!r}: match {self.match!r} is not a valid regex ({exc})"
                ) from exc
        if self.min_count < _ROLE_COUNT_MIN:
            raise ManifestError(f"role {self.id!r}: min_count={self.min_count} cannot be negative")
        if self.max_count is not None:
            if self.max_count < self.min_count:
                raise ManifestError(
                    f"role {self.id!r}: max_count={self.max_count} < min_count={self.min_count}"
                )
            if self.max_count > _ROLE_COUNT_MAX:
                raise ManifestError(
                    f"role {self.id!r}: max_count={self.max_count} exceeds cap {_ROLE_COUNT_MAX}"
                )
        if self.selection not in ("auto", "required"):
            raise ManifestError(
                f"role {self.id!r}: selection must be 'auto' or 'required', got {self.selection!r}"
            )


# ── Input spec ──────────────────────────────────────────────────────


# ``mapping`` is the one type no form can produce: a dict of values
# keyed by entity id, for a recipe that needs one answer PER selected
# device rather than one answer for the install. The Samsung wake
# recipe is the case — one MAC per television picked — and a scalar
# input caps such a recipe at a single device. It is resolver-only,
# enforced below.
#
# Literal-mode only: its keys are entity ids resolved at install, and
# ``recipes/rebind`` (group mode) swaps entities without re-running
# resolvers. ``load_manifest`` refuses the combination.
InputType = Literal["string", "number", "boolean", "select", "mapping"]

_VALID_INPUT_TYPES: frozenset[str] = frozenset({"string", "number", "boolean", "select", "mapping"})


@dataclass(frozen=True, slots=True)
class InputSpec:
    """Schema for one user-supplied form field.

    Inputs are the "human dials" of a recipe — anything the BOM can't
    auto-resolve. The wizard renders these as a form before the role
    resolution preview; defaults fill in so the user can install with
    one click if the recipe doesn't need ceremony.

    Attributes:
        id: Identifier the templates reference (``inputs.bedtime``).
            Must be a python identifier.
        type: One of ``string``, ``number``, ``boolean``, ``select``.
        label: Field label shown to the user.
        description: Optional helper text shown beneath the field.
        default: Default value used when the user doesn't override.
        required: When True (the default) the wizard refuses to submit
            with this field blank. When False, blank is allowed and the
            template sees ``None``.
        min / max: For ``number`` only — inclusive bounds the wizard
            enforces.
        choices: For ``select`` only — list of allowed values.
    """

    id: str
    type: InputType
    label: str
    description: str = ""
    default: Any = None
    required: bool = True
    min: float | None = None
    max: float | None = None
    choices: tuple[Any, ...] = ()
    # When set, the value is computed by a registered async resolver
    # (see ``selora_ai.recipes.resolvers``) instead of asked from the
    # user. The wizard hides resolver-driven inputs from the Settings
    # form; the pipeline runs the resolver before render so templates
    # can reference ``inputs.<id>`` exactly as if a human had typed it.
    resolver: str | None = None

    def validate(self) -> None:
        if not self.id.isidentifier():
            raise ManifestError(f"input.id {self.id!r} must be a Python-identifier")
        if self.type not in _VALID_INPUT_TYPES:
            raise ManifestError(
                f"input {self.id!r}: unknown type {self.type!r} "
                f"(expected one of: {', '.join(sorted(_VALID_INPUT_TYPES))})"
            )
        if self.type == "select" and not self.choices:
            raise ManifestError(f"input {self.id!r}: type='select' requires non-empty choices")
        if self.type != "select" and self.choices:
            raise ManifestError(f"input {self.id!r}: choices only allowed with type='select'")
        if self.type != "number" and (self.min is not None or self.max is not None):
            raise ManifestError(f"input {self.id!r}: min/max only allowed with type='number'")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ManifestError(f"input {self.id!r}: min={self.min} > max={self.max}")
        # A mapping is keyed by entity id, so only a resolver that has
        # seen the bindings can fill it. There is no form control for
        # one, and a hand-written default would be a guess at entity ids
        # in a home the author has never seen.
        if self.type == "mapping":
            if not self.resolver:
                raise ManifestError(
                    f"input {self.id!r}: type='mapping' requires a resolver — "
                    "the wizard can't render a form for one"
                )
            if self.default is not None and not isinstance(self.default, dict):
                raise ManifestError(
                    f"input {self.id!r}: type='mapping' default must be a mapping, "
                    f"got {type(self.default).__name__}"
                )


# ── Integration prereq ──────────────────────────────────────────────


# GitHub's own rules for an owner and a repository name: what the
# Marketplace resolves ``owner/repo`` against.
_REPOSITORY_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")


@dataclass(frozen=True, slots=True)
class MarketplaceSpec:
    """Where an integration the recipe needs comes from when it isn't there.

    With it, the wizard offers to download the integration from the Home
    Assistant Marketplace instead of telling the homeowner to go and find it.

    Attributes:
        repository: ``owner/repo`` as the Marketplace lists it.
        version: The release to install. Required: an integration is Python
            running inside Home Assistant, and a recipe is reviewed against
            one release of it, never whatever is newest on the day.
    """

    repository: str
    version: str

    def validate(self, domain: str) -> None:
        if not _REPOSITORY_RE.fullmatch(self.repository):
            raise ManifestError(
                f"integration {domain!r}: marketplace.repository must be 'owner/repo', "
                f"got {self.repository!r}"
            )
        if not self.version.strip():
            raise ManifestError(
                f"integration {domain!r}: marketplace.version is required — pin the release "
                "the recipe was tested with"
            )


@dataclass(frozen=True, slots=True)
class IntegrationSpec:
    """One required HA integration prereq.

    The pipeline checks each declared integration is loaded before
    rendering. If it isn't, the recipe halts at the prereq stage with a
    punch-list entry asking the user to install / configure it via the
    Integrations page. We deliberately do NOT trigger config flows
    automatically — that pulls the LLM-y "negotiate with the user"
    behaviour back in, and config flows often need credentials only the
    user has.
    """

    domain: str
    title: str = ""
    config_url: str = ""
    # Optional auto-setup spec. When present, the wizard's "Set up
    # <integration>" button drives the HA config flow directly via
    # backend orchestration instead of showing the form to the user.
    # Shape: ``{"values": {field: literal_value, ...},
    #          "resolved": {field: "<resolver_name>"}}`` — literals
    # are passed through as-is; resolved fields are computed via the
    # ``selora_ai.recipes.resolvers`` registry against HA state.
    auto_setup: dict[str, Any] | None = None
    # Optional: download it from the Marketplace when it isn't installed.
    marketplace: MarketplaceSpec | None = None

    def validate(self) -> None:
        if not self.domain or not self.domain.replace("_", "").isalnum():
            raise ManifestError(
                f"integration.domain {self.domain!r} must be a non-empty alphanumeric+underscore string"
            )
        if self.auto_setup is not None and not isinstance(self.auto_setup, dict):
            raise ManifestError(f"integration.auto_setup for {self.domain!r} must be a mapping")
        if self.marketplace is not None:
            self.marketplace.validate(self.domain)


# ── Binding spec (pre-pinned entities) ─────────────────────────────


@dataclass(frozen=True, slots=True)
class BindingSpec:
    """One pre-pinned entity for a role.

    Connect-authored installation manifests use this block to tell the
    integration "we already agreed on these devices with the customer
    — here's which entity_id each one will land at." The pipeline then
    runs as a *check*, not a *negotiation*: each pin is either present
    and matches the role filter (locked-bound), present but doesn't
    match (hard error), or missing (waiting-on punch list entry).

    Attributes:
        entity_id: The entity id the device should expose once paired.
            Authoritative — the resolver looks this up by name.
        device_class: Optional. Surfaced to the field tech in the
            "waiting on" card so they know what kind of device to
            pair.
        manufacturer / model: Optional. Same purpose — helps the tech
            identify the right hardware in the box.
        integration: Optional. Names the HA integration the device
            ships through (``zha``, ``zwave_js``, ``hue``); helps the
            tech know which workflow to use.
        identifier: Optional opaque vendor identifier (Z-Wave node id,
            ZHA IEEE, MAC, …). The pipeline doesn't try to match on
            this — it's purely informational so the tech can
            cross-reference the device card with the manifest.
        note: Optional free-text the recipe author can include for
            site-specific context (room, position, etc.).
    """

    entity_id: str
    device_class: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    integration: str | None = None
    identifier: str | None = None
    note: str = ""

    def validate(self, role_id: str) -> None:
        # entity_id must be of the form ``<domain>.<object>`` — HA's
        # universal entity-id grammar. Anything else is a malformed
        # binding and we'd rather reject it on disk than chase a
        # mysterious resolver miss at install time.
        if not self.entity_id or "." not in self.entity_id:
            raise ManifestError(
                f"binding entity_id {self.entity_id!r} in role "
                f"{role_id!r} must be of the form 'domain.object_id'"
            )


# ── Dashboard card spec ─────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class CardResourceSpec:
    """Where a ``custom:`` card's JavaScript comes from.

    Declaring this is what lets a recipe install its own card instead of
    telling the homeowner to go and fetch it: the pipeline downloads the
    pinned file, serves it, and registers it as a Lovelace resource.

    Attributes:
        name: Identifier for the bundle, used in the stored filename and
            in anything the homeowner is shown.
        url: Direct HTTPS link to the bundle, on GitHub. Pin a release
            asset, never a branch or ``latest`` — the point is that a
            given recipe version always installs the same bytes.
        version: Version tag, carried into the filename so upgrading a
            recipe's pinned card doesn't collide with a browser's cache
            of the old module URL.
        sha256: Digest of the file. Optional in the schema so a recipe
            can be authored before the digest is known, but omitting it
            means unverified JavaScript reaches the frontend, so treat
            it as required in review.
    """

    name: str
    url: str
    version: str = ""
    sha256: str = ""

    def validate(self) -> None:
        if not self.name.strip():
            raise ManifestError("dashboard.resource.name is required")
        if not self.url.strip():
            raise ManifestError("dashboard.resource.url is required")
        if not self.url.startswith("https://"):
            raise ManifestError(f"dashboard.resource.url must be https, got {self.url!r}")
        if self.sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", self.sha256.strip()):
            raise ManifestError("dashboard.resource.sha256 must be a 64-character hex digest")
        if not self.version.strip() and not self.sha256.strip():
            # Without one of these the stored filename never changes, and
            # an already-registered URL reads as "the home has this" — so
            # a later revision of the recipe could never reach a home that
            # installed the first one.
            raise ManifestError(
                "dashboard.resource needs a version or a sha256 so a revised "
                "recipe can replace what an earlier one installed"
            )


@dataclass(frozen=True, slots=True)
class DashboardCardSpec:
    """Optional ``dashboard:`` block — a single Lovelace card the recipe
    drops onto a dashboard as its final install step.

    This closes the "recipe creates a helper but leaves tapping it up to
    you" gap: instead of README prose telling the user to add a card by
    hand, the pipeline inserts it via HA's Lovelace storage API (a
    deterministic, reversible write — no LLM in the loop).

    Attributes:
        card: The raw Lovelace card config (``type`` required). Values
            may carry ``${role:<id>}`` / ``${device:<id>}`` /
            ``${input:<id>}`` placeholders that the apply stage
            substitutes against the resolved bindings + input values
            before insertion. ``${device:<id>}`` yields the device the
            role's first bound entity belongs to, for the custom cards
            that target a device rather than an entity.
        target: Dashboard ``url_path`` to insert into. ``None`` (the
            default) targets the user's default dashboard.
        view: Which view to append the card to — an integer index or a
            view title string. Defaults to the first view.
        resource: Where to get the card's JavaScript when it isn't
            installed. With it, the install fetches and registers the
            bundle; without it, a card whose element is missing is
            withheld and the homeowner told what to install.
        requires_resource: For ``custom:`` cards, a fragment matched
            against the URLs of Home Assistant's registered Lovelace
            resources to decide whether the card's JS is installed
            (``toothbrush-card`` matches
            ``/hacsfiles/toothbrush-card/toothbrush-card.js``). Declare
            it whenever the bundle is named for its project rather than
            its card, since the default is to look for the element name
            itself. Home Assistant registers resources by URL and only
            the browser knows which elements a bundle defines, so this
            can only ever be the author's best identifier — an
            unrecognised resource means the card is withheld with
            instructions, never that the install fails.

    Only storage-mode dashboards are writable; YAML-mode dashboards are
    read-only, so the apply stage skips them and falls back to the
    recipe's manual instructions.
    """

    card: dict[str, Any]
    target: str | None = None
    view: int | str = 0
    requires_resource: str = ""
    resource: CardResourceSpec | None = None

    def validate(self) -> None:
        if not isinstance(self.card, dict) or not self.card:
            raise ManifestError("dashboard.card must be a non-empty mapping")
        if not str(self.card.get("type", "")).strip():
            raise ManifestError("dashboard.card.type is required")
        if not isinstance(self.view, (int, str)):
            raise ManifestError("dashboard.view must be an integer index or a view title")
        if not isinstance(self.requires_resource, str):
            raise ManifestError("dashboard.requires_resource must be a string")
        if self.resource is not None:
            self.resource.validate()


@dataclass(frozen=True, slots=True)
class OwnedDashboardSpec:
    """A whole dashboard the recipe creates and owns: ``dashboard`` with
    ``views``, laid out like Home Assistant's own dashboard (its settings
    beside its views), and under ``dashboard.uses`` what it takes from the
    integration's shared dashboard helpers rather than ships itself.

    Unlike a placed card, the recipe writes the entire document: created
    at ``url_path`` on install, rewritten on every update and
    Reconfigure, deleted on uninstall. It never writes into a dashboard
    it did not create.

    Attributes:
        url_path: Where the dashboard lives, as Home Assistant's slug of
            what the manifest asks (it requires a hyphen in it, checked at
            install with HA's own rules).
        title / icon / show_in_sidebar / require_admin: The dashboard's
            settings, as Settings → Dashboards has them.
        views: The Lovelace views, verbatim except for the
            ``${role:…}`` / ``${device:…}`` / ``${input:…}``
            placeholders substituted at install.
        preview: A bundle-relative picture of the finished dashboard
            (PNG, JPEG or WebP, at most ``PREVIEW_MAX_BYTES``), which the
            wizard shows before the install and on its last step. Empty
            when the recipe ships none.
        fullscreen / keep_awake / return_after / fonts: ``uses``, how the
            dashboard shows, applied in the browser by the integration's dashboard
            helper (``dashboard_display.py``) so no card carries its own
            copy: Home Assistant's sidebar and toolbar hidden, the screen
            kept on, a browser that drifted to another page brought back
            after ``return_after`` idle minutes (0 is never), and the
            bundled fonts (``fonts.DASHBOARD_FONTS``) the card uses.
    """

    url_path: str
    title: str
    icon: str = ""
    show_in_sidebar: bool = True
    require_admin: bool = False
    views: tuple[dict[str, Any], ...] = ()
    preview: str = ""
    fullscreen: bool = False
    keep_awake: bool = False
    return_after: int = 0
    fonts: tuple[str, ...] = ()

    def validate(self) -> None:
        if not self.url_path:
            raise ManifestError("dashboard.url_path is required")
        if not self.title:
            raise ManifestError("dashboard.title is required")
        if not self.views:
            raise ManifestError("dashboard.views must list at least one view")
        if not 0 <= self.return_after <= RETURN_AFTER_MAX_MINUTES:
            raise ManifestError(
                f"dashboard.uses.return_after must be 0 to {RETURN_AFTER_MAX_MINUTES} minutes"
            )
        if self.return_after and not self.fullscreen:
            raise ManifestError(
                "dashboard.uses.return_after needs fullscreen: a browser comes back "
                "only while this dashboard is its full screen display"
            )
        unknown = sorted(set(self.fonts) - DASHBOARD_FONTS)
        if unknown:
            raise ManifestError(
                f"dashboard.uses.fonts: unknown {', '.join(unknown)}; "
                f"bundled fonts are {', '.join(sorted(DASHBOARD_FONTS))}"
            )


# A day: past it, "come back when idle" is not what anyone meant.
RETURN_AFTER_MAX_MINUTES = 1440

# The wizard receives the preview inline with the recipe's details, so
# it stays small. Raster formats only: an SVG can carry script.
PREVIEW_MAX_BYTES = 1024 * 1024
PREVIEW_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

AssetResource = Literal["module", "css"]

_ASSET_SUFFIXES: dict[str, tuple[str, ...]] = {"module": (".js", ".mjs"), "css": (".css",)}

# A version becomes a directory name when the recipe ships assets.
_PATH_SAFE_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")


@dataclass(frozen=True, slots=True)
class AssetSpec:
    """One file or directory from the bundle, served by Home Assistant.

    Assets land under ``/selora_ai_resources/<slug>/<version>/<path>``.
    ``resource`` additionally registers a file as a Lovelace resource:
    ``module`` for a card's JavaScript, ``css`` for a stylesheet such as
    the ``@font-face`` rules (a browser ignores those inside a card's
    shadow root, so they must reach the document).
    """

    path: str
    resource: AssetResource | None = None


# ── Manifest ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Manifest:
    """A loaded, validated recipe manifest.

    Construction goes via :func:`load_manifest`, never the constructor
    directly — validation is intentionally up-front so downstream
    pipeline stages can assume the manifest is well-formed.
    """

    slug: str
    version: str
    title: str
    # Short one-line blurb shown directly under the recipe title in the
    # wizard. Optional — falls back to the first sentence of
    # ``description`` when missing.
    tagline: str
    description: str
    author: str
    # ISO-8601 date the version was released. Surfaced in the wizard
    # header for context. Optional.
    released: str
    # Lowest Selora AI integration version that ships the features this
    # recipe relies on (e.g. integration-scoped roles, the ``event``
    # role kind). A recipe requiring a newer integration than the one
    # installed is hidden from the catalog — see ``version_gate``. Blank
    # (the default) means "runs on any version". Semver-style string.
    min_integration_version: str
    # Short keyword tags rendered as pills under the title (``safety``,
    # ``water``, ``alerts``…). Pure display metadata; the pipeline
    # never reads them.
    tags: tuple[str, ...]
    roles: tuple[RoleSpec, ...]
    inputs: tuple[InputSpec, ...]
    integrations: tuple[IntegrationSpec, ...]
    # Pre-pinned entity bindings keyed by role id. Connect-authored
    # installation manifests populate this so the field tech doesn't
    # have to pick on D-Day — pinned entities lock to the role, missing
    # ones surface as waiting-on punch entries. Empty dict (the
    # default) means "no pins, treat every role as freely selectable."
    bindings: dict[str, tuple[BindingSpec, ...]] = field(default_factory=dict)
    # Relative paths (from the bundle root) of Jinja template files to
    # render. Order matters only for cosmetic concatenation of the
    # rendered YAML — HA's package loader merges by top-level key, not
    # by line order.
    package_files: tuple[str, ...] = ()
    # ── Recipe-engine v3 prototype flag ────────────────────────
    # ``literal`` (default): bindings are baked into the rendered
    # package YAML as concrete entity_ids. Atomic install/uninstall,
    # but updating a binding requires re-running the wizard so the
    # package re-renders.
    #
    # ``group``: bindings live in an HA ``group:`` section emitted as
    # part of the package. Templates reference ``groups.<role_id>``
    # (resolves to ``group.selora_<slug>_<role_id>``) instead of
    # literal entity lists. Updating a binding = updating the group's
    # member list — no re-render needed. Behaviour package and groups
    # share one file so uninstall stays atomic.
    binding_mode: Literal["literal", "group"] = "literal"
    # Optional final-stage Lovelace card. When set, the install pipeline
    # inserts this card onto a dashboard after the package reloads.
    # ``None`` means the recipe surfaces no dashboard affordance.
    dashboard: DashboardCardSpec | None = None
    # ``dashboard`` with ``views``: a whole dashboard this recipe creates and owns.
    # Exclusive with ``dashboard`` (a single placed card).
    owned_dashboard: OwnedDashboardSpec | None = None
    # Files from the bundle served by Home Assistant (a card's JS, its
    # fonts), some registered as Lovelace resources.
    assets: tuple[AssetSpec, ...] = ()
    # A bundle-relative picture of what the recipe looks like installed,
    # for a recipe that owns no dashboard (a theme). A dashboard recipe
    # gives its picture as ``dashboard.preview``.
    preview: str = ""
    # Full raw manifest dict — preserved for templates that want to read
    # an unschematized field. Should be considered opaque downstream.
    raw: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)


def _coerce_role(data: Any) -> RoleSpec:
    if not isinstance(data, dict):
        raise ManifestError(f"role entry must be a mapping, got {type(data).__name__}")
    try:
        role = RoleSpec(
            id=str(data.get("id", "")).strip(),
            kind=str(data.get("kind", "")).strip(),
            device_class=(str(data["device_class"]).strip() if data.get("device_class") else None),
            integration=(str(data["integration"]).strip() if data.get("integration") else None),
            match=(str(data["match"]) if data.get("match") else None),
            features=tuple(str(f).strip() for f in (data.get("features") or [])),
            min_count=int(data.get("min_count", 1)),
            max_count=(int(data["max_count"]) if data.get("max_count") is not None else None),
            description=str(data.get("description", "")),
            title=str(data.get("title", "")).strip(),
            selection=str(data.get("selection", "auto")).strip().lower(),  # type: ignore[arg-type]
        )
    except (ValueError, TypeError) as exc:
        # Non-numeric min_count/max_count etc. Raise ManifestError so the
        # loader skips this one bundle instead of failing the whole list.
        raise ManifestError(f"invalid role entry: {exc}") from exc
    role.validate()
    return role


def _coerce_input(data: Any) -> InputSpec:
    if not isinstance(data, dict):
        raise ManifestError(f"input entry must be a mapping, got {type(data).__name__}")
    try:
        spec = InputSpec(
            id=str(data.get("id", "")).strip(),
            type=str(data.get("type", "")).strip(),  # type: ignore[arg-type]
            label=str(data.get("label", "")),
            description=str(data.get("description", "")),
            default=data.get("default"),
            required=bool(data.get("required", True)),
            resolver=(str(data["resolver"]).strip() if data.get("resolver") else None),
            min=(float(data["min"]) if data.get("min") is not None else None),
            max=(float(data["max"]) if data.get("max") is not None else None),
            choices=tuple(data.get("choices") or ()),
        )
    except (ValueError, TypeError) as exc:
        # Non-numeric min/max etc. Raise ManifestError so the loader skips
        # this one bundle instead of failing the whole list.
        raise ManifestError(f"invalid input entry: {exc}") from exc
    spec.validate()
    return spec


def _coerce_integration(data: Any) -> IntegrationSpec:
    if isinstance(data, str):
        # Shorthand: just the domain name.
        spec = IntegrationSpec(domain=data.strip())
    elif isinstance(data, dict):
        auto_setup = data.get("auto_setup")
        if auto_setup is not None and not isinstance(auto_setup, dict):
            raise ManifestError(f"integration {data.get('domain')!r}: auto_setup must be a mapping")
        raw_marketplace = data.get("marketplace")
        if raw_marketplace is not None and not isinstance(raw_marketplace, dict):
            raise ManifestError(
                f"integration {data.get('domain')!r}: marketplace must be a mapping"
            )
        spec = IntegrationSpec(
            domain=str(data.get("domain", "")).strip(),
            title=str(data.get("title", "")),
            config_url=str(data.get("config_url", "")),
            auto_setup=auto_setup,
            marketplace=(
                MarketplaceSpec(
                    repository=str(raw_marketplace.get("repository", "")).strip(),
                    version=str(raw_marketplace.get("version", "")).strip(),
                )
                if raw_marketplace is not None
                else None
            ),
        )
    else:
        raise ManifestError(
            f"integration entry must be a string or mapping, got {type(data).__name__}"
        )
    spec.validate()
    return spec


def _coerce_dashboard(data: Any) -> DashboardCardSpec | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ManifestError(f"dashboard must be a mapping, got {type(data).__name__}")
    card = data.get("card")
    if not isinstance(card, dict):
        raise ManifestError("dashboard.card must be a mapping")
    target_raw = data.get("target")
    # ``default`` is sugar for "the default dashboard" (url_path None).
    target = (
        None
        if target_raw is None or str(target_raw).strip().lower() in ("", "default")
        else str(target_raw).strip()
    )
    # Type-checked here rather than in validate(): str() would turn a list
    # or a mapping into a plausible-looking fragment that silently matches
    # nothing, and the manifest is the place to catch an authoring slip.
    requires_resource = data.get("requires_resource")
    if requires_resource is not None and not isinstance(requires_resource, str):
        raise ManifestError(
            f"dashboard.requires_resource must be a string, got {type(requires_resource).__name__}"
        )
    raw_resource = data.get("resource")
    if raw_resource is not None and not isinstance(raw_resource, dict):
        raise ManifestError(
            f"dashboard.resource must be a mapping, got {type(raw_resource).__name__}"
        )
    resource = (
        CardResourceSpec(
            name=str(raw_resource.get("name", "")).strip(),
            url=str(raw_resource.get("url", "")).strip(),
            version=str(raw_resource.get("version", "") or "").strip(),
            sha256=str(raw_resource.get("sha256", "") or "").strip(),
        )
        if raw_resource is not None
        else None
    )
    spec = DashboardCardSpec(
        card=dict(card),
        target=target,
        view=data.get("view", 0),
        requires_resource=(requires_resource or "").strip(),
        resource=resource,
    )
    spec.validate()
    return spec


def _validate_package_files(
    files: list[Any], root: Path, *, optional: bool = False
) -> tuple[str, ...]:
    """Reject path traversal, missing files, non-Jinja-suffix entries.

    ``optional``: the recipe has a result without a package (a dashboard
    it owns), so an empty list is allowed."""
    if not files:
        if optional:
            return ()
        raise ManifestError("package_files must list at least one template")
    out: list[str] = []
    for entry in files:
        if not isinstance(entry, str):
            raise ManifestError(f"package_files entry must be a string, got {type(entry).__name__}")
        rel = entry.strip()
        if not rel:
            raise ManifestError("package_files entry must not be empty")
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise ManifestError(
                f"package_files entry {rel!r}: absolute paths and '..' traversal are refused"
            )
        target = (root / rel).resolve()
        if not str(target).startswith(str(root.resolve())):
            raise ManifestError(f"package_files entry {rel!r}: resolves outside the bundle")
        if not target.is_file():
            raise ManifestError(f"package_files entry {rel!r}: file not found at {target}")
        if not (rel.endswith(".yaml.j2") or rel.endswith(".yml.j2")):
            raise ManifestError(f"package_files entry {rel!r}: must end with .yaml.j2 or .yml.j2")
        out.append(rel)
    return tuple(out)


def load_manifest(bundle_root: Path) -> Manifest:
    """Read, parse, and validate ``<bundle_root>/manifest.yaml``.

    Raises :class:`ManifestError` with a single-sentence reason on any
    structural problem. Callers should treat ManifestError as the
    pipeline's "Recipe definition" stage failure.
    """
    if not bundle_root.is_dir():
        raise ManifestError(f"bundle root not a directory: {bundle_root}")
    manifest_path = bundle_root / "manifest.yaml"
    if not manifest_path.is_file():
        # Friendly fallback for ``.yml``.
        alt = bundle_root / "manifest.yml"
        if alt.is_file():
            manifest_path = alt
        else:
            raise ManifestError(f"manifest.yaml not found in bundle: {bundle_root}")
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"could not read {manifest_path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ManifestError(f"manifest is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(
            f"manifest.yaml must parse to a mapping at the top level, got {type(data).__name__}"
        )

    slug = str(data.get("slug", "")).strip()
    if not slug or not all(c.isalnum() or c in "-_" for c in slug):
        raise ManifestError(
            f"slug {slug!r} must be a non-empty string of alphanumerics, '-', and '_'"
        )
    version = str(data.get("version", "")).strip()
    if not version:
        raise ManifestError("version is required (semver-style string)")
    title = str(data.get("title", slug)).strip()
    description = str(data.get("description", "")).strip()
    author = str(data.get("author", "")).strip()

    roles = tuple(_coerce_role(r) for r in (data.get("roles") or []))
    role_ids = {r.id for r in roles}
    if len(role_ids) != len(roles):
        raise ManifestError("role.id values must be unique within a manifest")

    inputs = tuple(_coerce_input(i) for i in (data.get("inputs") or []))
    input_ids = {i.id for i in inputs}
    if len(input_ids) != len(inputs):
        raise ManifestError("input.id values must be unique within a manifest")

    integrations = tuple(_coerce_integration(it) for it in (data.get("integrations") or []))

    raw_dashboard = data.get("dashboard")
    # ``views`` means the recipe writes a whole dashboard, laid out like
    # Home Assistant's own (settings beside the views); ``card`` places
    # one card on a dashboard the homeowner picks.
    owns_dashboard = isinstance(raw_dashboard, dict) and "views" in raw_dashboard

    # A recipe that writes a whole dashboard may have nothing else to
    # install: the dashboard is its result.
    package_files = _validate_package_files(
        data.get("package_files") or [], bundle_root, optional=owns_dashboard
    )

    bindings = _coerce_bindings(data.get("bindings") or {}, role_ids)

    tagline = str(data.get("tagline", "")).strip()
    released = str(data.get("released", "")).strip()
    min_integration_version = str(data.get("min_integration_version", "")).strip()
    if min_integration_version and _release_tuple(min_integration_version) is None:
        raise ManifestError(
            f"min_integration_version {min_integration_version!r} must be a "
            "semver-style string (e.g. '0.12.0')"
        )
    tags_raw = data.get("tags") or []
    if not isinstance(tags_raw, list):
        raise ManifestError(f"tags must be a list of strings, got {type(tags_raw).__name__}")
    tags = tuple(str(t).strip() for t in tags_raw if str(t).strip())

    binding_mode = str(data.get("binding_mode", "literal")).strip().lower()
    if binding_mode not in ("literal", "group"):
        raise ManifestError(f"binding_mode must be 'literal' or 'group', got {binding_mode!r}")
    # A mapping's keys are the entity ids bound at install. Group mode
    # exists so ``recipes/rebind`` can swap those entities later, and
    # rebind only rewrites group membership — it doesn't re-run
    # resolvers or re-render — so the mapping would keep answering for
    # the old devices while the rebind reports success. Refuse the
    # combination here rather than let it go stale silently.
    if binding_mode == "group" and (mapped := [i.id for i in inputs if i.type == "mapping"]):
        raise ManifestError(
            f"input {mapped[0]!r}: type='mapping' is not supported with binding_mode='group' "
            "— rebinding would leave its per-device values pointing at the old devices"
        )

    if owns_dashboard and isinstance(raw_dashboard, dict):
        dashboard = None
        owned_dashboard = _coerce_owned_dashboard(raw_dashboard)
        _validate_preview(owned_dashboard.preview, bundle_root)
        _validate_placeholders(
            "dashboard.views", owned_dashboard.views, role_ids, input_ids, lists=True
        )
        # Rebind rewrites only the package's groups, never the dashboard,
        # so the dashboard would keep showing the devices it was written for.
        if binding_mode == "group":
            raise ManifestError(
                "binding_mode='group' is not supported with dashboard.views — rebinding "
                "would leave the dashboard showing the old devices"
            )
    else:
        dashboard = _coerce_dashboard(raw_dashboard)
        owned_dashboard = None
        if dashboard is not None:
            _validate_placeholders(
                "dashboard.card", dashboard.card, role_ids, input_ids, lists=False
            )

    preview = str(data.get("preview", "") or "").strip()
    if preview and owned_dashboard is not None:
        raise ManifestError("preview: a dashboard recipe gives its picture as dashboard.preview")
    _validate_preview(preview, bundle_root, "preview")

    assets = _validate_assets(data.get("assets") or [], bundle_root)
    if assets and not _PATH_SAFE_VERSION_RE.fullmatch(version):
        raise ManifestError(
            f"version {version!r} names the directory the assets are served from: "
            "letters, digits, '.', '_', '+' and '-' only"
        )

    return Manifest(
        slug=slug,
        version=version,
        title=title,
        tagline=tagline,
        description=description,
        author=author,
        released=released,
        min_integration_version=min_integration_version,
        tags=tags,
        roles=roles,
        inputs=inputs,
        integrations=integrations,
        bindings=bindings,
        package_files=package_files,
        binding_mode=binding_mode,  # type: ignore[arg-type]
        dashboard=dashboard,
        owned_dashboard=owned_dashboard,
        assets=assets,
        preview=preview,
        raw=data,
    )


_DASHBOARD_KEYS = frozenset(
    {"url_path", "title", "icon", "show_in_sidebar", "require_admin", "preview", "uses", "views"}
)
# What a dashboard may use from the integration's shared helpers.
_USES_KEYS = frozenset({"fullscreen", "keep_awake", "return_after", "fonts"})


def _refuse_unknown(where: str, data: dict[str, Any], known: frozenset[str]) -> None:
    """A misplaced key (``fullscreen`` beside the views rather than under
    ``uses``) would otherwise be ignored without a word."""
    unknown = sorted(set(data) - known)
    if unknown:
        raise ManifestError(
            f"{where}: unknown {', '.join(unknown)}; expected {', '.join(sorted(known))}"
        )


def _coerce_owned_dashboard(data: dict[str, Any]) -> OwnedDashboardSpec:
    if "card" in data:
        raise ManifestError(
            "dashboard.views and dashboard.card are exclusive: a recipe either creates "
            "a dashboard or places one card"
        )
    _refuse_unknown("dashboard", data, _DASHBOARD_KEYS)
    uses = data.get("uses") or {}
    if not isinstance(uses, dict):
        raise ManifestError("dashboard.uses must be a mapping")
    _refuse_unknown("dashboard.uses", uses, _USES_KEYS)
    views = data.get("views")
    if not isinstance(views, list) or not all(isinstance(v, dict) for v in views):
        raise ManifestError("dashboard.views must be a list of mappings")
    # Home Assistant creates the dashboard at the slug of what is asked, and
    # the install records that: compared with the raw value, every update of
    # a recipe asking for "packers_fan" would read as a move from /packers-fan.
    from ..dashboard_manager import _dashboard_slug  # noqa: PLC0415

    raw_url_path = str(data.get("url_path", "")).strip()
    spec = OwnedDashboardSpec(
        url_path=_dashboard_slug("", raw_url_path) if raw_url_path else "",
        title=str(data.get("title", "")).strip(),
        icon=str(data.get("icon", "") or "").strip(),
        show_in_sidebar=bool(data.get("show_in_sidebar", True)),
        require_admin=bool(data.get("require_admin", False)),
        views=tuple(dict(v) for v in views),
        preview=str(data.get("preview", "") or "").strip(),
        fullscreen=_flag(uses, "fullscreen"),
        keep_awake=_flag(uses, "keep_awake"),
        return_after=_minutes(uses.get("return_after", 0)),
        fonts=_font_ids(uses.get("fonts") or []),
    )
    spec.validate()
    return spec


def _validate_placeholders(
    where: str, value: Any, role_ids: set[str], input_ids: set[str], *, lists: bool
) -> None:
    """Every placeholder names a role or input the manifest declares, so a
    typo fails at load instead of installing an empty card.

    ``${roles:<id>}`` stands for a list, so it must be a whole value, and
    only where ``lists`` (a dashboard the recipe owns, which builds the
    list's items)."""
    if isinstance(value, dict):
        for v in value.values():
            _validate_placeholders(where, v, role_ids, input_ids, lists=lists)
        return
    if isinstance(value, list | tuple):
        for v in value:
            _validate_placeholders(where, v, role_ids, input_ids, lists=lists)
        return
    if not isinstance(value, str):
        return
    for match in PLACEHOLDER_RE.finditer(value):
        kind, name = match.group(1), match.group(2)
        known = input_ids if kind == "input" else role_ids
        if name not in known:
            noun = "input" if kind == "input" else "role"
            raise ManifestError(f"{where}: {match.group(0)} names no {noun} {name!r}")
        if kind == "roles" and not lists:
            raise ManifestError(f"{where}: {match.group(0)} is only supported in dashboard.views")
        if kind == "roles" and match.group(0) != value:
            raise ManifestError(
                f"{where}: {match.group(0)} stands for a list, so it must be the whole value"
            )


def _flag(uses: dict[str, Any], key: str) -> bool:
    value = uses.get(key, False)
    if not isinstance(value, bool):
        raise ManifestError(f"dashboard.uses.{key} must be true or false")
    return value


def _minutes(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError("dashboard.uses.return_after must be a whole number of minutes")
    return value


def _font_ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ManifestError("dashboard.uses.fonts must be a list of font ids")
    return tuple(dict.fromkeys(v.strip() for v in value if v.strip()))


def _validate_preview(rel: str, root: Path, key: str = "dashboard.preview") -> None:
    """The preview is a small raster image inside the bundle."""
    if not rel:
        return
    where = f"{key} {rel!r}"
    if rel.startswith("/") or ".." in Path(rel).parts:
        raise ManifestError(f"{where}: absolute paths and '..' are refused")
    target = (root / rel).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ManifestError(f"{where}: resolves outside the bundle")
    if not target.is_file():
        raise ManifestError(f"{where}: not found in the bundle")
    if target.suffix.lower() not in PREVIEW_MEDIA_TYPES:
        raise ManifestError(f"{where}: must be a PNG, JPEG or WebP image")
    if target.stat().st_size > PREVIEW_MAX_BYTES:
        raise ManifestError(f"{where}: larger than {PREVIEW_MAX_BYTES // 1024} KB")


def _validate_assets(entries: list[Any], root: Path) -> tuple[AssetSpec, ...]:
    """Each asset is a file or directory inside the bundle; a registered
    one is a file of the type it registers as."""
    if not isinstance(entries, list):
        raise ManifestError("assets must be a list")
    out: list[AssetSpec] = []
    bundle = root.resolve()
    for entry in entries:
        if isinstance(entry, str):
            rel, resource = entry, None
        elif isinstance(entry, dict):
            rel, resource = str(entry.get("path", "")), entry.get("resource")
        else:
            raise ManifestError(f"assets entry must be a string or mapping, got {entry!r}")
        rel = rel.strip().rstrip("/")
        if not rel:
            raise ManifestError("assets entry must name a path")
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise ManifestError(f"assets entry {rel!r}: absolute paths and '..' are refused")
        target = (root / rel).resolve()
        if not target.is_relative_to(bundle):
            raise ManifestError(f"assets entry {rel!r}: resolves outside the bundle")
        if not target.exists():
            raise ManifestError(f"assets entry {rel!r}: not found in the bundle")
        if resource is not None:
            if resource not in _ASSET_SUFFIXES:
                raise ManifestError(
                    f"assets entry {rel!r}: resource must be 'module' or 'css', got {resource!r}"
                )
            if not target.is_file() or target.suffix.lower() not in _ASSET_SUFFIXES[resource]:
                raise ManifestError(
                    f"assets entry {rel!r}: a {resource} resource must be a "
                    f"{' or '.join(_ASSET_SUFFIXES[resource])} file"
                )
        out.append(AssetSpec(path=rel, resource=resource))
    return tuple(out)


def _coerce_binding(role_id: str, data: Any) -> BindingSpec:
    if isinstance(data, str):
        # Shorthand: bare entity_id with no identity hints. Connect
        # manifests usually carry the structured form, but a recipe
        # author working by hand may want to write just the id.
        spec = BindingSpec(entity_id=data.strip())
    elif isinstance(data, dict):
        ident = data.get("identity") or {}
        if not isinstance(ident, dict):
            raise ManifestError(
                f"binding {data.get('entity_id')!r} in role {role_id!r}: identity must be a mapping"
            )
        spec = BindingSpec(
            entity_id=str(data.get("entity_id", "")).strip(),
            device_class=(str(ident["device_class"]) if ident.get("device_class") else None),
            manufacturer=(str(ident["manufacturer"]) if ident.get("manufacturer") else None),
            model=(str(ident["model"]) if ident.get("model") else None),
            integration=(str(ident["integration"]) if ident.get("integration") else None),
            identifier=(str(ident["identifier"]) if ident.get("identifier") else None),
            note=str(data.get("note", "")),
        )
    else:
        raise ManifestError(
            f"binding entry in role {role_id!r} must be a string or mapping, "
            f"got {type(data).__name__}"
        )
    spec.validate(role_id)
    return spec


def _coerce_bindings(data: Any, role_ids: set[str]) -> dict[str, tuple[BindingSpec, ...]]:
    """Coerce + validate the manifest's optional ``bindings:`` block.

    Cross-checks every key against the declared role ids so a typo
    (``bedroom_light`` vs ``bedroom_lights``) fails on load instead of
    silently being ignored by the resolver.
    """
    if not data:
        return {}
    if not isinstance(data, dict):
        raise ManifestError(
            f"bindings must be a mapping of role_id -> [entries], got {type(data).__name__}"
        )
    out: dict[str, tuple[BindingSpec, ...]] = {}
    for role_id, entries in data.items():
        if role_id not in role_ids:
            raise ManifestError(
                f"bindings references unknown role {role_id!r} (declared roles: "
                f"{', '.join(sorted(role_ids))})"
            )
        if not isinstance(entries, list):
            raise ManifestError(f"bindings.{role_id} must be a list, got {type(entries).__name__}")
        coerced = tuple(_coerce_binding(role_id, e) for e in entries)
        # Reject duplicate entity_ids within a role — they'd double-
        # bind silently and inflate the count check.
        seen: set[str] = set()
        for b in coerced:
            if b.entity_id in seen:
                raise ManifestError(f"bindings.{role_id}: duplicate entity_id {b.entity_id!r}")
            seen.add(b.entity_id)
        out[role_id] = coerced
    return out
