"""Read and edit Lovelace dashboard content — views and cards.

Backs the chat tools that answer "what's on my dashboard", "put the thermostat
next to the lights", and "give me a page for the garage".

What is reachable, and what is not:

* **A dashboard's config is read/write.** ``LovelaceStorage.async_load`` /
  ``async_save`` round-trip the whole document, so views and cards are fully
  editable. Everything here works on that document.
* **A dashboard ENTRY is reachable only through its websocket commands.**
  ``DashboardsCollection`` — which owns adding and deleting dashboards — is a
  local inside ``lovelace.async_setup``, never put in ``hass.data``. The
  ``lovelace/dashboards/*`` command handlers it registers are bound to it, so
  ``_dashboards_collection`` recovers it from the websocket command registry.
  MCP creates and deletes through that directly; chat proposes and the panel
  performs it after the user confirms. See ``docs/dev/dashboards.md``.

Three properties of the document shape drive most of the code here:

* **Nothing is validated server-side.** Lovelace storage is free-form JSON; the
  frontend owns the schema. So view ``title`` and ``path`` are *not* unique, and
  a resolver that takes the first match will edit an arbitrary page. Only the
  index is a guaranteed handle.
* **A sections view keeps its cards somewhere else.** A classic view holds them
  at ``view["cards"]``; a ``type: sections`` view holds them at
  ``view["sections"][n]["cards"]`` and ignores a top-level ``cards`` key
  entirely. Card addressing is therefore a flat index across every card list in
  the view, not an index into one of them.
* **The UI writes this document too.** Saving is read-modify-write of the whole
  config, so a card index captured in one call means nothing by the next one.
  Every edit carries a content fingerprint that is re-checked against the
  freshly-loaded document immediately before the save. ``DASHBOARD_LOCK`` (in
  ``helpers``, shared with the recipe install stage) covers the writers we own.
"""

from __future__ import annotations

from collections import Counter
import contextlib
import copy
import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote
import uuid

from .const import MAX_TOOL_RESULT_CHARS
from .dashboard_cards import with_card_reference
from .dashboard_scripts import introduced_script_error
from .helpers import (
    CALLER_CAN_WRITE,
    CALLER_IS_ADMIN,
    DASHBOARD_LOCK,
    attach_previous,
    dashboard_info,
    default_dashboard_key,
    is_auto_generated_dashboard,
    is_strategy_document,
    registered_storage_collection,
    sanitize_untrusted_text,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Re-exported: the lock is shared with `recipes.dashboard`, whose install and
# uninstall stages rewrite these same documents. See helpers for why it is one
# lock for every dashboard and what it deliberately does not cover.
__all__ = ["DASHBOARD_LOCK"]

# Caps for what a read echoes back. Cards live inside a list of view dicts, which
# ``ToolExecutor._find_longest_list`` cannot reach — it only trims top-level
# lists and lists one dict deep — so an oversized dashboard would otherwise have
# a whole VIEW record popped rather than being trimmed. Counts stay exact.
_MAX_VIEWS: Final = 30
_MAX_CARDS_PER_VIEW: Final = 40
_MAX_OTHER_DASHBOARDS: Final = 30

# Ceiling on a single card fetched for editing, for the same reason and with the
# same margin — the executor trims the assembled result, not the card alone.
_MAX_CARD_CHARS: Final = MAX_TOOL_RESULT_CHARS - 2000

# A view whose cards all fit in this much is read whole: `get_dashboard` gives
# each card's config, so editing three cards is one read instead of four. All
# or none: a config cut short and written back deletes what was cut.
_MAX_WHOLE_VIEW_CHARS: Final = 6000


def _lovelace_dashboard(hass: HomeAssistant, target: str | None) -> tuple[Any, str | None]:
    """Return ``(config, error)`` for a dashboard, readable or not.

    Unlike ``recipes.dashboard._get_storage_dashboard`` this does not require
    storage mode — a YAML dashboard is perfectly readable, and telling the user
    what is on it is useful even though we cannot edit it. Writers call
    :func:`_writable_dashboard` instead.
    """
    try:
        from homeassistant.components.lovelace import LovelaceData  # noqa: PLC0415
        from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415
    except ImportError:  # pragma: no cover — lovelace ships with core
        return None, "Lovelace is not available on this install."

    data: LovelaceData | None = hass.data.get(LOVELACE_DATA)
    if data is None:
        return None, "Lovelace is not set up yet."

    # An unqualified target — omitted, empty, or the name list_dashboards
    # reports — resolves the way HA itself does, which is not always None.
    key = target or None
    if key in ("lovelace", "", None):
        key = default_dashboard_key(data.dashboards)
    config = data.dashboards.get(key)
    if config is not None and _hidden_from_caller(config):
        config = None
    if config is None:
        known = ", ".join(
            sorted(
                str(k or "lovelace")
                for k, v in data.dashboards.items()
                if not _hidden_from_caller(v)
            )
        )
        return None, (
            f"No dashboard '{sanitize_untrusted_text(target or 'lovelace', 60)}'. "
            f"Available: {known or 'none'}."
        )
    return config, None


def _hidden_from_caller(config: Any) -> bool:
    """Whether HA hides this dashboard from the caller of the current tool call.

    A dashboard carries ``require_admin`` in its metadata and Home Assistant
    registers no panel for it for a non-admin, so it is invisible to them in the
    UI. The read tools here are deliberately available to non-admin chat users
    and read-only MCP credentials, so without this check they hand back the full
    card configuration — camera entity ids, whatever the household admin chose to
    keep to themselves — of a dashboard HA is hiding on purpose.

    Reported as absent rather than refused. A distinct "you may not read that"
    confirms the dashboard exists, which is the one bit HA is withholding.
    """
    if CALLER_IS_ADMIN.get():
        return False
    meta = getattr(config, "config", None)
    return bool(isinstance(meta, dict) and meta.get("require_admin"))


async def list_dashboards(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every Lovelace dashboard, each marked with whether it can be edited.

    Distinct from ``recipes.dashboard.list_writable_dashboards``, which is the
    right answer for a card-placement picker and drops YAML boards because it
    cannot write to them. This is the discovery half of the READ tools, and they
    read YAML boards perfectly well — omitting those left a user able to see a
    dashboard in their sidebar that Selora insisted was not there, with no way
    to learn the ``url_path`` that would have fetched it.
    """
    try:
        from homeassistant.components.lovelace import LovelaceData  # noqa: PLC0415
        from homeassistant.components.lovelace.const import (  # noqa: PLC0415
            LOVELACE_DATA,
            MODE_STORAGE,
        )
    except ImportError:  # pragma: no cover — lovelace ships with core
        return []

    data: LovelaceData | None = hass.data.get(LOVELACE_DATA)
    if data is None:
        return []

    # When "lovelace" exists the None entry is the emptied placeholder the
    # migration left behind — HA registers no panel for it, so offering it would
    # be a dashboard the user cannot see anywhere.
    default_key = default_dashboard_key(data.dashboards)

    out: list[dict[str, Any]] = []
    for url_path, config in data.dashboards.items():
        if url_path is None and default_key is not None:
            continue
        if _hidden_from_caller(config):
            continue
        # Whether a write would actually be allowed, not merely what mode it is
        # in. A fresh install's Overview is storage-mode and still generated, so
        # a mode-only answer told the caller to go ahead and every write then
        # refused — inviting a workflow that cannot finish.
        # Asked of the same classifier the writes use, so the listing cannot
        # advertise a dashboard that every mutation then refuses — a Map-style
        # strategy board is storage-mode and reports storage from
        # `async_get_info`, so nothing cheaper distinguishes it.
        editable = (
            getattr(config, "mode", None) == MODE_STORAGE
            and CALLER_CAN_WRITE.get()
            and (await _load_or_reason(config))[1] is None
        )
        out.append(
            {
                "url_path": url_path,
                "title": _dashboard_title(config, url_path),
                "editable": editable,
            }
        )
    # Default dashboard first — it is what an unqualified request means.
    out.sort(key=lambda d: (d["url_path"] is not None, str(d["url_path"] or "")))
    return out


def _writable_dashboard(hass: HomeAssistant, target: str | None) -> tuple[Any, str | None]:
    """Return ``(config, error)`` for a dashboard that can be saved.

    A YAML dashboard is refused with an explanation rather than reported as
    missing — the user can see it in their sidebar, and "no such dashboard"
    would read as a bug in us rather than as a property of their setup.
    """
    from homeassistant.components.lovelace.const import MODE_STORAGE  # noqa: PLC0415

    config, error = _lovelace_dashboard(hass, target)
    if error or config is None:
        return None, error
    if getattr(config, "mode", None) != MODE_STORAGE:
        return None, (
            f"'{sanitize_untrusted_text(target or 'lovelace', 60)}' is a YAML-mode "
            f"dashboard, so Home Assistant does not let anything edit it through the "
            f"UI or the API. It has to be changed in its YAML file."
        )
    return config, None


_STRATEGY_NOTE: Final = (
    "That dashboard is generated by a strategy, so Home Assistant builds it from "
    "the strategy every time and ignores any views stored alongside it — an edit "
    "would save but never show. Open it, use the pencil and pick 'Take control' "
    "to turn it into a normal dashboard first."
)

# The dashboard strategies every supported frontend has (HA 2025.1's
# frontend 20250103 defines exactly these); newer ones (areas, home, energy)
# are read from the frontend actually installed — `_installed_strategies`.
_BASE_STRATEGIES: Final = ("original-states", "map", "iframe")
_STRATEGY_MAP_RE: Final = re.compile(r'dashboard:\{"original-states":(.*?)\},view:', re.S)
_STRATEGY_KEY_RE: Final = re.compile(r'(?:^|,)"?([a-z][a-z0-9-]*)"?:\(\)=>')
_STRATEGY_TYPE_RE: Final = re.compile(r"custom:[a-z0-9][a-z0-9_-]*")

_AUTO_GEN_NOTE: Final = (
    "Home Assistant is still generating that dashboard for you — it has no "
    "stored configuration of its own, which is why it has no views I can list. "
    "Open it, use the pencil in the top right and pick 'Take control', and Home "
    "Assistant will save the page you can see now as a real config. After that I "
    "can add views and cards to it."
)


async def _auto_generated(config: Any) -> bool:
    """See :func:`helpers.is_auto_generated_dashboard`.

    There is no way to materialise the generated config here: the strategy runs
    in the frontend, and core ships no server-side generator (the map dashboard
    is seeded by writing a strategy config, not by rendering one). So writes are
    refused and the user is pointed at Take control, which is the supported
    one-click way to turn the generated page into a stored one.
    """
    return await is_auto_generated_dashboard(config)


def _dashboard_title(config: Any, target: str | None) -> str:
    """A dashboard's display title.

    It lives in the dashboard's METADATA (`config.config["title"]`), not in the
    Lovelace document — `async_load` normally returns just `views`, so reading
    the title from there reported an empty string for every named dashboard
    while `list_dashboards` reported it correctly off the same object.
    """
    meta = getattr(config, "config", None)
    title = meta.get("title") if isinstance(meta, dict) else None
    if not title:
        # The legacy default dashboard has no metadata entry at all.
        title = "Overview" if target in (None, "", "lovelace") else str(target)
    return sanitize_untrusted_text(str(title), 60)


async def _load_or_reason(config: Any) -> tuple[dict[str, Any] | None, str | None]:
    """``(document, refusal)`` for a dashboard, without copying it.

    The one place that decides whether a dashboard can be read and written, so
    `_load_config` and `list_dashboards` cannot disagree about it — `editable`
    saying yes to something every write then refuses is the same bug as the
    write refusing something the listing called editable.

    ``({}, None)`` is a genuinely blank storage dashboard, which is writable.
    """
    from homeassistant.components.lovelace.const import ConfigNotFound  # noqa: PLC0415

    try:
        loaded = await config.async_load(False)
    except ConfigNotFound:
        info = await dashboard_info(config)
        if error := info.get("error"):
            # A YAML dashboard whose file is missing or unreadable. Its mode is
            # still `yaml`, so the auto-gen probe says nothing — and reporting
            # zero views hides a configuration problem behind an empty page.
            return None, (
                f"Home Assistant could not read that dashboard's YAML file: "
                f"{sanitize_untrusted_text(str(error), 120)}"
            )
        if info.get("mode", "auto-gen") == "auto-gen":
            # NOT an empty dashboard: HA is still generating it and the user is
            # looking at a full Overview. Guarded here rather than at each caller
            # so a reader cannot report zero views and a writer cannot save over
            # the generated page. `{}` from a failed probe lands here too.
            return None, _AUTO_GEN_NOTE
        return {}, None
    except Exception as exc:  # noqa: BLE001 — a broken board must not raise at the caller
        return None, f"Could not read that dashboard: {exc}"

    if is_strategy_document(loaded):
        return None, _STRATEGY_NOTE
    return dict(loaded or {}), None


def _scan_frontend_strategies() -> tuple[str, ...] | None:
    """The dashboard strategies the installed frontend registers, read from its
    own bundle: the one chunk holding its strategy map. None when unreadable."""
    try:
        import hass_frontend  # noqa: PLC0415
    except ImportError:
        return None
    from pathlib import Path  # noqa: PLC0415

    folder = Path(hass_frontend.where()) / "frontend_latest"
    marker = 'dashboard:{"original-states":'
    for path in sorted(folder.glob("*.js")):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if marker not in text or not (match := _STRATEGY_MAP_RE.search(text)):
            continue
        body = '"original-states":' + match.group(1)
        return tuple(dict.fromkeys(_STRATEGY_KEY_RE.findall(body)))
    return None


async def _installed_strategies(hass: HomeAssistant) -> tuple[str, ...]:
    """Dashboard strategies this Home Assistant's frontend can render.

    Read, not listed: a strategy the frontend lacks saves fine and renders
    "unknown strategy", and which ones exist depends on the frontend release
    (2025.1 has three). Cached for the process; the three every supported
    frontend has when the bundle cannot be read.
    """
    from .const import DOMAIN  # noqa: PLC0415

    cache = hass.data.setdefault(DOMAIN, {})
    if (known := cache.get("_frontend_strategies")) is None:
        scanned = await hass.async_add_executor_job(_scan_frontend_strategies)
        known = scanned if scanned and "original-states" in scanned else _BASE_STRATEGIES
        cache["_frontend_strategies"] = known
    return known


def _document_fingerprint(document: dict[str, Any]) -> str:
    import hashlib  # noqa: PLC0415
    import json  # noqa: PLC0415

    return hashlib.sha256(json.dumps(document, sort_keys=True, default=str).encode()).hexdigest()[
        :16
    ]


async def _describe_strategy(config: Any, target: str | None) -> dict[str, Any]:
    """A strategy dashboard as a read reports it: the strategy, not views.

    Refusing the read told the caller nothing about a dashboard the user can
    see. Its views and cards are generated in the browser every time, so the
    strategy and its options ARE its configuration.
    """
    loaded = await config.async_load(False)
    strategy = dict(loaded.get("strategy") or {})
    return {
        "dashboard": target or "lovelace",
        "title": _dashboard_title(config, target),
        "generated": True,
        "strategy": _json_safe_strategy(strategy),
        "editable": False,
        "note": (
            "Home Assistant generates this dashboard's views and cards from its "
            "strategy each time it is shown, so none are stored. Change the strategy "
            "or its options with set_dashboard_strategy; to edit its cards one by "
            "one, use 'Take control' in the dashboard's menu first."
        ),
    }


def _json_safe_strategy(strategy: dict[str, Any]) -> dict[str, Any]:
    import json  # noqa: PLC0415

    text = json.dumps(strategy, default=str)
    return json.loads(text) if len(text) <= 4000 else {"type": strategy.get("type")}


async def async_set_dashboard_strategy(
    hass: HomeAssistant,
    *,
    target: str | None,
    strategy: Any,
    confirmed: bool = False,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Make a dashboard generated by *strategy*, or change its strategy's options.

    A dashboard with views of its own loses them — the frontend renders the
    strategy and ignores stored views — so that asks first, saying what goes.
    A generated or empty dashboard, or one already on a strategy, changes
    directly: nothing stored is lost, and setting the old strategy back
    restores it. Going the other way (a strategy into stored cards) is the
    frontend's 'Take control': the strategy runs in the browser, so no server
    side can render it.
    """
    from homeassistant.components.lovelace.const import ConfigNotFound  # noqa: PLC0415

    if not isinstance(strategy, dict) or not str(strategy.get("type") or "").strip():
        return {"error": "strategy is an object with a type, e.g. {'type': 'areas'}."}
    kind = str(strategy["type"]).strip()
    available = await _installed_strategies(hass)
    if kind not in available and not _STRATEGY_TYPE_RE.fullmatch(kind):
        return {
            "error": (
                f"'{sanitize_untrusted_text(kind, 40)}' is not a dashboard strategy this "
                f"Home Assistant has: {', '.join(available)}. A custom one is "
                "'custom:<name>' and needs its resource registered."
            )
        }
    strategy = {**strategy, "type": kind}

    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        stored = True
        try:
            loaded = dict(await config.async_load(False) or {})
        except ConfigNotFound:
            loaded, stored = {}, False
        if is_strategy_document(loaded):
            # Only the strategy changes. Views saved beside one are ignored by
            # the frontend but are the user's; they stay where they are.
            views: list[dict[str, Any]] = []
            document = {**copy.deepcopy(loaded), "strategy": strategy}
        else:
            views = _views(loaded)
            document = {"strategy": strategy}
        cards = sum(len(_flat_cards(view)) for view in views)
        fingerprint = _document_fingerprint(loaded)
        if views and (not confirmed or expected_fingerprint != fingerprint):
            return {
                "requires_confirmation": True,
                "dashboard": target or "lovelace",
                "loses": {"views": len(views), "cards": cards},
                "fingerprint": fingerprint,
                **(
                    {"changed": "The dashboard changed since it was shown; confirm again."}
                    if confirmed and expected_fingerprint
                    else {}
                ),
                "hint": (
                    f"This dashboard has {len(views)} page(s) and {cards} card(s) of its "
                    "own, and a strategy replaces them: they are not kept. Tell the "
                    "user, and only once they agree call again with confirmed=true "
                    "and this fingerprint."
                ),
            }
        # An empty stored document is still the state to restore if the save
        # fails half way; only a dashboard with nothing stored has none.
        previous = copy.deepcopy(loaded) if stored else None
        if error := await _save(config, document, previous):
            return {"error": error}
    result: dict[str, Any] = {
        "status": "updated",
        "dashboard": target or "lovelace",
        "strategy": _json_safe_strategy(strategy),
        **({"replaced": {"views": len(views), "cards": cards}} if views else {}),
        "note": "Reload the dashboard to see the generated layout.",
    }
    if views:
        # A record of the pages, not something to replay: no tool writes a
        # whole document, and a strategy dashboard takes no page edits.
        result["note"] = (
            "previous holds the dashboard as it was, but no tool puts its pages "
            "back; the user can, by pasting it into the dashboard's raw "
            "configuration editor."
        )
    elif previous is not None and is_strategy_document(previous):
        # One strategy for another: the old one, as this tool takes it.
        previous = {"strategy": previous["strategy"]}
    else:
        # A generated or empty dashboard: nothing stored was replaced.
        previous = None
    return attach_previous(result, previous, what="old dashboard")


async def _load_config(config: Any) -> tuple[dict[str, Any], str | None]:
    """Load a dashboard's stored document, or ``({}, None)`` when it has none."""
    document, error = await _load_or_reason(config)
    if error or document is None:
        return {}, error

    # DEEP copy. LovelaceStorage.async_load hands back its cached config object
    # itself, and dict() copies only the root mapping — the views list and every
    # view and card inside it stay the live objects HA is serving. Writers here
    # mutate before they validate, so `dict()` alone lets a REJECTED edit stick
    # in the cache: rename a view, hit the duplicate-path check, return an
    # error, and the cached title has already changed. The next save by anyone
    # persists it. Readers copy too — the returned card would otherwise be a
    # live reference that whatever trims the tool result could shorten in place.
    return copy.deepcopy(document), None


async def _load_for_write(config: Any) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    """``(document, pre-mutation snapshot, error)`` for a writer.

    The snapshot is what `_save` needs to undo a failed write, and taking it
    here rather than at each mutation site is what stops a writer added later
    from being the one that forgets. Every function here mutates the loaded
    document in place and then saves it, so "as loaded" and "before the
    mutation" are the same thing.

    A second deep copy on top of `_load_config`'s, paid only on the write path:
    these are user-initiated and rare, and the alternative is a rejected edit
    that Home Assistant is nonetheless showing.
    """
    document, error = await _load_config(config)
    if error:
        return {}, {}, error
    return document, copy.deepcopy(document), None


def card_fingerprint(card: Any) -> str:
    """Content hash of one card, used to re-identify it across a round trip.

    A card has no id. Its index is the only handle a caller can hold, and the
    index moves the moment anything is inserted or removed — including by the
    Lovelace UI, which this module cannot lock out. Hashing the card is what
    makes "replace card 3" mean the card the caller was actually shown.
    """
    canonical = json.dumps(card, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def view_fingerprint(view: Any) -> str:
    """Content hash of a whole view, used to re-identify it across a round trip.

    A card COUNT is not identity. Two views commonly hold the same number of
    cards, so if another view is removed or reordered while a confirmation card
    is open, the stored index resolves to a different page whose count happens
    to match — the check passes and deletes a page the user never approved.
    """
    canonical = json.dumps(view, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _views(document: dict[str, Any]) -> list[dict[str, Any]]:
    views = document.get("views")
    return [v for v in views if isinstance(v, dict)] if isinstance(views, list) else []


def _flat_cards(view: dict[str, Any]) -> list[tuple[list[Any], int, Any]]:
    """Every card in a view as ``(owning_list, position, card)``, in render order.

    Flattens the classic and sections layouts into one addressable sequence so a
    caller can say "card 3" without knowing which of them it is looking at. The
    owning list is a live reference, so a caller can mutate through it.
    """
    from .recipes.dashboard import _view_card_lists  # noqa: PLC0415

    out: list[tuple[list[Any], int, Any]] = []
    for card_list in _view_card_lists(view):
        for position, card in enumerate(card_list):
            out.append((card_list, position, card))
    return out


# A view's layout, as Home Assistant's view `type`. `masonry` is the default
# and is stored as no type at all; `panel` shows ONE card across the whole
# page — how full-screen wall-panel pages are built, with the tiles inside a
# grid or stack card.
VIEW_LAYOUTS = ("masonry", "sections", "panel", "sidebar")

_PANEL_ONE_CARD = (
    "A panel page shows only its first card, full width. Put the cards inside one "
    "container card — a 'grid' (with 'columns') or a 'vertical-stack' — and make "
    "that the page's card."
)


def _layout_of(view: dict[str, Any]) -> str:
    kind = str(view.get("type") or "masonry")
    return kind if kind in VIEW_LAYOUTS else kind


def _set_layout(view: dict[str, Any], layout: str) -> str | None:
    """Re-lay *view* out as *layout*, carrying its cards over. An error, or None.

    Cards move with the layout: a sections page's cards are flattened into one
    list, and a list becomes a sections page's single grid section.
    """
    if layout not in VIEW_LAYOUTS:
        return f"layout must be one of {', '.join(VIEW_LAYOUTS)}."
    cards = [card for _owner, _position, card in _flat_cards(view)]
    if layout == "panel" and len(cards) > 1:
        return f"That page has {len(cards)} cards. {_PANEL_ONE_CARD}"
    from .dashboard_view_options import SECTIONS_ONLY  # noqa: PLC0415

    for key in ("type", "cards", "sections"):
        view.pop(key, None)
    if layout != "sections":
        # Options only a sections page has would be stored and ignored, then
        # come back unasked if the page were switched back.
        for key in SECTIONS_ONLY:
            view.pop(key, None)
    if layout == "sections":
        view["type"] = "sections"
        view["sections"] = [{"type": "grid", "cards": cards}]
        return None
    if layout != "masonry":
        view["type"] = layout
    view["cards"] = cards
    return None


def resolve_view(document: dict[str, Any], ref: object) -> tuple[int | None, str | None]:
    """Resolve a view to its index. Returns ``(index, error)``.

    Accepts an integer index, a numeric string, a ``path``, or a ``title``.
    Index wins because it is the only unambiguous handle: Lovelace validates
    nothing server-side, so two views may share a title *or* a path, and taking
    the first match would edit an arbitrary page. An ambiguous name is refused
    with the indices to choose between.
    """
    views = _views(document)
    if not views:
        # Names the tool that fixes it. A dashboard just created has no pages,
        # and a bare statement of that fact is something the model relays to the
        # user as a step for THEM to perform — it asked for a view to be created
        # by hand on a dashboard it had made itself moments earlier.
        return None, "That dashboard has no pages yet. add_dashboard_view creates one."

    if isinstance(ref, bool):  # bool is an int subclass; never a view reference
        return None, "A view index, path, or title is required."
    if isinstance(ref, int):
        index = ref
    elif isinstance(ref, str) and ref.strip().lstrip("-").isdigit():
        index = int(ref.strip())
    else:
        index = None

    if index is not None:
        if 0 <= index < len(views):
            return index, None
        return None, f"This dashboard has {len(views)} views, so index {index} is out of range."

    wanted = " ".join(str(ref or "").split()).casefold()
    if not wanted:
        return None, "A view index, path, or title is required."

    # Collect across both fields before deciding. A name can match one view's
    # title and a *different* view's path; checking path first and returning on
    # its single hit resolves that silently, and to the view the user was least
    # likely to mean — they named it by the label the sidebar shows.
    matched: dict[int, list[str]] = {}
    for i, view in enumerate(views):
        for key in ("path", "title"):
            if " ".join(str(view.get(key) or "").split()).casefold() == wanted:
                matched.setdefault(i, []).append(key)
    if len(matched) == 1:
        return next(iter(matched)), None
    if len(matched) > 1:
        detail = ", ".join(f"{i} (by {' and '.join(keys)})" for i, keys in sorted(matched.items()))
        return None, (
            f"'{sanitize_untrusted_text(str(ref), 40)}' matches {len(matched)} views "
            f"— {detail}. Use the index instead."
        )

    labels = ", ".join(
        f"{i}: {sanitize_untrusted_text(v.get('title') or v.get('path') or '(untitled)', 30)}"
        for i, v in enumerate(views[:_MAX_VIEWS])
    )
    return None, f"No view '{sanitize_untrusted_text(str(ref), 40)}'. Views are — {labels}."


_ENTITY_ID_RE: Final = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")

# How many domains a card summary names before it stops being a summary. A card
# referencing more than this is a mixed dashboard-wide card, and the point of
# the field — telling a media card from a light one — is already made.
_MAX_CARD_DOMAINS: Final = 6


def _card_entity_ids(card: Any) -> list[str]:
    """Every entity id a card references, however deeply it is nested.

    Walks the whole card rather than a fixed key list — an id can sit in
    ``entity``, ``entities`` (as a string or as ``{entity: ...}``), a nested
    stack's ``cards``, a ``tap_action`` target, or a custom card's own schema.

    A list carries its parent key down to its elements, so the bare form the
    entities card is normally written in — ``entities: ["light.one"]``, by far
    the most common shape — arrives keyed ``entities``.

    Every value is shape-checked, not just the ones under ``entities``: a custom
    card may hold a template where an id goes — button-card's
    ``[[[ return ... ]]]``, or Jinja — and a row under ``entities`` may be a
    label or a divider. An entity id always has a domain and a dot.
    """
    found: list[str] = []

    def walk(node: Any, key: str | None = None) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for item in node:
                walk(item, key)
        elif (
            isinstance(node, str)
            and key in ("entity", "entity_id", "entities")
            and _ENTITY_ID_RE.fullmatch(node)
        ):
            found.append(node)

    walk(card)
    return found


def _card_domains(card: Any) -> list[str]:
    """The entity domains a card shows, for a caller picking cards by kind.

    "Move all the media to the new view" is answered by reading the view once
    and keeping the cards whose domains include ``media_player``. Without this
    the summary says ``type: entities, title: "Samsung Q6 Series remote and
    media controls"`` and nothing about what is in it, so the only way to tell
    is ``get_dashboard_card`` per card — which on an ordinary 18-card view
    exhausts the turn's tool rounds before a single card has moved, and the user
    is told the move could not be done safely.

    The card TYPE does not answer it: ``tile`` and ``entities`` are the two
    commonest types and both are domain-agnostic.
    """
    return sorted({e.split(".", 1)[0] for e in _card_entity_ids(card)})[:_MAX_CARD_DOMAINS]


def _describe_card(card: Any, index: int) -> dict[str, Any]:
    """One card as the model needs to see it: what it is, and how to address it."""
    if not isinstance(card, dict):
        return {"index": index, "type": "(malformed)", "fingerprint": card_fingerprint(card)}

    described: dict[str, Any] = {
        "index": index,
        "type": str(card.get("type") or "(unspecified)"),
        "fingerprint": card_fingerprint(card),
    }
    if title := card.get("title") or card.get("name"):
        described["title"] = sanitize_untrusted_text(title, 60)
    # The entity a card points at is what a user names it by ("the thermostat
    # card"), so it is worth the tokens even though the full config is not.
    if entity := card.get("entity"):
        described["entity"] = str(entity)
    elif isinstance(card.get("entities"), list):
        described["entity_count"] = len(card["entities"])
    # What KIND of thing the card shows, which neither the type nor the title
    # reliably says. See `_card_domains`.
    if domains := _card_domains(card):
        described["domains"] = domains
    # A stack is addressed as one card, so the cards inside it are what a user
    # names it by ("the camera card") and what removing it would take along.
    if held := _held_cards(card):
        described["holds"] = _held_labels(held)
    return described


# How many of a container's cards its summary names before it says how many
# more there are.
_MAX_HELD_LABELS: Final = 8


def _held_cards(card: Any) -> list[Any]:
    """The cards a stack, grid or conditional card holds directly."""
    if not isinstance(card, dict):
        return []
    nested = card.get("cards")
    if isinstance(nested, list):
        return nested
    child = card.get("card")
    return [child] if isinstance(child, dict) else []


def _held_labels(held: list[Any]) -> list[str]:
    """Each held card as ``type entity`` (or ``type "title"``), position kept."""
    labels: list[str] = []
    for child in held[:_MAX_HELD_LABELS]:
        if not isinstance(child, dict):
            labels.append("(malformed)")
            continue
        label = str(child.get("type") or "(unspecified)")
        if entity := child.get("entity"):
            label += f" {entity}"
        elif title := child.get("title") or child.get("name") or child.get("heading"):
            label += f' "{sanitize_untrusted_text(title, 40)}"'
        labels.append(label)
    if len(held) > _MAX_HELD_LABELS:
        labels.append(f"…and {len(held) - _MAX_HELD_LABELS} more")
    return labels


# ── Read ────────────────────────────────────────────────────────────────────


def _other_dashboards(hass: HomeAssistant, config: Any) -> list[dict[str, Any]]:
    """The dashboards besides ``config`` the caller can see, by url_path and title.

    A read of one dashboard otherwise says nothing of the rest, and an
    unqualified read lands on the Overview: asked about "my Pool dashboard", the
    model read the Overview, found no Pool page and told the user it could not
    see their dashboard — never calling `list_dashboards`, because nothing it
    had read suggested another board existed.
    """
    from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415

    data = hass.data.get(LOVELACE_DATA)
    if data is None:
        return []
    default_key = default_dashboard_key(data.dashboards)
    others = [
        {"url_path": url_path, "title": _dashboard_title(other, url_path)}
        for url_path, other in data.dashboards.items()
        if other is not config
        # The emptied placeholder HA's migration leaves under None — see
        # `list_dashboards`.
        and not (url_path is None and default_key is not None)
        and not _hidden_from_caller(other)
    ]
    others.sort(key=lambda d: (d["url_path"] is not None, str(d["url_path"] or "")))
    return others


async def async_get_dashboard(
    hass: HomeAssistant, target: str | None = None, view: object = None
) -> dict[str, Any]:
    """Return a dashboard's views, and the cards in one of them.

    An unqualified read, or one whose view is not found, also names the other
    dashboards (:func:`_other_dashboards`).
    """
    config, error = _lovelace_dashboard(hass, target)
    if error or config is None:
        return {"error": error or "Dashboard not found."}
    result = await _read_dashboard(config, target, view)
    if (target in (None, "", "lovelace") or "error" in result) and (
        others := _other_dashboards(hass, config)
    ):
        result["other_dashboards"] = others[:_MAX_OTHER_DASHBOARDS]
        note = (
            "Separate dashboards, not views of this one. If the user named a "
            "dashboard or page you did not find here, read the matching one "
            "with dashboard_target set to its url_path."
        )
        if len(others) > _MAX_OTHER_DASHBOARDS:
            # A cut list that looks whole brings back the false "not there".
            result["other_dashboards_omitted"] = len(others) - _MAX_OTHER_DASHBOARDS
            note += " More exist than are listed: call list_dashboards for all of them."
        result["other_dashboards_note"] = note
    return result


async def _read_dashboard(config: Any, target: str | None, view: object) -> dict[str, Any]:
    """One dashboard's views, and the cards in one of them.

    Cards are returned for a single view at a time. Returning every card on
    every view is what makes a dashboard unreadable — a modest home runs to
    hundreds — and the caller almost always wants one page. Ask for the view
    when you know it; without one you get the view list and card counts, which
    is what you need to pick.
    """
    document, error = await _load_config(config)
    if error == _STRATEGY_NOTE:
        return await _describe_strategy(config, target)
    if error:
        return {"error": error}

    from homeassistant.components.lovelace.const import MODE_STORAGE  # noqa: PLC0415

    views = _views(document)
    writable_mode = getattr(config, "mode", None) == MODE_STORAGE
    result: dict[str, Any] = {
        "dashboard": target or "lovelace",
        "title": _dashboard_title(config, target),
        # Whether THIS caller could edit it. Every mutation tool is admin-gated,
        # so telling a read-only credential the dashboard is editable offers a
        # workflow it cannot finish. (An auto-generated board never reaches here
        # — `_load_config` refuses it outright.)
        "editable": writable_mode and CALLER_CAN_WRITE.get(),
        "view_count": len(views),
        "views": [
            {
                "index": i,
                "title": sanitize_untrusted_text(v.get("title") or "", 60),
                "path": str(v.get("path") or ""),
                # The layout name the view tools take — `masonry` for a view with
                # no type — so what is read can be passed back.
                "type": _layout_of(v),
                "card_count": len(_flat_cards(v)),
                # Pass this back on an edit so it cannot land on a different
                # page if the dashboard changed in between.
                "fingerprint": view_fingerprint(v),
            }
            for i, v in enumerate(views[:_MAX_VIEWS])
        ],
    }
    if len(views) > _MAX_VIEWS:
        result["views_omitted"] = len(views) - _MAX_VIEWS
    if not result["editable"]:
        # Naming the wrong reason is worse than naming none: the model repeats it
        # to the user, and "it's a YAML dashboard" is not something they can act on
        # when the real answer is that their account cannot edit dashboards.
        result["note"] = (
            "This is a YAML-mode dashboard: readable here, but only editable in its YAML file."
            if not writable_mode
            else "Readable but not editable by you: your credential cannot write dashboards."
        )

    if view is None:
        return with_card_reference(result)

    index, error = resolve_view(document, view)
    if error or index is None:
        return {**result, "error": error}

    from .dashboard_view_options import sections_summary, view_options_summary  # noqa: PLC0415

    cards = _flat_cards(views[index])
    section_of = {
        id(section.get("cards")): n
        for n, section in enumerate(views[index].get("sections") or [])
        if isinstance(section, dict)
    }
    described = []
    for i, (owner, _, card) in enumerate(cards[:_MAX_CARDS_PER_VIEW]):
        row = _describe_card(card, i)
        if views[index].get("type") == "sections" and id(owner) in section_of:
            row["section"] = section_of[id(owner)]
        described.append(row)
    result["view"] = {
        "index": index,
        "title": sanitize_untrusted_text(views[index].get("title") or "", 60),
        "card_count": len(cards),
        # Independently of the `views` cap above: a caller that selected view 30
        # or later finds it missing from that summary, and without a fingerprint
        # here it cannot pass `expected_view_fingerprint` to any of the writes
        # that demand one.
        "fingerprint": view_fingerprint(views[index]),
        "cards": described,
    }
    if options := view_options_summary(views[index]):
        result["view"]["options"] = options
    if views[index].get("type") == "sections":
        result["view"]["sections"] = sections_summary(views[index])
    if len(cards) > _MAX_CARDS_PER_VIEW:
        result["view"]["cards_omitted"] = len(cards) - _MAX_CARDS_PER_VIEW
    elif _whole_view_fits(cards):
        for row, (_, _, card) in zip(described, cards, strict=True):
            row["config"] = card
        result["view"]["configs_note"] = (
            "Every card's full config is here: edit from it with its "
            "fingerprint, without get_dashboard_card."
        )
    # The taxonomy rides on the read the model does BEFORE composing — this
    # tool's own description tells it to always call this first — so it arrives
    # once per turn rather than on every write.
    return with_card_reference(result)


def _whole_view_fits(cards: list[tuple[list[Any], int, Any]]) -> bool:
    """Whether every card's config fits in ``_MAX_WHOLE_VIEW_CHARS``."""
    try:
        size = len(json.dumps([card for _, _, card in cards], ensure_ascii=False))
    except (TypeError, ValueError):
        return False
    return size <= _MAX_WHOLE_VIEW_CHARS


async def async_get_card(
    hass: HomeAssistant, target: str | None, view: object, card_index: int
) -> dict[str, Any]:
    """Return one card's FULL configuration, plus its fingerprint.

    ``get_dashboard`` deliberately summarises — this is how a caller gets the
    whole card back before editing it. The fingerprint travels with it so the
    edit can prove it is changing the card it was shown.
    """
    config, error = _lovelace_dashboard(hass, target)
    if error or config is None:
        return {"error": error or "Dashboard not found."}
    document, error = await _load_config(config)
    if error:
        return {"error": error}

    index, error = resolve_view(document, view)
    if error or index is None:
        return {"error": error}

    cards = _flat_cards(_views(document)[index])
    if not 0 <= card_index < len(cards):
        return {
            "error": (f"That view has {len(cards)} cards, so index {card_index} is out of range.")
        }
    card = cards[card_index][2]
    result = {
        "dashboard": target or "lovelace",
        "view_index": index,
        "card_index": card_index,
        "fingerprint": card_fingerprint(card),
        "card": card,
    }

    # A card big enough to be trimmed on the way out must not travel with an
    # editable fingerprint. `_truncate_result` drops items from the longest
    # list — an `entities` list, or a nested stack's `cards` — while the
    # fingerprint still describes the WHOLE card, so sending the shortened
    # version back through update_dashboard_card passes the identity check and
    # silently deletes every entry that was trimmed. The caller is an LLM
    # editing what it was shown; it has no way to know rows went missing.
    if len(json.dumps(result, ensure_ascii=False, default=str)) > _MAX_CARD_CHARS:
        # `.get` only after the isinstance check. Lovelace storage is free-form
        # and the rest of this module handles a non-dict card deliberately, so
        # the one path that assumed a mapping turned an oversized malformed card
        # into an AttributeError surfacing as "Tool execution failed".
        card_type = (
            str(card.get("type") or "unknown") if isinstance(card, dict) else type(card).__name__
        )
        return {
            "error": (
                f"Card {card_index} in that view is too large to fetch intact "
                f"({len(json.dumps(card, ensure_ascii=False, default=str))} characters), and a "
                f"partial copy would delete whatever was cut when it was written back. "
                f"It is a '{sanitize_untrusted_text(card_type, 40)}' "
                f"card — edit it in the dashboard UI, or split it into smaller cards first."
            )
        }
    return result


# ── Write ───────────────────────────────────────────────────────────────────


async def _save(
    config: Any,
    document: dict[str, Any],
    previous: dict[str, Any] | None = None,
    *,
    also_held: tuple[dict[str, Any], ...] = (),
    restoring: bool = False,
) -> str | None:
    """Persist a dashboard document, returning an error string instead of raising.

    Every write refuses browser code it would introduce (``dashboard_scripts``):
    code already in ``previous`` — or in ``also_held``, the source of a card
    moved between dashboards — is the user's and passes. ``restoring`` puts back
    a document as it was stored, so there is nothing new to check.

    ``previous`` is the document as it stood BEFORE the mutation, and passing it
    makes a failed save leave nothing behind. A save that RAISES has already
    taken effect everywhere except the file: `LovelaceStorage.async_save`
    replaces its cached config and fires the update event before it awaits the
    store write, and `async_load` serves that cache rather than re-reading —
    so the frontend is showing the change and every later read agrees with it,
    while the caller is told the save failed. Re-saving the original puts both
    back, and whether its own write lands does not matter, because the cache
    and the event are updated ahead of the await either way.
    """
    if not restoring and (error := introduced_script_error(document, (previous, *also_held))):
        return error
    try:
        await config.async_save(document)
    except Exception as exc:  # noqa: BLE001 — surfaced to the user, never raised at them
        _LOGGER.warning("Could not save dashboard: %s", exc)
        if previous is not None:
            try:
                await config.async_save(previous)
            except Exception as revert_exc:  # noqa: BLE001 — the first failure is the one to report
                _LOGGER.warning(
                    "Could not restore the dashboard after a failed save: %s", revert_exc
                )
        return f"Home Assistant refused to save the dashboard: {exc}"
    return None


async def _disk_fingerprints(config: Any, view_index: int) -> Counter[str] | None:
    """The FILE's card fingerprints for one view, counted. ``None`` when unknowable.

    A ``_save`` that reports success means Home Assistant ACCEPTED the write,
    not that it landed. ``Store.async_save`` does not raise on an ordinary
    write failure — ``_async_handle_write_data`` catches ``WriteError`` and
    ``SerializationError``, logs them and returns — and it skips the write
    outright when the store is read-only or Home Assistant is stopping. So the
    commonest failures there are all silent.

    Reading the dashboard back settles nothing either: ``async_save`` replaced
    that cache before it attempted the write, so a read agrees with the caller
    whether or not anything reached the file. Only the file itself answers, and
    it is reachable only through the ``Store`` the dashboard keeps privately —
    which is why an unexpected shape is UNKNOWABLE rather than a failure. The
    caller treats unknowable as fine: this exists to catch a destination that
    silently did not save, and refusing every move on a Home Assistant whose
    internals have moved would be worse than the case it guards.

    Counted rather than tested, because a view may already hold a card
    identical to one being moved — a bare "is it there" then answers yes off
    the copy that was already on disk. Counted for the whole view in one read,
    because a move carries as many cards as the caller named.
    """
    store = getattr(config, "_store", None)
    if store is None or not hasattr(store, "async_load"):
        return None
    try:
        # Genuinely re-reads: `_async_handle_write_data` cleared the pending
        # data and invalidated the manager's cache before writing.
        raw = await store.async_load()
    except Exception:  # noqa: BLE001 — a probe that fails is unknowable, not a failure
        _LOGGER.debug("Could not read a dashboard store back", exc_info=True)
        return None
    if not isinstance(raw, dict) or not isinstance(document := raw.get("config"), dict):
        return None
    views = _views(document)
    if not 0 <= view_index < len(views):
        return Counter()
    return _view_fingerprints(views[view_index])


def _view_fingerprints(view: dict[str, Any]) -> Counter[str]:
    """A loaded view's card fingerprints, counted — the counts to expect on disk."""
    return Counter(card_fingerprint(card) for _, _, card in _flat_cards(view))


async def async_insert_card(hass: HomeAssistant, arguments: dict[str, Any]) -> dict[str, Any]:
    """Append a card to a view. Shared by the chat and MCP surfaces.

    Both surfaces need identical validation and the same ``view`` coercion, and
    a hand-written second copy drifts on the next argument added — quietly, in
    the shape where the MCP client rejects a card chat accepts. Same reason the
    MCP schemas are derived from the chat ``ToolDef``s rather than restated.
    """
    from .recipes.dashboard import async_place_card  # noqa: PLC0415

    card = arguments.get("card")
    if not isinstance(card, dict) or not str(card.get("type", "")).strip():
        return {"error": "card must be an object with a 'type' field"}
    # Lovelace stores whatever it is given, so an invented entity id renders as
    # "Entity not found" on the user's wall panel with nothing else to catch it.
    if error := _card_type_error(hass, card):
        return {"error": error}
    if error := _entity_error(hass, card):
        return {"error": error}
    # Placed by `async_place_card`, not `_save`, so the browser-code check that
    # every other write gets there runs here. A new card holds nothing stored.
    if error := introduced_script_error(card, ()):
        return {"error": error}

    # No auto-generation preflight here. `async_place_card` probes in the one
    # place the answer is needed — after `async_load` raises `ConfigNotFound`,
    # where seeding a document would replace a generated Overview. Probing
    # before the load meant a dashboard whose metadata read merely failed was
    # refused fail-closed without the load ever being attempted, so a transient
    # `async_get_info` error disabled card insertion alone while every other
    # dashboard write carried on working.

    # ``view`` arrives as a string; coerce a numeric one to an int so it indexes
    # the views list rather than matching a title.
    view_raw = arguments.get("view", 0)
    view: int | str
    if isinstance(view_raw, str) and view_raw.strip().lstrip("-").isdigit():
        view = int(view_raw)
    else:
        view = view_raw if view_raw not in ("", None) else 0

    # An index, or "new" for a section added at the end; blank is absent.
    section_raw = str(arguments.get("section") if arguments.get("section") is not None else "")
    section: int | str | None = section_raw.strip().lower() or None
    if section not in (None, "new"):
        if not str(section).isdigit():
            return {"error": "section is a section index ('0', '1', …) or 'new'."}
        section = int(str(section))

    result = await async_place_card(
        hass,
        card=card,
        # A tag of its own when none is given: a shared default made every
        # untagged insert REPLACE the previous one on the view (a tag names the
        # card a later call updates in place — recipes pass their slug for that).
        tag=str(arguments.get("tag") or f"selora_chat_{uuid.uuid4().hex[:12]}"),
        target=arguments.get("dashboard_target") or None,
        view=view,
        section=section,
    )
    return {
        "ok": result.ok,
        "reason": result.reason,
        "target": result.target,
        "view": result.view,
        "message": result.message,
        # Where to go and look. Composed here, where the target and the view
        # are known and encoded, rather than left to prose that names a page
        # and gives no way to reach it.
        **(
            {
                "url": _view_url(
                    result.target,
                    result.view if isinstance(result.view, str) else None,
                    result.view if isinstance(result.view, int) else 0,
                )
            }
            if result.ok
            else {}
        ),
    }


def _view_url(target: str | None, path: str | None, index: int) -> str:
    """The in-app URL of a view — what a user needs to go and look at it.

    Falls back to the index when the view has no path, which is how Home
    Assistant addresses an unnamed view in the URL bar.

    Both segments are percent-encoded. Lovelace validates nothing server-side,
    so a stored path may hold characters that mean something else in a URL — a
    view saved as ``kitchen#lights`` would otherwise produce
    ``/lovelace/kitchen#lights``, which the browser reads as the fragment
    ``#lights`` on a view that does not exist. The view was stored fine; only
    the link would have been wrong, which is the worst shape for this
    particular result since its whole job is to be followed.
    """
    dashboard = quote(str(target or "lovelace"), safe="")
    slug = quote(str(path or "").strip() or str(index), safe="")
    return f"/{dashboard}/{slug}"


async def async_add_view(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    title: str,
    path: str | None = None,
    icon: str | None = None,
    sections: bool = False,
    cards: list[Any] | None = None,
    layout: str | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a view (a page) to a dashboard, with its cards if it has any.

    ``options`` are ``dashboard_view_options.VIEW_OPTIONS``, checked with the
    cards before anything is written.

    ``layout`` is one of ``VIEW_LAYOUTS``; ``sections=True`` is the older way
    of asking for the sections one.

    Appends rather than inserts: a view's position is what the user's sidebar
    order looks like, and silently pushing their existing pages along is a
    change they did not ask for.

    ``cards`` makes a page and its contents ONE write, and it is validated
    before anything is stored. "A dashboard with all my cameras" is a single
    request, but creating the page and filling it were two calls with a gap
    between them — and a refusal in the second (an entity that does not
    resolve, a card type that is not one) landed AFTER the page existed. The
    user was left with an empty page they had to delete by hand, under a reply
    explaining why it was empty, which is a worse outcome than the request
    simply failing. All-or-nothing: an invalid card means no view.
    """
    title = str(title or "").strip()
    if not title:
        return {"error": "A view title is required."}
    chosen_layout = str(layout or ("sections" if sections else "masonry")).strip().lower()
    if chosen_layout not in VIEW_LAYOUTS:
        return {"error": f"layout must be one of {', '.join(VIEW_LAYOUTS)}."}

    # Empty is absent — models fill unused optional params with `[]`, and a
    # page created empty on purpose is an ordinary thing to ask for. A card
    # that is PRESENT but malformed is a different thing: `{}` is falsy and
    # satisfies the array-of-objects schema, so a truthiness filter would drop
    # it and report success having created exactly the empty page this refuses.
    # Only a placeholder with nothing in it at all is treated as padding.
    new_cards = [c for c in (cards or []) if c is not None and c != ""]
    for position, card in enumerate(new_cards):
        if not isinstance(card, dict) or not str(card.get("type", "")).strip():
            return {"error": f"cards[{position}] must be an object with a 'type' field"}
        # The same two checks `insert_dashboard_card` runs, and for the same
        # reason: Lovelace validates nothing server-side, so a card refused
        # here is a card that would otherwise render "Entity not found" or
        # "Unknown type encountered" on the user's wall panel.
        if error := _card_type_error(hass, card):
            return {"error": f"cards[{position}]: {error}"}
        if error := _entity_error(hass, card):
            return {"error": f"cards[{position}]: {error}"}

    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        document, before, error = await _load_for_write(config)
        if error:
            return {"error": error}

        views = document.setdefault("views", [])
        if not isinstance(views, list):
            return {"error": "That dashboard's stored config is malformed (views is not a list)."}

        view: dict[str, Any] = {"title": title}
        if path:
            slug = str(path).strip()
            if any(str(v.get("path") or "") == slug for v in _views(document)):
                return {
                    "error": f"A view with the path '{sanitize_untrusted_text(slug, 40)}' already exists."
                }
            view["path"] = slug
        if icon:
            view["icon"] = str(icon).strip()
        # A sections view stores cards under sections[]; _set_layout seeds one
        # so the view is immediately usable as an insert target rather than
        # silently dropping the first card added to it.
        view["cards"] = list(new_cards)
        if error := _set_layout(view, chosen_layout):
            return {"error": error}
        if options is not None:
            from .dashboard_view_options import (  # noqa: PLC0415
                OptionError,
                async_apply_view_options,
            )

            try:
                await async_apply_view_options(hass, view, options)
            except OptionError as exc:
                return {"error": str(exc)}

        views.append(view)
        if error := await _save(config, document, before):
            return {"error": error}
        # Off the FILTERED list. `views` is the free-form stored list and may
        # hold a stray non-dict; every reader here indexes the dict-only
        # sequence, so a raw index would be reported back and then rejected as
        # out of range by the next call that used it.
        new_index = len(_views(document)) - 1

    return {
        "status": "created",
        "dashboard": target or "lovelace",
        "view_index": new_index,
        "title": sanitize_untrusted_text(title, 60),
        # Where to actually find it. A view appended to an existing dashboard is
        # invisible to a user who was told "created" and then went looking under
        # Settings > Dashboards, because no dashboard was created — this is the
        # only thing in the result that points at the page itself.
        "url": _view_url(target, path, new_index),
        # States what was made, and nothing about whether it was the right tool.
        # That is a pre-call decision and belongs in the tool's description; the
        # only turn a restatement here can reach is one that already chose
        # correctly, and on a resumed turn — the dashboard created moments
        # earlier, this its first page — it reads as the wrong tool having been
        # used.
        "cards_added": len(new_cards),
        "note": (
            "This is a new page ON that dashboard, not a new dashboard."
            + ("" if new_cards else " It is empty until you add cards to it.")
        ),
    }


async def async_update_view(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    view: object,
    title: str | None = None,
    path: str | None = None,
    icon: str | None = None,
    clear: list[str] | None = None,
    expected_fingerprint: str | None = None,
    layout: str | None = None,
    options: dict[str, Any] | None = None,
    section: int | None = None,
) -> dict[str, Any]:
    """Change a view's title, path, icon, layout or options. Cards are kept — a
    layout change carries them over (``_set_layout``).

    With ``section``, ``options`` and ``clear`` apply to that section of a
    sections page instead (``SECTION_OPTIONS``).

    ``clear`` names fields to REMOVE. Setting and clearing need separate
    arguments because an empty string cannot mean "clear" here: `_opt_str`
    treats blank as absent throughout this codebase, precisely because models
    fill unused optional params with `""` — reading that as a clear would strip
    the icon off any view updated by a model that padded its arguments.

    ``expected_fingerprint`` (from ``get_dashboard``) pins the target across the
    read. A rename that lands on the wrong page is quieter than a deletion —
    nothing disappears, so nobody goes looking.
    """
    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        document, before, error = await _load_for_write(config)
        if error:
            return {"error": error}

        index, error = resolve_view(document, view)
        if error or index is None:
            return {"error": error}

        target_view = _views(document)[index]
        if expected_fingerprint and view_fingerprint(target_view) != expected_fingerprint:
            return {
                "error": (
                    "That view has changed since it was read — the index now points at "
                    "a different page. Read the dashboard again and retry."
                )
            }
        relayout = bool(layout) and str(layout).strip().lower() != _layout_of(target_view)
        settings_before = target_view if section is None else _section_at(target_view, section)
        from .dashboard_view_options import (  # noqa: PLC0415
            SECTION_OPTIONS as _SECTION_CLEARABLE,
        )
        from .dashboard_view_options import (
            VIEW_OPTIONS as _VIEW_OPTIONS,
        )

        clearable = (
            ("title", "icon", "path", *_VIEW_OPTIONS) if section is None else _SECTION_CLEARABLE
        )
        absent_before = (
            {k for k in clearable if settings_before.get(k) is None}
            if isinstance(settings_before, dict)
            else set()
        )
        # A layout change carries the cards over, so its settings undo it —
        # unless it drops sections no tool rebuilds (several, or one with
        # settings of its own): then the whole page comes back as a record.
        sections_now = _views_sections(target_view)
        lossy = relayout and (
            # A custom layout's own settings, which no layout argument restores.
            _layout_of(target_view) not in VIEW_LAYOUTS
            or len(sections_now) > 1
            or any(isinstance(sec, dict) and set(sec) - {"type", "cards"} for sec in sections_now)
        )
        if lossy:
            previous: dict[str, Any] | None = copy.deepcopy(target_view)
        else:
            previous = _settings_of(settings_before, page=section is None)

        changes: list[str] = []
        if title and str(title).strip():
            target_view["title"] = str(title).strip()
            changes.append("title")
        if path and str(path).strip():
            slug = str(path).strip()
            clash = [
                i
                for i, v in enumerate(_views(document))
                if i != index and str(v.get("path") or "") == slug
            ]
            if clash:
                return {
                    "error": f"View {clash[0]} already uses the path '{sanitize_untrusted_text(slug, 40)}'."
                }
            target_view["path"] = slug
            changes.append("path")
        if icon and str(icon).strip():
            target_view["icon"] = str(icon).strip()
            changes.append("icon")
        if layout and str(layout).strip().lower() != _layout_of(target_view):
            if error := _set_layout(target_view, str(layout).strip().lower()):
                return {"error": error}
            changes.append(f"layout {str(layout).strip().lower()}")
        from .dashboard_view_options import (  # noqa: PLC0415
            SECTION_OPTIONS,
            VIEW_OPTIONS,
            OptionError,
            apply_section_options,
            async_apply_view_options,
            check_view,
        )

        if section is not None:
            sections = target_view.get("sections")
            if target_view.get("type") != "sections" or not isinstance(sections, list):
                return {"error": "That page has no sections; section applies to a sections page."}
            if not 0 <= section < len(sections) or not isinstance(sections[section], dict):
                return {"error": f"That page has sections 0 to {len(sections) - 1}."}
            if title or path or icon or layout:
                return {"error": "With section, only options and clear apply."}
            target_section = sections[section]
            try:
                for name in clear or ():
                    if name not in SECTION_OPTIONS:
                        raise OptionError(
                            f"clear takes {', '.join(SECTION_OPTIONS)} for a section, not '{name}'."
                        )
                changed = (
                    apply_section_options(target_section, options) if options is not None else []
                )
            except OptionError as exc:
                return {"error": str(exc)}
            changes.extend(f"section {section} {name}" for name in changed)
            for name in clear or ():
                if target_section.pop(name, None) is not None:
                    changes.append(f"section {section} cleared {name}")
        else:
            for field in clear or ():
                if field not in ("title", "icon", "path", *VIEW_OPTIONS):
                    return {
                        "error": (
                            f"clear accepts title, icon, path or a view option "
                            f"({', '.join(VIEW_OPTIONS)}), not '{field}'."
                        )
                    }
            try:
                if options is not None:
                    changes.extend(await async_apply_view_options(hass, target_view, options))
                for field in clear or ():
                    if target_view.pop(field, None) is not None:
                        changes.append(f"cleared {field}")
                check_view(target_view)
            except OptionError as exc:
                return {"error": str(exc)}

        if not changes:
            return {
                "status": "unchanged",
                "view_index": index,
                "message": "No changes were requested.",
            }
        if error := await _save(config, document, before):
            return {"error": error}

    # Settings this update added, which only clear takes away again.
    added = sorted(k for k in absent_before if (settings_before or {}).get(k) is not None)
    if previous is not None and not lossy:
        # Only what changed: replaying a setting the edit never touched can be
        # refused (a badge whose entity has since gone) and fail the undo.
        previous = _changed_settings(
            previous, _settings_of(settings_before, page=section is None) or {}
        )
        if added:
            previous["clear"] = added
    result: dict[str, Any] = {
        "status": "updated",
        "dashboard": target or "lovelace",
        "view_index": index,
        "changed": changes,
    }
    if lossy:
        # Switching back makes one section; no tool rebuilds several, so the
        # copy is the record of how the page was, not something to replay.
        result["note"] = (
            "The layout change dropped what the old layout held (its sections, or "
            "a custom layout's settings). previous holds the page as it was, but "
            "no tool rebuilds that; the user can, in the dashboard editor."
        )
    return attach_previous(result, previous, what="old page")


def _changed_settings(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """The part of ``before`` that differs from ``after``, in the same shape."""
    changed = {k: v for k, v in before.items() if k != "options" and after.get(k) != v}
    old_options, new_options = before.get("options") or {}, after.get("options") or {}
    if options := {k: v for k, v in old_options.items() if new_options.get(k) != v}:
        changed["options"] = options
    return changed


def _views_sections(view: Any) -> list[Any]:
    sections = view.get("sections") if isinstance(view, dict) else None
    return sections if isinstance(sections, list) else []


def _section_at(view: dict[str, Any], section: int) -> Any:
    sections = view.get("sections")
    return (
        sections[section] if isinstance(sections, list) and 0 <= section < len(sections) else None
    )


def _settings_of(container: Any, *, page: bool) -> dict[str, Any] | None:
    """A page's or section's settings in ``update_dashboard_view``'s terms:
    a page's title, path, icon and ``layout`` (its ``type``) at the top, every
    option — badges included — under ``options``."""
    from .dashboard_view_options import SECTION_OPTIONS, VIEW_OPTIONS  # noqa: PLC0415

    if not isinstance(container, dict):
        return None
    settings: dict[str, Any] = {}
    if page:
        settings = {
            k: container[k] for k in ("title", "path", "icon") if container.get(k) is not None
        }
        settings["layout"] = _layout_of(container)
    names = VIEW_OPTIONS if page else SECTION_OPTIONS
    if options := {k: container[k] for k in names if container.get(k) is not None}:
        settings["options"] = options
    return copy.deepcopy(settings)


async def async_remove_view(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    view: object,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Delete a view and every card on it.

    ``expected_fingerprint`` is the identity check, re-computed here against the
    freshly-loaded document immediately before the save. A view has no id and
    its index shifts whenever an earlier one is removed, so the index alone can
    resolve to a different page by the time the user taps Delete.
    """
    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        document, before, error = await _load_for_write(config)
        if error:
            return {"error": error}

        index, error = resolve_view(document, view)
        if error or index is None:
            return {"error": error}

        views = _views(document)
        removed = views[index]
        card_count = len(_flat_cards(removed))
        if expected_fingerprint and view_fingerprint(removed) != expected_fingerprint:
            return {
                "error": (
                    "That view has changed since it was shown — the index now points at "
                    "a different page, or its contents moved. Read the dashboard again "
                    "and retry. Nothing was removed."
                )
            }

        # Removed by OBJECT identity, not by index. ``resolve_view`` indexes the
        # dict-only view list, while ``document["views"]`` is free-form and may
        # hold non-dict entries — a stray ``None`` ahead of the target shifts
        # every position, so applying the filtered index to the raw list deletes
        # the wrong element and reports success for a page still on screen.
        document["views"] = [v for v in document.get("views", []) if v is not removed]
        if error := await _save(config, document, before):
            return {"error": error}

    return attach_previous(
        {
            "status": "deleted",
            "dashboard": target or "lovelace",
            "view_index": index,
            "title": sanitize_untrusted_text(removed.get("title") or "", 60),
            "cards_removed": card_count,
        },
        removed,
        what="removed page",
    )


async def async_update_card(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    view: object,
    card_index: int,
    card: dict[str, Any],
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Replace one card outright.

    The replacement is total, not a merge — there is no way to express "keep the
    other keys" in a tool schema, and a half-merged card renders as neither what
    was there nor what was asked for. Call ``get_card`` first.
    """
    if not isinstance(card, dict) or not str(card.get("type", "")).strip():
        return {"error": "card must be an object with a 'type' field."}
    if error := _card_type_error(hass, card):
        return {"error": error}
    if error := _entity_error(hass, card):
        return {"error": error}

    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        document, before, error = await _load_for_write(config)
        if error:
            return {"error": error}

        index, error = resolve_view(document, view)
        if error or index is None:
            return {"error": error}

        cards = _flat_cards(_views(document)[index])
        if not 0 <= card_index < len(cards):
            return {
                "error": f"That view has {len(cards)} cards, so index {card_index} is out of range."
            }

        owner, position, existing = cards[card_index]
        if error := _fingerprint_error(existing, expected_fingerprint):
            return {"error": error}

        owner[position] = card
        if error := await _save(config, document, before):
            return {"error": error}

    return attach_previous(
        {
            "status": "updated",
            # Where the change landed, encoded, so the reply can link it instead
            # of naming a page the user then has to go and find.
            "url": _view_url(target, str(_views(document)[index].get("path") or "") or None, index),
            "dashboard": target or "lovelace",
            "view_index": index,
            "card_index": card_index,
            "fingerprint": card_fingerprint(card),
        },
        existing,
        what="old card",
    )


async def async_remove_card(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    view: object,
    card_index: int,
    expected_fingerprint: str | None = None,
    with_held_cards: bool = False,
) -> dict[str, Any]:
    """Remove one card from a view.

    A stack or grid holding several cards is refused unless ``with_held_cards``
    says to take them all: asked to drop one card nested in a stack, a model
    removes the whole stack, and every card beside it goes too.
    """
    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        document, before, error = await _load_for_write(config)
        if error:
            return {"error": error}

        index, error = resolve_view(document, view)
        if error or index is None:
            return {"error": error}

        cards = _flat_cards(_views(document)[index])
        if not 0 <= card_index < len(cards):
            return {
                "error": f"That view has {len(cards)} cards, so index {card_index} is out of range."
            }

        owner, position, existing = cards[card_index]
        if error := _fingerprint_error(existing, expected_fingerprint):
            return {"error": error}
        if not with_held_cards and len(held := _held_cards(existing)) > 1:
            kind = str(existing.get("type") or "container")
            return {
                "error": (
                    f"Card {card_index} is a {kind} holding {len(held)} cards, and "
                    "removing it removes all of them. To drop only some, "
                    "update_dashboard_card this card with its 'cards' minus those. "
                    "To remove every one, call again with with_held_cards true."
                ),
                "holds": _held_labels(held),
            }

        owner.pop(position)
        if error := await _save(config, document, before):
            return {"error": error}

    result: dict[str, Any] = {
        "status": "deleted",
        "dashboard": target or "lovelace",
        "view_index": index,
        "card_index": card_index,
        "card_type": str(existing.get("type") or "") if isinstance(existing, dict) else "",
    }
    # The whole card comes back, which is what makes removal reversible: a type
    # alone restores none of a card's entities, actions, or styling.
    return attach_previous(result, existing, key="card", what="removed card")


def _fingerprint_error(card: Any, expected: str | None) -> str | None:
    """Why the card at this index is not the one the caller was shown.

    Checked against the document about to be written, with nothing awaited in
    between. An absent fingerprint is allowed through so a caller that knows
    exactly what it is doing — or a card placed and removed in one turn — is not
    forced through a read first.
    """
    if not expected:
        return None
    if card_fingerprint(card) != expected:
        return (
            "That card has changed since it was read — the index now points at "
            "something else. Read the view again and retry."
        )
    return None


# An entity id as Home Assistant spells it. Used to tell an entity row from a
# label in a bare ``entities`` list, where both are plain strings.
def _unknown_entities(hass: HomeAssistant, card: Any) -> list[str]:
    """Entity ids a card references that do not exist.

    Lovelace validates nothing on save, so a card naming a typo'd entity is
    stored happily and renders as "Entity not found" on the user's dashboard.
    Nothing else catches it: the model composes the card, we write it, and the
    first sign of trouble is a red tile on the wall panel.

    Which ids a card holds is `_card_entity_ids`' question, and the read path
    asks it too — the shape-checking that keeps a template or an `entities`-list
    label from being read as a typo lives there.
    """
    return sorted({e for e in _card_entity_ids(card) if hass.states.get(e) is None})


# Card types named after an entity DOMAIN. This is the whole list, and it is
# the only thing here that needs maintaining — a handful of names that change
# about once a year, rather than HA's card catalogue, which grows every release
# and can never include the custom cards a home has installed.
#
# The check is inverted for that reason: instead of asking "is this a known
# card?" (unanswerable — Lovelace has no server-side validator and custom cards
# come from resources this integration cannot enumerate), it asks "is this the
# name of a domain in THIS home that has no card of its own?". A model writing
# `type: fan` for a fan is drawing on the home's own vocabulary, which is
# exactly where the wrong guesses come from, and an unknown type we have never
# heard of is left alone rather than refused on a guess.
_DOMAIN_NAMED_CARDS: Final = frozenset(
    {
        "light",
        "lock",
        "thermostat",
        "humidifier",
        "water_heater",
        "sensor",
        "calendar",
        "map",
        "todo_list",
        "media_control",
        "alarm_panel",
        "weather_forecast",
        # Core cards too: nearly every home has button.* entities (ESPHome,
        # restart buttons), and leaving `button` out refused the button card
        # there as "a domain, not a card type".
        "button",
        "clock",
    }
)

# Structural elements of a SECTIONS VIEW, not cards. A different explanation:
# the model reached for real Lovelace vocabulary, just in the wrong position.
_VIEW_STRUCTURE_TYPES: Final = frozenset({"section", "view"})


def _card_type_error(hass: HomeAssistant, card: Any) -> str | None:
    """Refuse a card type Home Assistant cannot render.

    Lovelace resolves a type to a custom element and calls setConfig on it; a
    type with no element renders "Unknown type encountered" on the user's wall.
    The document validates, saves, and breaks — a card is just a dict with a
    `type`, so nothing else catches it, and unlike an automation there is no
    `async_validate_config_item` to ask.

    What can be answered without a catalogue is the shape the mistakes take: a
    domain the home has, used as a card. Anything else — including every
    `custom:` card and any card type newer than this code — passes.
    """
    if not isinstance(card, dict):
        return None
    # Every card in the tree, not just the outer one. A container holds its
    # children under `cards`, and the wrong type is usually one of THOSE — a
    # grid of tiles with a single `type: fan` among them. Checking the root
    # alone passed the container and stored the broken child, which is exactly
    # what `_unknown_entities` walks the whole card to avoid.
    domains: set[str] | None = None
    for nested in _cards_in_tree(card):
        raw = str(nested.get("type", "")).strip()
        kind = raw.lower().replace("-", "_")
        if not kind or kind.startswith("custom:"):
            continue
        if domains is None:
            domains = {eid.split(".", 1)[0] for eid in hass.states.async_entity_ids()}
        if error := _one_card_type_error(raw, kind, domains):
            return error
    return None


def _cards_in_tree(card: dict[str, Any]) -> list[dict[str, Any]]:
    """The card and every card nested inside it.

    Only dicts under a `cards` key count as cards. A `features` list holds
    feature configs which carry their own `type` vocabulary (`light-brightness`,
    `fan-speed`) and are not cards — walking those would refuse every tile that
    has one.
    """
    found: list[dict[str, Any]] = [card]
    stack: list[Any] = [card]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        nested = node.get("cards")
        if isinstance(nested, list):
            for item in nested:
                if isinstance(item, dict):
                    found.append(item)
                    stack.append(item)
        # A sections view's grid, and the conditional card's single child.
        for key in ("sections", "card"):
            value = node.get(key)
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, dict):
                    found.append(item)
                    stack.append(item)
    return found


def _one_card_type_error(raw: str, kind: str, domains: set[str]) -> str | None:
    """The refusal for a single card type, or None."""
    safe = sanitize_untrusted_text(raw, 40)
    if kind in _VIEW_STRUCTURE_TYPES:
        return (
            f"'{safe}' is not a card type — it is how a sections VIEW holds its "
            f"cards, and Home Assistant renders it as 'Configuration error'. To "
            f"group cards inside a view, use a container card ('grid', "
            f"'vertical-stack', 'horizontal-stack') and put them in its 'cards'. "
            f"To get a sections layout, create the view with sections=true."
        )
    if kind in _DOMAIN_NAMED_CARDS or kind not in domains:
        return None
    return (
        f"'{safe}' is a domain, not a card type, so the dashboard would show "
        f"'Unknown type encountered: {safe}'. Use 'tile' for a single entity or "
        f"'entities' for a list. Only these domains have a card of their own: "
        f"{', '.join(sorted(_DOMAIN_NAMED_CARDS))}."
    )


def _entity_error(hass: HomeAssistant, card: Any) -> str | None:
    """Refuse a card that names entities the home does not have."""
    if missing := _unknown_entities(hass, card):
        return (
            f"This card references {len(missing)} entity id"
            f"{'s' if len(missing) != 1 else ''} that do not exist: "
            f"{', '.join(missing[:5])}. Home Assistant would store it and render "
            f"'Entity not found'. Look the entities up with search_entities and retry."
        )
    return None


async def async_move_card(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    view: object,
    from_index: int | None = None,
    from_indices: list[int] | None = None,
    to_index: int | None = None,
    to_dashboard: str | None = None,
    to_view: object = None,
    expected_fingerprint: str | None = None,
    expected_view_fingerprint: str | None = None,
    expected_to_view_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Move one card or several: within a view, onto another view, or onto another dashboard.

    The same-view case is a REORDER, and the only way to achieve one. Without it
    a caller can append, replace in place, or remove — so "keep the garage door
    at the top" is unachievable, and the attempt turns into rewriting cards by
    hand, which is how a mistyped entity reaches the dashboard.

    The other two are a TRANSFER, which is the same operation seen from one
    dashboard rather than one view. Nothing else here performs one:
    ``get_dashboard_card`` then ``insert_dashboard_card`` then
    ``remove_dashboard_card`` only LOOKS equivalent, because the caller
    re-serialises the card in between — and the caller is an LLM working from
    what it was shown, so it drops whatever it did not think to copy, and a card
    too large to fetch intact cannot be moved at all. That composition also has
    no safe ordering: remove-then-insert loses the card outright when the insert
    is refused.

    Every path moves the card OBJECT, so a move can never alter what the card
    shows.

    ``from_indices`` moves SEVERAL cards in one call, which is a different
    operation from repeating this one. Every index is relative to the view as it
    was read, and taking one card out shifts every later index in it — so a
    caller moving "all the media" one call at a time is working from indices
    that stopped meaning what it read after the first move, and a stale index
    silently moves whichever card now sits there. It is also the only way the
    cards keep their relative order and land together, and it costs one tool
    round rather than one per card.

    ``to_dashboard`` omitted means the source dashboard. ``to_view`` omitted
    means the source view on the same dashboard, and the FIRST page of a
    different one — a transfer names the dashboard, and which page it lands on
    is rarely the point.

    A transfer has TWO views to pin, and ``expected_view_fingerprint`` covers
    only the source. On a same-view move they are the same object, so one
    fingerprint answers for both; the moment the destination is somewhere else
    that guarantee is silently gone, and it is the destination that carries the
    index. ``expected_to_view_fingerprint`` is the other half — without it a
    page reordered between the read and this call takes the card at an index
    that no longer means what the caller read, on a page it may not even have
    looked at.
    """
    from .recipes.dashboard import _insert_target_cards  # noqa: PLC0415

    wanted, error = _move_sources(from_index, from_indices)
    if error or wanted is None:
        return {"error": error or "Name the card to move."}
    if expected_fingerprint and len(wanted) > 1:
        # It pins ONE card, and there is no honest way to spread it over
        # several. Pass `expected_view_fingerprint` instead, which covers every
        # index at once — the same pin `group_dashboard_cards` takes for the
        # same reason. Refused rather than dropped: a caller asking for the
        # cards it read to be the cards that move wants something real, and
        # reporting `status: moved` having ignored it claims a guarantee that
        # was not applied.
        return {
            "error": (
                "expected_fingerprint describes a single card, so it cannot pin a move of "
                f"{len(wanted)}. Pass expected_view_fingerprint instead — it covers every "
                "index at once."
            )
        }

    async with DASHBOARD_LOCK:
        src_config, error = _writable_dashboard(hass, target)
        if error or src_config is None:
            return {"error": error or "Dashboard not found."}
        src_document, error = await _load_config(src_config)
        if error:
            return {"error": error}

        src_index, error = resolve_view(src_document, view)
        if error or src_index is None:
            return {"error": error}

        # Compared by resolved IDENTITY, never by the argument strings. The
        # default dashboard answers to None, "" and "lovelace" at once, so
        # comparing what was passed reads a move onto the same dashboard as a
        # cross-dashboard transfer — which then loads that one document twice
        # and saves the second copy over the first, discarding either the
        # removal or the insert depending on the order they land in.
        if to_dashboard is None:
            dst_config, dst_document = src_config, src_document
        else:
            dst_config, error = _writable_dashboard(hass, to_dashboard)
            if error or dst_config is None:
                # Marked as the DESTINATION's problem. Both dashboards can be
                # refused for the same reasons and the messages read alike, so
                # unmarked the caller retries against the source it was never
                # told was fine.
                return {
                    "error": (
                        f"The destination dashboard cannot be written to: "
                        f"{error or 'Destination dashboard not found.'}"
                    )
                }
            if dst_config is src_config:
                dst_document = src_document
            else:
                dst_document, error = await _load_config(dst_config)
                if error:
                    return {"error": f"The destination dashboard cannot be written to: {error}"}

        cross_dashboard = dst_document is not src_document
        if to_view is not None:
            dst_ref: object = to_view
        elif cross_dashboard:
            # Its first page. Resolving the SOURCE view's path or title against
            # another dashboard fails on every dashboard that does not happen to
            # carry the same name, which is most of them.
            dst_ref = 0
        else:
            dst_ref = src_index

        if cross_dashboard and not _views(dst_document):
            # Exactly the state a dashboard Selora has just created is in: the
            # entry exists and it has no pages. Naming the tool that fixes it is
            # the difference between the model making the page and handing the
            # job back to the user.
            return {
                "error": (
                    "The destination dashboard has no pages yet, so there is nowhere to "
                    "put the card. Call add_dashboard_view to give it one, then move the "
                    "card onto it."
                )
            }
        dst_index, error = resolve_view(dst_document, dst_ref)
        if error or dst_index is None:
            return {"error": error}

        src_view_obj = _views(src_document)[src_index]
        cards = _flat_cards(src_view_obj)
        if out_of_range := [i for i in wanted if not 0 <= i < len(cards)]:
            return {
                "error": (
                    f"That view has {len(cards)} cards, so "
                    f"{', '.join(str(i) for i in out_of_range)} is out of range."
                )
            }

        # In source order, so the cards land together the way they were read.
        moving = [cards[i][2] for i in wanted]
        if error := _fingerprint_error(moving[0], expected_fingerprint):
            return {"error": error}
        # The card fingerprint pins the SOURCE only. Another edit between the
        # read and this call can leave it at from_index while to_index now
        # names somewhere else — the move then succeeds and produces a layout
        # nobody asked for.
        if (
            expected_view_fingerprint
            and view_fingerprint(src_view_obj) != expected_view_fingerprint
        ):
            return {
                "error": (
                    "That view has changed since it was read, so the destination index "
                    "no longer means what it did. Read the dashboard again and retry."
                )
            }

        dst_view_obj = _views(dst_document)[dst_index]
        same_view = dst_view_obj is src_view_obj
        # The DESTINATION's own pin, and the one that matters most on a
        # transfer: the index the caller named is relative to that page, on a
        # dashboard it may have read in a separate call. Checked before either
        # document is mutated, so a stale destination cannot leave the card
        # pulled out of the source. A caller that passes it for a same-view move
        # is checking the source twice, which is harmless and stays correct.
        if (
            expected_to_view_fingerprint
            and view_fingerprint(dst_view_obj) != expected_to_view_fingerprint
        ):
            return {
                "error": (
                    "The destination view has changed since it was read, so the "
                    "destination index no longer means what it did. Read that dashboard "
                    "again and retry."
                )
            }
        dst_cards = cards if same_view else _flat_cards(dst_view_obj)

        if same_view:
            if to_index is None:
                return {
                    "error": (
                        "to_index is required to reorder a card within a view. To move it "
                        "to another page or dashboard, pass to_view or to_dashboard."
                    )
                }
            if not 0 <= to_index < len(dst_cards):
                return {
                    "error": f"That view has {len(dst_cards)} cards, so index {to_index} is out of range."
                }
        elif to_index is not None and not 0 <= to_index <= len(dst_cards):
            # Inclusive upper bound: the destination gains a card, so landing
            # past its last one is the end of the view rather than an overrun.
            return {
                "error": (
                    f"The destination view has {len(dst_cards)} cards, so index "
                    f"{to_index} is out of range."
                )
            }

        # A panel page renders only its first card: moving cards onto one that
        # would then hold more would store them where they never show. Asked
        # before either document is touched.
        if (
            not same_view
            and dst_view_obj.get("type") == "panel"
            and len(dst_cards) + len(wanted) > 1
        ):
            return {"error": f"The destination is a panel page. {_PANEL_ONE_CARD}"}

        # Snapshotted before anything is touched, so a failed save can put the
        # cache back — see `_save`. Two documents means two snapshots, and one
        # document shared by both views means one.
        src_before = copy.deepcopy(src_document)
        dst_before = copy.deepcopy(dst_document) if cross_dashboard else src_before

        # Highest index first, so the earlier positions this walk still has to
        # reach stay valid. Within one card list that is descending position;
        # across the lists of a sections view the positions are independent, so
        # either order would do.
        first_owner = cards[wanted[0]][0]
        for i in reversed(wanted):
            owner, position, _ = cards[i]
            owner.pop(position)

        # Re-flattened after the removal, because pulling the cards out shifts
        # every later index — including the destination the caller named. That
        # holds for a transfer between two views of ONE dashboard as well, where
        # both of them live in the same document.
        remaining = _flat_cards(dst_view_obj)
        if to_index is not None and to_index < len(remaining):
            # Land BEFORE whatever now sits at the destination — plain
            # ``pop(from); insert(to)`` semantics. Adding one for a forward move
            # lands after it instead, so moving 0 → 1 in [A, B, C] gives
            # [B, C, A] rather than the [B, A, C] that was asked for.
            dest_owner, base = remaining[to_index][0], remaining[to_index][1]
        elif remaining:
            # Past the last remaining card, or no destination named at all: the
            # end of the view.
            dest_owner, last_position, _ = remaining[-1]
            base = last_position + 1
        elif same_view:
            # They were the view's only cards, so there is no destination to
            # land relative to. Back into the list they came from —
            # `_insert_target_cards` would send them to the FIRST section,
            # silently moving a lone card in a later section somewhere the
            # caller did not ask for.
            dest_owner, base = first_owner, len(first_owner)
        else:
            # An empty destination view, where for a sections view the cards go
            # in the first section — a top-level `cards` key would store fine
            # and render nothing.
            dest_owner = _insert_target_cards(dst_view_obj)
            base = len(dest_owner)

        # Contiguous and in source order, so a group of cards moved together
        # reads on the new page the way it read on the old one.
        for offset, card in enumerate(moving):
            dest_owner.insert(base + offset, card)

        # Where they actually landed, by identity. An appended card's index is
        # the one thing the caller cannot work out from its own arguments, and
        # it is what addresses the card on every later call.
        landed_by_identity = {
            id(card): i for i, (_, _, card) in enumerate(_flat_cards(dst_view_obj))
        }
        landed_indices = [
            landed_by_identity.get(id(card), to_index if to_index is not None else 0)
            for card in moving
        ]
        dst_path = str(dst_view_obj.get("path") or "") or None

        if cross_dashboard:
            # Two documents, so two saves and no transaction. DESTINATION
            # FIRST: when the second one fails the cards are on both dashboards,
            # which the user can see and undo. The other order loses them, and a
            # card nobody kept a copy of cannot be put back.
            #
            # Both saves carry their snapshot, which is what makes these two
            # sentences TRUE rather than merely intended: without the rollback a
            # failed write still lands in HA's cache, so "the card was not
            # moved" would be said over a destination already showing it, and
            # "it now appears on both" over a source it had just vanished from.
            if error := await _save(dst_config, dst_document, dst_before, also_held=(src_before,)):
                return {"error": f"The card was not moved: {error}"}

            # Confirmed on DISK before the removal, because a `_save` that
            # reports success has only been ACCEPTED — HA swallows an ordinary
            # write failure (see `_disk_fingerprints`). Removing the source on
            # the strength of that is how a card is lost outright: both halves
            # look fine, the cache agrees, and the dashboard it was moved to is
            # empty after the next restart. Destination-first only protects
            # anything if the destination is known to have landed.
            moved_fps = Counter(card_fingerprint(card) for card in moving)
            on_disk = await _disk_fingerprints(dst_config, dst_index)
            expected_here = _view_fingerprints(dst_view_obj)
            if on_disk is not None and any(on_disk[fp] < expected_here[fp] for fp in moved_fps):
                await _save(dst_config, dst_before, restoring=True)
                return {
                    "error": (
                        "The card was not moved: Home Assistant accepted the write to the "
                        "destination dashboard but it did not reach disk, so removing it "
                        "from the original would have lost it. Its config directory may be "
                        "read-only or out of space, or Home Assistant may be shutting down."
                    )
                }

            if error := await _save(src_config, src_document, src_before):
                return {
                    "error": (
                        "The card was added to the destination dashboard but could not be "
                        f"removed from the original, so it now appears on both: {error}"
                    )
                }
            # Same question of the source, where a silent failure costs a
            # duplicate rather than the card — worth reporting, not worth
            # undoing a destination that did land.
            left_on_disk = await _disk_fingerprints(src_config, src_index)
            expected_left = _view_fingerprints(src_view_obj)
            if left_on_disk is not None and any(
                left_on_disk[fp] > expected_left[fp] for fp in moved_fps
            ):
                return {
                    "error": (
                        "The card was added to the destination dashboard, but Home "
                        "Assistant did not write the removal from the original to disk, so "
                        "it will appear on both after a restart. Remove it from "
                        f"'{sanitize_untrusted_text(target or 'lovelace', 60)}' by hand."
                    )
                }
        elif error := await _save(src_config, src_document, src_before):
            return {"error": error}

    result: dict[str, Any] = {
        "status": "moved",
        "dashboard": target or "lovelace",
        "view_index": src_index,
        "from_index": wanted[0],
        "to_index": landed_indices[0],
        "moved_card_count": len(moving),
    }
    if len(wanted) > 1:
        # Both spellings, because the caller addresses cards by index on every
        # later call and a group move gives it several new ones at once.
        result["from_indices"] = wanted
        result["to_indices"] = landed_indices
    if not same_view:
        destination = to_dashboard if to_dashboard is not None else target
        result["to_dashboard"] = destination or "lovelace"
        result["to_view_index"] = dst_index
        # A card moved to another page is invisible to a user who was told
        # "moved" and then looked where it used to be.
        result["url"] = _view_url(destination, dst_path, dst_index)
    return result


def _move_sources(
    from_index: int | None, from_indices: list[int] | None
) -> tuple[list[int] | None, str | None]:
    """The card indices a move is about, as ``(sorted_indices, error)``.

    An empty ``from_indices`` is treated as ABSENT, not as "move nothing":
    models routinely fill an optional list parameter they are not using with
    ``[]``, and there is no request "move no cards" for that to be discarding.

    Both spellings present and both non-empty is REFUSED. They are two ways of
    saying which cards, so honouring one means silently dropping cards the
    caller asked to move — and the two can disagree, which is exactly when
    picking a winner is wrong.
    """
    plural = sorted(
        {i for i in (from_indices or []) if isinstance(i, int) and not isinstance(i, bool)}
    )
    if plural and from_index is not None and [from_index] != plural:
        return None, (
            "Pass either from_index or from_indices, not both — they each say which cards "
            "to move, and honouring one would silently drop what the other named."
        )
    if plural:
        return plural, None
    if from_index is not None:
        return [from_index], None
    return None, "Name the card to move: from_index for one, from_indices for several."


async def async_group_cards(
    hass: HomeAssistant,
    *,
    target: str | None = None,
    view: object,
    card_indices: list[int],
    container: dict[str, Any],
    expected_view_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Move existing cards into a container card, in place.

    This is how "put these three on the same row" is done. A masonry view has no
    rows — cards flow into columns — so side-by-side placement is a *container*,
    not an ordering, and no amount of reordering achieves it.

    The existing card objects are moved into the container untouched. That is
    the point: the alternative is the caller re-describing each card from a
    summary, which loses whatever it did not think to copy and invents entity
    ids that were never there.

    The container lands at the position of the first grouped card, so the group
    stays where the user was already looking.

    ``container`` is the caller's own card config — ``{"type": "grid",
    "columns": 3}``, a stack, whatever fits — and only its ``cards`` is filled
    in. The caller already knows Lovelace's card schemas, so restating which
    container types exist and what each one's options mean would be a second,
    staler copy of that knowledge here, and every option it did not think to
    include would be unreachable.

    Every card index is relative to the view as it was read, so a stale view
    invalidates all of them at once — hence ``expected_view_fingerprint``.
    """
    if not isinstance(container, dict) or not str(container.get("type", "")).strip():
        return {"error": "container must be a card object with a 'type' field."}
    # The container is a caller-supplied card like any other, so it carries the
    # same obligation: a custom one can name entities of its own, and Lovelace
    # stores a typo happily and renders "Entity not found" on the wall panel.
    # The cards being grouped were validated when they were written.
    if error := _card_type_error(hass, container):
        return {"error": error}
    if error := _entity_error(hass, container):
        return {"error": error}

    wanted = sorted({i for i in card_indices if isinstance(i, int)})
    if len(wanted) < 2:
        return {"error": "Give at least two card indices to group."}

    async with DASHBOARD_LOCK:
        config, error = _writable_dashboard(hass, target)
        if error or config is None:
            return {"error": error or "Dashboard not found."}
        document, before, error = await _load_for_write(config)
        if error:
            return {"error": error}

        index, error = resolve_view(document, view)
        if error or index is None:
            return {"error": error}

        view_obj = _views(document)[index]
        if expected_view_fingerprint and view_fingerprint(view_obj) != expected_view_fingerprint:
            return {
                "error": (
                    "That view has changed since it was read, so the card indices no "
                    "longer mean what they did. Read the dashboard again and retry."
                )
            }

        cards = _flat_cards(view_obj)
        if out_of_range := [i for i in wanted if not 0 <= i < len(cards)]:
            return {
                "error": (
                    f"That view has {len(cards)} cards, so "
                    f"{', '.join(str(i) for i in out_of_range)} is out of range."
                )
            }

        grouped = [cards[i][2] for i in wanted]
        anchor_owner, anchor_position, _ = cards[wanted[0]]

        container_card: dict[str, Any] = {**container, "cards": grouped}

        # Removed by identity, high index first, so earlier positions stay valid.
        for i in reversed(wanted):
            owner, position, _ = cards[i]
            owner.pop(position)

        # Where the first grouped card was, which is the whole point of the
        # anchor. Correct when nothing else remains too: an empty `anchor_owner`
        # takes the insert at 0, whereas `_insert_target_cards` would put the
        # group in the FIRST section regardless of which one it came from.
        anchor_owner.insert(min(anchor_position, len(anchor_owner)), container_card)

        if error := await _save(config, document, before):
            return {"error": error}

    return {
        "status": "grouped",
        "dashboard": target or "lovelace",
        "view_index": index,
        "container": container_card.get("type"),
        "grouped_card_count": len(grouped),
    }


# ── Dashboard creation and deletion ──────────────────────────────────────────
#
# Creating a dashboard ENTRY needs `DashboardsCollection`, which lovelace keeps
# as a local and exposes only through its admin-only `lovelace/dashboards/*`
# websocket commands. `_dashboards_collection` recovers it from those commands'
# handlers, and MCP — which has no panel to defer to — calls it directly. Chat
# still defers to the panel, under the user's own credentials, after a tap.
#
# The proposal half only ever PROPOSES. It validates against HA's own create schema,
# returns a closed intent, and the panel builds the fixed websocket call from
# it. The model never authors a websocket payload — if it could, it could issue
# any admin command through the user's session.

_DASHBOARD_SLUG_RE: Final = re.compile(r"[a-z0-9-]+")


def _dashboard_slug(title: str, url_path: str | None) -> str:
    """A url_path HA will accept, derived from the title when not given.

    Uses HA's own ``slugify``, as `script_manager` and `scene_utils` do, rather
    than folding the string through an ASCII character class. This ships in 13
    locales: a title written in the user's own script — "Кухня", "厨房" — has no
    ASCII to keep, so it reduced to nothing and the request was refused as
    having "no usable URL path", and a merely accented one lost the accented
    letters outright ("Küche Öl" → "k-che-l"). ``slugify`` transliterates
    instead ("kukhnia", "chu-fang", "kuche-ol"), which is both a path HA
    accepts and one the user can recognise.
    """
    from homeassistant.util import slugify  # noqa: PLC0415

    raw = str(url_path or title or "").strip()
    slug = slugify(raw, separator="-")
    # ``slugify`` substitutes the literal "unknown" when nothing of the input
    # survives, so a title of "!!!" would quietly become /unknown — and the
    # next one would collide with it. Report it as unusable instead, which is
    # what the caller's empty-slug branch already says, unless "unknown" is
    # what was actually asked for.
    if slug == "unknown" and "unknown" not in raw.casefold():
        return ""
    return slug


def _panel_exists(hass: HomeAssistant, url_path: str) -> bool:
    """Whether a panel already answers to this URL.

    `frontend.async_panel_exists` is absent from some supported HA versions,
    while the registry it reads — `hass.data[DATA_PANELS]` — is present in all
    of them, so fall back to reading it directly.
    """
    from homeassistant.components import frontend  # noqa: PLC0415

    panel_exists = getattr(frontend, "async_panel_exists", None)
    if panel_exists is not None:
        return bool(panel_exists(hass, url_path))
    return url_path in hass.data.get(frontend.DATA_PANELS, {})


async def async_initialize_created_dashboard(hass: HomeAssistant, url_path: str) -> bool:
    """Give a just-created dashboard a stored document, so it can be written to.

    ``lovelace/dashboards/create`` creates the ENTRY and nothing else: the
    dashboard has no stored config, and ``LovelaceStorage.async_get_info``
    reports that as ``mode: auto-gen`` — the same answer a generated Overview
    gives, because from storage's side they are the same state. So without this
    every write to the dashboard Selora just made is refused with the Take
    control note, `list_dashboards` calls it ``editable: false``, and the user
    is told to go and do by hand the thing they had just asked for. Creating a
    dashboard nobody can then fill is not creating a dashboard.

    Saving an empty document is what Take control does, minus the strategy
    render there is no server-side way to perform. The dashboard is empty
    either way — the difference is that this one is EDITABLE, and the next
    request can put the cards on it.

    Only ever when nothing is stored: a document that exists is never touched,
    so a re-report cannot blank a dashboard that has since been filled.
    Returns whether it seeded.
    """
    from homeassistant.components.lovelace.const import ConfigNotFound  # noqa: PLC0415

    config, error = _writable_dashboard(hass, url_path)
    if error or config is None:
        # The entry not being registered yet is not worth failing the report
        # over — the create itself succeeded, and the next write reports its own
        # problem. Same for a caller-hidden dashboard.
        _LOGGER.debug("Cannot initialize dashboard %s: %s", url_path, error)
        return False

    save = getattr(config, "async_save", None)
    if save is None:
        return False

    async with DASHBOARD_LOCK:
        try:
            await config.async_load(False)
        except ConfigNotFound:
            pass
        except Exception:  # noqa: BLE001 — a failed read must not blank a document
            _LOGGER.debug("Not initializing %s: its config could not be read", url_path)
            return False
        else:
            # Something is stored. Never overwrite it.
            return False

        try:
            await save({"views": []})
        except Exception as exc:  # noqa: BLE001 — the dashboard exists either way
            _LOGGER.warning("Could not initialize dashboard %s: %s", url_path, exc)
            return False
    return True


def _entry_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """The four fields a dashboard entry is told apart by, normalised."""
    return {
        "title": str(meta.get("title") or ""),
        "icon": str(meta.get("icon") or ""),
        "require_admin": bool(meta.get("require_admin")),
        "show_in_sidebar": bool(meta.get("show_in_sidebar", True)),
    }


async def async_propose_dashboard_delete(hass: HomeAssistant, target: str) -> dict[str, Any]:
    """Validate a delete-dashboard request and hand back a closed intent.

    Deletes nothing. Like creation, removing a dashboard ENTRY needs
    `DashboardsCollection`, which lovelace publishes only to its admin-only
    websocket commands — so the panel performs it, and everything that can be
    known in advance is checked here rather than after the button.

    The card names the blast radius. HA deletes the dashboard and its stored
    document together, so every view and every card on it goes; a count is the
    difference between an informed confirmation and a surprised one.
    """
    target = str(target or "").strip()

    config, error = _lovelace_dashboard(hass, target)
    if error or config is None:
        return {"error": error or "Dashboard not found."}

    # Whether this IS the default, not whether it is spelled like one.
    # `/default` is a URL path a user can genuinely have — single-word paths
    # are allowed and this module's own create tool makes them — so reserving
    # the STRING left that dashboard undeletable while telling its owner it was
    # the built-in Overview. Asking the resolver a second time is what keeps
    # the two answers in agreement: it already collapses "", None and
    # "lovelace" onto whichever key HA is actually serving.
    default_config, _ = _lovelace_dashboard(hass, None)
    if default_config is not None and config is default_config:
        return {
            "error": (
                "The default dashboard cannot be deleted — Home Assistant always "
                "keeps one. Name the dashboard's url_path from list_dashboards."
            )
        }

    from homeassistant.components.lovelace.const import MODE_STORAGE  # noqa: PLC0415

    if getattr(config, "mode", None) != MODE_STORAGE:
        return {
            "error": (
                f"'{sanitize_untrusted_text(target, 60)}' is a YAML-mode dashboard. "
                f"It is defined in configuration.yaml, so it has to be removed there."
            )
        }

    title = _dashboard_title(config, target)
    # Read for the label only, so a document that cannot be loaded — an
    # auto-generated board, a strategy — does not block a deletion the user is
    # entitled to make.
    document, _ = await _load_or_reason(config)

    # UNKNOWN, not zero. `_load_or_reason` returns None precisely when the
    # dashboard renders content we cannot enumerate — a generated Overview is
    # covered in cards — so counting `{}` would put "0 views, 0 cards" on the
    # confirmation for an irreversible delete. A false blast radius is worse
    # than no number: it invites the tap.
    view_count: int | None = None
    card_count: int | None = None
    if document is not None:
        views = _views(document)
        view_count = len(views)
        # Every card, not just the addressable ones. `_flat_cards` yields what
        # a card index can name; a grid holding twenty tiles is one of those
        # and all twenty go with it.
        card_count = sum(
            # A stored card need not be a dict — Lovelace storage is free-form.
            # It has no tree to walk, but it is an entry the delete removes, so
            # it counts as one rather than as nothing. `_flat_cards` yields
            # (owning_list, position, card); the card is the third element.
            len(_cards_in_tree(card)) if isinstance(card, dict) else 1
            for view in views
            for _, _, card in _flat_cards(view)
        )

    # The collection id, which is what HA deletes by and the only STABLE handle
    # on this dashboard. A url_path is not: delete a dashboard and make another
    # at the same path, and a card approved for the first would remove the
    # second. `config.config` is the collection item the dashboard was built
    # from — `_dashboard_title` reads the same mapping.
    meta = getattr(config, "config", None)
    meta = meta if isinstance(meta, dict) else {}
    dashboard_id = str(meta.get("id") or "")

    return {
        "requires_approval": True,
        "client_action": {
            "kind": "delete_dashboard",
            # Both: the id is what identifies it, the url_path is what the user
            # named and what the panel checks the id still answers to.
            "dashboard_id": dashboard_id,
            "url_path": target,
            "title": title,
            # Omitted rather than zeroed when the document cannot be read —
            # the panel says "contents unknown" instead of naming a count.
            **({"view_count": view_count} if view_count is not None else {}),
            **({"card_count": card_count} if card_count is not None else {}),
            # The metadata as it stands now, so the panel can tell this
            # dashboard from a DIFFERENT one wearing its id. A collection id is
            # the url_path (`DashboardsCollection._get_suggested_id`), so
            # deleting a dashboard frees BOTH handles at once: make another at
            # the same path between the proposal and the tap and it inherits
            # them. Nothing a dashboard carries is immutable enough to be a
            # true identity, so this is the same four fields the create
            # reconciles on — a recreation made identical is one nobody can
            # tell apart, the user included.
            #
            # Raw, not `title`: that one is sanitized and truncated for the
            # card label, and comparing it against what HA stores would report
            # a mismatch for any dashboard named at length.
            "expected": _entry_fields(meta),
        },
    }


async def async_propose_dashboard(
    hass: HomeAssistant,
    *,
    title: str,
    url_path: str | None = None,
    icon: str | None = None,
    require_admin: bool = False,
    show_in_sidebar: bool = True,
) -> dict[str, Any]:
    """Validate a new-dashboard request and hand back a closed intent.

    Creates nothing. Everything HA's schema can reject is checked here so the
    user is not shown a button that fails when they press it, but the create
    itself happens in the panel under the user's own credentials.
    """
    from homeassistant.helpers import config_validation as cv  # noqa: PLC0415
    import voluptuous as vol  # noqa: PLC0415

    title = str(title or "").strip()
    if not title:
        return {"error": "A dashboard title is required."}

    slug = _dashboard_slug(title, url_path)
    if not slug or not _DASHBOARD_SLUG_RE.fullmatch(slug):
        return {
            "error": (
                f"'{sanitize_untrusted_text(str(url_path or title), 60)}' does not give a "
                f"usable URL path. Use lowercase letters, numbers and hyphens."
            )
        }
    # Validated with HA's own validator, not a regex of our own: the schema this
    # proposal is destined for uses `cv.icon`, so anything it rejects makes a
    # Create button that always fails after the user presses it.
    clean_icon = str(icon).strip() if icon and str(icon).strip() else None
    if clean_icon is not None:
        try:
            cv.icon(clean_icon)
        except vol.Invalid:
            return {
                "error": (
                    f"'{sanitize_untrusted_text(clean_icon, 40)}' is not a usable icon. "
                    f"Home Assistant wants the 'prefix:name' form, like 'mdi:chef-hat'."
                )
            }

    if _panel_exists(hass, slug):
        return {
            "error": (
                f"A dashboard or panel already uses the URL '/{slug}'. Pick another "
                f"url_path, or edit the existing one instead."
            )
        }

    return {
        "requires_approval": True,
        "client_action": {
            # Every field here is validated above and allowlisted by the panel.
            # The panel constructs `lovelace/dashboards/create` itself; it never
            # forwards anything shaped by the model.
            "kind": "create_dashboard",
            "title": title,
            "url_path": slug,
            "icon": clean_icon,
            "require_admin": bool(require_admin),
            "show_in_sidebar": bool(show_in_sidebar),
            # HA rejects a single-word path unless told otherwise, and a
            # one-word title is the common case ("Kitchen").
            "allow_single_word": "-" not in slug,
            "label": f"Create the {sanitize_untrusted_text(title, 60)} dashboard at /{slug}",
        },
    }


def _dashboards_collection(hass: HomeAssistant) -> Any | None:
    """HA's ``DashboardsCollection``, or None when it cannot be reached.

    See ``helpers.registered_storage_collection``; ``tests/test_dashboard_entry.py``
    pins the layout against the installed core.
    """
    from homeassistant.components.lovelace.dashboard import (  # noqa: PLC0415
        DashboardsCollection,
    )

    return registered_storage_collection(hass, "lovelace/dashboards/create", DashboardsCollection)


_NO_COLLECTION_NOTE: Final = (
    "This Home Assistant version does not let Selora reach its dashboard list, so "
    "the dashboard has to be {verb} in Settings > Dashboards."
)


async def async_create_dashboard(
    hass: HomeAssistant,
    *,
    title: str,
    url_path: str | None = None,
    icon: str | None = None,
    require_admin: bool = False,
    show_in_sidebar: bool = True,
) -> dict[str, Any]:
    """Create a dashboard ENTRY, and give it a stored document to write to.

    Validated by the same checks as the panel proposal, so both surfaces refuse
    the same requests with the same words; the entry is then created through
    HA's own collection. Without the seeded document every write to the new
    dashboard is refused as auto-generated — see
    `async_initialize_created_dashboard`.
    """
    from homeassistant.exceptions import HomeAssistantError  # noqa: PLC0415
    import voluptuous as vol  # noqa: PLC0415

    # A write-scoped credential need not be an HA admin. An admin-only
    # dashboard is hidden from such a caller the moment it exists, so it could
    # neither be seeded nor filled — a dashboard created only to be lost.
    if require_admin and not CALLER_IS_ADMIN.get():
        return {
            "error": (
                "Only an administrator can create an admin-only dashboard: it would "
                "be hidden from you as soon as it existed. Create it without "
                "require_admin, or ask an administrator."
            )
        }

    proposal = await async_propose_dashboard(
        hass,
        title=title,
        url_path=url_path,
        icon=icon,
        require_admin=require_admin,
        show_in_sidebar=show_in_sidebar,
    )
    if "error" in proposal:
        return proposal
    intent = proposal["client_action"]

    collection = _dashboards_collection(hass)
    if collection is None:
        return {"error": _NO_COLLECTION_NOTE.format(verb="created")}

    slug = intent["url_path"]
    data: dict[str, Any] = {
        "title": intent["title"],
        "url_path": slug,
        "require_admin": intent["require_admin"],
        "show_in_sidebar": intent["show_in_sidebar"],
        "allow_single_word": intent["allow_single_word"],
    }
    if intent["icon"]:
        data["icon"] = intent["icon"]
    try:
        await collection.async_create_item(data)
    except (vol.Invalid, HomeAssistantError, ValueError) as err:
        return {"error": f"Home Assistant refused the dashboard: {err}"}

    seeded = await async_initialize_created_dashboard(hass, slug)
    return {
        "status": "created",
        "title": intent["title"],
        "url_path": slug,
        "url": f"/{slug}",
        # Without a stored document every write is refused as auto-generated,
        # so promising add_dashboard_view would send the caller into a refusal.
        "note": (
            "The dashboard exists and has no pages yet. Give it its first one with "
            "add_dashboard_view, passing the cards."
            if seeded
            else "The dashboard exists, but it could not be prepared for editing. "
            "Open it, use the pencil and pick 'Take control', then it can be filled."
        ),
    }


async def async_delete_dashboard(hass: HomeAssistant, target: str) -> dict[str, Any]:
    """Delete a dashboard ENTRY and its document, on the spot.

    The checks are the delete proposal's — never the default, never a YAML
    dashboard, hidden ones are absent — and so is the identity: the collection
    id the proposal resolved, which is what HA deletes by. Resolving it awaits
    a document read, and a dashboard's id is derived from its url_path, so one
    deleted and remade at that path meanwhile would answer to the same id. The stored item
    is compared against the proposal's ``expected`` fields under the lock, as
    the panel's ``matchesProposal`` does before its delete.
    """
    from homeassistant.helpers.collection import ItemNotFound  # noqa: PLC0415

    proposal = await async_propose_dashboard_delete(hass, target)
    if "error" in proposal:
        return proposal
    intent = proposal["client_action"]

    dashboard_id = intent["dashboard_id"]
    if not dashboard_id:
        return {"error": _NO_COLLECTION_NOTE.format(verb="deleted")}
    collection = _dashboards_collection(hass)
    if collection is None:
        return {"error": _NO_COLLECTION_NOTE.format(verb="deleted")}

    async with DASHBOARD_LOCK:
        item = collection.data.get(dashboard_id)
        if item is not None and _entry_fields(item) != intent["expected"]:
            return {
                "error": (
                    "That dashboard changed while it was being read. Check it with "
                    "list_dashboards and retry."
                )
            }
        # Read under the same lock as the delete, so what comes back is what
        # went. A dashboard that cannot be loaded is still deleted — the
        # restore copy is a convenience, not a precondition.
        document: dict[str, Any] | None = None
        lovelace, _ = _writable_dashboard(hass, intent["url_path"])
        if lovelace is not None:
            loaded, load_error = await _load_config(lovelace)
            # An unreadable document is not an empty one: handing back {} would
            # look like a restore copy and bring the dashboard back blank.
            document = None if load_error else loaded
        # Gone between the read and the delete: what was asked for is true.
        with contextlib.suppress(ItemNotFound):
            await collection.async_delete_item(dashboard_id)

    previous = (
        {"settings": intent["expected"], "config": document}
        if item is not None and document is not None
        else None
    )
    return attach_previous(
        {
            "status": "deleted",
            "title": intent["title"],
            "url_path": intent["url_path"],
            **{k: intent[k] for k in ("view_count", "card_count") if k in intent},
        },
        previous,
        what="deleted dashboard",
    )


_UPDATABLE_CLEAR: Final = frozenset({"icon"})


async def async_update_dashboard(
    hass: HomeAssistant,
    target: str,
    *,
    title: str | None = None,
    icon: str | None = None,
    require_admin: bool | None = None,
    show_in_sidebar: bool | None = None,
    clear: list[str] | None = None,
) -> dict[str, Any]:
    """Change a dashboard ENTRY's settings: title, icon, sidebar, admin-only.

    Executes directly on both surfaces, like every other non-destructive edit:
    nothing is lost, and each setting can be changed back. The url_path is not
    a setting — Home Assistant's update schema does not take it.

    Needs a collection item, which every UI-created dashboard has and so does
    the default Overview once Home Assistant has migrated it to a ``lovelace``
    entry. An unmigrated default has none and is refused with where to change
    it; so is a YAML dashboard.
    """
    from homeassistant.components.lovelace.const import MODE_STORAGE  # noqa: PLC0415
    from homeassistant.exceptions import HomeAssistantError  # noqa: PLC0415
    from homeassistant.helpers import config_validation as cv  # noqa: PLC0415
    from homeassistant.helpers.collection import ItemNotFound  # noqa: PLC0415
    import voluptuous as vol  # noqa: PLC0415

    unknown = sorted(set(clear or ()) - _UPDATABLE_CLEAR)
    if unknown:
        return {"error": f"Only the icon can be cleared, not {', '.join(unknown)}."}
    clear_icon = "icon" in (clear or ())
    if clear_icon and icon:
        return {"error": "Pass either a new icon or clear it, not both."}

    updates: dict[str, Any] = {}
    if title is not None:
        clean_title = str(title).strip()
        if not clean_title:
            return {"error": "A dashboard title cannot be empty."}
        updates["title"] = clean_title
    if icon:
        clean_icon = str(icon).strip()
        try:
            cv.icon(clean_icon)
        except vol.Invalid:
            return {
                "error": (
                    f"'{sanitize_untrusted_text(clean_icon, 40)}' is not a usable icon. "
                    f"Home Assistant wants the 'prefix:name' form, like 'mdi:chef-hat'."
                )
            }
        updates["icon"] = clean_icon
    elif clear_icon:
        updates["icon"] = None
    if require_admin is not None:
        # Same reason as at creation: a non-admin who makes it admin-only
        # loses it the moment the change lands.
        if require_admin and not CALLER_IS_ADMIN.get():
            return {
                "error": (
                    "Only an administrator can make a dashboard admin-only: it would "
                    "be hidden from you as soon as the change was saved."
                )
            }
        updates["require_admin"] = bool(require_admin)
    if show_in_sidebar is not None:
        updates["show_in_sidebar"] = bool(show_in_sidebar)
    if not updates:
        return {
            "error": (
                "Nothing to change. Pass a title, icon, require_admin or "
                "show_in_sidebar, or clear=['icon']."
            )
        }

    target = str(target or "").strip()
    config, error = _lovelace_dashboard(hass, target or None)
    if error or config is None:
        return {"error": error or "Dashboard not found."}
    if getattr(config, "mode", None) != MODE_STORAGE:
        return {
            "error": (
                f"'{sanitize_untrusted_text(target or 'lovelace', 60)}' is a YAML-mode "
                f"dashboard. Its settings are in configuration.yaml, so they have to "
                f"be changed there."
            )
        }
    meta = getattr(config, "config", None)
    dashboard_id = str(meta.get("id") or "") if isinstance(meta, dict) else ""
    if not dashboard_id:
        return {
            "error": (
                "This default dashboard has no settings of its own yet — Home "
                "Assistant has not turned it into a regular dashboard entry, so its "
                "title and icon cannot be changed here."
            )
        }

    collection = _dashboards_collection(hass)
    if collection is None:
        return {"error": _NO_COLLECTION_NOTE.format(verb="changed")}
    try:
        item = await collection.async_update_item(dashboard_id, updates)
    except ItemNotFound:
        return {"error": "That dashboard no longer exists."}
    except (vol.Invalid, HomeAssistantError, ValueError) as err:
        return {"error": f"Home Assistant refused the change: {err}"}

    # The stored strings are user-controlled — a title set in the UI can carry
    # newlines or run long — so they leave bounded, as list_dashboards' do.
    fields = _entry_fields(item)
    return {
        "status": "updated",
        "url_path": sanitize_untrusted_text(str(item.get("url_path") or target), 60),
        **fields,
        "title": sanitize_untrusted_text(fields["title"], 60),
        "icon": sanitize_untrusted_text(fields["icon"], 60),
        "changed": sorted(updates),
    }
