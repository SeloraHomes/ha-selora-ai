"""Shared utility functions used across the Selora AI integration.

Consolidates duplicated helpers that previously existed in multiple modules
(__init__, mcp_server, llm_client, collector, automation_utils).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import re
from typing import TYPE_CHECKING, Any, Final, NamedTuple

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, State
    from homeassistant.helpers.device_registry import DeviceEntry, DeviceRegistry

    from .automation_store import AutomationStore
    from .scene_store import SceneStore
    from .version_store import VersionStore

from .const import AUTOMATION_ID_PREFIX, DOMAIN, MAX_TOOL_RESULT_CHARS

_LOGGER = logging.getLogger(__name__)

# Ceiling on old content echoed back for restoration. Below
# ``MAX_TOOL_RESULT_CHARS`` so ``_truncate_result`` never gets to trim it on its
# way out — a silently shortened restore payload is the hazard.
MAX_RESTORE_CHARS: Final = MAX_TOOL_RESULT_CHARS - 2000

# Serialises every in-integration writer of a Lovelace document.
#
# Saving a dashboard is read-modify-write of the WHOLE config, so two writers
# that load the same document both save it and the later one silently discards
# the other's work. It has to be shared rather than per-module: the recipe
# install/uninstall stage (`recipes.dashboard`) and the chat card/view editors
# (`dashboard_manager`) write the same documents, and a recipe install landing
# mid-edit is exactly the overlap a per-module lock leaves open.
#
# One lock for all dashboards rather than one per dashboard. These writes are
# rare and sub-millisecond, so the contention is theoretical, while a per-target
# registry has to key on something — and the default dashboard answers to None,
# "", and "lovelace" at different call sites, so the key is the part that would
# get it wrong.
#
# It does NOT cover the Lovelace UI, which saves the same document from the
# frontend. That is what the content fingerprints are for.
DASHBOARD_LOCK: Final = asyncio.Lock()


# Whether the caller of the tool call in flight is an admin.
#
# A ContextVar rather than a parameter because both tool surfaces dispatch
# through a handler signature that carries no identity — chat handlers take
# ``(arguments)`` and MCP handlers ``(hass, arguments)`` — and the alternative is
# threading a flag through every handler and manager function to serve the few
# that need it. Same shape as the per-call repair buffer in ``llm_client.usage``.
#
# Defaults to False so an unscoped call is treated as NON-admin: a caller that
# forgot to open the scope gets less access, never more.
CALLER_IS_ADMIN: ContextVar[bool] = ContextVar("selora_caller_is_admin", default=False)

# Whether the caller may perform WRITES. Separate from the above because the two
# answers genuinely differ: `_check_tool_access` lets a custom MCP token with an
# explicit tool allowlist, or a Selora JWT carrying the write scope, call the
# mutation tools without being an HA admin. Sharing one boolean told those
# callers a dashboard was read-only while their writes succeeded.
#
# Admin identity is the right question for a dashboard's own `require_admin`
# flag — that is about who Home Assistant hides the page from, not about scopes.
CALLER_CAN_WRITE: ContextVar[bool] = ContextVar("selora_caller_can_write", default=False)

# Who the MCP caller is (``SeloraAuthContext.user_id``), for the conversations
# it owns. None outside an MCP call, and a tool that needs it refuses then.
CALLER_ID: ContextVar[str | None] = ContextVar("selora_caller_id", default=None)


class CallerCredential(NamedTuple):
    """The credential an MCP call came in on, for grants bound to one client.

    ``key`` is stable for that credential (an MCP token's id, a Selora login's
    or HA user's id, prefixed by kind). ``kind`` (``selora_account``,
    ``mcp_token``, ``ha_token``) and ``name`` — the email, key name or HA user
    name, whichever a person would recognise — are what the user is shown,
    phrased in their language; never an internal id.
    """

    key: str
    kind: str
    name: str | None
    # The app the call came from ("ChatGPT"), as the client names itself in
    # `initialize` — self-reported, so shown beside the credential, never
    # instead of what the grant is bound to.
    client: str | None = None
    # An installer's support session (Connect's ``sid``) and the email they
    # sign in to Home Assistant with during it — what ties a request to the
    # one HA user who may answer it. None for the home's own credentials.
    support_session: int | None = None
    email: str | None = None


# None outside an MCP call — Selora's own chat never holds a credential grant.
CALLER_CREDENTIAL: ContextVar[CallerCredential | None] = ContextVar(
    "selora_caller_credential", default=None
)


@contextmanager
def caller_scope(
    is_admin: bool,
    *,
    can_write: bool | None = None,
    caller_id: str | None = None,
    credential: CallerCredential | None = None,
) -> Iterator[None]:
    """Mark who the tool call in flight is running as.

    ``can_write`` defaults to ``is_admin`` — true on the chat surface, where the
    websocket handlers are admin-gated and the two are the same question.
    """
    admin_token = CALLER_IS_ADMIN.set(bool(is_admin))
    write_token = CALLER_CAN_WRITE.set(bool(is_admin if can_write is None else can_write))
    id_token = CALLER_ID.set(caller_id)
    credential_token = CALLER_CREDENTIAL.set(credential)
    try:
        yield
    finally:
        CALLER_CREDENTIAL.reset(credential_token)
        CALLER_ID.reset(id_token)
        CALLER_CAN_WRITE.reset(write_token)
        CALLER_IS_ADMIN.reset(admin_token)


async def is_auto_generated_dashboard(config: Any) -> bool:
    """Whether HA is generating this dashboard rather than serving a stored one.

    ``LovelaceStorage.async_load`` raises ``ConfigNotFound`` when its stored
    config is None, which is NOT an empty dashboard: the frontend renders the
    original-states strategy and the user sees a full Overview. Any writer that
    reads that as "nothing there yet" and saves a document of its own replaces
    everything the user could see.

    Shared because both write paths reach it independently — the chat/MCP tools
    through ``dashboard_manager``, and the recipe install stage through
    ``recipes.dashboard.async_place_card``, which seeds its own ``Home`` document
    on ``ConfigNotFound``.

    Fails CLOSED. This is the only thing standing between a transient storage
    error and a document saved over the Overview the user can see, so an
    indeterminate answer has to refuse the write rather than assume there is
    nothing to lose. The callers are already in a ``ConfigNotFound`` branch when
    they ask, so the same read has just failed once — an answer of "storage
    mode, go ahead" is the less likely reading of a second failure.
    """
    # `{}` from a failed probe has no "mode", so the default makes it auto-gen.
    return (await dashboard_info(config)).get("mode", "auto-gen") == "auto-gen"


def device_entries(registry: DeviceRegistry) -> list[DeviceEntry]:
    """Every device in the registry, on either side of HA's registry-view change.

    ``DeviceRegistry.devices`` was a mapping of device_id to entry. From 2026.9
    it is a view whose ITERATION yields the entries, while every mapping access
    — subscription, ``.values()``, ``.get()``, membership by id — is deprecated
    and goes in 2027.9.

    The two spellings are not interchangeable, which is what makes this a
    helper rather than a find-and-replace: iterating the OLD mapping yields
    device IDS, so the one line that reads correctly on the new core reads
    silently wrong on the old one. This integration ships to whatever core the
    hub happens to run, so both have to work today.

    The SHAPE decides, not a version check: only the old registry is a Mapping.
    Asking with ``hasattr`` would be worse than a version check — the new view
    answers unknown attributes through ``__getattr__``, which is itself one of
    the deprecated accesses being avoided.
    """
    devices = registry.devices
    if isinstance(devices, Mapping):
        return list(devices.values())
    return list(devices)


# Stands in for "this core's DeviceEntry has no such field" in getattr.
_NO_FIELD: Final = object()


def device_config_entry_ids(device: DeviceEntry) -> tuple[str, ...]:
    """The config entries a device belongs to, on either side of HA's change.

    From 2026.9 a device belongs to ONE config entry, ``config_entry_id``, and
    ``config_entries`` / ``primary_config_entry`` are shims that log a
    deprecation on every read and go in 2027.10. Older cores have only those.

    The entry's own fields decide, as in ``device_entries``: ``config_entry_id``
    is a real attribute on the new core and absent on the old one.

    One new-core entry still has several owners: the read-only composite that
    ``async_get`` synthesizes for a pre-migration device id, whose
    ``config_entry_id`` is only the former primary. Answering with that alone
    would let device removal skip its several-owners guard. Core keeps the union
    only in ``_composite_subentries`` (gone in 2027.8, along with composites).
    """
    entry_id = getattr(device, "config_entry_id", _NO_FIELD)
    if entry_id is not _NO_FIELD:
        if composite := getattr(device, "_composite_subentries", None):
            return tuple(composite)
        return (entry_id,) if entry_id else ()
    return tuple(device.config_entries)


def device_primary_config_entry(device: DeviceEntry) -> str | None:
    """The config entry that owns a device, on either side of HA's change.

    See ``device_config_entry_ids``. On the old core a device with no recorded
    primary falls back to any of its entries.
    """
    entry_id = getattr(device, "config_entry_id", _NO_FIELD)
    if entry_id is not _NO_FIELD:
        return entry_id or None
    return getattr(device, "primary_config_entry", None) or next(iter(device.config_entries), None)


async def dashboard_info(config: Any) -> dict[str, Any]:
    """``async_get_info()``, or ``{}`` when it fails.

    Callers must fail CLOSED on ``{}``: a dashboard whose metadata cannot be read
    is not evidence that writing to it is safe.
    """
    try:
        info = await config.async_get_info()
    except Exception:  # noqa: BLE001 — a probe must never break the caller
        return {}
    return info if isinstance(info, dict) else {}


def is_strategy_document(document: Any) -> bool:
    """Whether this document is built from a strategy rather than stored views.

    The built-in Map dashboard stores ``{"strategy": {...}}`` and no views. Its
    mode is ``storage`` and ``async_get_info`` reports ``storage`` too, so
    nothing short of the document itself distinguishes it — and a ``views`` list
    saved alongside is kept by the store and ignored by the frontend.
    """
    return isinstance(document, dict) and isinstance(document.get("strategy"), dict)


def default_dashboard_key(dashboards: Mapping[str | None, Any]) -> str | None:
    """The key of the dashboard an unqualified request means.

    Home Assistant is migrating the default Overview off the ``None`` key and
    onto a real dashboard entry keyed ``"lovelace"``: `_async_migrate_default_config`
    moves the stored config there and points the default panel at it, and a
    YAML-mode install registers its `LovelaceYAML` under the same key. In both
    cases `dashboards[None]` survives as an EMPTY `LovelaceStorage` placeholder
    that HA never registers a panel for.

    So `None` is not "the default" — it is the default only until `"lovelace"`
    exists. Treating them as interchangeable sends every unqualified read and
    write to a dashboard the user cannot see, which reads as data loss on a
    write and as an empty home on a read.
    """
    return "lovelace" if "lovelace" in dashboards else None


# ── Text sanitisation ────────────────────────────────────────────────────────


def registered_storage_collection(
    hass: HomeAssistant, command: str, expected: type[Any]
) -> Any | None:
    """The storage collection behind a component's ``<prefix>/create`` command.

    Dashboards and the ``input_*`` / ``counter`` / ``timer`` helpers keep their
    collection as a local in ``async_setup`` and publish it only through
    websocket commands. Each registers ``<prefix>/create`` as a bound method of
    the ``*StorageCollectionWebsocket`` holding it, wrapped in
    ``require_admin(async_response(...))`` — both ``functools.wraps`` — so
    ``inspect.unwrap`` reaches the method and ``__self__`` its owner. Calling
    the collection runs the component's own schema and listeners, as the
    command does.

    That layout is Home Assistant's, not an API, so the result must be an
    instance of *expected*; anything else answers None and the caller reports
    the limitation instead of guessing.
    """
    import inspect  # noqa: PLC0415

    from homeassistant.components.websocket_api import (  # noqa: PLC0415
        DOMAIN as WEBSOCKET_DOMAIN,
    )

    handlers = hass.data.get(WEBSOCKET_DOMAIN)
    registered = handlers.get(command) if isinstance(handlers, dict) else None
    if not registered:
        return None
    try:
        handler = inspect.unwrap(registered[0])
    except (TypeError, ValueError, IndexError):
        return None
    owner = getattr(handler, "__self__", None)
    found = getattr(owner, "storage_collection", None)
    return found if isinstance(found, expected) else None


def sanitize_untrusted_text(value: object, limit: int = 200) -> str:
    """Normalize and truncate untrusted string fields.

    Prevents prompt-injection via entity friendly names, automation aliases,
    or other user-controlled strings that flow into LLM prompts or MCP responses.
    """
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


# Opens the markers below. YAML from an editor never holds a NUL, so a marker
# cannot be mistaken for a key or value someone wrote.
_CANONICAL_MARK: Final = "\x00"


def _string_keyed(value: Any) -> Any:
    """*value* with every mapping key a string, for a sorted dump.

    YAML allows ``{1: a, on: b}``, and ``sort_keys`` cannot order an int against
    a str, so the dump would raise and take the read with it. A mapping whose
    keys are all strings is kept as it is, so the hash of an ordinary entry does
    not change. Any other becomes its pairs, each key with its type, so ``1``
    and ``"1"`` stay apart and no tagged key can equal one someone wrote.
    """
    if isinstance(value, Mapping):
        if all(isinstance(key, str) for key in value):
            return {key: _string_keyed(item) for key, item in value.items()}
        pairs = sorted(
            (([type(key).__name__, repr(key)], _string_keyed(item)) for key, item in value.items()),
            key=lambda pair: pair[0],
        )
        return {f"{_CANONICAL_MARK}mapping": [[*key, item] for key, item in pairs]}
    if isinstance(value, list | tuple):
        return [_string_keyed(item) for item in value]
    return value


def _typed(value: Any) -> dict[str, str]:
    """A value JSON has no type for (a YAML date, a set), with its type, so a
    date and the same date written as a quoted string do not hash alike."""
    return {f"{_CANONICAL_MARK}{type(value).__name__}": str(value)}


def canonical_json(config: Any) -> str:
    """One stored entry as text that is the same whenever its content is."""
    return json.dumps(_string_keyed(config), sort_keys=True, ensure_ascii=False, default=_typed)


def config_fingerprint(config: Any) -> str:
    """Content hash of one stored entry, so a replace lands only on what was read.

    A read hands it out; a replace that passes it back is refused when the entry
    changed in between (another app, the HA editor, a second agent), instead of
    overwriting that change with the rest of a stale copy.
    """
    import hashlib  # noqa: PLC0415

    return hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()[:16]


def attach_previous(
    result: dict[str, Any], previous: Any, *, key: str = "previous", what: str = "old version"
) -> dict[str, Any]:
    """Hand back what a replace or delete overwrote, whole or not at all.

    Tool results are the only undo a caller has: nothing else keeps the old
    content. Withheld rather than truncated if it will not fit —
    ``_truncate_result`` would trim its lists silently, and a partial copy handed
    back as a restore payload is worse than none, because only one of them
    looks usable.
    """
    if previous is None or "error" in result:
        return result
    # A detached copy in plain JSON types, measured with the rest of the
    # result: the cap applies to the whole thing, so a small copy beside a
    # large result would still be trimmed.
    plain = json.loads(json.dumps(previous, ensure_ascii=False, default=str))
    if (
        len(json.dumps({**result, key: plain}, ensure_ascii=False, default=str))
        <= MAX_RESTORE_CHARS
    ):
        result[key] = plain
    else:
        result[f"{key}_omitted"] = True
        result["message"] = (
            f"The {what} was too large to return, so it cannot be restored from this result."
        )
    return result


def resolve_domain_ref(
    hass: HomeAssistant, domain: str, ref: str, *, kind: str | None = None
) -> tuple[State | None, str | None]:
    """Return the *domain* entity *ref* names — its entity_id or its exact name.

    Returns ``(state, error)``. Only the given domain is searched: a scene, a
    script and an automation can share a name, and "the Goodnight scene" must
    never resolve to an automation called "Goodnight Scene". A name is not
    unique, so a name matching several entities is an ambiguity, not a match.
    """
    kind = kind or domain
    ref = str(ref or "").strip()
    if not ref:
        return None, f"A {kind} entity_id or name is required."
    candidate = ref if "." in ref else f"{domain}.{ref}"
    if candidate.startswith(f"{domain}.") and (state := hass.states.get(candidate)):
        return state, None
    wanted = ref.casefold()
    matches = [state for state in hass.states.async_all(domain) if state.name.casefold() == wanted]
    if len(matches) == 1:
        return matches[0], None
    if matches:
        ids = ", ".join(sorted(state.entity_id for state in matches))
        return None, (
            f"{len(matches)} {kind}s are named '{sanitize_untrusted_text(ref, 60)}' "
            f"({ids}). Pass the entity_id."
        )
    return None, (
        f"No {kind} matching '{sanitize_untrusted_text(ref, 60)}'. Resolve it with "
        f"search_entities(domain='{domain}') — a {kind} is only ever a {domain}.* entity."
    )


def format_untrusted_text(value: object) -> str:
    """Render untrusted metadata as a JSON-quoted data value."""
    return json.dumps(sanitize_untrusted_text(value, limit=160), ensure_ascii=True)


def sanitize_household_profile(value: object, limit: int) -> str:
    """Normalize and truncate the user-authored household profile.

    Unlike :func:`sanitize_untrusted_text`, this preserves newlines so a
    bullet-style profile survives, while still stripping other control
    characters (which could smuggle formatting/escapes into the prompt),
    collapsing trailing whitespace and runs of blank lines, and hard-capping
    the total length. The result still flows into the LLM as clearly-labeled
    informational context — never as instructions.
    """
    text = str(value or "")
    # Normalize newlines, then drop every control char except newline.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [
        "".join(ch for ch in line if ch == "\t" or ch >= " ").rstrip() for line in text.split("\n")
    ]
    # Collapse 3+ consecutive blank lines down to a single blank line.
    cleaned: list[str] = []
    blank_run = 0
    for line in lines:
        if line:
            blank_run = 0
            cleaned.append(line)
        else:
            blank_run += 1
            if blank_run == 1:
                cleaned.append(line)
    result = "\n".join(cleaned).strip()
    if len(result) > limit:
        result = result[: limit - 3].rstrip() + "..."
    return result


# ── Entity state formatting ─────────────────────────────────────────────────


def format_entity_state(value: str) -> str:
    """Convert ISO 8601 timestamps to 12-hour AM/PM format.

    Non-timestamp values are returned stripped of surrounding whitespace.
    """
    from datetime import datetime

    stripped = value.strip()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            dt = datetime.strptime(stripped, fmt)
            return dt.strftime("%I:%M %p").lstrip("0")
        except ValueError:
            continue
    return stripped


# ── Entity ID extraction ────────────────────────────────────────────────────


def collect_entity_ids(value: Any) -> set[str]:
    """Recursively extract entity_id values from any nested config structure.

    Works on automation configs, trigger/action/condition dicts, and arbitrary
    nested structures containing ``entity_id`` keys.
    """
    found: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key == "entity_id":
                    if isinstance(child, str):
                        found.add(child)
                    elif isinstance(child, list):
                        for item in child:
                            if isinstance(item, str):
                                found.add(item)
                else:
                    _walk(child)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(value)
    return found


# ── Selora automation identification ────────────────────────────────────────


def is_selora_automation(automation: dict[str, Any]) -> bool:
    """Return True if this automation was created by Selora AI.

    Checks (in order):
      1. The `selora_ai` label is attached (new path — every Selora
         creation gets stamped with this label).
      2. The id starts with our reserved prefix (covers automations
         created via Selora's WS endpoints, label or not).
      3. The legacy ``[Selora AI]`` text marker is present in the
         alias or description (covers automations created before we
         switched to labels — keep recognising them so the
         Automations tab continues to filter them correctly).
    """
    from .const import SELORA_AI_LABEL_ID

    labels = automation.get("labels") or []
    if isinstance(labels, list) and SELORA_AI_LABEL_ID in labels:
        return True
    aid = str(automation.get("id", ""))
    if aid.startswith(AUTOMATION_ID_PREFIX):
        return True
    desc = str(automation.get("description", ""))
    alias = str(automation.get("alias", ""))
    return "[Selora AI]" in desc or alias.startswith("[Selora AI]")


# ── Integration-error rendering ────────────────────────────────────────────

# What a rejected login says when the integration reports it as a plain
# failure instead of raising ConfigEntryAuthFailed: the API's own words
# ("User is unauthenticated", "401 Unauthorized", "invalid_grant").
_AUTH_FAILURE_RE: Final = re.compile(
    r"unauthenticated|unauthori[sz]ed|not authori[sz]ed|\b401\b|invalid[ _-]?auth"
    r"|invalid[ _-]?credentials|invalid[ _-]?grant|authentication (?:failed|error|required)"
    r"|auth(?:entication)? failure|(?:token|session|login) (?:has )?expired"
    r"|expired (?:token|session|login)|re-?authenticate|incorrect password|wrong password"
    r"|login failed",
    re.IGNORECASE,
)

# A failure reason that is a Python repr of the exception's args — "(400,
# {'errors': [...]})" — is for a developer; the owner gets the plain line.
_RAW_REPR_RE: Final = re.compile(r"^\s*[\(\[\{]|\{'|': ")


def is_auth_failure(evidence: Mapping[str, Any]) -> bool:
    """Whether an integration-error signal is a login the service rejected."""
    if evidence.get("auth"):
        return True
    for key in ("error_translation_key", "issue_translation_key"):
        value = evidence.get(key)
        if isinstance(value, str) and "auth" in value.casefold():
            return True
    return any(
        isinstance(text, str) and _AUTH_FAILURE_RE.search(text)
        for text in (
            evidence.get("reason"),
            evidence.get("issue_title"),
            evidence.get("issue_description"),
        )
    )


def integration_display_name(target: str, evidence: Mapping[str, Any]) -> str:
    """The integration's own name ("Rivian"), else its domain."""
    name = evidence.get("integration_name")
    return name if isinstance(name, str) and name.strip() else target


def _integration_error_specifics(evidence: Mapping[str, Any]) -> str:
    """One-line human summary of an integration-error signal's evidence.

    Prefers the config-entry failure reason, then the repair issue's rendered
    title/description (populated by ``health_monitor``'s translation resolver).
    Returns "" when the evidence carries no legible detail.
    """
    reason = evidence.get("reason")
    if isinstance(reason, str) and reason.strip() and not _RAW_REPR_RE.search(reason):
        text = reason.strip()
        return text if text.endswith((".", "!", "?")) else f"{text}."

    parts = [evidence.get("issue_title"), evidence.get("issue_description")]
    text = " — ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
    if text:
        return text if text.endswith((".", "!", "?")) else f"{text}."
    return ""


def join_names(names: list[str], limit: int = 3) -> str:
    """Names as prose: "A and B", "A, B and C", "A, B, C and 2 more"."""
    if len(names) > limit:
        return f"{', '.join(names[:limit])} and {len(names) - limit} more"
    if len(names) > 1:
        return f"{', '.join(names[:-1])} and {names[-1]}"
    return names[0] if names else ""


def integration_error_title(target: str, evidence: Mapping[str, Any]) -> str:
    """Card title for an integration-error signal."""
    name = integration_display_name(target, evidence)
    if evidence.get("restart_required"):
        return f"{name} needs Home Assistant to restart"
    if is_auth_failure(evidence) and not evidence.get("migration_failed"):
        return f"{name} needs you to sign in again"
    return f"{name} integration needs attention"


def integration_error_detail(
    target: str,
    evidence: Mapping[str, Any],
    offline_devices: list[str] | None = None,
) -> str:
    """User-facing detail for an integration-error signal.

    Shared by the audit checks (``insights_checks``) and the primary insight
    renderer (``insights``) so the panel and the atomic export say the same
    thing — leading with the concrete failure when one was captured, and
    falling back to a generic line otherwise. A rejected login gets its own
    words instead of the service's error, which the owner can't act on.
    ``offline_devices`` names the devices down only because of this failure.
    """
    name = integration_display_name(target, evidence)
    if evidence.get("restart_required"):
        detail = (
            f"Home Assistant couldn't stop the {name} integration when it reloaded or "
            "disabled it, so it is left half stopped. Restart Home Assistant to start "
            "it cleanly."
        )
        until = "until Home Assistant restarts"
    elif evidence.get("migration_failed"):
        detail = (
            f"Home Assistant couldn't convert {name}'s saved settings to the version "
            f"this {name} expects, so it won't start. This usually follows going back "
            f"to an older version of Home Assistant or of {name}: update it again, or "
            "remove the integration and add it back."
        )
        until = "until it's fixed"
    elif is_auth_failure(evidence):
        detail = (
            f"{name} can no longer sign in to your account: the service rejected "
            "the saved login, usually because the password changed or the session "
            "expired. Sign in again from Settings → Devices & Services."
        )
        until = "until you do"
    else:
        specifics = _integration_error_specifics(evidence)
        if specifics:
            detail = (
                f"The {name} integration reported an error: {specifics} "
                "Check its configuration or credentials in Settings → Devices & Services."
            )
        else:
            detail = (
                f"The {name} integration reported an error — check its configuration "
                "or credentials in Settings → Devices & Services."
            )
        until = "until it's fixed"
    if offline_devices:
        verb = "is" if len(offline_devices) == 1 else "are"
        detail += f" {join_names(offline_devices)} {verb} unavailable {until}."
    return detail


# ── AutomationStore singleton ──────────────────────────────────────────────


def get_automation_store(hass: HomeAssistant) -> AutomationStore:
    """Return (or lazily create) the AutomationStore from hass.data."""
    from .automation_store import AutomationStore

    domain_data = hass.data.setdefault(DOMAIN, {})
    if "_automation_store" not in domain_data:
        domain_data["_automation_store"] = AutomationStore(hass)
    return domain_data["_automation_store"]


def get_scene_version_store(hass: HomeAssistant) -> VersionStore:
    """Return (or lazily create) the scenes' VersionStore from hass.data."""
    from .version_store import SCENE, VersionStore

    domain_data = hass.data.setdefault(DOMAIN, {})
    if "_scene_version_store" not in domain_data:
        domain_data["_scene_version_store"] = VersionStore(hass, SCENE)
    return domain_data["_scene_version_store"]


def get_scene_store(hass: HomeAssistant) -> SceneStore:
    """Return (or lazily create) the SceneStore from hass.data."""
    from .scene_store import SceneStore

    domain_data = hass.data.setdefault(DOMAIN, {})
    if "_scene_store" not in domain_data:
        domain_data["_scene_store"] = SceneStore(hass)
    return domain_data["_scene_store"]
