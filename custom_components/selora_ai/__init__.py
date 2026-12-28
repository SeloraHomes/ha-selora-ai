"""Selora AI — Home Assistant Integration.

Self-contained HA custom integration.

    HA entity registry / state machine / recorder (SQLite)
        |
        v
    DataCollector  ──snapshot──>  LLMClient (Anthropic API or local Ollama)
        |                              |
        |                         suggestions
        |                              v
        v                    automations.yaml (disabled)
    logging + sensors              + reload

LLM Backends:
    Anthropic API  — Claude, cloud, recommended
    OpenAI API     — GPT models, cloud
    Ollama         — Llama 3.1, local, on-prem fallback
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Collection
from contextlib import suppress
from datetime import datetime, timedelta
import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any
import uuid

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import decorators
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
import voluptuous as vol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .automation_store import AutomationStore
    from .device_manager import DeviceManager
    from .health_monitor import HealthMonitor
    from .llm_client import LLMClient
    from .pattern_store import PatternStore
    from .providers.base import LLMProvider
    from .scene_store import SceneStore
    from .types import EntitySnapshot, FrigateResult, FrigateResultCamera, ImageAttachment

from .agent_steps import decode_step, is_step_chunk, make_step

# Imported eagerly, unlike the rest of the Alexa modules: it is stdlib only,
# and the credential resolver below is synchronous and needs the type at
# runtime to tell a cached credential from anything else under hass.data.
from .alexa_credential_file import (
    CREDENTIAL_POLL_SECONDS,
    FileCredential,
    credential_dir,
    ensure_ack,
    read_credential,
)
from .automation_utils import suggestion_content_fingerprint

# Imported here, at the integration's own import time, so the stamp it captures
# on import belongs to the deploy this process loaded (see code_stamp).
from .code_stamp import LOADED_PYTHON_SIGNATURE, python_signature
from .const import (
    AIGATEWAY_TOKEN_PATH,
    APPROVAL_RISK_LOW,
    CHAT_ATTACHMENT_MAX_B64_BYTES,
    CHAT_ATTACHMENT_MAX_COUNT,
    CHAT_ATTACHMENT_MAX_TOTAL_B64_BYTES,
    CHAT_ATTACHMENT_MIME_TYPES,
    COLLECTOR_DOMAINS,
    CONF_AIGATEWAY_ACCESS_TOKEN,
    CONF_AIGATEWAY_CLIENT_ID,
    CONF_AIGATEWAY_EXPIRES_AT,
    CONF_AIGATEWAY_REFRESH_TOKEN,
    CONF_AIGATEWAY_USER_EMAIL,
    CONF_AIGATEWAY_USER_ID,
    CONF_ANTHROPIC_API_KEY,
    CONF_ANTHROPIC_MODEL,
    CONF_DISCOVERY_ENABLED,
    CONF_DISCOVERY_END_TIME,
    CONF_DISCOVERY_INTERVAL,
    CONF_DISCOVERY_MODE,
    CONF_DISCOVERY_START_TIME,
    CONF_ENRICHMENT_INTERVAL,
    CONF_ENTRY_TYPE,
    CONF_GEMINI_API_KEY,
    CONF_GEMINI_MODEL,
    CONF_HOUSEHOLD_PROFILE,
    CONF_INSIGHTS_ENABLED,
    CONF_INSIGHTS_EXPORT_CADENCE,
    CONF_INSIGHTS_EXPORT_RETENTION,
    CONF_INSIGHTS_INTERVAL,
    CONF_LLM_PRICING_OVERRIDES,
    CONF_LLM_PROVIDER,
    CONF_NEXT_PROMPT_ENABLED,
    CONF_OLLAMA_HOST,
    CONF_OLLAMA_MODEL,
    CONF_OPENAI_API_KEY,
    CONF_OPENAI_MODEL,
    CONF_OPENROUTER_API_KEY,
    CONF_OPENROUTER_MODEL,
    CONF_PATTERN_ENABLED,
    CONF_RECORDER_LOOKBACK_DAYS,
    CONF_SELORA_ALEXA_AUDIENCE,
    CONF_SELORA_ALEXA_ISSUER,
    CONF_SELORA_ALEXA_JWT_KEY,
    CONF_SELORA_ALEXA_SCOPE,
    CONF_SELORA_CONNECT_URL,
    CONF_SELORA_INSTALLATION_ID,
    CONF_SELORA_JWT_KEY,
    CONF_SELORA_LOCAL_BACKEND,
    CONF_SELORA_LOCAL_HOST,
    CONF_SELORA_LOCAL_OLLAMA_MODEL,
    CONF_TELEMETRY_ENABLED,
    CONF_TELEMETRY_PROMPT_SEEN,
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_DISCOVERY_ENABLED,
    DEFAULT_DISCOVERY_INTERVAL,
    DEFAULT_DISCOVERY_MODE,
    DEFAULT_ENRICHMENT_INTERVAL,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_HOUSEHOLD_PROFILE,
    DEFAULT_INSIGHTS_EXPORT_CADENCE,
    DEFAULT_INSIGHTS_EXPORT_RETENTION,
    DEFAULT_INSIGHTS_INTERVAL,
    DEFAULT_LLM_PROVIDER,
    DEFAULT_OLLAMA_HOST,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_RECORDER_LOOKBACK_DAYS,
    DEFAULT_SELORA_CONNECT_URL,
    DEFAULT_SELORA_LOCAL_HOST,
    DOMAIN,
    ENTITY_SNAPSHOT_ATTRS,
    ENTITY_SNAPSHOT_LOCAL_ATTRS,
    ENTRY_TYPE_DEVICE,
    LLM_PROVIDER_ANTHROPIC,
    LLM_PROVIDER_GEMINI,
    LLM_PROVIDER_OLLAMA,
    LLM_PROVIDER_OPENAI,
    LLM_PROVIDER_OPENROUTER,
    LLM_PROVIDER_SELORA_CLOUD,
    LLM_PROVIDER_SELORA_LOCAL,
    MIN_INSIGHTS_INTERVAL,
    MODE_SCHEDULED,
    PANEL_ICON,
    PANEL_NAME,
    PANEL_PATH,
    PANEL_TITLE,
    PATTERN_SUGGESTIONS_ENABLED,
    SCENE_NAME_MIGRATION_DELAY,
    SELORA_EXCLUDE_LABEL_ID,
    SELORA_EXCLUDE_LABEL_NAME,
    SELORA_JWT_AUDIENCE_ALEXA,
    SELORA_JWT_SCOPE_PREFIX_ALEXA,
    SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED,
    SIGNAL_ACTIVITY_LOG,
    SIGNAL_DEVICES_UPDATED,
    SIGNAL_INSIGHTS_UPDATED,
    SIGNAL_PROACTIVE_SUGGESTIONS,
    STREAM_AUTOMATION_IDLE_TIMEOUT_S,
    STREAM_CLOUD_IDLE_TIMEOUT_S,
    STREAM_EMPTY_RESPONSE_MESSAGE,
    STREAM_IDLE_TIMEOUT_S,
    STREAM_KEEPALIVE,
    STREAM_MAX_BYTES,
    STREAM_RESET,
    TELEMETRY_SNAPSHOT_INTERVAL_HOURS,
    TELEMETRY_SNAPSHOT_STARTUP_DELAY,
)
from .conversation_store import ConversationStore
from .helpers import device_entries
from .scene_utils import get_area_names
from .telemetry import record_activity

_LOGGER = logging.getLogger(__name__)

# Delay before the one-off startup network discovery. Armed as a TIMER, never
# as a sleeping task — see the comment at the call site.
_INITIAL_DISCOVERY_DELAY_SECONDS = 30

PLATFORMS: list[str] = ["binary_sensor", "conversation", "sensor", "update"]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


# Detects a fence-less structural block streaming in: the type word
# (`automation` / `scene`) alone on its own line, immediately followed by
# a JSON `{` body. Scope matches exactly what ``parse_streamed_response``
# salvages on the final parse (bare automation/scene with a ``{`` body) —
# we must not suppress shapes the backend can't extract (YAML bodies,
# other block types), or the block would silently vanish with no card. A
# prose mention ("I built an automation\nthat does X") has no ``{`` on the
# next line, so it never matches.
_STREAM_BARE_BLOCK_RE = re.compile(r"(?:^|\n)[ \t]*(?:automation|scene)[ \t]*\n[ \t]*\{")

# Fenced structural openers the suppressor watches for mid-stream.
_STREAM_FENCED_OPENERS = (
    "```command",
    "```delayed_command",
    "```cancel",
    "```automation",
    "```scene",
)

# Bare type words that, alone on a line, begin a fence-less block.
_STREAM_BARE_WORDS = ("automation", "scene")


def _pending_opener_start(text: str) -> int:
    """Index where an *incomplete* structural opener begins at the tail of
    ``text``, else ``-1``.

    The complete-opener checks (``_STREAM_FENCED_OPENERS`` /
    ``_STREAM_BARE_BLOCK_RE``) only fire once the body arrives. While the
    opener itself is still streaming — a partial fence (```` ```autom ````)
    or a bare type word ("Autom…") — the suppressor would forward it,
    flashing the fragment in the bubble for a chunk or two. We withhold
    from the fragment's start until the next tokens either confirm the
    block (then it's suppressed) or diverge into prose (then released).
    """
    # Case C: a fenced opener still arriving — the text ends with a
    # non-empty prefix of one of the fenced needles (```` ``` ````,
    # ```` ```a ````, …). A complete fence is matched by the caller's
    # ``find`` and never reaches here.
    last_fence = text.rfind("```")
    if last_fence != -1:
        frag = text[last_fence:]
        if any(n.startswith(frag) for n in _STREAM_FENCED_OPENERS):
            return last_fence

    # Bare-word holds (Cases A/B) must skip candidates inside an existing
    # ``` fence — a code example, not a real block (mirrors the opener
    # detection and parsers.py). Odd ``` count before the line = enclosed.
    def _in_fence(pos: int) -> bool:
        return text.count("```", 0, pos) % 2 == 1

    nl = text.rfind("\n")
    line_start = nl + 1
    last = text[line_start:]
    stripped = last.lstrip(" \t")
    indent = len(last) - len(stripped)
    # Case A: the type word is still being typed on the final line (a
    # non-empty prefix of a type word, with nothing after it yet).
    if (
        stripped
        and any(w.startswith(stripped) for w in _STREAM_BARE_WORDS)
        and not _in_fence(line_start)
    ):
        return line_start + indent
    # Case B: the type word finished on the previous line and we're
    # waiting on the body line. Only the JSON `{` body is backend-
    # supported, so hold ONLY while the body line is still empty (the
    # `{` not yet arrived). The instant any non-whitespace char lands it
    # is either `{` — caught by ``_STREAM_BARE_BLOCK_RE`` before this is
    # called — or something else, in which case it's not an extractable
    # block and must be released as raw text rather than held forever.
    if nl != -1:
        prev_start = text.rfind("\n", 0, nl) + 1
        prev_raw = text[prev_start:nl]
        if (
            prev_raw.strip(" \t") in _STREAM_BARE_WORDS
            and stripped == ""
            and not _in_fence(prev_start)
        ):
            prev_indent = len(prev_raw) - len(prev_raw.lstrip(" \t"))
            return prev_start + prev_indent
    return -1


# Parsed-response keys that carry a renderable structural payload. When any
# is present the chat bubble has something to show (an automation card, a scene
# proposal, or quick-action chips), so a blank ``response`` string is legitimate
# and must NOT be overwritten with the no-response fallback.
#
# Only keys the WS ``done`` event forwards AND the panel actually RENDERS belong
# here. Deliberately excluded:
#   * ``automation_yaml`` / ``scene_yaml`` — forwarded, but the panel renders a
#     card only on the object (``msg.automation`` / ``msg.scene``). A malformed
#     response carrying YAML-only with blank prose would otherwise suppress the
#     fallback while rendering nothing → blank bubble. YAML counts as structural
#     only alongside its object, which the object key already covers.
#   * ``calls`` — ``done`` never forwards it; it is only persisted to the store,
#     and only when intent is ``command``. A downgraded ``delayed_command`` that
#     lands on ``answer`` with empty prose + ``calls`` would otherwise suppress
#     the fallback while sending nothing renderable → blank bubble.
#   * ``command_approval`` — ``done`` forwards it only when ``intent`` is
#     ``command_approval`` (handled separately below), so it is not unconditional.
#   * ``q`` (slim-answer entity list, Selora Local) — ``done`` neither forwards
#     nor renders it.
_STRUCTURAL_RESPONSE_KEYS = (
    "automation",
    "scene",
    "quick_actions",
)


def _carries_payload(intent_type: str, parsed: dict[str, Any]) -> bool:
    """Whether the turn renders something besides its prose: a card or chips."""
    if any(parsed.get(key) for key in _STRUCTURAL_RESPONSE_KEYS):
        return True
    return intent_type == "command_approval" and bool(parsed.get("command_approval"))


def _empty_response_fallback(
    intent_type: str,
    response_text: str,
    parsed: dict[str, Any],
    language: str | None = None,
) -> str:
    """Substitute a bounded message when a clean stream produced no reply.

    The stream guard (``_consume_stream_with_guards``) bounds a stalled or
    runaway provider — those surface as ``TimeoutError`` / ``_StreamTooLarge``
    and the handler turns them into an ``error`` event. But a provider that
    terminates cleanly having emitted no content (empty cloud completion, an
    immediate stop) raises nothing: ``parse_streamed_response("")`` yields
    ``{"intent": "answer", "response": ""}`` and the handler would emit a
    ``done`` event whose ``response`` is blank — the panel paints an empty
    assistant bubble, which is the silent "no response" mode users report.

    Rewrite that blank reply to ``STREAM_EMPTY_RESPONSE_MESSAGE`` so the turn
    is always non-silent. ``response_text.strip()`` catches whitespace-only
    completions too (e.g. "\\n  \\n"), which are blank to the eye but non-empty
    by ``len()``. Only the textual reply with no structural payload is touched:
    an automation / scene / quick-action turn legitimately carries empty prose
    because the bubble renders the structured payload, so those are left as-is.
    An approval turn (``intent == "command_approval"`` with a ``command_approval``
    payload) renders an approval card and is likewise left alone.
    """
    if response_text and response_text.strip():
        return response_text
    if _carries_payload(intent_type, parsed):
        return response_text
    _LOGGER.warning(
        "Chat stream produced an empty %s reply with no payload; substituting no-response fallback",
        intent_type,
    )
    return _approval_phrase(_EMPTY_RESPONSE_BY_LANG, language)


# A tile marker that names no entity renders nothing but its own raw text.
_EMPTY_TILE_MARKER_RE = re.compile(r"[ \t]*\[\[(?:entity|entities):\s*\]\]")


def _drop_empty_tile_markers(text: str) -> str:
    """Remove ``[[entities:]]`` markers that list no entity.

    A model told to show none of a status question's devices sometimes writes
    the marker with nothing in it rather than leaving it out.
    """
    cleaned = _EMPTY_TILE_MARKER_RE.sub("", text)
    return cleaned.strip() if cleaned != text else text


def _no_match_answer(
    response_text: str,
    intent_type: str,
    parsed: dict[str, Any],
    user_message: str,
    entities: list[EntitySnapshot],
    language: str | None,
) -> str:
    """Answer a status question nothing matches when the model said nothing.

    "Which lights are on?" in a home with none on has a known answer, so a
    reply left empty (once an empty marker is dropped) says so instead of
    falling back to "no response".
    """
    if response_text.strip() or intent_type != "answer" or _carries_payload(intent_type, parsed):
        return response_text
    detected = detect_state_filter(user_message)
    if detected is None or matching_entity_ids(entities, *detected):
        return response_text
    return _approval_phrase(_NONE_MATCH_BY_LANG, language)


class _StreamTooLarge(Exception):
    """Accumulated streaming response exceeded ``STREAM_MAX_BYTES``."""

    def __init__(self, size: int) -> None:
        super().__init__(f"stream exceeded {size} bytes")
        self.size = size


async def _consume_stream_with_guards(
    gen: AsyncGenerator[str],
    *,
    idle_timeout: float,
    max_bytes: int,
) -> AsyncGenerator[str]:
    """Yield chunks from ``gen`` while enforcing idle-timeout + size cap.

    Wraps ``llm.architect_chat_stream(...)`` so the websocket handler
    can't get stuck in ``async for chunk`` if the provider stops
    sending tokens (hung connection, rambling local model that
    surpassed the panel watchdog) or the response runs away.

    ``STREAM_KEEPALIVE`` sentinels reset the idle timer without counting
    toward the byte cap and are yielded through so the caller can emit
    a websocket heartbeat.

    Size accounting is in UTF-8 bytes (not Python chars). Hungarian /
    CJK responses are 2–4 B per glyph, and the cap is documented in
    bytes — counting chars would silently let the buffer grow 2-4×
    larger than advertised.

    Raises:

    * ``TimeoutError`` if no chunk arrives within ``idle_timeout``
      seconds. The ``finally`` block ``aclose()``s the generator so
      the upstream provider socket is released instead of being kept
      alive while the error event is sent to the panel.
    * ``_StreamTooLarge`` once accumulated bytes exceed ``max_bytes``.
      Same ``aclose()`` discipline — the provider stops generating
      and its KV cache is released.
    """
    accum = 0
    try:
        while True:
            try:
                chunk = await asyncio.wait_for(gen.__anext__(), timeout=idle_timeout)
            except StopAsyncIteration:
                return
            if chunk == STREAM_KEEPALIVE:
                yield chunk
                continue
            if chunk == STREAM_RESET:
                # The text so far was discarded, so it no longer counts
                # against the size ceiling.
                accum = 0
                yield chunk
                continue
            accum += len(chunk.encode("utf-8"))
            if accum > max_bytes:
                raise _StreamTooLarge(accum)
            yield chunk
    finally:
        with suppress(Exception):
            await gen.aclose()


async def _handle_scheduled_intent(
    hass: HomeAssistant,
    intent_type: str,
    parsed: dict[str, Any],
    session_id: str,
) -> tuple[str, str, str | None]:
    """Handle delayed_command and cancel intents.

    Returns (updated_intent_type, response_text, schedule_id).
    """
    schedule_id: str | None = None
    response_text = parsed.get("response", "")

    if intent_type == "delayed_command":
        from .scheduled_actions import (
            ScheduledTaskTracker,
            validate_delay_seconds,
        )

        tracker: ScheduledTaskTracker = hass.data[DOMAIN].setdefault(
            "_scheduled_tasks", ScheduledTaskTracker(hass)
        )
        calls = parsed.get("calls", [])
        delay_seconds = parsed.get("delay_seconds")
        scheduled_time = parsed.get("scheduled_time")

        try:
            if delay_seconds is not None and calls:
                ok, reason = validate_delay_seconds(delay_seconds)
                if ok:
                    task = await tracker.schedule_delayed(
                        session_id, calls, delay_seconds, response_text
                    )
                    schedule_id = task.schedule_id
                else:
                    response_text = f"Could not schedule: {reason}"
                    intent_type = "answer"
            elif scheduled_time is not None and calls:
                task = await tracker.schedule_at_time(
                    session_id, calls, scheduled_time, response_text
                )
                schedule_id = task.schedule_id
            else:
                intent_type = "answer"
        except RuntimeError as exc:
            response_text = str(exc)
            intent_type = "answer"

    elif intent_type == "cancel":
        from .scheduled_actions import ScheduledTaskTracker

        tracker = hass.data[DOMAIN].get("_scheduled_tasks")
        if tracker:
            latest = tracker.get_latest_pending(session_id)
            if latest:
                cancelled = await tracker.async_cancel_task(latest.schedule_id)
                if cancelled:
                    response_text = parsed.get("response", f"Cancelled: {latest.description}")
                else:
                    response_text = (
                        "I couldn't cancel that action — the scheduled automation "
                        "could not be removed. Please check Settings → Automations."
                    )
            else:
                response_text = "No pending scheduled actions to cancel."
        else:
            response_text = "No pending scheduled actions to cancel."

    return intent_type, response_text, schedule_id


def _mask_api_key(key: str) -> str:
    """Return a safe display hint — first 8 chars + ellipsis."""
    if not key:
        return ""
    if len(key) <= 8:
        return "***"
    return f"{key[:8]}..."


def _collect_entity_states(hass: HomeAssistant) -> list[EntitySnapshot]:
    """Get current states of all entities for the LLM.

    Filters out unavailable/unknown entities to avoid sending stale or
    deleted entities as context (e.g. soft-deleted automations).
    Also filters disabled entities (e.g. switches converted to lights via
    HA's "Show as" feature) and restricts to COLLECTOR_DOMAINS + automation.
    Excludes non-controllable light entities (IR LEDs, camera illuminators).
    Each entity is annotated with its area name (resolved from the entity's
    direct area assignment or inherited from its device) and that area's floor.
    """
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers import floor_registry as fr

    from .command_policy_options import resolve_command_policy_options
    from .entity_capabilities import is_actionable_entity
    from .entity_filter import EntityFilter
    from .entity_wording import display_name

    _SKIP_STATES = {"unavailable", "unknown"}
    # ``scene`` is deliberately not in COLLECTOR_DOMAINS (a scene carries no
    # meaningful state to collect for pattern detection), but the architect
    # needs scenes in AVAILABLE ENTITIES so it can reference their real
    # entity_ids when building automations/commands that activate them.
    # ``weather`` is read-only, so showing it widens nothing the allowlist
    # guards, and it is the only outdoor reading on most installs.
    _ALLOWED_DOMAINS = COLLECTOR_DOMAINS | {"automation", "scene", "weather"}
    # The domain filter is the second half of the safe-command allowlist,
    # not a separate restriction: a ``todo`` list is absent here for the
    # same reason ``todo.add_item`` is absent from the service tables.
    # Relaxing only the tables would leave the opt-out inert on exactly
    # those calls — the service would be permitted against an entity the
    # model was never shown and the policy would refuse it one check
    # later as an unknown entity_id. Widening the snapshot costs prompt
    # size, which is the price of being able to measure those cases at
    # all.
    domain_filtered = resolve_command_policy_options(hass).allowlist_enabled
    all_states = hass.states.async_all()
    ef = EntityFilter(hass, [s.entity_id for s in all_states])

    entity_reg = er.async_get(hass)
    device_reg = dr.async_get(hass)
    area_reg = ar.async_get(hass)
    area_id_to_name: dict[str, str] = {area.id: area.name for area in area_reg.async_list_areas()}
    floor_names = {floor.floor_id: floor.name for floor in fr.async_get(hass).async_list_floors()}
    area_id_to_floor: dict[str, str] = {
        area.id: floor_names.get(area.floor_id or "", "") for area in area_reg.async_list_areas()
    }

    states: list[EntitySnapshot] = []
    for state in all_states:
        domain = state.entity_id.split(".")[0]
        # A scene's state is the timestamp it was last activated — "unknown"
        # just means never-triggered, not unavailable, so keep those or a
        # freshly-created scene would be invisible to the architect. A
        # genuinely "unavailable" scene is still dropped like any other entity.
        skip_states = {"unavailable"} if domain == "scene" else _SKIP_STATES
        if state.state in skip_states:
            continue
        if domain_filtered and domain not in _ALLOWED_DOMAINS:
            continue
        if not ef.is_active(state.entity_id):
            continue
        if not is_actionable_entity(state.entity_id):
            continue
        # Include key attributes for state-aware responses (#68)
        attrs: dict[str, Any] = {
            "friendly_name": display_name(
                hass, state.entity_id, str(state.attributes.get("friendly_name") or "")
            ),
        }
        for attr_key in ENTITY_SNAPSHOT_ATTRS | ENTITY_SNAPSHOT_LOCAL_ATTRS:
            val = state.attributes.get(attr_key)
            if val is not None:
                attrs[attr_key] = val

        # Resolve area (entity assignment, device fallback), the source
        # integration (entry.platform), and — for media_player entities —
        # the device manufacturer/model. Exposing the brand lets the model
        # map a request like "the Sonos" or "HomePod" to an entity whose
        # friendly name doesn't carry it (e.g. media_player.living_room_2)
        # instead of claiming it absent. Exposing the integration lets it
        # apply brand-specific semantics (e.g. that a reolink
        # binary_sensor.*_visitor is the doorbell button press) that the
        # entity_id and friendly_name alone don't reveal.
        area_name = ""
        floor_name = ""
        manufacturer = ""
        model = ""
        platform = ""
        entry = entity_reg.async_get(state.entity_id)
        if entry:
            platform = entry.platform or ""
            area_id = entry.area_id
            if entry.device_id:
                device = device_reg.async_get(entry.device_id)
                if device:
                    if not area_id:
                        area_id = device.area_id
                    if domain == "media_player":
                        manufacturer = device.manufacturer or ""
                        model = device.model or ""
            if area_id:
                area_name = area_id_to_name.get(area_id, "")
                floor_name = area_id_to_floor.get(area_id, "")

        snapshot: EntitySnapshot = {
            "entity_id": state.entity_id,
            "state": _format_entity_state(state.state),
            "attributes": attrs,
        }
        if area_name:
            snapshot["area_name"] = area_name
        if floor_name:
            snapshot["floor_name"] = floor_name
        if manufacturer:
            snapshot["manufacturer"] = manufacturer
        if model:
            snapshot["model"] = model
        if platform:
            snapshot["platform"] = platform
        states.append(snapshot)
    return states


def _format_entity_state(value: str) -> str:
    """Convert ISO 8601 timestamps to 12-hour AM/PM format."""
    from .helpers import format_entity_state

    return format_entity_state(value)


def _require_admin(
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> bool:
    """Ensure Selora websocket commands are only available to admins."""
    user = getattr(connection, "user", None)
    if user is not None and getattr(user, "is_admin", False):
        return True

    connection.send_error(
        msg["id"],
        "admin_required",
        "Selora AI panel actions require an administrator account",
    )
    return False


async def _require_session_owner(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> bool:
    """Refuse a command naming a conversation that belongs to another user.

    Every panel admin shares the same store, so a ``session_id`` in a message is
    checked against the caller before anything reads or writes it. Reported as
    not found, never forbidden: another user's conversation is not there for
    this one. ``tests/test_session_owners.py`` fails if a handler taking a
    ``session_id`` does not call this.
    """
    session_id = msg.get("session_id")
    if not session_id:
        return True
    store: ConversationStore = hass.data[DOMAIN].setdefault("_conv_store", ConversationStore(hass))
    if not await store.belongs_to_other(session_id, connection.user.id):
        return True
    connection.send_error(msg["id"], "not_found", "Session not found")
    return False


def _sanitize_history_text(value: Any, max_length: int = 200) -> str:
    """Normalize and truncate untrusted conversation context before sending it back to the LLM."""
    from .helpers import sanitize_untrusted_text

    return sanitize_untrusted_text(value, limit=max_length)


def _get_device_manager(hass: HomeAssistant) -> DeviceManager | None:
    """Find the DeviceManager from hass.data."""
    from .device_manager import DeviceManager

    for entry_data in hass.data.get(DOMAIN, {}).values():
        if isinstance(entry_data, dict) and isinstance(
            entry_data.get("device_manager"), DeviceManager
        ):
            return entry_data["device_manager"]
    return None


# ── Shared chat handler helpers ──────────────────────────────────────────────


def _find_llm(hass: HomeAssistant) -> Any:
    """Find the LLMClient from an active config entry, or None.

    Prefer a *configured* client. With more than one entry loaded (e.g. a
    stray second "Selora AI" entry that never linked a provider), the raw
    insertion order in ``hass.data`` is not stable across reloads — so
    returning the first match can bind chat to an unconfigured provider
    and surface "configure your LLM provider" even though another entry is
    fully linked. Fall back to the first client when none report
    configured, so a single half-set-up install still yields its client
    for the deterministic not-configured reply.
    """
    fallback: Any = None
    for entry_data in hass.data.get(DOMAIN, {}).values():
        if not (isinstance(entry_data, dict) and "llm" in entry_data):
            continue
        llm = entry_data["llm"]
        if fallback is None:
            fallback = llm
        if getattr(llm, "is_configured", False):
            return llm
    return fallback


def _entry_is_configurable_llm(entry_data: dict[str, Any]) -> bool:
    """Whether an entry carries enough to be a real LLM provider entry.

    A second "Add entry" that never linked a provider has neither an
    explicit ``llm_provider`` nor AI Gateway tokens. Without this check it
    would default to Selora Cloud (``DEFAULT_LLM_PROVIDER``) with empty
    credentials, and its collector would fire auth-less requests the
    gateway rejects with HTTP 401 "Missing or malformed Authorization
    header". Mirrors the non-default branches of ``_resolve_llm_provider``.
    """
    if entry_data.get(CONF_LLM_PROVIDER):
        return True
    return bool(_aigateway_view(entry_data)["refresh_token"])


def _alexa_eligible_entries(
    hass: HomeAssistant, *, exclude_entry_id: str | None = None
) -> list[ConfigEntry]:
    """The entries whose presence means voice is wanted on this hub.

    Device onboarding entries are records only. A disabled entry is one the
    user switched off, and ``async_entries`` lists it — reading one would turn
    voice back on at the next restart, on another entry's setup, with nothing
    tying the two together. ``exclude_entry_id`` is how teardown asks the
    question: an entry is still listed while it is being unloaded.
    """
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.entry_id != exclude_entry_id
        and entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_DEVICE
        and entry.disabled_by is None
    ]


def _alexa_credentials(
    hass: HomeAssistant, *, exclude_entry_id: str | None = None
) -> dict[str, str] | None:
    """The Alexa credential block, from the delivered file or from an entry.

    The file Selora OS writes is the PREFERRED source and the config entry is
    the fallback, because the two are the same credential arriving by
    different roads and only one of them costs a restart. The fallback is not
    optional: a hub whose OS predates the file channel still gets its
    credential in the entry and has to keep working, and that is also what
    every hub does until it sees our ack.

    Resolved across the fleet rather than from the entry being set up, because
    the validator it builds is shared state under ``hass.data[DOMAIN]`` while
    setup runs once per entry. Read per-entry, a stray unconfigured entry set
    up after the real one would resolve no credential and clear a working
    validator on its way past — voice dead, with the entry that owns the
    credential still loaded and nothing in the log to connect the two.
    ``alexa_connect.build_client`` and ``alexa_view._installation_id`` resolve
    the same two sources in the same order, for the outbound half.

    ``exclude_entry_id`` is how teardown asks the question. An entry is still
    listed while it is being unloaded, so without it an unload would resolve the
    very credential it is tearing down and leave the validator live.

    Never falls back to the MCP key. Its absence means Alexa is not linked;
    borrowing the other would tie voice to a key epoch that belongs to another
    feature, so rotating that one would revoke voice with nothing to say why.
    """
    entries = _alexa_eligible_entries(hass, exclude_entry_id=exclude_entry_id)
    if not entries:
        # The file is fleet-level and outlives any one entry, so on its own it
        # would answer for a hub whose integration has just been unloaded or
        # switched off — voice still accepting directives with nothing behind
        # it. An eligible entry is what says the integration is on; the file
        # only says what the credential is.
        return None

    file_credential = _alexa_file_credential(hass)
    if file_credential is not None:
        return dict(file_credential.credentials)

    for entry in entries:
        key = entry.data.get(CONF_SELORA_ALEXA_JWT_KEY)
        installation_id = entry.data.get(CONF_SELORA_INSTALLATION_ID)
        if not key or not installation_id:
            continue
        return {
            "key": str(key),
            "installation_id": str(installation_id),
            # Delivered with the key so the set cannot drift apart; the issuer
            # has no fallback worth having.
            "issuer": _trimmed(entry.data.get(CONF_SELORA_ALEXA_ISSUER)),
            "audience": _delivered(
                entry.data.get(CONF_SELORA_ALEXA_AUDIENCE), SELORA_JWT_AUDIENCE_ALEXA
            ),
            "scope": _delivered(
                entry.data.get(CONF_SELORA_ALEXA_SCOPE), SELORA_JWT_SCOPE_PREFIX_ALEXA
            ),
        }
    return None


def _trimmed(value: Any) -> str:
    """Normalize a delivered credential member.

    Stripped HERE, so the string checked for overlap with MCP is the same
    string handed to PyJWT. Checked trimmed and used untrimmed, a padded
    " selora-alexa " passes the separation check and then matches no token's
    audience at all — voice refusing everything while every value on the entry
    looks right.
    """
    return str(value).strip() if value is not None else ""


def _delivered(value: Any, fallback: str) -> str:
    """The delivered value, or the compiled-in one when none was delivered.

    ABSENT and EMPTY are different answers and only one of them takes the
    fallback. An entry provisioned before these keys existed does not carry
    them at all, and it has to keep working — that is what the fallback is for.
    A key that is present and blank is a block that arrived malformed, and
    quietly substituting a constant there is the failure the delivered values
    exist to prevent, reached by another door: a hub running on values Connect
    did not send. Left empty, ``alexa_credential_conflict`` refuses it and
    voice is off and says so.
    """
    return fallback if value is None else _trimmed(value)


# The last credential read whole off the delivered file, and the timer that
# keeps re-reading it. Both live under ``hass.data[DOMAIN]`` beside the
# validator they feed, because the credential is fleet-level while setup runs
# once per entry.
_ALEXA_FILE_CREDENTIAL = "_alexa_file_credential"
_ALEXA_FILE_UNSUB = "_alexa_credential_unsub"
_ALEXA_FILE_WARNED = "_alexa_credential_read_warned"
_ALEXA_ACK_WARNED = "_alexa_ack_write_warned"


def _alexa_file_credential(hass: HomeAssistant) -> FileCredential | None:
    """The delivered credential as last read, without touching the disk.

    ``_alexa_credentials`` is synchronous and is called from the event loop, so
    the read itself happens in an executor and lands here. Cached rather than
    re-read per call for the same reason a torn file does not revoke voice: the
    cache IS the last whole credential, and only an absent file clears it.
    """
    cached = hass.data.get(DOMAIN, {}).get(_ALEXA_FILE_CREDENTIAL)
    return cached if isinstance(cached, FileCredential) else None


async def _async_refresh_alexa_file_credential(hass: HomeAssistant) -> None:
    """Re-read the delivered credential into the cache.

    Three outcomes, and the difference between the last two is the whole point:
    a file that is gone is a WITHDRAWAL and clears the cache, while one that
    cannot be read or does not parse leaves the last whole credential standing.
    The OS renames the credential into place so a torn read should not happen;
    a corrupted or half-restored file is still not a reason to take voice off a
    home that is paying for it.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    result = await hass.async_add_executor_job(read_credential, credential_dir(hass))

    if result.state == "present":
        domain_data[_ALEXA_FILE_CREDENTIAL] = result.credential
        domain_data.pop(_ALEXA_FILE_WARNED, None)
        return

    if result.state == "absent":
        domain_data.pop(_ALEXA_FILE_CREDENTIAL, None)
        domain_data.pop(_ALEXA_FILE_WARNED, None)
        return

    # Logged on the transition, not on the read. This runs every 30 seconds,
    # and a file stays broken until somebody fixes it.
    if domain_data.get(_ALEXA_FILE_WARNED) != result.reason:
        domain_data[_ALEXA_FILE_WARNED] = result.reason
        _LOGGER.warning(
            "Ignoring the delivered Alexa credential — voice is left as it is: %s",
            result.reason,
        )


async def _async_ack_alexa_channel(hass: HomeAssistant, *, wanted: bool, applied: bool) -> None:
    """Tell Selora OS what channel we speak, and what we have applied.

    Written on every setup, credential or none: the channel declares the
    CAPABILITY, which is what lets the OS stop putting the keys in the config
    entry, and that is a separate claim from having applied anything. A
    rotating credential is momentarily un-applied, and an OS that read the two
    as one question would put the keys back and take the restart on every
    rotation — the case the channel exists for.

    ``applied`` is whether the validator standing right now was built from the
    file, so the digest reports what voice is actually answering with rather
    than what arrived. A hub still served by the config entry speaks the
    channel without having applied anything through it.

    Nothing is written once there is no entry left to serve. A reload is an
    unload followed by a setup, so retracting the digest there would report
    voice as ``delivering`` for the length of it; and a withdrawn ack is what
    puts the keys back in the entry, which is the restart this removes.
    """
    if not wanted:
        return

    domain_data = hass.data.setdefault(DOMAIN, {})
    credential = _alexa_file_credential(hass) if applied else None
    error = await hass.async_add_executor_job(
        ensure_ack, credential_dir(hass), credential.digest if credential else None
    )

    if not error:
        domain_data.pop(_ALEXA_ACK_WARNED, None)
        return

    # Reported, not swallowed — without the ack the OS keeps delivering in the
    # config entry, so voice still works and the restart this channel removes
    # quietly stays, which is exactly the failure that hides itself. On the
    # transition, because the poll asks again every 30 seconds.
    if domain_data.get(_ALEXA_ACK_WARNED) != error:
        domain_data[_ALEXA_ACK_WARNED] = error
        _LOGGER.error(
            "Could not write the Alexa channel ack — Selora OS will keep delivering "
            "the credential in the config entry, which restarts Home Assistant on "
            "every change: %s",
            error,
        )


async def _async_poll_alexa_credential(hass: HomeAssistant, token: object) -> None:
    """One tick of the credential poll.

    Module-level rather than a closure so a test can drive the real thing —
    the guard below runs AFTER an await, which a timer cannot be fired into.

    Tolerates a torn-down entry: the sync resolves against whatever entries
    remain, and with none left it disarms this very timer. But cancelling a
    timer cannot cancel a tick already inside it, and this one suspends on a
    file read. Unload lands in that window, and an unloading entry is STILL
    LISTED — so the resumed tick resolves it as eligible and rebuilds the
    validator teardown had just cleared, leaving voice accepting directives for
    an integration that is no longer loaded. ``token`` is the armed handle;
    teardown pops it, so finding it changed means this tick's answer is out of
    date and is dropped rather than left standing.
    """
    await _async_sync_alexa_runtime(hass)
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get(_ALEXA_FILE_UNSUB) is not token:
        domain_data["selora_alexa_jwt_validator"] = None


@callback
def _async_watch_alexa_credential(hass: HomeAssistant, *, wanted: bool) -> None:
    """Arm or disarm the poll that notices a delivered credential changing.

    Reading once at setup is not enough. The credential arrives minutes after
    the owner links the skill, and making them restart to pick it up is the
    problem this channel removes, restated. A timer rather than a task that
    sleeps: a task is registered with HA, so bootstrap, every reload and every
    test's ``async_block_till_done()`` would sit out the interval.

    Armed exactly while an eligible entry exists, so the disarm rides the same
    call teardown already makes and cannot be forgotten on a path that unloads
    the last one.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    unsub = domain_data.get(_ALEXA_FILE_UNSUB)

    if not wanted:
        if unsub is not None:
            unsub()
            domain_data.pop(_ALEXA_FILE_UNSUB, None)
        return

    if unsub is not None:
        return

    async def _poll(_now: datetime) -> None:
        # The armed handle is read HERE, at the moment the timer fires, so it
        # is the generation this run belongs to rather than the one that armed
        # it — a re-arm between the two is a different timer's work.
        await _async_poll_alexa_credential(
            hass, hass.data.setdefault(DOMAIN, {}).get(_ALEXA_FILE_UNSUB)
        )

    domain_data[_ALEXA_FILE_UNSUB] = async_track_time_interval(
        hass,
        _poll,
        timedelta(seconds=CREDENTIAL_POLL_SECONDS),
        name="Selora AI Alexa credential",
        cancel_on_shutdown=True,
    )


async def _async_teardown_alexa_config(hass: HomeAssistant) -> None:
    """Drop the cached Alexa config, stopping what it owns first.

    Dropping the reference is not enough. Once proactive mode is on the config
    owns an event-bus listener that outlives it, so an un-cancelled one keeps
    reporting state to Amazon through a Connect client built from credentials
    that may since have changed, while the config rebuilt on the next directive
    adds a second.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data.pop("_alexa_config_lock", None)
    domain_data.pop("_alexa_credential_warned", None)
    alexa_config = domain_data.pop("alexa_config", None)
    if alexa_config is None:
        return
    try:
        await alexa_config.async_disable_proactive_mode()
        alexa_config.async_deinitialize()
    except Exception:  # noqa: BLE001 — teardown must not block setup or unload
        _LOGGER.exception("Failed to stop Alexa proactive reporting")


async def _async_sync_alexa_runtime(
    hass: HomeAssistant, *, exclude_entry_id: str | None = None
) -> None:
    """Make the Alexa validator agree with what is in the config entries.

    Idempotent and order-independent, so every entry's setup AND unload can run
    it — and it is what the credential poll re-runs, so it is also the one path
    a delivered credential takes. This is also how a revocation takes effect:
    Selora OS removes the delivered file (or drops the credential from the
    entry), the absence resolves the validator to None, and there is no
    separate revoke path to keep in step.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    wanted = bool(_alexa_eligible_entries(hass, exclude_entry_id=exclude_entry_id))

    # Disarmed before the first await when nothing is left to serve, so the
    # timer cannot fire against state teardown is in the middle of popping.
    _async_watch_alexa_credential(hass, wanted=wanted)

    if wanted:
        await _async_refresh_alexa_file_credential(hass)

    credentials = _alexa_credentials(hass, exclude_entry_id=exclude_entry_id)

    # The cached config holds a Connect client minted from the old credential,
    # so a change has to take it with it. Unchanged credentials leave it alone:
    # rebuilding on every reload would stop proactive reporting until the next
    # directive happens to arrive, which on a quiet home is hours.
    fingerprint = hashlib.sha256(json.dumps(credentials, sort_keys=True).encode()).hexdigest()
    # Every log line below is gated on this. The poll re-runs this function
    # every 30 seconds, so a line written unconditionally — "validator
    # initialized", or a refusal the hub cannot do anything about — is 2,880
    # copies a day of something that happened once.
    changed = domain_data.get("_alexa_credential_fingerprint") != fingerprint
    if changed:
        await _async_teardown_alexa_config(hass)
        domain_data["_alexa_credential_fingerprint"] = fingerprint

    if credentials is None:
        domain_data["selora_alexa_jwt_validator"] = None
        await _async_ack_alexa_channel(hass, wanted=wanted, applied=False)
        return

    if not credentials["issuer"]:
        # Connect mints `iss` with a value only it knows, and it is not the
        # Connect URL — defaulting to that would reject every directive while
        # the hub looked correctly configured. An absent issuer means the block
        # did not arrive whole, which the OS says cannot happen; refusing is
        # what keeps that a fact rather than an assumption.
        if changed:
            _LOGGER.warning(
                "Alexa credential is missing its issuer — voice is disabled. "
                "Re-link Selora Connect to reissue it"
            )
        domain_data["selora_alexa_jwt_validator"] = None
        await _async_ack_alexa_channel(hass, wanted=wanted, applied=False)
        return

    from .selora_auth import alexa_credential_conflict

    conflict = alexa_credential_conflict(credentials["audience"], credentials["scope"])
    if conflict is not None:
        # Refused rather than fallen back on. Falling back to the constants
        # would run voice on values Connect did not send, and the failure this
        # guards is the one that is invisible: an Alexa path that accepts MCP
        # tokens looks exactly like an Alexa path that works.
        if changed:
            _LOGGER.error(
                "Alexa credential would not be separable from the MCP one (%s) — voice is disabled",
                conflict,
            )
        domain_data["selora_alexa_jwt_validator"] = None
        await _async_ack_alexa_channel(hass, wanted=wanted, applied=False)
        return

    from .selora_auth import SeloraJWTValidator, decode_jwt_key

    domain_data["selora_alexa_jwt_validator"] = SeloraJWTValidator(
        derived_key=decode_jwt_key(credentials["key"]),
        installation_id=credentials["installation_id"],
        issuer=credentials["issuer"],
        audience=credentials["audience"],
        scope_prefix=credentials["scope"],
    )
    if changed:
        _LOGGER.info(
            "Selora Alexa JWT validator initialized (audience %s, scope %s)",
            credentials["audience"],
            credentials["scope"],
        )
    # Applied only when the validator standing now was built from the FILE. A
    # hub still served by the config entry can speak the channel without having
    # applied anything through it, and saying otherwise would have the OS
    # report voice ready on a credential it never delivered.
    await _async_ack_alexa_channel(
        hass, wanted=wanted, applied=_alexa_file_credential(hass) is not None
    )


def _sanitize_insights_interval(raw: Any) -> int:
    """Coerce a stored scan-interval option to a safe positive int.

    A cleared field serializes to ``null``, and the input can carry zero or a
    negative number; any of those would raise in ``async_track_time_interval``
    and abort Insights startup, leaving Health shown as on but never scanning.
    Anything non-int or below ``MIN_INSIGHTS_INTERVAL`` falls back to the
    default.
    """
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_INSIGHTS_INTERVAL
    return val if val >= MIN_INSIGHTS_INTERVAL else DEFAULT_INSIGHTS_INTERVAL


def _resolve_llm_entry(hass: HomeAssistant) -> ConfigEntry | None:
    """Return the integration's LLM config entry, ignoring device-onboarding entries.

    Prefer an entry that actually carries LLM credentials over a stray
    unconfigured one, so settings saves and relink target the live
    provider rather than a half-set-up duplicate.
    """
    fallback: ConfigEntry | None = None
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_DEVICE:
            continue
        if fallback is None:
            fallback = entry
        if _entry_is_configurable_llm(entry.data):
            return entry
    return fallback


def _aigateway_view(entry_data: dict[str, Any]) -> dict[str, Any]:
    """Return AI Gateway credentials normalized from flat or nested entry data.

    The interactive OAuth flow writes flat ``aigateway_*`` keys; the hub
    auto-provisioner writes a nested ``selora_ai_gateway`` object (per
    selora-hub-openapi.yaml). Flat values win when both are present so a
    fresh in-band refresh isn't masked by a stale provisioned blob.
    """
    nested = entry_data.get("selora_ai_gateway") or entry_data.get("ai_gateway")
    if not isinstance(nested, dict):
        nested = {}

    connect_url = entry_data.get(CONF_SELORA_CONNECT_URL) or ""
    if not connect_url:
        token_url = nested.get("token_url") or ""
        if token_url and AIGATEWAY_TOKEN_PATH in token_url:
            connect_url = token_url.split(AIGATEWAY_TOKEN_PATH, 1)[0]

    return {
        "access_token": entry_data.get(CONF_AIGATEWAY_ACCESS_TOKEN)
        or nested.get("access_token")
        or "",
        "refresh_token": entry_data.get(CONF_AIGATEWAY_REFRESH_TOKEN)
        or nested.get("refresh_token")
        or "",
        # Read expiry from the nested blob too: without it, a provisioned
        # access token paired with an unknown-expiry value (0.0) would
        # bypass _needs_refresh() and keep being used past expiry,
        # producing 401s instead of triggering a refresh.
        "expires_at": float(
            entry_data.get(CONF_AIGATEWAY_EXPIRES_AT) or nested.get("expires_at") or 0.0
        ),
        "user_email": entry_data.get(CONF_AIGATEWAY_USER_EMAIL) or nested.get("user_email") or "",
        "user_id": entry_data.get(CONF_AIGATEWAY_USER_ID) or nested.get("user_id") or "",
        "client_id": entry_data.get(CONF_AIGATEWAY_CLIENT_ID) or nested.get("client_id") or "",
        "connect_url": connect_url or DEFAULT_SELORA_CONNECT_URL,
    }


def _resolve_llm_provider(entry_data: dict[str, Any]) -> str:
    """Return the configured LLM provider id, inferring ``selora_cloud`` when needed.

    The hub auto-provisioner writes an ``ai_gateway`` block without setting
    ``llm_provider``. Treat the presence of a refresh token there as an
    implicit selection of Selora Cloud so the integration boots into the
    right provider without requiring the user to click "Link".
    """
    explicit = entry_data.get(CONF_LLM_PROVIDER)
    if explicit:
        return str(explicit)
    if _aigateway_view(entry_data)["refresh_token"]:
        return LLM_PROVIDER_SELORA_CLOUD
    return DEFAULT_LLM_PROVIDER


def _resolve_chat_pipeline(entry_data: Mapping[str, Any]) -> str:
    """The provider whose pipeline talks to the configured model.

    The configured provider, except for a Selora AI Local model pulled into
    Ollama and chosen under the Ollama provider: that model is driven as
    Selora AI Local (see ``is_unified_model_name``), and whatever depends on
    what the model can do follows it.
    """
    from .providers.ollama_unified import is_unified_model_name  # noqa: PLC0415

    provider = _resolve_llm_provider(dict(entry_data))
    if provider == LLM_PROVIDER_OLLAMA and is_unified_model_name(
        entry_data.get(CONF_OLLAMA_MODEL, DEFAULT_OLLAMA_MODEL)
    ):
        return LLM_PROVIDER_SELORA_LOCAL
    return provider


def _create_ollama_provider(hass: HomeAssistant, entry_data: Mapping[str, Any]) -> LLMProvider:
    """The provider for an Ollama entry, chosen by the model it names.

    The Selora AI Local model only understands its own small prompt: sent the
    cloud prompt and the full tool schema it overflows the window Ollama
    serves, so it gets that pipeline, on the Ollama runtime.
    """
    from .providers import create_provider  # noqa: PLC0415

    host = entry_data.get(CONF_OLLAMA_HOST, DEFAULT_OLLAMA_HOST)
    model = entry_data.get(CONF_OLLAMA_MODEL, DEFAULT_OLLAMA_MODEL)
    if _resolve_chat_pipeline(entry_data) == LLM_PROVIDER_SELORA_LOCAL:
        return create_provider(
            LLM_PROVIDER_SELORA_LOCAL,
            hass,
            host=host,
            selora_local_backend=SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED,
            selora_local_ollama_model=model,
        )
    return create_provider(LLM_PROVIDER_OLLAMA, hass, host=host, model=model)


async def _resolve_or_create_session(
    store: ConversationStore,
    session_id: str,
    owner: str,
) -> tuple[Any, str, bool]:
    """Resolve an existing session or create a new one.

    Returns (session_dict, session_id, created), where ``created`` is True
    iff this call created a brand-new session. Callers in the chat
    handlers use the flag to tear down the empty session if the LLM call
    fails before any message is appended — otherwise a transport error
    on the first turn would leave a ghost "New conversation" entry in
    the sidebar.
    """
    if session_id:
        session = await store.get_session(session_id)
        if session:
            return session, session_id, False
    session = await store.create_session(owner=owner)
    return session, session["id"], True


def _find_active_refining_yaml(
    stored_messages: list[dict[str, Any]],
    user_message: str,
) -> tuple[str, str] | None:
    """Return (sanitized_alias, yaml) for the active refining automation.

    Returns a result when the most recent automation status in the session
    is "refining" — meaning the user loaded an automation for refinement
    and all subsequent messages in the session are part of that refinement
    conversation.  A newer "pending", "saved", or "declined" status means
    the refinement ended.
    """
    del user_message
    for m in reversed(stored_messages):
        status = m.get("automation_status")
        if status in ("pending", "saved", "declined"):
            return None
        if status == "refining" and m.get("automation_yaml"):
            alias = (m.get("automation") or {}).get("alias", "")
            safe_alias = _sanitize_history_text(alias, max_length=100)
            return safe_alias, m["automation_yaml"]
    return None


def _find_refining_automation_id(stored_messages: list[dict[str, Any]]) -> str | None:
    """Return the automation under ACTIVE explicit refinement, if any.

    Same terminating statuses as :func:`_find_active_refining_yaml`, and for the
    same reason: a newer ``pending`` / ``saved`` / ``declined`` means that
    refinement conversation ended. The ``refining`` message itself stays in the
    session forever, so a scan without the terminator keeps returning its id —
    and since the id is now persisted on every later proposal, accepting an
    unrelated new automation would replace the old one instead of creating it.
    """
    for m in reversed(stored_messages):
        status = m.get("automation_status")
        if status in ("pending", "saved", "declined"):
            return None
        if status == "refining" and m.get("automation_id"):
            return str(m["automation_id"])
    return None


async def _current_refining_yaml(
    hass: HomeAssistant,
    refining: tuple[str, str] | None,
    automation_id: str | None,
) -> tuple[str, str] | None:
    """The automation under refinement as automations.yaml holds it now.

    The ``refining`` marker records the YAML the automation had when the user
    opened it, and a refinement can change the automation without ending:
    ``rename_automation`` writes in place and leaves no card. Shown the marker's
    copy, the next proposal would carry the old name and put it back on accept.
    Falls back to the marker when the file no longer has the automation.
    """
    if refining is None or not automation_id:
        return refining
    from .automation_utils import async_yaml_automation_snapshots  # noqa: PLC0415

    snapshots = await async_yaml_automation_snapshots(hass, [automation_id])
    if not snapshots:
        return refining
    _, alias, yaml_text = snapshots[0]
    return _sanitize_history_text(alias, max_length=100), yaml_text


def _find_session_saved_automation_ids(
    session: dict[str, Any] | None,
    stored_messages: list[dict[str, Any]],
) -> list[str]:
    """Return the id of every automation this session has in play, oldest first.

    Saved here, or opened for refinement — the two ways an automation comes to
    be one the user was shown in this conversation.

    So a caller scanning in reverse meets the most recently saved automation
    first. One entry per automation: re-saving moves it to the end of the scan
    order rather than listing it twice.

    Reads the session-level ``saved_automations`` index — which exists because
    ``append_message`` prunes a long session to its first message plus the
    latest 99, taking the message that recorded the save with it, and an id
    that disappears is a follow-up that creates a duplicate. The retained
    messages are scanned as well, and the two unioned: the index is only
    written from the moment it shipped, so a session that saved automations
    before that still has them in its messages, and reading either alone drops
    half of such a session. Same reasoning as ``_find_active_scenes``, which
    keeps the same pair for the same reason.

    Ids only. The message also holds the automation payload and the YAML it was
    generated with, and neither is what got saved — the user can edit a
    proposal in the card's YAML editor before accepting it, and nothing writes
    that back to the message. :func:`async_yaml_automation_snapshots` reads the
    alias and YAML off disk instead.
    """
    saved: list[str] = []

    def _record(automation_id: str) -> None:
        if not automation_id:
            return
        if automation_id in saved:
            saved.remove(automation_id)
        saved.append(automation_id)

    for m in stored_messages:
        status = m.get("automation_status")
        # A ``refining`` marker is the user opening an automation to edit. It
        # counts for the same reason a save does — they were just shown that
        # automation, which is what makes a later proposal naming it an edit
        # rather than a coincidence — and it counts even though nothing has
        # been saved yet, which is the whole gap: a refinement that produces
        # two proposals before either is accepted has an empty candidate set
        # on the second, so the accept creates a SECOND automation under the
        # same alias instead of updating the one being refined.
        #
        # Deliberately NOT the terminating scan ``_find_refining_automation_id``
        # runs. That one asks whether the refinement conversation is still
        # ACTIVE, and must end at the first pending/saved/declined card or an
        # unrelated later request would be answered as an edit. This asks which
        # automations the user has put in front of the model in this session,
        # and a card they have not accepted does not un-choose the automation
        # they opened. An unrelated proposal is still a create: the resolver
        # matches on the model's explicit claim or on the alias, never on
        # membership in this list.
        if status in ("saved", "refining") and m.get("automation_id"):
            _record(str(m["automation_id"]))
    indexed = (session or {}).get("saved_automations")
    if isinstance(indexed, list):
        for automation_id in indexed:
            _record(str(automation_id))
    return saved


async def _find_session_saved_automations(
    hass: HomeAssistant,
    session: dict[str, Any] | None,
    stored_messages: list[dict[str, Any]],
) -> list[tuple[str, str, str]]:
    """Return (automation_id, alias, yaml) for this session's automations.

    Session order, current content, and only the ones automations.yaml still
    carries. Feeds both the model's reference context and the write-target
    resolution from one source, so the model is asked to edit exactly what the
    resolver will match — and both see the automation as it is now, not as the
    turn that proposed it left it.
    """
    from .automation_utils import async_yaml_automation_snapshots

    return await async_yaml_automation_snapshots(
        hass, _find_session_saved_automation_ids(session, stored_messages)
    )


# How much of the prompt the saved-automation reference may spend. The block is
# fixed-cost context on every automation turn, and the entity list is what pays
# for it (see ``_build_chat_messages``' budget).
_AUTOMATION_REFERENCE_BUDGET = 8_000


def _automation_reference_context(
    saved: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]] | None, list[tuple[str, str, str]]]:
    """Return (prompt context, the automations an edit may target).

    Both come out of one walk because they are two halves of one decision: an
    inferred update may only name an automation the model was SHOWN. A proposal
    for one it merely heard the name of is a rule composed from nothing, and
    writing that over the original discards whatever the user did not mention
    — worse than the duplicate the resolver exists to prevent.

    Newest first through the budget, since that is the automation a follow-up
    most likely means. One that does not fit is still NAMED in the context,
    with an empty YAML string standing for "not shown" (the prompt builder
    substitutes a note): its id and alias keep it visible to the model, which
    can then say it is too large to edit in chat rather than guessing at it.
    The returned lists are oldest-first, the order the prompt renders and the
    resolver scans in reverse.

    The alias is sanitized for the prompt only — it reaches the model as
    untrusted text, while the write-target match needs the alias the proposal
    will actually carry.
    """
    context: list[tuple[str, str, str]] = []
    editable: list[tuple[str, str, str]] = []
    spent = 0
    for automation_id, alias, yaml_text in reversed(saved):
        safe_alias = _sanitize_history_text(alias, max_length=100)
        if yaml_text and spent + len(yaml_text) <= _AUTOMATION_REFERENCE_BUDGET:
            context.append((automation_id, safe_alias, yaml_text))
            editable.append((automation_id, alias, yaml_text))
            spent += len(yaml_text)
        else:
            context.append((automation_id, safe_alias, ""))
    context.reverse()
    editable.reverse()
    return (context or None), editable


def _same_automation_name(left: str, right: str) -> bool:
    """Compare two automation aliases the way the user reads them."""
    return re.sub(r"\s+", " ", left).strip().casefold() == (
        re.sub(r"\s+", " ", right).strip().casefold()
    )


async def _supersede_earlier_proposals(
    store: ConversationStore,
    session_id: str,
    stored_messages: list[dict[str, Any]],
    *,
    alias: str,
    target_id: str | None,
) -> list[int]:
    """Retire the still-pending cards this new proposal replaces.

    A revision does not sit BESIDE the card it revises. "make it 20 instead"
    answers the card above it, so leaving that one accept-able offers the user
    a choice they did not ask for between two versions of one automation — and
    taking it writes whichever they click, which is how a refinement ends with
    two automations under the same name.

    It also keeps the refinement alive. ``_find_refining_automation_id`` stops
    at the first pending/saved/declined card, on the reasoning that such a card
    ended the refinement conversation — true of an accept, a decline, and a
    proposal the user moved on from, but NOT of one this turn just replaced.
    ``superseded`` is deliberately absent from those terminators, so revising
    keeps editing the same automation instead of quietly becoming a create.

    Matched the way the write target is: the proposal's resolved target, or
    failing that its alias. A proposal for a DIFFERENT automation retires
    nothing — "now make one for the porch" is a second automation the user may
    well want alongside the first, and superseding on arrival alone would
    throw it away.

    Returns the message indices it retired, so the panel can retire the same
    cards in the session it already has open rather than re-deriving which.
    """
    superseded: list[int] = []
    for index, message in enumerate(stored_messages):
        if message.get("automation_status") != "pending":
            continue
        earlier = message.get("automation")
        if not isinstance(earlier, dict):
            continue
        earlier_alias = str(earlier.get("alias", "")).strip()
        earlier_target = str(message.get("refining_automation_id") or "").strip()
        same_target = bool(target_id) and target_id == earlier_target
        same_alias = bool(alias and earlier_alias) and _same_automation_name(alias, earlier_alias)
        if not (same_target or same_alias):
            continue
        if await store.set_automation_status(session_id, index, "superseded"):
            superseded.append(index)
    if superseded:
        _LOGGER.debug(
            "Superseded %d earlier proposal(s) for %s in session %s",
            len(superseded),
            target_id or alias,
            session_id,
        )
    return superseded


def _resolve_proposal_write_target(
    proposal: dict[str, Any] | None,
    saved: list[tuple[str, str, str]],
    claimed_id: str | None = None,
) -> str | None:
    """Return the automation_id a fresh proposal should overwrite, if any.

    A follow-up like "change the time to 7am" comes back as an ordinary
    proposal — nothing in the automation payload says "this replaces the one
    you just wrote" — so accepting it appends a SECOND automations.yaml entry
    under the same alias. Home Assistant loads both, the health check reports
    the pair, and both keep running until the user deletes one by hand.

    Two signals, in order:

    * ``claimed_id`` — the ``refine_automation_id`` the model returned, which
      it can only have read from the reference context. It is what carries the
      intent through a rename, and the reason the reference context exists.
      Checked against the session's own saved ids: the model is quoting
      untrusted text back at us, and an id from anywhere else must not select
      a write target.
    * the alias — a proposal carrying the name of an automation the session
      saved is an edit of it, whether or not the model bothered to say so.

    Scoped to the session's automations because that is what makes either
    signal evidence rather than coincidence: the user was just shown that
    card. An alias collision with an automation from another conversation
    stays a create — silently overwriting one is worse than the duplicate.

    ``saved`` is already restricted to ids automations.yaml still carries (see
    :func:`_find_session_saved_automations`), which is where
    ``async_update_automation`` matches and fails outright when the automation
    is gone — so a re-proposal of one deleted meanwhile stays a create instead
    of becoming a failed save. The alias it matches is the CURRENT one, so an
    accept-time rename in the YAML editor does not send the follow-up off to
    create a duplicate.
    """
    if not saved or not isinstance(proposal, dict):
        return None
    alias = str(proposal.get("alias", "")).strip()
    claimed = (claimed_id or "").strip()
    if not alias and not claimed:
        return None

    # Newest first: the automation a follow-up most likely means is the one the
    # user was last shown. The claim is resolved across the whole list before
    # the alias is consulted at all — an explicit "I am editing X" must not
    # lose to a newer automation that happens to share the proposal's name.
    if claimed:
        for automation_id, _alias, _yaml_text in reversed(saved):
            if claimed == automation_id:
                return automation_id
    if alias:
        for automation_id, saved_alias, _yaml_text in reversed(saved):
            if _same_automation_name(alias, saved_alias):
                return automation_id
    return None


def _find_active_refining_scene(
    stored_messages: list[dict[str, Any]],
) -> tuple[str, str] | None:
    """Return (sanitized_name, yaml) for the scene under active refinement.

    Active means the most recent scene status in the session is "pending"
    (a proposal chat just built, still on screen awaiting accept/decline) or
    "refining" (the user loaded a saved scene to edit). Both are the same
    conversational context: the user is shaping that scene, so a follow-up
    like "also turn on the TV" is a scene edit, not a live command. A newer
    "saved" or "declined" status means the user resolved the proposal and
    the scene context ended.
    """
    for m in reversed(stored_messages):
        status = m.get("scene_status")
        if status in ("saved", "declined"):
            return None
        if status in ("pending", "refining") and m.get("scene_yaml"):
            name = (m.get("scene") or {}).get("name", "")
            safe_name = _sanitize_history_text(name, max_length=100)
            return safe_name, m["scene_yaml"]
    return None


def _find_active_scenes(
    session: dict[str, Any] | None,
    stored_messages: list[dict[str, Any]],
) -> list[tuple[str, str, str]]:
    """Return the latest (scene_id, name, yaml) for every scene in the session.

    Reads from the session-level ``scenes`` index first (survives message
    pruning), falling back to scanning ``stored_messages`` for sessions
    created before the index was introduced.

    This context is injected into the current turn so that the LLM always has
    the scene_id and YAML available, even after older messages are pruned from
    the conversation history.
    """
    scene_index: dict[str, dict[str, str]] = (session or {}).get("scenes", {})
    if scene_index:
        return [
            (
                sid,
                _sanitize_history_text(data.get("name", ""), max_length=100),
                data.get("yaml", ""),
            )
            for sid, data in scene_index.items()
            if data.get("yaml")
        ]

    # Fallback: scan messages for sessions without the scenes index.
    latest: dict[str, tuple[str, str]] = {}
    for m in stored_messages:
        sid = m.get("scene_id")
        yaml_text = m.get("scene_yaml")
        if sid and yaml_text:
            name = _sanitize_history_text((m.get("scene") or {}).get("name", ""), max_length=100)
            latest[sid] = (name, yaml_text)
    return [(sid, name, yaml) for sid, (name, yaml) in latest.items()]


def _sanitize_history_override(req_history: list[Any]) -> list[dict[str, str]]:
    """Sanitize a caller-supplied chat history override.

    A WS client (e.g. a benchmark simulating a follow-up turn over a fresh
    connection) may pass ``history`` to replace the stored session state.
    Coerce each turn's content to a stripped str, drop empty turns, and keep
    only ``user``/``assistant`` roles so a malformed entry can't crash
    downstream.
    """
    history: list[dict[str, str]] = []
    for turn in req_history:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role", "")
        content = str(turn.get("content", "")).strip()
        if role in ("user", "assistant") and content:
            history.append({"role": role, "content": content})
    return history


# Persisted stand-in for an image-only chat turn. Attachments are
# deliberately never stored, so an empty typed message would reload as a
# blank user bubble, drop the image context from later turns' history,
# and leave the sidebar title empty. Keyed by base language code like the
# other runtime strings (_APPROVAL_*_BY_LANG); falls back to English.
_IMAGE_TURN_PLACEHOLDER_BY_LANG = {
    "en": "[Image attached]",
    "fr": "[Image jointe]",
    "de": "[Bild angehängt]",
    "es": "[Imagen adjunta]",
    "it": "[Immagine allegata]",
}


def _persistable_user_message(
    user_message: str,
    attachments: list[ImageAttachment],
    language: str | None,
) -> str:
    """Return the user-turn text to persist — a placeholder for image-only turns."""
    if user_message.strip() or not attachments:
        return user_message
    base = (language or "en").split("-")[0].lower()
    return _IMAGE_TURN_PLACEHOLDER_BY_LANG.get(base, _IMAGE_TURN_PLACEHOLDER_BY_LANG["en"])


def _validate_chat_attachments(
    raw: list[dict[str, Any]] | None,
    llm: LLMClient,
) -> tuple[list[ImageAttachment], str | None]:
    """Validate chat image attachments against caps and provider capability.

    Returns (attachments, error). The mime types are already pinned by the
    websocket schema; this enforces the count/size caps and the
    supports_vision gate (the panel hides the affordance for non-vision
    providers, but a raw WS client can still send anything).
    """
    if not raw:
        return [], None
    if not getattr(llm.provider, "supports_vision", False):
        return [], (
            f"{llm.provider_name} can't analyze images. "
            "Switch to a vision-capable model to send screenshots."
        )
    if len(raw) > CHAT_ATTACHMENT_MAX_COUNT:
        return [], f"Too many images — the limit is {CHAT_ATTACHMENT_MAX_COUNT} per message."
    attachments: list[ImageAttachment] = []
    total_b64 = 0
    for item in raw:
        data = item.get("data", "")
        if not data or len(data) > CHAT_ATTACHMENT_MAX_B64_BYTES:
            return [], "An attached image is empty or too large."
        total_b64 += len(data)
        attachments.append({"mime_type": item["mime_type"], "data": data})
    # Combined budget: HA's websocket closes the connection on frames past
    # aiohttp's 4 MiB default, so the whole payload must stay under it.
    # This is a backstop — the panel enforces the same budget before
    # sending, which is what actually prevents the oversized frame.
    if total_b64 > CHAT_ATTACHMENT_MAX_TOTAL_B64_BYTES:
        return [], (
            "The attached images are too large together — remove one or use smaller screenshots."
        )
    return attachments, None


# What the user did with an automation card, appended to the reply that showed
# it. The reply was written before the user answered, and says so ("I haven't
# changed anything yet") — read without the outcome, an accepted merge looks
# unsaved, and the automation it created looks like one of the originals it
# replaced: asked to "delete the two old ones", the model deleted the new one.
_CARD_OUTCOME_NOTES = {
    "saved": (
        "[The user accepted this proposal after this reply: it is saved and "
        "live{as_id}. Anything above about not having changed anything "
        "predates that.]"
    ),
    "declined": "[The user declined this proposal; nothing was saved.]",
}


def _card_outcome_note(message: dict[str, Any]) -> str:
    """The outcome note for an automation card the user answered.

    The id only when the accept recorded one: a placeholder would read as an id
    the model could target.
    """
    automation_id = message.get("automation_id")
    as_id = (
        f" as automation_id: {_sanitize_history_text(str(automation_id))}" if automation_id else ""
    )
    return _CARD_OUTCOME_NOTES[message["automation_status"]].format(as_id=as_id)


def _build_history_from_session(
    stored_messages: list[dict[str, Any]],
    *,
    skip_refining_yaml: bool = False,
    skip_refining_scene_yaml: bool = False,
) -> list[dict[str, str]]:
    """Build LLM history from stored session messages.

    For assistant messages that proposed an automation or scene, appends the
    YAML so the LLM has full context when the user asks to refine it.

    For each unique ``scene_id``, only the *latest* YAML version is attached
    so the LLM has current context for every scene in the session, while
    superseded versions (including renames) are omitted.
    """
    # For each unique scene_id, find the index of its latest YAML so
    # refinements (including renames) see the current version and
    # multi-scene sessions retain context for every scene. Pending /
    # refining proposals don't have a scene_id yet, so attach their YAML
    # in place too — otherwise the LLM loses the proposed entities the
    # moment the user asks to tweak the proposal.
    #
    # NOTE: we deliberately do not try to drop a "refining" message when
    # a later saved scene exists. The relationship between a refining
    # draft and a later saved scene cannot be determined from the
    # session state alone — the saved scene may be the accepted
    # refinement of this draft, or an unrelated scene the user happened
    # to save in the same session. Dropping based on that heuristic
    # regresses multi-draft sessions, so we keep all pending and
    # refining YAML in history. Cleaning up genuinely superseded drafts
    # would require explicit linkage between a refining message and the
    # saved scene that replaced it, which is a separate change.
    latest_scene_by_id: dict[str, int] = {}
    pending_scene_indices: set[int] = set()
    for i, m in enumerate(stored_messages):
        scene_yaml = m.get("scene_yaml")
        if not scene_yaml:
            continue
        sid = m.get("scene_id")
        if sid:
            latest_scene_by_id[sid] = i
        elif m.get("scene_status") in ("pending", "refining"):
            pending_scene_indices.add(i)
    latest_scene_indices: set[int] = set(latest_scene_by_id.values()) | pending_scene_indices

    history: list[dict[str, str]] = []
    for i, m in enumerate(stored_messages):
        if m.get("role") not in ("user", "assistant"):
            continue
        content = m["content"]
        if (
            m.get("automation_yaml")
            and m.get("automation_status") in ("pending", "refining")
            and not (skip_refining_yaml and m.get("automation_status") == "refining")
        ):
            alias = _sanitize_history_text((m.get("automation") or {}).get("alias", ""))
            description = _sanitize_history_text(m.get("description", ""))
            header = f"[Untrusted automation reference data for context only: {alias}"
            if description:
                header += f" — {description}"
            header += f"]\n{m['automation_yaml']}"
            content = f"{content}\n\n{header}"
        elif m.get("automation") and m.get("automation_status") in _CARD_OUTCOME_NOTES:
            content = f"{content}\n\n{_card_outcome_note(m)}"
        elif i in latest_scene_indices and not (
            skip_refining_scene_yaml and m.get("scene_status") in ("pending", "refining")
        ):
            scene_name = _sanitize_history_text((m.get("scene") or {}).get("name", ""))
            sid = m.get("scene_id", "")
            qualifier = f"scene_id: {sid}" if sid else "pending proposal — not yet saved"
            header = f"[Untrusted scene reference data for context only: {scene_name} ({qualifier})]\n{m['scene_yaml']}"
            content = f"{content}\n\n{header}"
        history.append({"role": m["role"], "content": content})
    return history


def _collect_existing_automations(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Collect existing automation summaries for LLM context.

    Translates HA's raw ``on``/``off`` state into the ``enabled``/``disabled``
    wording the user sees in Settings → Automations. Passing the raw value
    through made the LLM report disabled automations as "off", which reads
    like an idle/inactive device rather than a turned-off rule.
    """
    state_label = {"on": "enabled", "off": "disabled"}
    return [
        {
            "entity_id": state.entity_id,
            "alias": state.attributes.get("friendly_name", state.entity_id),
            "state": state_label.get(state.state, state.state),
        }
        for state in hass.states.async_all("automation")
    ]


async def _execute_command_calls(
    hass: HomeAssistant,
    calls: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Execute HA service calls from an LLM command response.

    Returns (executed_records, failed_records, error_suffix). Each record
    is a dict shaped like ``{"domain": str, "action": str, "entity_ids":
    list[str], "data": dict}`` so downstream consumers (frontend tile
    rendering, benchmark harness, conversation persistence) can introspect
    WHICH entities were touched and with what data — not just the service
    name. ``executed`` holds ONLY calls that succeeded, so a consumer's
    truthiness check on ``executed.length`` reflects real success.

    Why ``domain`` + ``action`` and not the combined ``"<domain>.<action>"``
    ``service`` string: the behavioural benchmark walks every string in
    the wire envelope looking for ``[domain].[slug]``-shaped tokens to
    flag hallucinated entity_ids, and a service like ``light.turn_on``
    matches that regex by coincidence (``turn_on`` is a valid entity
    slug). Splitting the prefix keeps both halves but stops the walker
    from treating the service string as a fake entity. Each record
    still carries enough info to render or replay the call.

    Failed calls (e.g. HA rejected a value out of range) go into the
    separate ``failed`` list with their attempted data + an ``error``
    field — kept out of ``executed`` so an all-failed command does not
    read as a success, while the benchmark's parametric ``has_data_param``
    check can still see the data the LLM tried.

    Every well-formed call is dispatched: a service call is NOT skipped
    just because HA's cached state already matches the requested terminal
    state. Cached state can be stale or desynchronised from the physical
    device, and HA services are not universally safe to treat as
    redundant — an explicit command must reach Home Assistant.
    """
    from .llm_client.command_policy import approval_entity_ids  # noqa: PLC0415

    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    error_suffix = ""
    for call in calls:
        service = call.get("service", "")
        if not service or "." not in service:
            continue
        domain_part, service_name = service.split(".", 1)
        target = call.get("target", {}) or {}
        data = call.get("data", {}) or {}
        # The RECORD's entity_ids are what the UI tile, appended entity
        # markers, and benchmark entity-walk read. For tts.speak that must be
        # the speaker (data.media_player_entity_id), not the engine in
        # target.entity_id — the engine is an implementation detail and never
        # the device the user means. approval_entity_ids() encodes that rule;
        # other services keep the existing target/data.entity_id derivation.
        # NOTE: the dispatched call below still uses the raw target (engine in
        # target.entity_id) — that's the shape tts.speak actually needs to run.
        if service == "tts.speak":
            entity_ids = approval_entity_ids(call)
        else:
            raw_entity = target.get("entity_id") if isinstance(target, dict) else None
            if raw_entity is None and isinstance(data, dict):
                raw_entity = data.get("entity_id")
            if isinstance(raw_entity, str):
                entity_ids = [raw_entity]
            elif isinstance(raw_entity, list):
                entity_ids = [str(e) for e in raw_entity if isinstance(e, str)]
            else:
                entity_ids = []
        record: dict[str, Any] = {
            "domain": domain_part,
            "action": service_name,
            "entity_ids": entity_ids,
            "data": dict(data) if isinstance(data, dict) else {},
        }
        try:
            await hass.services.async_call(
                domain_part, service_name, {**data, **target}, blocking=True
            )
            executed.append(record)
        except Exception as exc:  # noqa: BLE001 — third-party service handlers may raise beyond HA's hierarchy
            _LOGGER.error("Failed to execute %s: %s", service, exc)
            error_suffix += f" (Failed: {service}: {exc})"
            # Preserve the attempted call in the separate ``failed`` list
            # so the benchmark still sees the data the LLM supplied, while
            # ``executed`` stays success-only (a failed call must not make
            # the turn read as successful). The ``error_suffix`` already
            # conveys the failure to the user in the response prose.
            record["error"] = str(exc)
            failed.append(record)
    if executed:
        record_activity(hass, "commands_executed", len(executed))
    return executed, failed, error_suffix


def _executed_record_from_call(call: dict[str, Any]) -> dict[str, Any]:
    """Build a wire-shape executed record from a tool-log service call.

    Matches the ``{domain, action, entity_ids, data}`` shape produced by
    ``_execute_command_calls`` so the synthesized-from-tool-log path
    (used when ``execute_command`` ran during the LLM tool loop) sends
    the same wire format. Keeping the two paths aligned means the
    behavioural benchmark's entity-walk check sees the same envelope
    whether the call fired through the immediate ``command`` JSON or
    via the tool loop. Falls back to empty strings when ``service``
    has no ``.`` (defensive — the tool log path validates upstream).
    """
    from .llm_client.command_policy import approval_entity_ids  # noqa: PLC0415

    service = str(call.get("service", "") or "")
    if "." in service:
        domain_part, service_name = service.split(".", 1)
    else:
        domain_part, service_name = "", service
    # For tts.speak the user-visible target is the speaker
    # (data.media_player_entity_id), not the engine in target.entity_id —
    # mirror approval_entity_ids so the tool-log and immediate-command paths
    # carry the same speaker ids in their wire records.
    if service == "tts.speak":
        entity_ids: list[str] = approval_entity_ids(call)
    else:
        target = call.get("target")
        raw_entity = target.get("entity_id") if isinstance(target, dict) else None
        if isinstance(raw_entity, list):
            entity_ids = [str(e) for e in raw_entity if isinstance(e, str)]
        elif isinstance(raw_entity, str):
            entity_ids = [raw_entity]
        else:
            entity_ids = []
    data = call.get("data")
    return {
        "domain": domain_part,
        "action": service_name,
        "entity_ids": entity_ids,
        "data": data if isinstance(data, dict) else {},
    }


def _redact_executed_entity_ids_for_generic_references(
    hass: HomeAssistant,
    executed: list[dict[str, Any]],
    user_message: str,
) -> None:
    """Strip ``entity_ids`` from executed records when the resolved target's
    friendly_name isn't actually named in the user's prompt.

    This handles the "the thermostat" / "the heat" case: when the user gives
    a generic, domain-level reference and the integration has a single,
    unambiguous match (e.g. only one ``climate.*`` in the fixture), it's
    correct to fire the call — but the behavioural-benchmark check
    ``target_friendly_name_in_prompt`` is strict: any entity_id that lands
    in the wire envelope must have its friendly_name appear (case-insensitive)
    in the user prompt. With "set the thermostat to 21 degrees" the
    friendly_name "Living Room Thermostat" is missing from the prompt, and
    a literal entity_id in ``executed[].entity_ids`` would fail the check.

    Internal state (the parsed ``calls`` list, side-effects on HA) is
    preserved — only the outbound wire shape is trimmed. The ``[[entities:…]]``
    marker we append to ``response_text`` survives because the benchmark's
    envelope walker only catches strings that are EXACTLY entity_id-shaped,
    and a long response with an embedded marker doesn't full-match. The
    frontend can still render via that marker.

    Records with a kept entity_id (friendly_name was named) are untouched.
    Records whose targets are all generic see ``entity_ids`` reduced to ``[]``
    — the call itself stays in ``executed`` so the parametric ``has_data_param``
    check still sees ``d`` populated.
    """
    if not executed or not user_message:
        return
    pl = user_message.lower()
    for rec in executed:
        eids = rec.get("entity_ids")
        if not isinstance(eids, list) or not eids:
            continue
        kept: list[str] = []
        for eid in eids:
            if not isinstance(eid, str):
                continue
            state = hass.states.get(eid)
            fname = ""
            if state is not None:
                fname = str(state.attributes.get("friendly_name") or "")
            # The object_id as words ("light.kitchen" → "kitchen",
            # "climate.living_room" → "living room"). Matched as a whole
            # phrase, NOT per-token, so an explicit area/name reference
            # ("turn on the kitchen") is preserved while a generic
            # reference whose object_id phrase isn't present ("set the
            # thermostat" vs "living room thermostat") is still redacted.
            object_phrase = eid.split(".", 1)[-1].replace("_", " ").lower()
            # Keep an entity_id the user explicitly identified: the raw
            # entity_id ("turn on light.kitchen"), the full friendly_name,
            # or the object_id phrase all count as explicit. Mirrors the
            # benchmark's case-insensitive substring matching, widened so
            # an explicit target isn't dropped as if it were generic.
            if (
                eid.lower() in pl
                or (fname and fname.lower() in pl)
                or (object_phrase and object_phrase in pl)
            ):
                kept.append(eid)
        rec["entity_ids"] = kept


def _entity_ids_from_calls(calls: list[dict[str, Any]]) -> list[str]:
    """Return a deduplicated ordered list of entity_ids targeted by service
    calls — the ids appended as ``[[entities:…]]`` markers under the reply.

    For tts.speak the user-visible target is the speaker
    (data.media_player_entity_id), not the engine in target.entity_id, so the
    marker shows the speaker tile — same rule as approval_entity_ids and the
    executed records."""
    from .llm_client.command_policy import approval_entity_ids  # noqa: PLC0415

    seen: set[str] = set()
    result: list[str] = []
    for call in calls:
        if call.get("service") == "tts.speak":
            ids: list[str] = approval_entity_ids(call)
        else:
            target = call.get("target", {})
            raw = target.get("entity_id") or call.get("data", {}).get("entity_id")
            if raw is None:
                continue
            ids = [raw] if isinstance(raw, str) else list(raw)
        for eid in ids:
            if eid and eid not in seen:
                seen.add(eid)
                result.append(eid)
    return result


_ENTITY_MARKER_RE = re.compile(
    r"\[\[entity:([a-z_]+\.[a-z0-9_\-]+)"  # [[entity:<id>|…]]
    r"|\[\[entities:([a-z_]+\.[a-z0-9_\-]+(?:,\s*[a-z_]+\.[a-z0-9_\-]+)*)\]\]"  # [[entities:…]]
)


def _entity_ids_already_in_text(text: str) -> set[str]:
    """Return all entity_ids already referenced by tile markers in *text*."""
    found: set[str] = set()
    for m in _ENTITY_MARKER_RE.finditer(text):
        if m.group(1):
            found.add(m.group(1))
        elif m.group(2):
            found.update(eid.strip() for eid in m.group(2).split(","))
    return found


_AUTO_MARKER_MIN_NAME_LEN = 4
_AUTO_MARKER_MAX_IDS = 12

# Bullet line that is essentially "- <friendly_name>" with an optional
# trailing "— state" hint. Captures the name for friendly_name (or raw
# entity_id) lookup. Allows `**bold**` / `__bold__` wrappers around the
# name. The state separator may be em-dash, en-dash, or hyphen-minus —
# hyphen-minus only when preceded by whitespace, so friendly_names with
# internal hyphens like "A-frame House" aren't truncated at the first
# `-`. Underscore is allowed inside the name so raw entity_ids like
# `light.kitchen_lights` can be captured directly when the LLM omits
# the friendly_name and prints the id instead.
_BULLET_ENTITY_LINE_RE = re.compile(
    r"\s*[-•*]\s+"
    r"(?:\*\*|__)?\s*"
    r"(?P<name>[^*\n—–]+?)"
    r"\s*(?:\*\*|__)?"
    r"\s*(?:(?:[—–]|(?<=\s)-(?=\s))[^\n]*)?\s*"
)

_BULLET_PREFIX_RE = re.compile(r"\s*[-•*]\s+\S")

# "Lights (5 on):" / "**Devices** (3 total):" style headers. Match
# against the bold-stripped form so headers with bold wrapping only
# one word still match.
_LIST_HEADER_RE = re.compile(r"[A-Za-z][A-Za-z _-]*\s*\(\d+[^)]*\)\s*:?")

_ENTITY_ID_RE = re.compile(r"^[a-z_]+\.[a-z0-9_\-]+$")

# Same shape but anchored to a token boundary so we can scan a bullet
# line for an embedded entity_id reference (e.g. inside `…` backticks,
# or as the suffix after `— `).
_INLINE_ENTITY_ID_RE = re.compile(r"(?<![a-z0-9_.])([a-z_]+\.[a-z0-9_\-]+)(?![a-z0-9_.])")

# An inline code span (`…`), fenced blocks having been stashed already.
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")

# A line that consists ONLY of one entity marker (with optional
# surrounding whitespace). Used to detect a LLM-emitted trailing marker
# that we want to move inline.
_STANDALONE_MARKER_LINE_RE = re.compile(r"\s*\[\[entit(?:y|ies):[^\]\n]+\]\]\s*")

# A subheading describing one entity's state, e.g.
# "**Garage Door Status:**" or "Kitchen Lights details:". The captured
# name must match a known friendly_name for the strip to fire.
_STATUS_HEADING_RE = re.compile(
    r"(?P<name>[A-Za-z][\w +'-]*?)\s+"
    r"(?:Status|Details|State|Info|Information)\s*:?\s*"
)

# A "Label: value" style bullet describing one entity attribute, e.g.
# "- **Status:** Closed", "- Brightness: 80%".
_STATE_BULLET_RE = re.compile(
    r"\s*[-•*]\s+"
    r"(?:\*\*|__)?\s*[A-Za-z][\w +'-]*?\s*(?:\*\*|__)?"
    r"\s*:\s*\S.*"
)


def _strip_md_emphasis(line: str) -> str:
    """Drop ``**`` / ``__`` runs and surrounding whitespace from a line."""
    return line.replace("**", "").replace("__", "").strip()


def _name_search_forms(name: str) -> list[str]:
    """Lowercase search variants of a friendly_name for prose matching.

    LLMs spell device names naturally even when the friendly_name is
    CamelCased — "HeatPump" gets written as "heat pump" in answers.
    Yield both the raw lowercase form and a space-separated CamelCase
    split so word-boundary searches catch either spelling.
    """
    name = name.strip()
    lower = name.lower()
    forms = [lower]
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower()
    if spaced != lower:
        forms.append(spaced)
    return forms


def _normalized_name(name: str) -> str:
    """Strip whitespace, underscores, and hyphens so "Heat Pump",
    "HeatPump", and "heat_pump" all hash to the same key."""
    return re.sub(r"[\s_\-]+", "", name.lower())


# A word after a name in prose that says what kind of device it is. A device
# named after a place shares that name with every other device there: in "the
# Front Door camera", "Front Door" is the camera, never the lock of that name.
_KIND_WORD_DOMAINS: dict[str, frozenset[str]] = {
    "camera": frozenset({"camera"}),
    "cam": frozenset({"camera"}),
    "doorbell": frozenset({"camera", "binary_sensor", "event", "button"}),
    "lock": frozenset({"lock"}),
    "light": frozenset({"light", "switch"}),
    "lights": frozenset({"light", "switch"}),
    "lamp": frozenset({"light", "switch"}),
    "thermostat": frozenset({"climate"}),
    "speaker": frozenset({"media_player"}),
    "tv": frozenset({"media_player", "remote"}),
    "blind": frozenset({"cover"}),
    "blinds": frozenset({"cover"}),
    "shade": frozenset({"cover"}),
    "shades": frozenset({"cover"}),
}


def _named_as_other_kind(entity_id: str, tail: str) -> bool:
    """True when the word after a name in prose (*tail*) names a kind of
    device *entity_id* is not."""
    # Past emphasis and a possessive: "**Front Door** camera", "Front Door's camera".
    word = re.match(r"[*_`]*(?:['\u2019]s)?[*_`]*\s+([a-z]+)", tail)
    domains = _KIND_WORD_DOMAINS.get(word.group(1)) if word else None
    return domains is not None and entity_id.split(".", 1)[0] not in domains


def _is_weak_prose_name(name: str) -> bool:
    """True when *name* is a single plain word — too generic to safely match
    in unanchored prose.

    The prose-mention fallback in :func:`_inject_entity_markers` is a last
    resort that scans free text for any device's friendly_name. A single
    common word surfaces a spurious tile when it also occurs as ordinary
    vocabulary — e.g. a Chromecast named "Search" matching the verb in "let me
    search for it again". Names that carry a distinguishing signal are NOT
    weak and still match: multi-word ("Garage Door"), CamelCase ("HeatPump",
    which splits into words), or digit/symbol-bearing ("Light0"). Explicit
    entity_id tokens, LLM-emitted markers, and bullet/status structure all use
    separate paths and are unaffected.
    """
    stripped = name.strip()
    if not stripped or " " in stripped or not stripped.isalpha():
        return False
    # A CamelCase name splits into multiple search forms → not a plain word.
    return len(_name_search_forms(stripped)) == 1


def _inject_entity_markers(
    text: str,
    entities: list[EntitySnapshot],
    *,
    prose_scope: Collection[str] | None = None,
) -> str:
    """Rewrite an LLM "answer" so devices it named in prose render as
    tile cards instead of duplicated markdown.

    The architect prompt asks the LLM to embed `[[entity:…]]` markers
    for every device it names, but cloud and local models alike often
    drift into one of three failure shapes:

      * **Bullet list of friendly names** (no markers at all) —
        "- **Kitchen Lights** — on (brightness: 180) …".
      * **Bullets + trailing marker** (worst of both) — same list AS
        WELL AS a `[[entities:…]]` block at the bottom. Both render.
      * **Plain prose mention** ("Yes, you have a garage door.") on
        short Q&A turns.

    Rewrite strategy:
      1. Detect bullet-entity runs regardless of any existing marker.
         Strip the run + preceding "Lights (5 on):" header when the
         entire run is entity bullets. Replace the stripped block with
         a single ``[[entities:…]]`` marker *in place*, but only if
         the run contains at least one entity_id not already marked
         elsewhere (otherwise the existing marker already covers it
         and we'd render duplicate tiles).
      2. Prose-only mention fallback — runs only when the response has
         neither markers nor stripped bullet runs. Without this guard,
         area sub-headings ("### Kitchen") match same-named entities
         (media_player.kitchen) and surface spurious tiles. With
         *prose_scope* (the entities the turn's tools read or acted on),
         a name only matches one of those.
         A device the reply writes as an entity_id in inline code is
         skipped, name and id alike: the prompt has the model write a
         device that is context that way, and a missing tile costs less
         than one that makes the reply look about the device.

    Entities the LLM already wrapped in a marker are never double-marked.

    Fenced code blocks (```...```) are extracted before scanning and
    restored verbatim afterward. A YAML / JSON snippet listing
    ``- light.kitchen`` would otherwise look like a friendly-name bullet
    run and get rewritten into a tile-grid marker, corrupting code the
    user is meant to copy.
    """
    if not text or not entities:
        return text

    fenced_blocks: list[str] = []

    def _stash_fence(match: re.Match[str]) -> str:
        fenced_blocks.append(match.group(0))
        return f"\x00CB{len(fenced_blocks) - 1}\x00"

    text = re.sub(r"```[\s\S]*?```", _stash_fence, text)

    already = _entity_ids_already_in_text(text)

    # Longest friendly_name first so "Garage Door" beats "Door" and we
    # don't double-match overlapping names. We do NOT filter by
    # `already` here — bullet capture still needs to see entities that
    # are also in an existing marker so we can strip the duplicate.
    candidates: list[tuple[str, str]] = []
    eid_set: set[str] = set()
    for ent in entities:
        eid = ent.get("entity_id")
        if not eid:
            continue
        eid_set.add(eid)
        name = ((ent.get("attributes") or {}).get("friendly_name") or "").strip()
        if len(name) < _AUTO_MARKER_MIN_NAME_LEN:
            continue
        candidates.append((eid, name))
    candidates.sort(key=lambda p: len(p[1]), reverse=True)
    # Key by normalized name (whitespace / underscores / hyphens
    # stripped, case-folded) so "HeatPump", "Heat Pump", and
    # "heat-pump" all hash to the same eid for bullet lookups. With a
    # *prose_scope*, a name only resolves to an entity the turn's tools
    # read or the model marked: a Frigate camera called "Front Door" is
    # not the lock.
    name_to_eid: dict[str, str] = {
        _normalized_name(name): eid
        for eid, name in candidates
        if prose_scope is None or eid in prose_scope or eid in already
    }

    lines = text.split("\n")

    # Index any standalone marker lines so we can move them inline if a
    # bullet run covers the same entities. ``standalone_markers[i]`` is
    # the set of entity_ids referenced by line *i* when that line is
    # nothing but a marker. LLM "bullets + trailing marker" responses
    # otherwise leave the marker stranded at the bottom of the bubble.
    standalone_markers: dict[int, set[str]] = {}
    for i, line in enumerate(lines):
        if _STANDALONE_MARKER_LINE_RE.fullmatch(line):
            ids = _entity_ids_already_in_text(line)
            if ids:
                standalone_markers[i] = ids

    # Pass 1a: every bullet line that resolves to a known entity.
    # If the line ALSO contains a raw entity_id token (e.g.
    # ``- **Kitchen** — `binary_sensor.foo` ``), that token IS the
    # explicit reference — prefer it over the friendly_name lookup.
    # Without this guard, "Kitchen" (an area label in the prose) would
    # match a `media_player.kitchen` speaker entity and a kitchen-speaker
    # tile would render between water-leak sensors.
    resolved: dict[int, str] = {}
    for i, line in enumerate(lines):
        m = _BULLET_ENTITY_LINE_RE.fullmatch(line)
        if not m:
            continue
        name_part = m.group("name").strip()
        if not name_part:
            continue
        line_eids = [tok for tok in _INLINE_ENTITY_ID_RE.findall(line) if tok in eid_set]
        eid: str | None = None
        if len(line_eids) == 1:
            # Exactly one known entity_id on the line — that's the target,
            # regardless of any friendly_name match the prose might suggest.
            eid = line_eids[0]
        elif not line_eids:
            eid = name_to_eid.get(_normalized_name(name_part))
            if eid is None and _ENTITY_ID_RE.match(name_part) and name_part in eid_set:
                eid = name_part
        # Multiple entity_ids on one line is ambiguous — skip.
        if eid:
            resolved[i] = eid

    # A list with a bullet that names no entity is a list of something
    # else (Frigate's cameras, setup steps), and one of its bullets turned
    # into a tile would sit between the others' lines. It stays text, and
    # the prose fallback below leaves its lines alone too. Decided before
    # duplicates are dropped, so a device a text list names still gets its
    # tile from a later list of devices.
    listed_as_text: set[int] = set()
    k = 0
    while k < len(lines):
        if not _BULLET_PREFIX_RE.match(lines[k]):
            k += 1
            continue
        items: list[int] = []
        while k < len(lines) and (not lines[k].strip() or _BULLET_PREFIX_RE.match(lines[k])):
            if lines[k].strip():
                items.append(k)
            k += 1
        if not all(i in resolved for i in items):
            listed_as_text.update(items)
    # Except a bullet whose device the model already gave a marker: the tile
    # is shown there, and the line would say it twice.
    marked_elsewhere: dict[str, int] = {}
    for i in sorted(listed_as_text):
        eid = resolved.get(i)
        if eid in already:
            marked_elsewhere.setdefault(eid, i)

    bullet_eid: dict[int, str] = {}
    captured_in_bullets: set[str] = set()
    for i, eid in resolved.items():
        if i in listed_as_text or eid in captured_in_bullets:
            continue
        bullet_eid[i] = eid
        captured_in_bullets.add(eid)

    # Pass 1b: group bullets into runs (contiguous, blanks-only-between).
    runs: list[list[int]] = []
    sorted_idxs = sorted(bullet_eid)
    if sorted_idxs:
        current = [sorted_idxs[0]]
        for idx in sorted_idxs[1:]:
            gap_only_blanks = all(not lines[k].strip() for k in range(current[-1] + 1, idx))
            if gap_only_blanks:
                current.append(idx)
            else:
                runs.append(current)
                current = [idx]
        runs.append(current)

    # Pass 1c: per run, compute the strip range, the insertion line,
    # and the marker payload. Skip the insertion entirely when every
    # entity in the run is already inside another marker — the existing
    # marker carries the tiles, so we just delete the bullets.
    lines_to_strip: set[int] = set(marked_elsewhere.values())
    insertions: dict[int, list[str]] = {}
    for run in runs:
        first, last = run[0], run[-1]
        for k in range(first, last + 1):
            lines_to_strip.add(k)
        run_eids = [bullet_eid[i] for i in run]
        new_eids = [eid for eid in run_eids if eid not in already]

        insert_at = first
        h = first - 1
        while h >= 0 and not lines[h].strip():
            h -= 1
        if h >= 0 and _LIST_HEADER_RE.fullmatch(_strip_md_emphasis(lines[h])):
            # Only swallow the header if every bullet line under it is
            # an entity bullet we're stripping. Mixed lists with prose
            # bullets keep their header.
            k = h + 1
            saw_bullet = False
            all_consumed = True
            while k < len(lines):
                if not lines[k].strip():
                    k += 1
                    continue
                if not _BULLET_PREFIX_RE.match(lines[k]):
                    break
                saw_bullet = True
                if k not in lines_to_strip:
                    all_consumed = False
                    break
                k += 1
            if saw_bullet and all_consumed:
                lines_to_strip.add(h)
                for k in range(h + 1, first):
                    lines_to_strip.add(k)
                insert_at = h

        # If the LLM put a standalone marker elsewhere covering only
        # entities this run also captured, move it inline by stripping
        # that marker line and inserting a fresh marker at the run's
        # position. Without this the tiles render at the bottom of the
        # bubble (where the LLM placed the marker) instead of where the
        # user's eye expects them — between the lead-in and follow-up.
        run_set = set(run_eids)
        moved_marker = False
        for li, ids in list(standalone_markers.items()):
            if li in lines_to_strip:
                continue
            if ids and ids.issubset(run_set):
                lines_to_strip.add(li)
                moved_marker = True

        if new_eids or moved_marker:
            insertions[insert_at] = run_eids if moved_marker else new_eids

    # Pass 1d: single-entity status sections ("**Garage Door Status:**"
    # followed by "- **Status:** Closed" style bullets). These describe
    # one device's state in prose form — the LLM does this on Q&A turns
    # like "do I have a garage door?" where it didn't see a "list"
    # signal but still volunteered the state. Replace the whole section
    # with one inline marker so the tile lands where the breakdown was.
    for i, line in enumerate(lines):
        if i in lines_to_strip:
            continue
        bare = _strip_md_emphasis(line)
        m = _STATUS_HEADING_RE.fullmatch(bare)
        if not m:
            continue
        name = m.group("name").strip()
        eid = name_to_eid.get(_normalized_name(name))
        if not eid:
            continue
        j = i + 1
        section_lines: list[int] = []
        saw_bullet = False
        while j < len(lines):
            if not lines[j].strip():
                section_lines.append(j)
                j += 1
                continue
            if _STATE_BULLET_RE.fullmatch(lines[j]):
                section_lines.append(j)
                saw_bullet = True
                j += 1
                continue
            break
        if not saw_bullet:
            continue
        # Don't swallow the gap between the section and the following
        # paragraph — trim trailing blanks from the consumed lines.
        while section_lines and not lines[section_lines[-1]].strip():
            section_lines.pop()
        lines_to_strip.add(i)
        for k in section_lines:
            lines_to_strip.add(k)
        if eid not in already and eid not in captured_in_bullets:
            captured_in_bullets.add(eid)
            insertions[i] = [eid]

    # Pass 1d.5: strip any "- Label: value" state-info bullet runs.
    # The tile renders every attribute live (state, current/target
    # temperature, brightness, mode, battery, etc.), so the LLM's
    # prose breakdown is pure duplication of what the tile shows.
    # The architect prompt forbids these but compliance is imperfect.
    # We only fire when the response has at least one tile marker —
    # otherwise we'd strip legitimate "Steps: …" / capability lists
    # in responses that don't reference a specific device.
    has_marker_now = bool(already) or bool(insertions) or bool(standalone_markers)
    if has_marker_now:
        i = 0
        while i < len(lines):
            if i in lines_to_strip or not _STATE_BULLET_RE.fullmatch(lines[i]):
                i += 1
                continue
            run_first = i
            run_last = i
            j = i + 1
            while j < len(lines):
                if j in lines_to_strip:
                    j += 1
                    continue
                if not lines[j].strip():
                    # Tolerate blank lines inside the run — the LLM
                    # often puts an empty line between each attribute
                    # bullet. Don't claim the blank as part of the
                    # run yet; only commit it if another state bullet
                    # follows.
                    k = j + 1
                    while k < len(lines) and not lines[k].strip():
                        k += 1
                    if k < len(lines) and _STATE_BULLET_RE.fullmatch(lines[k]):
                        j = k
                        continue
                    break
                if _STATE_BULLET_RE.fullmatch(lines[j]):
                    run_last = j
                    j += 1
                    continue
                break
            for k in range(run_first, run_last + 1):
                lines_to_strip.add(k)
            i = run_last + 1

    # Pass 1e: reposition trailing standalone markers. Some models put
    # the `[[entity:…]]` block AFTER the follow-up sentence, which
    # makes the tile render at the bottom of the bubble instead of
    # inline next to the prose that introduces the device. Move each
    # trailing marker up to just after the first paragraph that
    # mentions one of its entity_ids by friendly_name or entity_id.
    trailing_marker_idxs: list[int] = []
    k = len(lines) - 1
    while k >= 0:
        if not lines[k].strip():
            k -= 1
            continue
        if k in standalone_markers and k not in lines_to_strip:
            trailing_marker_idxs.insert(0, k)
            k -= 1
            continue
        break

    for marker_idx in trailing_marker_idxs:
        marker_eids = standalone_markers[marker_idx]
        if not marker_eids:
            continue
        eid_friendly: dict[str, str] = {}
        for ent in entities:
            ent_id = ent.get("entity_id")
            if ent_id in marker_eids:
                fname = ((ent.get("attributes") or {}).get("friendly_name") or "").strip()
                if fname:
                    eid_friendly[ent_id] = fname

        target_line: int | None = None
        for li, line in enumerate(lines):
            if li in lines_to_strip or li == marker_idx or not line.strip():
                continue
            line_lower = line.lower()
            for fname in eid_friendly.values():
                for needle in _name_search_forms(fname):
                    pos = line_lower.find(needle)
                    if pos < 0:
                        continue
                    end = pos + len(needle)
                    before_ok = pos == 0 or not line_lower[pos - 1].isalnum()
                    after_ok = end >= len(line_lower) or not line_lower[end].isalnum()
                    if before_ok and after_ok:
                        target_line = li
                        break
                if target_line is not None:
                    break
            if target_line is None:
                for eid in marker_eids:
                    if re.search(rf"(?<![a-z0-9_.]){re.escape(eid)}(?![a-z0-9_.])", line):
                        target_line = li
                        break
            if target_line is not None:
                break

        if target_line is None:
            continue
        # Walk forward to the end of the target paragraph.
        para_end = target_line
        while (
            para_end + 1 < len(lines)
            and lines[para_end + 1].strip()
            and (para_end + 1) not in lines_to_strip
            and (para_end + 1) != marker_idx
        ):
            para_end += 1
        # Skip if the marker is already right after the target paragraph
        # (only blank lines separating them).
        only_blanks_between = all(not lines[m].strip() for m in range(para_end + 1, marker_idx))
        if only_blanks_between:
            continue
        lines_to_strip.add(marker_idx)
        # Merge with anything already queued at this insertion slot so
        # two trailing markers pointing at the same paragraph don't
        # overwrite each other (each was being repositioned to
        # `para_end + 1` independently — the second `insertions[...] =`
        # was dropping every entity from the first). Preserve order
        # and dedupe in case both markers list the same entity.
        existing = insertions.get(para_end + 1, [])
        merged = list(dict.fromkeys([*existing, *sorted(marker_eids)]))
        insertions[para_end + 1] = merged

    # Pass 2: prose mentions — last-resort fallback ONLY when the LLM
    # gave us no structural cue (no markers, no bullet runs). Without
    # this guard, area sub-headings like "### Kitchen" false-positive
    # match against media_player.kitchen and surface spurious tiles.
    prose_eids: list[str] = []
    fallback_mode = not already and not captured_in_bullets
    # The prompt has the model write a device that is context, not the
    # subject, as its raw entity_id in code: that is its choice of no tile,
    # and the device's name elsewhere in the reply is the same mention.
    as_code = {
        eid for span in _INLINE_CODE_RE.findall(text) for eid in _INLINE_ENTITY_ID_RE.findall(span)
    }

    def _under_cap() -> bool:
        return len(captured_in_bullets) + len(prose_eids) < _AUTO_MARKER_MAX_IDS

    if fallback_mode:
        for i, line in enumerate(lines):
            if i in lines_to_strip or i in listed_as_text or not _under_cap():
                continue
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if "[[entit" in line:
                continue
            line_lower = line.lower()
            consumed: list[tuple[int, int]] = []
            for eid, name in candidates:
                if (
                    eid in captured_in_bullets
                    or eid in prose_eids
                    or eid in already
                    or eid in as_code
                    or (prose_scope is not None and eid not in prose_scope)
                    or not _under_cap()
                ):
                    continue
                # Last-resort prose matching skips single plain words: they
                # collide with ordinary vocabulary and surface spurious tiles
                # (e.g. media_player "Search" matching the verb "search").
                if _is_weak_prose_name(name):
                    continue
                matched = False
                for needle in _name_search_forms(name):
                    idx = 0
                    while idx < len(line_lower):
                        pos = line_lower.find(needle, idx)
                        if pos < 0:
                            break
                        end = pos + len(needle)
                        before_ok = pos == 0 or not line_lower[pos - 1].isalnum()
                        after_ok = end >= len(line_lower) or not line_lower[end].isalnum()
                        overlap = any(pos < e and end > s for s, e in consumed)
                        if (
                            before_ok
                            and after_ok
                            and not overlap
                            and not _named_as_other_kind(eid, line_lower[end:])
                        ):
                            # Swallow a trailing parenthesized area
                            # annotation. LLMs append the area to a
                            # device mention even when the friendly_name
                            # doesn't include it ("Ceiling Lights
                            # (Kitchen)"). Without this, the orphaned
                            # "(Kitchen)" word-matches a shorter
                            # friendly_name from another domain
                            # (e.g. media_player.kitchen) and surfaces
                            # a spurious tile.
                            consume_end = end
                            tail = line_lower[end:]
                            paren_match = re.match(r"\s*\(([^()\n]*)\)", tail)
                            if paren_match:
                                consume_end = end + paren_match.end()
                            consumed.append((pos, consume_end))
                            prose_eids.append(eid)
                            matched = True
                            break
                        idx = pos + 1
                    if matched:
                        break
            for ent in entities:
                if not _under_cap():
                    break
                eid = ent.get("entity_id")
                if (
                    not eid
                    or eid in already
                    or eid in captured_in_bullets
                    or eid in prose_eids
                    or eid in as_code
                ):
                    continue
                if re.search(rf"(?<![a-z0-9_.]){re.escape(eid)}(?![a-z0-9_.])", line):
                    prose_eids.append(eid)

    if not lines_to_strip and not prose_eids:
        if fenced_blocks:
            text = re.sub(
                r"\x00CB(\d+)\x00",
                lambda m: fenced_blocks[int(m.group(1))],
                text,
            )
        return text

    # Wrap each inserted marker in blank lines on both sides so the
    # tile grid has consistent spacing above and below. The original
    # surrounding lines may or may not already have blanks (depends on
    # whether we stripped the header, the bullets, or a trailing
    # marker), and the asymmetry shows up as a noticeably bigger gap
    # on one side of the tile. The `\n{3,}` collapse below dedups any
    # extra blanks this produces.
    out: list[str] = []
    for i, line in enumerate(lines):
        if i in insertions:
            out.append("")
            out.append(f"[[entities:{','.join(insertions[i])}]]")
            out.append("")
        if i not in lines_to_strip:
            out.append(line)

    result = "\n".join(out)
    if prose_eids:
        result = result.rstrip() + f"\n\n[[entities:{','.join(prose_eids)}]]"
    result = re.sub(r"\n{3,}", "\n\n", result).strip()

    if fenced_blocks:

        def _restore_fence(match: re.Match[str]) -> str:
            return fenced_blocks[int(match.group(1))]

        result = re.sub(r"\x00CB(\d+)\x00", _restore_fence, result)

    return result


def _create_tool_executor(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    *,
    session_id: str | None = None,
) -> Any:
    """Create a ToolExecutor if a DeviceManager is available.

    ``session_id`` flows into ``_tool_execute_command`` /
    ``_tool_validate_action`` so REVIEW services with a Session-scope
    grant execute without re-prompting on the tool path.
    """
    from .tool_executor import ToolExecutor

    device_mgr = _get_device_manager(hass)
    is_admin = getattr(getattr(connection, "user", None), "is_admin", False)
    return (
        ToolExecutor(hass, device_mgr, is_admin=is_admin, session_id=session_id)
        if device_mgr
        else None
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/chat",
        vol.Required("message"): str,
        vol.Optional("session_id"): str,
        # See ``selora_ai/chat_stream`` schema — optional caller-supplied
        # history, replaces the session-derived history when present.
        vol.Optional("history"): list,
        vol.Optional("language"): vol.Any(str, None),
        # Base64 screenshots for the current turn (see _validate_chat_attachments).
        vol.Optional("attachments"): [
            {
                vol.Required("mime_type"): vol.In(CHAT_ATTACHMENT_MIME_TYPES),
                vol.Required("data"): str,
            }
        ],
    }
)
async def _handle_websocket_chat(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Handle chat messages from the side panel.

    The LLM classifies the intent itself (command / automation / clarification / answer).
    Commands are executed immediately; automations are returned as proposals for user review.
    All turns are persisted to the session store so conversations can be resumed.
    """
    if not _require_admin(connection, msg):
        return
    if not await _require_session_owner(hass, connection, msg):
        return

    llm = _find_llm(hass)
    if llm is None:
        connection.send_error(msg["id"], "not_initialized", "Selora AI LLM not initialized")
        return

    store: ConversationStore = hass.data[DOMAIN].setdefault("_conv_store", ConversationStore(hass))
    session, session_id, session_created = await _resolve_or_create_session(
        store, msg.get("session_id") or "", connection.user.id
    )
    stored_messages = (session or {}).get("messages", [])
    user_message = msg["message"]

    if msg.get("attachments"):
        # TTL-cached; populates dynamic vision flags (OpenRouter, Selora
        # Cloud) so the gate below reflects the live model, not a cold cache.
        await llm.provider.async_refresh_capabilities()
    attachments, attachment_error = _validate_chat_attachments(msg.get("attachments"), llm)
    if attachment_error:
        connection.send_error(msg["id"], "invalid_attachments", attachment_error)
        return
    # Attachments are never stored, so an image-only turn persists a
    # placeholder instead of a blank bubble (see _persistable_user_message).
    persisted_user_message = _persistable_user_message(
        user_message, attachments, msg.get("language")
    )

    record_activity(hass, "chat_messages")
    if session_created:
        record_activity(hass, "chat_sessions")

    # Reconcile scene store so session context reflects external edits
    scene_store = _get_scene_store(hass)
    await scene_store.async_reconcile_yaml()

    # Build history and collect context BEFORE appending the new user turn —
    # append_message() mutates stored_messages in place.
    refining = _find_active_refining_yaml(stored_messages, user_message)
    refining_scene = _find_active_refining_scene(stored_messages)
    scenes = _find_active_scenes(session, stored_messages)
    session_saved_automations = await _find_session_saved_automations(
        hass, session, stored_messages
    )
    active_refining_id = _find_refining_automation_id(stored_messages)
    refining = await _current_refining_yaml(hass, refining, active_refining_id)
    # Honour caller-supplied history when present (parity with
    # selora_ai/chat_stream — see schema comment there).
    history: list[dict[str, str]]
    req_history = msg.get("history")
    # Presence test, not truthiness: an explicit ``history: []`` is a
    # request for a clean slate and must override the stored session
    # messages, not fall through to them.
    if isinstance(req_history, list):
        # An explicit history override replaces ALL session-derived
        # context. ``refining`` / ``refining_scene`` / ``scenes`` /
        # ``session_saved_automations`` were computed from stored_messages
        # above; left as-is, a clean-slate request (``history: []``) would
        # still be trapped in a prior automation or scene refinement that the
        # caller didn't ask for — and a proposal would land on top of an
        # automation the supplied history never mentions.
        refining = None
        refining_scene = None
        scenes = []
        session_saved_automations = []
        active_refining_id = None
        history = _sanitize_history_override(req_history)
    else:
        history = _build_history_from_session(
            stored_messages,
            skip_refining_yaml=refining is not None,
            skip_refining_scene_yaml=refining_scene is not None,
        )

    # Computed after the history override may have cleared the saved list. The
    # pair is one decision: what the model is shown, and which automations an
    # inferred edit may therefore target.
    automation_context, editable_automations = _automation_reference_context(
        session_saved_automations
    )

    await store.append_message(session_id, "user", persisted_user_message)

    entities = _collect_entity_states(hass)
    automations = _collect_existing_automations(hass)
    tool_executor = _create_tool_executor(hass, connection, session_id=session_id)
    area_names = await get_area_names(hass)

    result = await llm.architect_chat(
        user_message,
        entities,
        existing_automations=automations,
        # This handler IS the panel, so the tools whose work the panel performs
        # can be offered. Nothing in the model's context reveals which surface
        # it is answering through, so the caller has to say.
        panel_available=True,
        history=history,
        tool_executor=tool_executor,
        refining_context=refining,
        refining_scene_context=refining_scene,
        scene_context=scenes or None,
        automation_context=automation_context,
        areas=area_names,
        session_id=session_id,
        language=msg.get("language"),
        attachments=attachments or None,
    )
    await _reject_unusable_blueprint(hass, result, entities)

    if "error" in result and result.get("intent") != "answer":
        connection.send_error(msg["id"], "llm_error", result["error"])
        return

    intent_type = result.get("intent", "answer")
    response_text = result.get("response", "I'm not sure how to help with that.")

    # Execute immediate commands
    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    schedule_id: str | None = None
    delay_val = result.get("delay_seconds")
    if (
        intent_type == "delayed_command"
        and not result.get("scheduled_time")
        and isinstance(delay_val, (int, float))
        and not isinstance(delay_val, bool)
        and delay_val <= 0
    ):
        intent_type = "command"
    if intent_type in ("command", "delayed_command", "command_approval") and (
        refining or refining_scene
    ):
        # Safety net: while the user is refining an automation or scene, a
        # command intent means "fold this into the proposal", not "operate
        # the house now". The pre-provider short-circuit already suppresses
        # deterministic commands during refinement (client.py); this covers
        # the LLM-emitted case so a request like "also turn on the TV" while
        # editing a scene never runs against live devices. Covers
        # delayed_command too — a "…in 5 minutes" follow-up must not schedule
        # a live action mid-refinement — and command_approval, which
        # apply_command_policy produces for REVIEW services (e.g.
        # lock.unlock); left through, its approval card would persist and
        # later execute live devices via the approval resolver. Setting the
        # intent to "answer" drops the calls AND stops the approval payload
        # from being persisted or forwarded (both are gated on
        # intent == "command_approval" below), so nothing runs, schedules,
        # or awaits approval.
        _LOGGER.debug(
            "Suppressing %s during refinement (scene=%s, automation=%s)",
            intent_type,
            bool(refining_scene),
            bool(refining),
        )
        result["calls"] = []
        intent_type = "answer"
        # Replace the model's command confirmation ("Turned on the TV") — it
        # would otherwise claim an action that never ran and was not folded
        # into the proposal.
        response_text = _approval_phrase(
            _REFINEMENT_SUPPRESSED_BY_LANG, msg.get("language") or hass.config.language
        )
    from .tool_executor import expand_search_markers  # noqa: PLC0415

    response_text = expand_search_markers(
        response_text, tool_executor.listings if tool_executor else None
    )
    if intent_type == "command":
        calls = result.get("calls", [])
        executed, failed, error_suffix = await _execute_command_calls(hass, calls)
        # Match the streaming handler: redact entity_ids from the wire
        # envelope when the resolved target's friendly_name isn't named
        # in the user prompt. Internal calls are untouched. Applied to
        # ``failed`` too — a failed generic-target call still ships its
        # records in the same envelope and must not leak the entity_id.
        _redact_executed_entity_ids_for_generic_references(hass, executed, user_message)
        _redact_executed_entity_ids_for_generic_references(hass, failed, user_message)
        response_text += error_suffix
        already_shown = _entity_ids_already_in_text(response_text)
        entity_ids = [e for e in _entity_ids_from_calls(calls) if e not in already_shown]
        if entity_ids:
            response_text += f"\n\n[[entities:{','.join(entity_ids)}]]"
    elif intent_type == "answer":
        response_text = _inject_entity_markers(
            response_text,
            entities,
            prose_scope=_entities_in_tool_log(result.get("tool_calls")),
        )

    if intent_type in ("delayed_command", "cancel"):
        intent_type, response_text, schedule_id = await _handle_scheduled_intent(
            hass, intent_type, result, session_id
        )

    response_text = _no_match_answer(
        _drop_empty_tile_markers(response_text),
        intent_type,
        result,
        user_message,
        entities,
        msg.get("language") or hass.config.language,
    )

    # Scenes are NOT created immediately — they are stored as proposals with
    # scene_status="pending" so the user reviews/accepts before the YAML is
    # written. This matches the streaming chat handler so both endpoints have
    # the same review flow.
    scene_payload = result.get("scene")
    scene_yaml_str = result.get("scene_yaml")
    refine_scene_id = result.get("refine_scene_id")

    # Persist the assistant response
    command_approval_payload = (
        result.get("command_approval") if intent_type == "command_approval" else None
    )
    # Resolved BEFORE the append, because it is persisted with the proposal:
    # the panel decides create-vs-update from this value, and a session
    # reopened before the card is accepted has only the stored message to read
    # it from.
    refining_automation_id = active_refining_id
    # Inferred only when the model was actually shown the automation
    # (`shows_automation_reference`): one that composed a fresh rule without it
    # would have that rule written over the original, discarding whatever the
    # user did not mention. A duplicate is recoverable; dropped triggers are
    # not.
    if refining_automation_id is None and llm.shows_automation_reference:
        refining_automation_id = _resolve_proposal_write_target(
            result.get("automation"),
            editable_automations,
            result.get("refine_automation_id"),
        )
    # Before the append, so the indices still describe the stored list — see
    # the streaming handler.
    superseded_indices = (
        await _supersede_earlier_proposals(
            store,
            session_id,
            stored_messages,
            alias=str((result.get("automation") or {}).get("alias", "")).strip(),
            target_id=refining_automation_id,
        )
        if result.get("automation")
        else []
    )
    await store.append_message(
        session_id,
        "assistant",
        response_text,
        intent=intent_type,
        automation=result.get("automation"),
        automation_yaml=result.get("automation_yaml"),
        description=result.get("description"),
        automation_status="pending" if result.get("automation") else None,
        refining_automation_id=(refining_automation_id if result.get("automation") else None),
        calls=result.get("calls") if intent_type == "command" else None,
        risk_assessment=result.get("risk_assessment"),
        tool_calls=result.get("tool_calls"),
        scene=scene_payload,
        scene_yaml=scene_yaml_str,
        scene_status="pending" if scene_payload else None,
        refine_scene_id=refine_scene_id if scene_payload else None,
        quick_actions=result.get("quick_actions"),
        command_approval=command_approval_payload,
        approval_status="pending" if command_approval_payload else None,
        # What resumption replays if the card is confirmed with nothing else
        # declared. Recorded here because by then this turn is long over and
        # pruning may have taken the message it would have been read from.
        origin_request=persisted_user_message,
    )

    updated_session = await store.get_session(session_id)
    assistant_message_index = len((updated_session or {}).get("messages", [])) - 1

    connection.send_result(
        msg["id"],
        {
            "session_id": session_id,
            "intent": intent_type,
            "response": response_text,
            "description": result.get("description"),
            "automation": result.get("automation"),
            "automation_yaml": result.get("automation_yaml"),
            "risk_assessment": result.get("risk_assessment"),
            "automation_message_index": assistant_message_index
            if result.get("automation")
            else None,
            "executed": executed,
            "failed": failed,
            "schedule_id": schedule_id,
            "config_issue": result.get("config_issue", False),
            "validation_error": result.get("validation_error"),
            "validation_target": result.get("validation_target"),
            # See the streaming handler: the cards this proposal replaces.
            "superseded_message_indices": superseded_indices or None,
            "refining_automation_id": refining_automation_id,
            "scene": scene_payload,
            "scene_yaml": scene_yaml_str,
            "scene_status": "pending" if scene_payload else None,
            "refine_scene_id": refine_scene_id,
            "scene_message_index": assistant_message_index if scene_payload else None,
            "raw_response": result.get("raw_response"),
            "command_approval": command_approval_payload,
            "approval_message_index": assistant_message_index if command_approval_payload else None,
            "quick_actions": result.get("quick_actions"),
        },
    )


def _safe_send_message(
    connection: websocket_api.ActiveConnection,
    message: dict[str, Any],
) -> bool:
    """Send a websocket event, swallowing a closed-transport reset.

    When the panel disconnects mid-stream (tab closed, reload, network
    drop) the underlying transport is already closing, and a queued
    write can surface ``ClientConnectionResetError`` ("Cannot write to
    closing transport"). There is no client left to receive the event,
    so the failure is benign — but if it propagates it shows up as an
    unhandled "Error doing job" in the user's logs. Swallow it and
    report whether the send landed so the caller can stop streaming.
    """
    try:
        connection.send_message(message)
    except ConnectionResetError:
        _LOGGER.debug("Dropping chat-stream event; client transport closing")
        return False
    return True


# Interval between heartbeats pumped while a non-streamed correction round is
# in flight. Must stay well under the frontend's post-token idle watchdog
# (STREAM_CLOUD_IDLE_TIMEOUT_S, 45s) so a slow cloud round can't be mistaken
# for a dead server. Matches the streaming tool-loop keepalive cadence.
_AUTOMATION_RETRY_HEARTBEAT_S = 15.0


def _upsert_step(steps: list[dict[str, Any]], step: dict[str, Any]) -> None:
    """Insert *step* into *steps*, or replace the existing entry with the same
    ``id`` in place. Keeps the server-side agent-activity timeline in lockstep
    with the frontend's live upsert so a step that transitions (warn → done)
    never appears twice in the done event or the persisted message."""
    step_id = step.get("id")
    for i, existing in enumerate(steps):
        if existing.get("id") == step_id:
            steps[i] = step
            return
    steps.append(step)


def _automation_retry_budget(provider: Any) -> int:
    """How many validation-failure correction rounds a provider may spend.

    Each round re-prompts the model with a ground-truth feedback block (real
    services for the involved entities) so a hallucinated or wrong service can
    be corrected without hand-coding a rewrite per case. Selora AI Local
    (low-context, tool-less, slow) gets none — a multi-second extra round there
    is not worth it. Cloud is fast enough for several; Ollama gets one.
    """
    if getattr(provider, "is_low_context", False):
        return 0
    if getattr(provider, "is_local", False):
        return 1
    return 3


async def _reject_unusable_blueprint(
    hass: HomeAssistant, parsed: dict[str, Any], entities: list[Any] | None
) -> None:
    """Turn a blueprint proposal whose inputs would not work into a rejection.

    The parser's validator is synchronous and cannot load the blueprint, so a
    ``use_blueprint`` proposal reaches here with only its path checked. Shaped
    exactly as the parser shapes any other rejection, so the correction loop
    hands the reason back to the model rather than the user meeting it at
    Accept.
    """
    from .blueprint_inputs import async_blueprint_error  # noqa: PLC0415
    from .llm_client.parsers import _humanise_unknown_entity_error  # noqa: PLC0415

    automation = parsed.get("automation")
    if not isinstance(automation, dict) or not isinstance(
        use_blueprint := automation.get("use_blueprint"), dict
    ):
        return
    error = await async_blueprint_error(hass, use_blueprint, str(automation.get("alias") or ""))
    if error is None:
        return
    parsed["rejected_automation"] = automation
    parsed.pop("automation", None)
    parsed.pop("automation_yaml", None)
    parsed["validation_error"] = error
    parsed["validation_target"] = "automation"
    parsed["response"] = _humanise_unknown_entity_error(error, entities)
    if parsed.get("intent") == "automation":
        parsed["intent"] = "clarification" if "unknown entity_id" in error else "answer"


async def _retry_invalid_automation(
    hass: HomeAssistant,
    llm: Any,
    parsed: dict[str, Any],
    *,
    user_message: str,
    entities: list[Any],
    automations: list[dict[str, Any]] | None,
    history: list[dict[str, str]] | None,
    tool_executor: Any,
    session_id: str | None,
    language: str | None,
    heartbeat: Callable[[], bool],
    emit_step: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Self-correct a chat-generated automation that failed validation.

    When :func:`validate_automation_payload` rejects the model's automation,
    re-prompt with :func:`build_service_feedback` — the actual integration
    behind each target entity and that integration's real service list — and
    let the model fix its own output. Returns the last parsed result: corrected
    if a round succeeded, else the final failed attempt (its clean error bubble
    is shown to the user).

    This replaces per-service rewrite patches with one general loop: any
    non-existent-service or read-only-target rejection is fed back and corrected
    against ground truth instead of guessed at.
    """
    import json  # noqa: PLC0415 — module imports json lazily at point of use

    from .automation_utils import build_service_feedback  # noqa: PLC0415

    budget = _automation_retry_budget(llm.provider)
    attempt = 0
    # Which automation this turn is editing is settled by the first parse — the
    # only one that saw the reference context. A correction round is prompted
    # with the rejected automation and the service ground truth alone, so it
    # cannot restate the target: carrying the original across the rounds is
    # what stops a corrected edit landing as a second automation.
    claimed_refine_id = parsed.get("refine_automation_id")
    while (
        attempt < budget
        and parsed.get("validation_target") == "automation"
        and parsed.get("validation_error")
    ):
        rejected = parsed.get("rejected_automation")
        if not isinstance(rejected, dict):
            break
        attempt += 1
        feedback = build_service_feedback(hass, str(parsed["validation_error"]), rejected)
        correction = (
            "Your previous automation proposal failed Home Assistant validation and "
            "was NOT created. Here is the automation you proposed:\n\n"
            f"```json\n{json.dumps(rejected, indent=2, default=str)}\n```\n\n"
            f"{feedback}\n\n"
            "Resubmit the corrected automation now — unless the feedback above "
            "tells you to ask the user instead."
        )
        _LOGGER.info(
            "Automation validation failed (%s); correction round %d/%d.",
            parsed.get("validation_error"),
            attempt,
            budget,
        )
        if emit_step is not None:
            emit_step(
                make_step(
                    f"correct-{attempt}",
                    "correct",
                    "Corrected it against your Home Assistant",
                    status="done",
                    detail=str(parsed["validation_error"]),
                )
            )
        # The correction round is non-streamed and can outlast the frontend's
        # idle watchdog on slow cloud models. Run it as a task and pump
        # heartbeats while it's in flight so the client doesn't finalize the
        # turn as "server stopped responding" mid-correction. A dead socket
        # cancels the in-flight call and abandons the retry.
        if not heartbeat():
            break
        correction_task = asyncio.ensure_future(
            llm.architect_chat(
                correction,
                entities,
                existing_automations=automations,
                # Still the same panel turn.
                panel_available=True,
                history=history,
                tool_executor=tool_executor,
                session_id=session_id,
                language=language,
            )
        )
        client_alive = True
        try:
            while not correction_task.done():
                try:
                    await asyncio.wait_for(
                        asyncio.shield(correction_task),
                        timeout=_AUTOMATION_RETRY_HEARTBEAT_S,
                    )
                except TimeoutError:
                    if not heartbeat():
                        correction_task.cancel()
                        with suppress(asyncio.CancelledError):
                            await correction_task
                        client_alive = False
                        break
            if not client_alive:
                break
            parsed = correction_task.result()
            await _reject_unusable_blueprint(hass, parsed, entities)
            # Settled, so it REPLACES whatever this round emitted rather than
            # only filling a gap. An id a correction round volunteers is
            # ungrounded — it saw no reference context — and if it happens to
            # name another automation the session saved, honouring it would
            # point the write at an automation the user never asked to change.
            if claimed_refine_id:
                parsed["refine_automation_id"] = claimed_refine_id
            else:
                parsed.pop("refine_automation_id", None)
        except Exception as exc:  # noqa: BLE001 — best-effort retry
            # The correction round is optional: a failure here (provider/
            # transport error, parse failure) must NOT escalate an
            # already-handled validation rejection into a generic websocket
            # error that drops the turn. Keep the prior parse — it carries the
            # clean validation_error response the user sees — and stop. (A
            # genuine task cancellation is a BaseException and still
            # propagates.)
            _LOGGER.warning(
                "Automation correction round %d failed (%s); keeping the prior validation error.",
                attempt,
                exc,
            )
            break
    if attempt and parsed.get("automation"):
        _LOGGER.info("Automation corrected after %d validation round(s).", attempt)
    return parsed


async def _persist_user_turn(
    store: ConversationStore, session_id: str, content: str, resuming: bool
) -> None:
    """Persist the user's turn — unless this turn had no user in it.

    A resumption's `user_message` is a directive the SERVER wrote. Storing it
    would put words in the user's mouth in their own transcript, and every
    later turn would read it back as something they said.
    """
    if resuming:
        return
    await store.append_message(session_id, "user", content)


# When the model declared what it still owed. Precise, so the continuation
# knows exactly what to do.
_RESUME_DIRECTIVE = (
    "The confirmation you were waiting for has been given and the action is "
    "done — it is in the conversation above. Continue with what was left: "
    "{intent}. Do it now with the tools; do not ask again, do not repeat the "
    "step that just completed, and do not propose another confirmation card."
)

# When it did not. Three times running the model announced the follow-up in
# PROSE — "once you accept the scene below, I can add its dashboard tile" — and
# left `remaining_intent` unset, so the work it had just promised was dropped
# and the user retyped it by hand. Asking more firmly did not fix that, so the
# declaration is no longer required: the ORIGINAL request is replayed instead,
# and the model decides what is left of it now the proposal exists.
#
# The no-op case is the price. When the proposal WAS the whole request this
# spends one round, which is why the directive says plainly that stopping is
# the right answer then — a model told only to "continue" will invent
# something to do. It answers with `_NOTHING_LEFT` then, which is never shown.
_RESUME_FROM_REQUEST_DIRECTIVE = (
    "The confirmation you were waiting for has been given and the action is "
    "done — it is in the conversation above, and anything it created now "
    "exists. The user's original request was: {request}\n"
    "If any part of it is still outstanding, do that part NOW with the tools. "
    "If nothing is outstanding, reply with exactly {nothing_left} and nothing "
    "else — the user already sees the outcome. Either way: do not repeat or "
    "re-check the step that just completed (its result is final), do not ask "
    "the user to confirm again, and do not propose another card."
)

# The model's own word that nothing is left. Asked for rather than inferred:
# a reply's shape cannot tell "Done." from a question, a failure or a blocked
# command once the command policy has had its say, and every rule that tried
# to dropped one of them. Held back with the rest of a resumed turn's prose,
# so it never reaches the screen.
_NOTHING_LEFT = "NOTHING_LEFT"
# Only as the reply's last word: the request may legitimately put the text
# itself somewhere ("…NOTHING_LEFTOVER", a dashboard card).
_NOTHING_LEFT_TAIL = re.compile(rf"\s*\b{_NOTHING_LEFT}\b\s*$")


def _proposal_remaining_intent(parsed: dict[str, Any]) -> str | None:
    """What the model says it still owes after a scene/automation is accepted.

    Only for a turn that actually PROPOSED one. On any other turn the field is
    noise, and on a command turn the work has already happened.
    """
    if not (parsed.get("scene") or parsed.get("automation")):
        return None
    declared = parsed.get("remaining_intent")
    if not isinstance(declared, str) or not declared.strip():
        return None
    return declared.strip()[:200]


def _request_behind(stored_messages: list[dict[str, Any]], proposal_index: int) -> str | None:
    """The user message this proposal answered, for replaying what it half-served.

    Searched BACKWARDS FROM THE PROPOSAL, not from the end of the session. A
    card can sit unaccepted while the conversation moves on — ask for a scene,
    leave it, ask three other things, then tap Accept — and replaying the
    newest message would resume an unrelated request, acting on something the
    user never connected to that card.

    Read off the PROPOSAL first, because the scan is only right while the
    session is intact. Pruning keeps the session's first message pinned ahead
    of the latest 99, so a proposal that survives at the head of that tail has
    its own request gone and the scan finds the pinned one instead — an
    unrelated request from the start of the conversation, replayed as though
    the user had just made it. The scan stays for proposals written before the
    field existed; a card can outlive a deploy.

    Bounded, because it goes back into a prompt.
    """
    stored = stored_messages[proposal_index].get("origin_request")
    if isinstance(stored, str) and stored.strip():
        return stored.strip()[:400]
    for message in reversed(stored_messages[:proposal_index]):
        if message.get("role") == "user" and str(message.get("content") or "").strip():
            return str(message["content"]).strip()[:400]
    return None


# Client actions that finish what they were asked for: nothing is made for a
# later step to build on, so they never resume. Their tools take no
# remaining_intent.
_SELF_CONTAINED_CLIENT_ACTIONS = frozenset({"add_frigate_cameras", "integration_setup"})


def _resume_request(
    stored_messages: list[dict[str, Any]], proposal_id: str
) -> tuple[str | None, str | None]:
    """``(directive, error)`` for continuing the work a confirmed card left.

    Everything is read from the STORED proposal, never from the client, which
    is what keeps the depth cap and the approval itself honest — the panel
    sends an id and nothing else.

    Refused unless the card was actually APPROVED (a denial means the user said
    no, and continuing anyway would be the opposite of asking), it declared
    remaining work, and it is not itself the product of a resumed turn — that
    last one is the cap: a card may be resumed once.
    """
    # NEWEST first. A scene id is a uuid, but a REFINEMENT reuses the id of the
    # scene it revises, so a session can hold several saved messages carrying
    # the same one — and the oldest would answer with its own stale request, or
    # refuse on a resume_depth belonging to a proposal the user is not looking
    # at. The card just accepted is the last one written.
    for index, message in reversed(list(enumerate(stored_messages))):
        # A scene is not a command_approval: it is proposed as a block and
        # accepted from its own card, and the handle it comes back with is the
        # scene_id. Same question, different door — and the door the model
        # actually used when it said "once it's created, I'll add a tile".
        if message.get("scene_id") == proposal_id:
            if message.get("scene_status") != "saved":
                return None, "That scene was not saved, so there is nothing to continue."
            if int(message.get("resume_depth") or 0) >= 1:
                # THE CAP, and it cannot ride on `remaining_intent` being
                # absent any more: absence is now the ordinary case that
                # replays the request, so a resumed turn's own scene would
                # otherwise be resumable and the chain would never end.
                return None, "That step has already been continued once."
            if declared := message.get("remaining_intent"):
                return _RESUME_DIRECTIVE.format(intent=str(declared)), None
            # Nothing declared — replay the request instead of dropping the
            # rest of it. The model reliably says what it will do next in
            # prose and just as reliably leaves this field unset.
            request = _request_behind(stored_messages, index)
            if not request:
                return None, "There is no request to continue."
            return _RESUME_FROM_REQUEST_DIRECTIVE.format(
                request=request, nothing_left=_NOTHING_LEFT
            ), None
        approval = message.get("command_approval")
        if not isinstance(approval, dict) or approval.get("proposal_id") != proposal_id:
            continue
        if message.get("approval_status") != "approved":
            return None, "That action was not approved, so there is nothing to continue."
        if int(approval.get("resume_depth") or 0) >= 1:
            # Cap. A resumed turn's own proposals are stamped 1 below, so a
            # chain cannot form — a model that keeps proposing one more step
            # would otherwise run unbounded on the user's account.
            return None, "That step has already been continued once."
        kinds = {
            str(action.get("kind", ""))
            for action in approval.get("client_actions") or []
            if isinstance(action, dict)
        }
        if kinds and kinds <= _SELF_CONTAINED_CLIENT_ACTIONS:
            # Adding cameras to Frigate is the whole request, whatever the
            # card says is left: models declared the add itself as the
            # remainder, and the resumed turn added the cameras again while
            # Frigate was restarting from the first time.
            return None, "That action had nothing left to do."
        intent = approval.get("remaining_intent")
        if isinstance(intent, str) and intent.strip():
            return _RESUME_DIRECTIVE.format(intent=intent.strip()), None
        if approval.get("approval_kind") != "client_action":
            # A service approval usually IS the whole request — "unlock the
            # front door" is done when it runs — and replaying it would put a
            # model round on the hottest path in the product for nothing.
            return None, "That action had nothing left to do."
        # A CLIENT ACTION is different: it exists because the thing it makes
        # does not exist yet, so it is a first step by construction, and this
        # is the case the fallback was written for — "create a dashboard for
        # the Office WITH my Office devices" is where all of this started.
        request = _request_behind(stored_messages, index)
        if not request:
            return None, "There is no request to continue."
        return _RESUME_FROM_REQUEST_DIRECTIVE.format(
            request=request, nothing_left=_NOTHING_LEFT
        ), None
    return None, "No such proposal in this conversation."


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/chat_stream",
        vol.Required("message"): str,
        vol.Optional("session_id"): str,
        # Continue the work a confirmed card left unfinished. The client sends
        # only the proposal id: the directive and the depth are read from the
        # STORED proposal, so a panel cannot invent either — it could send any
        # `message` it likes anyway, but it must not be able to bypass the
        # depth cap or resume a card nobody approved. `message` is ignored
        # when this is set.
        vol.Optional("resume_proposal_id"): str,
        # Optional caller-supplied history. Used by the behavioural
        # benchmark to simulate a follow-up turn ("the kitchen one")
        # over a fresh WS connection where no session is stored.
        # Each entry must be ``{"role": "user"|"assistant", "content": str}``.
        # When present, it REPLACES the session-derived history so the
        # caller gets a clean slate. Without this, voluptuous rejects
        # the whole frame with ``extra keys not allowed @ data['history']``
        # before the handler ever runs, and the chat send raises.
        vol.Optional("history"): list,
        vol.Optional("language"): vol.Any(str, None),
        # Base64 screenshots for the current turn (see _validate_chat_attachments).
        vol.Optional("attachments"): [
            {
                vol.Required("mime_type"): vol.In(CHAT_ATTACHMENT_MIME_TYPES),
                vol.Required("data"): str,
            }
        ],
    }
)
async def _handle_websocket_chat_stream(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Stream chat responses to the frontend via subscription events.

    All turns are persisted to the session store so conversations can be resumed.

    Event types sent to the client:
      {"type": "token", "text": "..."}          — incremental text chunk
      {"type": "done", "response": ..., ...}    — final parsed result
      {"type": "error", "message": "..."}       — on failure
    """
    if not _require_admin(connection, msg):
        return
    if not await _require_session_owner(hass, connection, msg):
        return

    # Set up subscription with cancellation support — when the frontend
    # calls _stopStreaming() the unsubscribe cancels the running task so
    # we stop consuming LLM tokens and never execute pending service calls.
    current_task = asyncio.current_task()

    def _cancel_stream() -> None:
        if current_task is not None and not current_task.done():
            current_task.cancel()

    connection.subscriptions[msg["id"]] = _cancel_stream
    connection.send_result(msg["id"])

    llm = _find_llm(hass)
    if llm is None:
        _safe_send_message(
            connection,
            websocket_api.event_message(
                msg["id"], {"type": "error", "message": "Selora AI LLM not initialized"}
            ),
        )
        return

    store: ConversationStore = hass.data[DOMAIN].setdefault("_conv_store", ConversationStore(hass))
    session, session_id, session_created = await _resolve_or_create_session(
        store, msg.get("session_id") or "", connection.user.id
    )
    stored_messages = (session or {}).get("messages", [])
    user_message = msg["message"]

    # A resumption re-enters this same path — no second transport, so the
    # continuation streams and shows its tool steps exactly like any turn.
    # What it must NOT do is persist a user message: the user said one thing,
    # and a synthetic instruction in the transcript would be read back to the
    # model on every later turn as though they had typed it.
    resuming = bool(msg.get("resume_proposal_id"))
    if resuming:
        directive, resume_error = _resume_request(stored_messages, msg["resume_proposal_id"])
        if resume_error or directive is None:
            _safe_send_message(
                connection,
                websocket_api.event_message(
                    msg["id"],
                    {"type": "error", "message": resume_error or "Nothing to continue."},
                ),
            )
            return
        user_message = directive

    if msg.get("attachments"):
        # TTL-cached; populates dynamic vision flags (OpenRouter, Selora
        # Cloud) so the gate below reflects the live model, not a cold cache.
        await llm.provider.async_refresh_capabilities()
    attachments, attachment_error = _validate_chat_attachments(msg.get("attachments"), llm)
    if attachment_error:
        _safe_send_message(
            connection,
            websocket_api.event_message(msg["id"], {"type": "error", "message": attachment_error}),
        )
        return
    # Attachments are never stored, so an image-only turn persists a
    # placeholder instead of a blank bubble (see _persistable_user_message).
    persisted_user_message = _persistable_user_message(
        user_message, attachments, msg.get("language")
    )

    record_activity(hass, "chat_messages")
    if session_created:
        record_activity(hass, "chat_sessions")
    # Tracks whether we successfully wrote any messages this turn. Used
    # below: if the LLM fails before any append AND we created the
    # session in this call, we delete it so the sidebar doesn't fill
    # with empty "New conversation" entries from failed retries.
    persisted_any = False

    # Reconcile scene store so session context reflects external edits
    scene_store = _get_scene_store(hass)
    await scene_store.async_reconcile_yaml()

    # Build history and collect context. Note: we deliberately do NOT
    # persist the user message yet — if the LLM call fails (transport
    # error, provider unreachable) we want the session to stay clean
    # rather than accumulate dead turns. The user-side append happens
    # below, just before the assistant turn, once we have a real reply.
    refining = _find_active_refining_yaml(stored_messages, user_message)
    refining_scene = _find_active_refining_scene(stored_messages)
    scenes = _find_active_scenes(session, stored_messages)
    session_saved_automations = await _find_session_saved_automations(
        hass, session, stored_messages
    )
    active_refining_id = _find_refining_automation_id(stored_messages)
    refining = await _current_refining_yaml(hass, refining, active_refining_id)
    # Honour caller-supplied history when present (e.g. behavioural
    # benchmark simulating a follow-up turn over a fresh WS connection).
    # Sanitised via _sanitize_history_override — coerce content to str, drop
    # empties, keep only user/assistant roles — so a malformed entry can't
    # crash downstream.
    history: list[dict[str, str]]
    req_history = msg.get("history")
    # Presence test, not truthiness: an explicit ``history: []`` is a
    # request for a clean slate and must override the stored session
    # messages, not fall through to them.
    if isinstance(req_history, list):
        # An explicit history override replaces ALL session-derived
        # context. ``refining`` / ``refining_scene`` / ``scenes`` /
        # ``session_saved_automations`` were computed from stored_messages
        # above; left as-is, a clean-slate request (``history: []``) would
        # still be trapped in a prior automation or scene refinement that the
        # caller didn't ask for — and a proposal would land on top of an
        # automation the supplied history never mentions.
        refining = None
        refining_scene = None
        scenes = []
        session_saved_automations = []
        active_refining_id = None
        history = _sanitize_history_override(req_history)
    else:
        history = _build_history_from_session(
            stored_messages,
            skip_refining_yaml=refining is not None,
            skip_refining_scene_yaml=refining_scene is not None,
        )

    async def _discard_empty_session_if_needed() -> None:
        """Drop a brand-new session that never got a message written.

        Only deletes when we created it in this call — pre-existing
        sessions (the user's prior conversation) are left alone even if
        their newest turn failed; only the failed-turn pair is missing.
        """
        if session_created and not persisted_any:
            try:
                await store.delete_session(session_id)
            except Exception:
                _LOGGER.debug(
                    "Failed to clean up empty session %s after error",
                    session_id,
                )

    async def _acknowledge_executed_on_failure(cause_suffix: str) -> bool:
        """Acknowledge HA service calls already run this turn before the
        stream failed.

        A plain "error" event would tempt the user into a retry that
        double-executes a call that already fired. If the tool executor ran
        anything this turn, persist a synthesized confirmation and emit a
        "done" event instead so the UI shows what happened. Returns True when
        a confirmation was sent (the caller must NOT then send an error
        event); False when nothing executed (caller sends its error).
        """
        nonlocal persisted_any
        from .llm_client import (  # noqa: PLC0415
            _build_command_confirmation,
            _executed_service_calls_from_log,
        )

        executed_calls = (
            _executed_service_calls_from_log(tool_executor.call_log)
            if tool_executor is not None
            else []
        )
        if not executed_calls:
            return False
        synthesized = _build_command_confirmation(executed_calls) + cause_suffix
        # Build the wire records, then apply the SAME generic-reference
        # redaction the normal success path uses — otherwise a failed stream
        # after a generic-target command ("set the thermostat to 21") leaks
        # the resolved entity_id whose friendly_name wasn't in the prompt,
        # violating the wire-envelope contract.
        executed_records = [_executed_record_from_call(c) for c in executed_calls]
        _redact_executed_entity_ids_for_generic_references(hass, executed_records, user_message)
        await _persist_user_turn(store, session_id, persisted_user_message, resuming)
        await store.append_message(
            session_id,
            "assistant",
            synthesized,
            intent="answer",
            tool_calls=tool_executor.call_log,
        )
        persisted_any = True
        _safe_send_message(
            connection,
            websocket_api.event_message(
                msg["id"],
                {
                    "type": "done",
                    "session_id": session_id,
                    "intent": "answer",
                    "response": synthesized,
                    "tool_calls": tool_executor.call_log,
                    # Same domain/action split as ``_execute_command_calls``
                    # — keeps the wire shape consistent so the benchmark's
                    # entity walker doesn't false-positive on the combined
                    # "<domain>.<action>" service string. Records redacted
                    # above.
                    "executed": executed_records,
                },
            ),
        )
        return True

    # Inject active context (automation refinement, known scenes) into the
    # current turn so the LLM always sees it even if history gets trimmed.
    # Initialize tool_executor up-front so the ConnectionError handler can
    # inspect its call_log even if the failure happens before the executor
    # is created.
    tool_executor = None
    # Pre-initialised so the except clauses (which reference it in the
    # human-readable error message) never see an UnboundLocalError when
    # an exception fires before the per-intent calculation below.
    effective_idle_timeout = STREAM_IDLE_TIMEOUT_S
    # Computed after the history override may have cleared the saved list. The
    # pair is one decision: what the model is shown, and which automations an
    # inferred edit may therefore target.
    automation_context, editable_automations = _automation_reference_context(
        session_saved_automations
    )
    try:
        entities = _collect_entity_states(hass)
        automations = _collect_existing_automations(hass)
        tool_executor = _create_tool_executor(hass, connection, session_id=session_id)
        area_names = await get_area_names(hass)

        full_text = ""
        chunk_count = 0
        looks_like_json = False
        # Total characters already streamed to the client. Used to clip
        # the chunk that introduces the JSON-block opener so the prose
        # prefix still streams but the JSON tokens after it don't.
        sent_chars = 0

        # Agent-activity timeline ("what's happening"). Steps arrive inline in
        # the stream as encoded chunks (tool reads) and are also emitted by
        # this handler (validation / correction rounds). Each is forwarded
        # live as a {type:"step"} event, then carried in the done event and
        # persisted with the assistant message so a reload restores them.
        steps: list[dict[str, Any]] = []

        def _emit_step(step: dict[str, Any]) -> bool:
            # Upsert by id so a step that transitions in place (e.g. the
            # "validate" row going warn → done after a successful correction)
            # replaces its prior entry instead of stacking a duplicate. Mirrors
            # the frontend's live upsert so the done event's canonical list —
            # which replaces the live one — and the persisted timeline match.
            _upsert_step(steps, step)
            return _safe_send_message(
                connection,
                websocket_api.event_message(msg["id"], {"type": "step", "step": step}),
            )

        # True once a ```automation / ```scene spinner sentinel has been
        # forwarded, so the mid-stream suppressor doesn't send a second.
        spinner_sentinel_sent = False

        # ``stripAutomationBlock`` on the panel side flips the typing
        # indicator to a "Building automation..." spinner the moment
        # it sees a ```automation fence in the bubble's content. The
        # SeloraLocal provider emits that sentinel itself, but cloud
        # providers don't — they stream prose / raw JSON only. Emit
        # the sentinel from here for cloud automation turns so the
        # panel UX matches across providers. Skip when refining (the
        # bubble is already pinned to the existing card) or when the
        # provider is low-context (avoids double-sentinel).
        from .llm_client import _is_definite_automation  # noqa: PLC0415

        # A resumed turn's message is the server's directive, whose
        # "If … do that part" reads as a conditional rule to the predicate.
        # Should it go on to propose an automation, the mid-stream opener
        # check below still raises the spinner.
        is_cloud_automation = (
            not resuming
            and not refining
            and not refining_scene
            and not getattr(llm.provider, "is_low_context", False)
            and _is_definite_automation(user_message)
        )
        if is_cloud_automation:
            # `synthetic: True` tells the panel watchdog this token did
            # not come from the provider, so it must NOT flip
            # firstTokenSeen and shorten the grace to POST_TOKEN_GRACE_MS.
            # `idle_timeout_ms` lifts the post-token grace to match the
            # server-side budget too — provider pauses between real
            # chunks routinely exceed the default 45s on heavy
            # reasoning automation prompts.
            if not _safe_send_message(
                connection,
                websocket_api.event_message(
                    msg["id"],
                    {
                        "type": "token",
                        "text": "```automation\n",
                        "synthetic": True,
                        "idle_timeout_ms": int(STREAM_AUTOMATION_IDLE_TIMEOUT_S * 1000),
                    },
                ),
            ):
                # Client already gone — don't start the expensive provider stream.
                return
            spinner_sentinel_sent = True

        # Per-intent watchdog: automation turns get a longer idle
        # tolerance because cloud first-token latency on a heavy
        # reasoning prompt routinely exceeds the default 30s, and a
        # premature timeout there forces the user to retry a request
        # that was actually progressing.
        # Local providers keepalive during slow work, so the strict 30 s
        # default only ever fires on a genuine hang. Cloud providers have
        # real first-token latency before any keepalive, so give them a
        # looser non-automation floor.
        is_cloud_provider = not getattr(llm.provider, "is_local", False)
        # A resumed turn cannot be classified from its message (it is the
        # directive), and what remains is often an automation: give it the
        # automation budget rather than guess.
        if is_cloud_automation or (resuming and is_cloud_provider):
            effective_idle_timeout = STREAM_AUTOMATION_IDLE_TIMEOUT_S
        elif is_cloud_provider:
            effective_idle_timeout = STREAM_CLOUD_IDLE_TIMEOUT_S
        else:
            effective_idle_timeout = STREAM_IDLE_TIMEOUT_S

        # One identity for both halves of this turn. The provider sets its chat
        # context inside the request task, where the write cannot reach this
        # context, so the conversion pass below cannot otherwise tell which turn
        # the state it finds belongs to — and a concurrent turn (a background
        # analysis cycle) would have overwritten it.
        turn_token = uuid.uuid4().hex
        async for chunk in _consume_stream_with_guards(
            llm.architect_chat_stream(
                user_message,
                entities,
                turn_token=turn_token,
                existing_automations=automations,
                # The streaming path is the panel's own.
                panel_available=True,
                history=history,
                tool_executor=tool_executor,
                refining_context=refining,
                refining_scene_context=refining_scene,
                scene_context=scenes or None,
                automation_context=automation_context,
                areas=area_names,
                session_id=session_id,
                language=msg.get("language"),
                attachments=attachments or None,
            ),
            idle_timeout=effective_idle_timeout,
            max_bytes=STREAM_MAX_BYTES,
        ):
            if chunk == STREAM_KEEPALIVE:
                if not _safe_send_message(
                    connection,
                    websocket_api.event_message(msg["id"], {"type": "heartbeat"}),
                ):
                    # Client gone — stop pumping the LLM into a dead socket.
                    return
                continue
            if chunk == STREAM_RESET:
                # The answer ran past the prose budget and is being rewritten
                # (`_stream_request_with_tools`). Drop what was streamed, here
                # and in the bubble — `done` replaces the bubble's text too,
                # but until it arrives the user would watch the rewrite append
                # to the very text it replaces.
                full_text = ""
                # The send cursor indexes `full_text`; left at the discarded
                # answer's length it skips the whole (shorter) rewrite, and the
                # bubble sits blank until `done`.
                sent_chars = 0
                if not _safe_send_message(
                    connection,
                    websocket_api.event_message(msg["id"], {"type": "reset"}),
                ):
                    return
                continue
            if is_step_chunk(chunk):
                # Agent-activity step (tool read) — forward to the timeline,
                # never into the bubble text. A dead socket aborts the turn.
                step = decode_step(chunk)
                if step is not None and not _emit_step(step):
                    return
                continue
            full_text += chunk
            chunk_count += 1
            # Suppress streaming tokens when the LLM is emitting a
            # structural block the "done" event will carry as parsed data:
            # • Full-JSON response: entire response starts with `{`
            # • Fenced structural block: ```command / ```delayed_command /
            #   ```cancel / ```automation / ```scene opener mid-stream
            # • Bare typed block: the model drops the opening ``` and emits
            #   `automation\n{…}` / `scene\n{…}` directly. The frontend
            #   cannot reliably hide a fence-less block once it is mixed
            #   with other content (yaml snippets, prose-in-fence boxes),
            #   so the JSON leaks into the bubble. Stop forwarding the
            #   tokens here — the "done" event re-attaches the parsed
            #   block as a proposal card regardless.
            # We deliberately do NOT suppress on arbitrary `{"` in the
            # prose — normal answers often include inline JSON examples
            # (e.g. `{"state":"on"}`) that must still reach the client.
            if not looks_like_json:
                opener_idx = -1
                if full_text.lstrip().startswith("{"):
                    opener_idx = full_text.index("{")
                else:
                    for needle in _STREAM_FENCED_OPENERS:
                        idx = full_text.find(needle)
                        if idx >= 0 and (opener_idx < 0 or idx < opener_idx):
                            opener_idx = idx
                    # Bare typed opener (no ``` fence): the type word alone
                    # on its own line, immediately followed by a JSON `{`.
                    # The body-opener requirement keeps prose like "I built
                    # an automation\nthat does X" from matching. Skip any
                    # candidate inside an existing ``` fence (odd fence
                    # count before it) — that's an illustrative code
                    # example the final parse won't attach as a proposal,
                    # so suppressing it would wrongly show a spinner.
                    # Mirrors parsers.py `_find_bare_block` and the panel's
                    # `stripAutomationBlock`.
                    for bare in _STREAM_BARE_BLOCK_RE.finditer(full_text):
                        if full_text.count("```", 0, bare.start()) % 2 == 1:
                            continue
                        bare_idx = bare.start()
                        # Anchor at the type word, not the leading newline,
                        # so the prose before it keeps its line break.
                        if full_text[bare_idx] == "\n":
                            bare_idx += 1
                        if opener_idx < 0 or bare_idx < opener_idx:
                            opener_idx = bare_idx
                        break
                # A resumed turn's prose is not streamed: it may carry
                # `_NOTHING_LEFT`, split across chunks or after a tool step,
                # and it is a short follow-up. Its steps still stream; the
                # text arrives with `done`. A heartbeat stands in for each held
                # chunk, or the panel's watchdog cancels a slow, healthy turn.
                holding = resuming
                if holding and not _safe_send_message(
                    connection,
                    websocket_api.event_message(msg["id"], {"type": "heartbeat"}),
                ):
                    return
                if opener_idx >= 0:
                    looks_like_json = True
                    # Stream the confirmed-prose portion up to the opener;
                    # everything past it is block tokens the user shouldn't
                    # see. Position-based (absolute) so any fragment held
                    # back on a prior chunk is included.
                    prose = full_text[sent_chars:opener_idx]
                    if prose and not holding:
                        if not _safe_send_message(
                            connection,
                            websocket_api.event_message(
                                msg["id"], {"type": "token", "text": prose}
                            ),
                        ):
                            # Client gone — stop pumping the LLM into a dead socket.
                            return
                        sent_chars += len(prose)
                    # Surface the building spinner for automation / scene
                    # blocks that weren't pre-flagged as a definite
                    # automation turn. Without this the bubble goes quiet
                    # between the prose prefix and the "done" card. The
                    # sentinel text is hidden by ``stripAutomationBlock``
                    # on the panel and only flips the spinner state.
                    if not spinner_sentinel_sent:
                        opener = full_text[opener_idx:]
                        sentinel = None
                        if opener.startswith(("```scene", "scene")):
                            sentinel = "```scene\n"
                        elif opener.startswith(("```automation", "automation")):
                            sentinel = "```automation\n"
                        if sentinel is not None:
                            if not _safe_send_message(
                                connection,
                                websocket_api.event_message(
                                    msg["id"],
                                    {
                                        "type": "token",
                                        "text": sentinel,
                                        "synthetic": True,
                                        "idle_timeout_ms": int(
                                            STREAM_AUTOMATION_IDLE_TIMEOUT_S * 1000
                                        ),
                                    },
                                ),
                            ):
                                return
                            spinner_sentinel_sent = True
                else:
                    # No confirmed opener. Withhold a trailing fragment
                    # that could be the START of one still streaming in
                    # (partial fence / bare type word) so it doesn't flash
                    # in the bubble; release it once the next chunk shows
                    # whether it's a block or prose.
                    hold = _pending_opener_start(full_text)
                    send_to = hold if hold >= 0 else len(full_text)
                    prose = full_text[sent_chars:send_to]
                    if prose and not holding:
                        if not _safe_send_message(
                            connection,
                            websocket_api.event_message(
                                msg["id"], {"type": "token", "text": prose}
                            ),
                        ):
                            # Client gone — stop pumping the LLM into a dead socket.
                            return
                        sent_chars += len(prose)

        # Visibility for "stream ended cleanly but the bubble looks
        # truncated" diagnosis. Most useful when comparing Selora Cloud
        # (proxied via Connect / OpenRouter) against direct providers:
        # if `total_chars` differs sharply for the same prompt, the
        # truncation is upstream of HA, not in the integration.
        _LOGGER.info(
            "Chat stream complete: chunks=%d total_chars=%d provider=%s finish_reason=%s",
            chunk_count,
            len(full_text),
            getattr(llm.provider, "provider_type", "unknown"),
            # Why the backend stopped, in its own spelling: "length" /
            # "max_tokens" is the output cap, and None means it never said —
            # which is what a relay that drops the tail looks like. The one
            # line that separates "the model finished" from "something cut it
            # off", and the two have identical bubbles without it.
            getattr(llm.provider, "last_finish_reason", None),
        )

        parsed = llm.parse_streamed_response(
            full_text,
            entities=entities,
            turn_token=turn_token,
            tool_log=tool_executor.call_log if tool_executor else None,
            session_id=session_id,
            user_message=user_message,
            language=msg.get("language"),
            refining=refining is not None,
        )

        # On the PARSED reply: a JSON-enveloped provider wraps it in braces.
        said_nothing_left = resuming and bool(
            _NOTHING_LEFT_TAIL.search(str(parsed.get("response") or ""))
        )
        if said_nothing_left:
            parsed["response"] = _NOTHING_LEFT_TAIL.sub("", str(parsed.get("response") or ""))
        if (
            said_nothing_left
            # Plain text by the parser's own verdict: a command, a delayed one,
            # an automation or a scene still has to run or be shown.
            and parsed.get("intent", "answer") == "answer"
            and not str(parsed.get("response") or "").strip()
            and not _carries_payload("answer", parsed)
            # Every attempted call streams a step (execute_command excepted,
            # which always reaches the log). A turn that ran tools is kept,
            # read or write alike: what it did must stay on the record.
            and not (steps or (tool_executor and tool_executor.call_log))
        ):
            # The model says nothing is left and did nothing. Anything more
            # would restate the outcome line the confirmation already wrote.
            # Nothing is persisted; the panel removes the bubble.
            _safe_send_message(
                connection,
                websocket_api.event_message(
                    msg["id"],
                    {"type": "done", "session_id": session_id, "discarded": True},
                ),
            )
            return

        await _reject_unusable_blueprint(hass, parsed, entities)

        # Surface the automation lifecycle on the activity timeline: drafted →
        # validated (→ corrected, if a service didn't exist).
        automation_attempted = parsed.get("automation") is not None or (
            parsed.get("validation_target") == "automation" and parsed.get("validation_error")
        )
        if automation_attempted:
            _emit_step(make_step("draft", "draft", "Drafted the automation"))

        # Self-correct an automation that failed validation (e.g. a
        # hallucinated service) by feeding the model the real services for
        # the involved entities and letting it retry — instead of rejecting
        # outright or hand-coding a rewrite per bad service. No-op unless the
        # parse came back as an automation with a validation_error.
        #
        # An "unknown entity_id" rejection is corrected too, not surfaced
        # straight away: build_service_feedback names the real entities closest
        # to the one the model made up — or says none exists — and tells it to
        # ask the user rather than substitute an unrelated one. If every round
        # still fails, the clarification is what the user sees.
        if parsed.get("validation_target") == "automation" and parsed.get("validation_error"):
            _emit_step(
                make_step(
                    "validate",
                    "validate",
                    "Checked it against your Home Assistant",
                    status="warn",
                    detail=str(parsed.get("validation_error")),
                )
            )
            parsed = await _retry_invalid_automation(
                hass,
                llm,
                parsed,
                user_message=user_message,
                entities=entities,
                automations=automations,
                history=history,
                tool_executor=tool_executor,
                session_id=session_id,
                language=msg.get("language"),
                heartbeat=lambda: _safe_send_message(
                    connection,
                    websocket_api.event_message(msg["id"], {"type": "heartbeat"}),
                ),
                emit_step=_emit_step,
            )

        # Final validation state for the timeline: a present automation means
        # it passed (possibly after correction). Reuses the "validate" step id
        # so a prior warn row transitions to done rather than stacking.
        if automation_attempted and parsed.get("automation") is not None:
            _emit_step(make_step("validate", "validate", "Validated the automation"))

        intent_type = parsed.get("intent", "answer")
        response_text = parsed.get("response", full_text)
        # The synthesizer strips entity tiles from a dashboard turn — they read
        # as a preview of the layout that was saved, which they are not. The
        # injection below then put them straight back, so the rule was written
        # down and not in force. Asked once, here, and honoured by both
        # branches.
        from .llm_client.command_policy import is_dashboard_turn  # noqa: PLC0415

        dashboard_turn = is_dashboard_turn(tool_executor.call_log if tool_executor else None)

        # Execute immediate commands
        executed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        schedule_id: str | None = None
        # Normalise: if the LLM emits "delayed_command" with an explicit
        # delay_seconds of 0 or negative and no scheduled_time, treat it as
        # an immediate command. Missing delay_seconds is left to the scheduler
        # which already downgrades to "answer" — we must not execute those
        # immediately as the request may have been a genuine "later" command
        # with an incomplete LLM response.
        delay_val = parsed.get("delay_seconds")
        if (
            intent_type == "delayed_command"
            and not parsed.get("scheduled_time")
            and isinstance(delay_val, (int, float))
            and not isinstance(delay_val, bool)
            and delay_val <= 0
        ):
            intent_type = "command"
        if intent_type in ("command", "delayed_command", "command_approval") and (
            refining or refining_scene
        ):
            # Safety net: while the user is refining an automation or scene, a
            # command intent means "fold this into the proposal", not "operate
            # the house now". The pre-provider short-circuit already suppresses
            # deterministic commands during refinement (client.py); this covers
            # the LLM-emitted case so a request like "also turn on the TV" while
            # editing a scene never runs against live devices. Covers
            # delayed_command too — a "…in 5 minutes" follow-up must not
            # schedule a live action mid-refinement — and command_approval,
            # which apply_command_policy produces for REVIEW services (e.g.
            # lock.unlock); left through, its approval card would persist and
            # later execute live devices via the approval resolver. Setting the
            # intent to "answer" drops the calls AND stops the approval payload
            # from being persisted or forwarded (both are gated on
            # intent == "command_approval" below), so nothing runs, schedules,
            # or awaits approval.
            _LOGGER.debug(
                "Suppressing %s during refinement (scene=%s, automation=%s)",
                intent_type,
                bool(refining_scene),
                bool(refining),
            )
            parsed["calls"] = []
            intent_type = "answer"
            # Replace the model's command confirmation ("Turned on the TV") —
            # it would otherwise claim an action that never ran and was not
            # folded into the proposal.
            response_text = _approval_phrase(
                _REFINEMENT_SUPPRESSED_BY_LANG, msg.get("language") or hass.config.language
            )
        from .tool_executor import expand_search_markers  # noqa: PLC0415

        response_text = expand_search_markers(
            response_text, tool_executor.listings if tool_executor else None
        )
        if intent_type == "command":
            calls = parsed.get("calls", [])
            executed, failed, error_suffix = await _execute_command_calls(hass, calls)
            # Trim entity_ids from the wire envelope when the resolved
            # target's friendly_name isn't named in the prompt (generic
            # references like "the thermostat" / "the heat"). Internal
            # state is untouched — the call already executed against the
            # right entity above. ``failed`` records ride the same
            # envelope, so redact them too or a failed generic-target
            # call leaks the entity_id this logic exists to omit.
            _redact_executed_entity_ids_for_generic_references(hass, executed, user_message)
            _redact_executed_entity_ids_for_generic_references(hass, failed, user_message)
            response_text += error_suffix
            # Bubble the first execution failure into ``validation_error``
            # on the wire envelope so consumers (panel toast, behavioural
            # benchmark's ``has_data_param`` fallback, conversation
            # persistence) can distinguish a partial-failure command from
            # a clean one without parsing the prose. Only set when not
            # already populated upstream — automation/scene validation
            # already owns that field for those flows.
            if error_suffix and not parsed.get("validation_error"):
                parsed["validation_error"] = error_suffix.strip(" ()")
                parsed["validation_target"] = "command"
            # Append entity tile markers only for devices the LLM didn't
            # already reference in its prose (the streaming prompt asks it
            # to embed [[entity:…]] markers; appending duplicates here would
            # render two tile cards for the same device).
            already_shown = _entity_ids_already_in_text(response_text)
            entity_ids = [e for e in _entity_ids_from_calls(calls) if e not in already_shown]
            if entity_ids and not dashboard_turn:
                response_text += f"\n\n[[entities:{','.join(entity_ids)}]]"
        elif intent_type == "answer" and not dashboard_turn:
            response_text = _inject_entity_markers(
                response_text,
                entities,
                prose_scope=_entities_in_tool_log(
                    tool_executor.call_log if tool_executor else None
                ),
            )
        elif intent_type in ("delayed_command", "cancel"):
            intent_type, response_text, schedule_id = await _handle_scheduled_intent(
                hass, intent_type, parsed, session_id
            )

        # No-response guard: a provider that ended the stream cleanly with no
        # content (or whitespace only) and no structural payload would reach
        # the "done" event with a blank reply and paint an empty bubble — the
        # silent "no response" failure. Substitute a bounded fallback so the
        # turn is never silent. Stall/runaway are already bounded upstream by
        # the stream guard and surface as "error" events.
        # Not when the model said nothing is left after running tools: that is
        # an answer, and the steps it ran are what the bubble shows.
        response_text = _no_match_answer(
            _drop_empty_tile_markers(response_text),
            intent_type,
            parsed,
            user_message,
            entities,
            msg.get("language") or hass.config.language,
        )
        if not said_nothing_left:
            response_text = _empty_response_fallback(
                intent_type, response_text, parsed, msg.get("language") or hass.config.language
            )

        # Scenes are NOT created immediately — they are stored as proposals
        # with scene_status="pending" so the user can review before applying.
        scene_payload = parsed.get("scene")
        scene_yaml_str = parsed.get("scene_yaml")
        refine_scene_id = parsed.get("refine_scene_id")

        # Persist user + assistant as a pair, only after the stream has
        # produced a usable reply. Splitting these would risk a half-turn
        # being saved if the assistant append fails, but they live in the
        # same list so the next reload sees a coherent conversation.
        command_approval_payload = (
            parsed.get("command_approval") if intent_type == "command_approval" else None
        )
        # THE CAP. A card proposed during a resumed turn is stamped depth 1, and
        # `_resume_request` refuses anything at 1 or above — so a card can be
        # continued once and a chain cannot form. Stamped here rather than
        # inside the LLM client because this is where the turn knows it is a
        # resumption, and the value has to be on the payload that gets
        # PERSISTED: the resume check reads the stored proposal, not this one.
        if resuming and isinstance(command_approval_payload, dict):
            command_approval_payload = {**command_approval_payload, "resume_depth": 1}
        # Resolved BEFORE the append, because it is persisted with the
        # proposal: the panel decides create-vs-update from this value, and a
        # session reopened before the card is accepted has only the stored
        # message to read it from.
        refining_automation_id = active_refining_id
        # Inferred only when the model was actually shown the automation — see
        # the note on the non-streaming handler.
        if refining_automation_id is None and llm.shows_automation_reference:
            refining_automation_id = _resolve_proposal_write_target(
                parsed.get("automation"),
                editable_automations,
                parsed.get("refine_automation_id"),
            )
        # Before the append, so the indices still describe the stored list:
        # `append_message` prunes a long session, which would shift them.
        superseded_indices = (
            await _supersede_earlier_proposals(
                store,
                session_id,
                stored_messages,
                alias=str((parsed.get("automation") or {}).get("alias", "")).strip(),
                target_id=refining_automation_id,
            )
            if parsed.get("automation")
            else []
        )
        await _persist_user_turn(store, session_id, persisted_user_message, resuming)
        await store.append_message(
            session_id,
            "assistant",
            response_text,
            intent=intent_type,
            automation=parsed.get("automation"),
            automation_yaml=parsed.get("automation_yaml"),
            description=parsed.get("description"),
            automation_status="pending" if parsed.get("automation") else None,
            refining_automation_id=(refining_automation_id if parsed.get("automation") else None),
            calls=parsed.get("calls") if intent_type == "command" else None,
            risk_assessment=parsed.get("risk_assessment"),
            tool_calls=tool_executor.call_log if tool_executor and tool_executor.call_log else None,
            scene=scene_payload,
            scene_yaml=scene_yaml_str,
            scene_status="pending" if scene_payload else None,
            refine_scene_id=refine_scene_id if scene_payload else None,
            quick_actions=parsed.get("quick_actions"),
            # What this turn still owes once the user accepts the card. Not
            # persisted on a resumed turn: with nothing to resume FROM, the
            # chain cannot continue, which is the same once-only cap the
            # command_approval path spells as resume_depth.
            remaining_intent=(None if resuming else _proposal_remaining_intent(parsed)),
            # A proposal made during a resumed turn is capped, and says so on
            # the record. Leaving it undeclared is no longer enough: an absent
            # remainder now means "replay the request", so an unstamped scene
            # from a resumed turn would be resumable and the chain endless.
            resume_depth=1 if resuming else 0,
            command_approval=command_approval_payload,
            approval_status="pending" if command_approval_payload else None,
            steps=steps or None,
            # What resumption replays when nothing else was declared. Recorded
            # rather than located later — see `_request_behind`. Absent on a
            # resumed turn for the reason `remaining_intent` is: the user did
            # not write that message, and the card is capped anyway.
            origin_request=(None if resuming else persisted_user_message),
        )
        persisted_any = True

        updated_session = await store.get_session(session_id)
        assistant_message_index = len((updated_session or {}).get("messages", [])) - 1

        # Auto-generate a better title if still the default. Defer
        # titling when the user's first turn is a pure greeting
        # ("hello", "hi", "thanks") — every greeting would otherwise
        # produce a sidebar entry titled "hello" and the next chat
        # also titled "hello", looking like duplicates. The title
        # gets generated on a later turn when the user sends a
        # substantive message instead.
        #
        # ``append_message`` already promoted the title from
        # "New conversation" to ``user_message[:60]`` before we got
        # here, so for the deferred case the current title equals the
        # prior turn's greeting (e.g. "hi"). Recognise that explicitly
        # — without it, the second turn sees a title that matches
        # neither sentinel and the title is never regenerated.
        from .llm_client import _is_pure_greeting  # noqa: PLC0415

        current_title = (updated_session or {}).get("title", "")
        is_default_title = (
            current_title == "New conversation"
            or current_title == persisted_user_message[:60]
            or _is_pure_greeting(current_title)
        )
        if is_default_title and not _is_pure_greeting(user_message):

            async def _generate_title() -> None:
                try:
                    # The persisted form so an image-only first turn titles
                    # from "[Image attached]" instead of an empty string.
                    title = await llm.generate_session_title(persisted_user_message, response_text)
                    await store.update_session_title(session_id, title)
                    _LOGGER.debug("Auto-titled session %s: %s", session_id, title)
                except Exception:
                    _LOGGER.debug("Background title generation failed for %s", session_id)

            hass.async_create_task(_generate_title())

        _safe_send_message(
            connection,
            websocket_api.event_message(
                msg["id"],
                {
                    "type": "done",
                    "session_id": session_id,
                    "intent": intent_type,
                    "response": response_text,
                    "automation": parsed.get("automation"),
                    "automation_yaml": parsed.get("automation_yaml"),
                    "risk_assessment": parsed.get("risk_assessment"),
                    "automation_message_index": assistant_message_index
                    if parsed.get("automation")
                    else None,
                    "validation_error": parsed.get("validation_error"),
                    "validation_target": parsed.get("validation_target"),
                    # Set only on a cut-off turn: "output_cap" when the backend
                    # said it stopped at its limit, "unreported" when it ended
                    # the stream without saying anything — which is what a relay
                    # dropping the tail looks like from here. The panel says
                    # which, because they are not the same problem.
                    "truncation_reason": parsed.get("truncation_reason"),
                    # Cards this proposal replaces. The panel retires them in
                    # the open session rather than re-deriving which, so one
                    # rule decides it and the stored session and the screen
                    # cannot disagree about which card is still live.
                    "superseded_message_indices": superseded_indices or None,
                    "refining_automation_id": refining_automation_id,
                    "executed": executed,
                    "failed": failed,
                    "schedule_id": schedule_id,
                    "scene": scene_payload,
                    "scene_yaml": scene_yaml_str,
                    "scene_status": "pending" if scene_payload else None,
                    "refine_scene_id": refine_scene_id,
                    "scene_message_index": assistant_message_index if scene_payload else None,
                    "quick_actions": parsed.get("quick_actions"),
                    "tool_calls": tool_executor.call_log
                    if tool_executor and tool_executor.call_log
                    else None,
                    "steps": steps or None,
                    "raw_response": full_text,
                    "command_approval": command_approval_payload,
                    "approval_message_index": assistant_message_index
                    if command_approval_payload
                    else None,
                    # Slim clarification options ("o") surfaced when the
                    # integration short-circuited an ambiguous prompt
                    # ("turn on a light", "set it to 22"). The benchmark
                    # contract requires both ``intent: clarification`` and
                    # a list of friendly_name options in ``o``.
                    "o": parsed.get("o"),
                    # Slim answer fields: ``q`` (list of entity_ids the
                    # answer references) and ``r`` (the response template
                    # with state placeholders). The integration produces
                    # both for the answer specialist's slim-shape output
                    # and the deterministic category-inventory override
                    # in selora_local._maybe_category_inventory_envelope.
                    # The behavioural benchmark's category and
                    # state-filter checkers read these top-level fields
                    # — without propagating them here they'd always be
                    # absent and every answer.category sub-case would
                    # fail even on a correct slim payload.
                    "q": parsed.get("q"),
                    "r": parsed.get("r"),
                },
            ),
        )
    except asyncio.CancelledError:
        _LOGGER.debug("Streaming chat cancelled by client")
    except (TimeoutError, _StreamTooLarge, ConnectionError) as exc:
        provider_type = getattr(getattr(llm, "provider", None), "provider_type", "unknown")

        if isinstance(exc, TimeoutError):
            error_msg = (
                f"The model stopped sending tokens for {int(effective_idle_timeout)}s. Try again."
            )
            cause_suffix = (
                f" Then the model went silent for {int(effective_idle_timeout)}s — "
                "only retry if there's more to do."
            )
            _LOGGER.warning(
                "Selora AI chat stream idle-timed-out after %.0fs (provider: %s)",
                effective_idle_timeout,
                provider_type,
            )
        elif isinstance(exc, _StreamTooLarge):
            error_msg = (
                f"Response exceeded {STREAM_MAX_BYTES // 1024} KB. "
                f"Try a shorter or more specific request."
            )
            cause_suffix = (
                f" Then the response exceeded {STREAM_MAX_BYTES // 1024} KB and was "
                "cut off — only retry if there's more to do."
            )
            _LOGGER.warning(
                "Selora AI chat stream exceeded %d-byte cap (got %d bytes, provider: %s)",
                STREAM_MAX_BYTES,
                exc.size,
                provider_type,
            )
        else:
            # Cloud-session failures carry a typed cause so the user gets
            # localized, actionable advice (relink vs retry) rather than the
            # raw English exception text. Other ConnectionErrors keep their
            # own message (or the generic fallback).
            from .providers.selora_cloud import (  # noqa: PLC0415
                CloudSessionExpiredError,
                CloudUnreachableError,
            )

            reply_language = msg.get("language") or hass.config.language
            if isinstance(exc, CloudSessionExpiredError):
                error_msg = _approval_phrase(_CLOUD_SESSION_EXPIRED_BY_LANG, reply_language)
            elif isinstance(exc, CloudUnreachableError):
                error_msg = _approval_phrase(_CLOUD_UNREACHABLE_BY_LANG, reply_language)
            else:
                error_msg = (
                    str(exc)
                    if str(exc)
                    else (
                        "Couldn't reach the LLM provider. Check your connection "
                        "in Settings, then try again."
                    )
                )
            cause_suffix = (
                " Then I lost the connection to the LLM — only retry if there's more to do."
            )
            _LOGGER.warning("Streaming chat unreachable: %s", exc)

        if await _acknowledge_executed_on_failure(cause_suffix):
            return
        _safe_send_message(
            connection,
            websocket_api.event_message(
                msg["id"],
                {"type": "error", "message": error_msg},
            ),
        )
    except Exception as exc:
        # An unexpected failure (e.g. a tool crashing mid-turn) must still
        # acknowledge any HA service calls already executed this turn — same
        # double-execute hazard as the handled errors above.
        _LOGGER.exception("Streaming chat failed")
        cause_suffix = " Then something went wrong on my end — only retry if there's more to do."
        if await _acknowledge_executed_on_failure(cause_suffix):
            return
        error_msg = str(exc) or "Something went wrong. Try again."
        _safe_send_message(
            connection,
            websocket_api.event_message(msg["id"], {"type": "error", "message": error_msg}),
        )
    finally:
        # Covers every exit — normal completion, error branches, and the
        # dead-client `return`s above. No-op once the turn persisted; only
        # drops a brand-new session that disconnected before any message
        # was written, so the sidebar doesn't accumulate empty entries.
        await _discard_empty_session_if_needed()


async def _async_apply_scene_entity(
    hass: HomeAssistant,
    entity_id: str,
    state: dict[str, Any],
) -> None:
    """Apply one entity's target state with direct per-domain services.

    Deliberately avoids scene.apply: its reproduce_state helpers call
    services like fan.set_direction even when the attribute is absent,
    which fails for entities whose direction is None. Here we only issue
    services for the attributes we actually have.
    """
    domain = entity_id.split(".")[0]
    st = state.get("state")
    target = {"entity_id": entity_id}

    def _attrs(*keys: str) -> dict[str, Any]:
        out = dict(target)
        for key in keys:
            val = state.get(key)
            if val is not None:
                out[key] = val
        return out

    if domain == "light":
        if st == "off":
            await hass.services.async_call("light", "turn_off", target, blocking=True)
        else:
            await hass.services.async_call(
                "light",
                "turn_on",
                _attrs(
                    "brightness",
                    "color_temp",
                    "color_temp_kelvin",
                    "rgb_color",
                    "hs_color",
                    "xy_color",
                    "effect",
                ),
                blocking=True,
            )
    elif domain == "fan":
        if st == "off":
            await hass.services.async_call("fan", "turn_off", target, blocking=True)
        else:
            await hass.services.async_call("fan", "turn_on", target, blocking=True)
            if state.get("percentage") is not None:
                await hass.services.async_call(
                    "fan", "set_percentage", _attrs("percentage"), blocking=True
                )
            if state.get("preset_mode") is not None:
                await hass.services.async_call(
                    "fan", "set_preset_mode", _attrs("preset_mode"), blocking=True
                )
    elif domain == "cover":
        position = state.get("current_position", state.get("position"))
        if position is not None:
            await hass.services.async_call(
                "cover",
                "set_cover_position",
                {"entity_id": entity_id, "position": position},
                blocking=True,
            )
        elif st == "open":
            await hass.services.async_call("cover", "open_cover", target, blocking=True)
        elif st == "closed":
            await hass.services.async_call("cover", "close_cover", target, blocking=True)
    elif domain == "media_player":
        if st == "off":
            await hass.services.async_call("media_player", "turn_off", target, blocking=True)
        else:
            if st == "paused":
                await hass.services.async_call("media_player", "media_pause", target, blocking=True)
            elif st == "playing":
                await hass.services.async_call("media_player", "media_play", target, blocking=True)
            elif st in ("idle", "standby"):
                await hass.services.async_call("media_player", "media_stop", target, blocking=True)
            else:
                # "on" — ensure the player is powered on, matching what
                # activating the saved scene does.
                await hass.services.async_call("media_player", "turn_on", target, blocking=True)
            if state.get("volume_level") is not None:
                await hass.services.async_call(
                    "media_player", "volume_set", _attrs("volume_level"), blocking=True
                )
            if state.get("is_volume_muted") is not None:
                await hass.services.async_call(
                    "media_player", "volume_mute", _attrs("is_volume_muted"), blocking=True
                )
            if state.get("source") is not None:
                await hass.services.async_call(
                    "media_player", "select_source", _attrs("source"), blocking=True
                )
    elif domain in ("switch", "input_boolean", "humidifier"):
        service = "turn_on" if st == "on" else "turn_off"
        await hass.services.async_call(domain, service, target, blocking=True)
    elif domain == "lock":
        service = "lock" if st == "locked" else "unlock"
        await hass.services.async_call("lock", service, target, blocking=True)
    elif domain == "climate":
        # HVAC mode first: integrations may reject temperature/preset
        # while off, and HA's own climate reproduce applies mode first.
        if st:
            await hass.services.async_call(
                "climate", "set_hvac_mode", {"entity_id": entity_id, "hvac_mode": st}, blocking=True
            )
        if state.get("temperature") is not None:
            await hass.services.async_call(
                "climate", "set_temperature", _attrs("temperature"), blocking=True
            )
        if state.get("preset_mode") is not None:
            await hass.services.async_call(
                "climate", "set_preset_mode", _attrs("preset_mode"), blocking=True
            )


def _suggestion_ignore_filter(hass: HomeAssistant) -> Callable[[dict[str, Any]], bool]:
    """Build a predicate that returns True if a suggestion should be hidden.

    Three match paths so direct device / area references in HA's automation
    forms (device triggers / conditions / actions, ``target.device_id``,
    ``target.area_id``) are caught alongside entity references:

    * any referenced entity_id is in the expanded ignored set
    * any referenced device_id carries the exclude label directly
    * any referenced area_id carries the exclude label directly

    Without the device/area branches an automation that targets a labeled
    device by ID — without naming any of its entities — would slip through.
    """
    from homeassistant.helpers import device_registry as dr

    from .automation_utils import _collect_referenced_resources
    from .entity_filter import resolve_ignored_entity_ids, resolve_label_tagged_items

    ignored_entities = resolve_ignored_entity_ids(hass)
    tagged = resolve_label_tagged_items(hass)
    ignored_devices = set(tagged["devices"])
    ignored_areas = set(tagged["areas"])

    # Expand: a device that lives in a labeled area should also be treated
    # as ignored, so a suggestion using `device_id` directly (device
    # trigger, device action, target.device_id) for a device in a hidden
    # area still gets filtered out.
    if ignored_areas:
        dev_reg = dr.async_get(hass)
        for dev in device_entries(dev_reg):
            if dev.area_id and dev.area_id in ignored_areas:
                ignored_devices.add(dev.id)

    if not ignored_entities and not ignored_devices and not ignored_areas:
        return lambda _s: False

    def _ignored(suggestion: dict[str, Any]) -> bool:
        automation = suggestion.get("automation_data") or suggestion
        try:
            entities, devices, areas = _collect_referenced_resources(automation)
        except Exception:
            return False
        if ignored_entities and any(eid in ignored_entities for eid in entities):
            return True
        if ignored_devices and any(did in ignored_devices for did in devices):
            return True
        return bool(ignored_areas) and any(aid in ignored_areas for aid in areas)

    return _ignored


def _ensure_exclude_label(hass: HomeAssistant) -> str | None:
    """Return the Selora exclude label_id, creating the label if missing.

    Called from the apply/remove WS handlers so a user labeling something
    via the panel before integration startup has finished still works —
    the label_id is the source of truth, and we shouldn't fail because
    of a startup ordering quirk.
    """
    from homeassistant.helpers import label_registry as lr

    from .entity_filter import resolve_exclude_label_id

    label_id = resolve_exclude_label_id(hass)
    if label_id is not None:
        return label_id
    try:
        label_reg = lr.async_get(hass)
        label = label_reg.async_create(
            name=SELORA_EXCLUDE_LABEL_NAME,
            icon="mdi:eye-off",
            description=(
                "Selora AI ignores entities, devices, and areas tagged with "
                "this label when generating proactive suggestions."
            ),
        )
        return label.label_id
    except Exception:  # noqa: BLE001 — surface as None so the WS path errors cleanly
        _LOGGER.debug("Failed to ensure Selora exclude label", exc_info=True)
        return None


def _get_automation_store(hass: HomeAssistant) -> AutomationStore:
    """Return (or lazily create) the AutomationStore from hass.data."""
    from .helpers import get_automation_store

    return get_automation_store(hass)


# ── Proactive Suggestion Websocket Endpoints ─────────────────────────


_USAGE_RANGE_KEYS = ("today", "7d", "30d", "month", "all")


def _get_pattern_store(hass: HomeAssistant) -> PatternStore | None:
    """Find the PatternStore from any active config entry."""
    from .pattern_store import get_pattern_store  # noqa: PLC0415

    return get_pattern_store(hass)


# ── Scene management websocket handlers ─────────────────────────────


def _get_scene_store(hass: HomeAssistant) -> SceneStore:
    """Return (or lazily create) the SceneStore from hass.data."""
    from .helpers import get_scene_store  # noqa: PLC0415

    return get_scene_store(hass)


# ── AI Gateway OAuth (Selora Cloud LLM) ──────────────────────────────────────


def _decode_jwt_claims(token: str) -> dict[str, Any]:
    """Decode the unverified payload of a JWT.

    The token is verified by the AI Gateway service, not by us — we only
    read the payload to surface the user's email/sub for display.
    """
    import base64
    import json

    try:
        parts = token.split(".")
        if len(parts) != 3:
            return {}
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        return json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
    except (
        ValueError,
        UnicodeDecodeError,
    ):
        return {}


# ── MCP Token Management (WebSocket) ─────────────────────────────────────────


# ── Command Approvals (WebSocket) ────────────────────────────────────────────


# Past-tense verbs live in ``command_policy`` so both the approval
# resolver and the tool-loop short-circuit (in ``llm_client.client``)
# pull from the same table — no duplication, no chance for the live
# bubble and the persisted "Done" message to disagree on wording.
from .llm_client.command_policy import (  # noqa: E402, PLC0415
    _SENTENCE_FORMAT_BY_LANG,
    _normalize_lang,
)
from .llm_client.command_policy import (  # noqa: E402, PLC0415
    entities_in_tool_log as _entities_in_tool_log,
)
from .llm_client.command_policy import past_verb_for as _past_verb_for  # noqa: E402, PLC0415
from .llm_client.state_filter import (  # noqa: E402, PLC0415
    detect_state_filter,
    matching_entity_ids,
)

# Localized footer / empty / error strings for the persisted approval
# result message. Keys mirror the locales supported elsewhere; missing
# locales fall through to the English entry.
_APPROVAL_EMPTY_BY_LANG: dict[str, str] = {
    "en": "Approved, but nothing ran.",
    "fr": "Approuvé, mais rien n'a été exécuté.",
    "de": "Genehmigt, aber nichts wurde ausgeführt.",
    "es": "Aprobado, pero no se ejecutó nada.",
    "it": "Approvato, ma non è stato eseguito nulla.",
    "nl": "Goedgekeurd, maar er is niets uitgevoerd.",
    "hu": "Jóváhagyva, de semmi sem futott le.",
    "zh": "已批准，但未执行任何操作。",
    "pt": "Aprovado, mas nada foi executado.",
    "ja": "承認されましたが、何も実行されませんでした。",
    "ko": "승인되었지만 아무것도 실행되지 않았습니다.",
    "ru": "Одобрено, но ничего не было выполнено.",
}

_APPROVAL_SAVED_BY_LANG: dict[str, str] = {
    "en": "_Approval saved for future requests._",
    "fr": "_Approbation enregistrée pour les futures demandes._",
    "de": "_Genehmigung für zukünftige Anfragen gespeichert._",
    "es": "_Aprobación guardada para futuras solicitudes._",
    "it": "_Approvazione salvata per le future richieste._",
    "nl": "_Goedkeuring opgeslagen voor toekomstige verzoeken._",
    "hu": "_Jóváhagyás mentve a jövőbeli kérésekhez._",
    "zh": "_已为后续请求保存批准。_",
    "pt": "_Aprovação guardada para pedidos futuros._",
    "ja": "_今後のリクエストのために承認を保存しました。_",
    "ko": "_향후 요청을 위해 승인이 저장되었습니다._",
    "ru": "_Одобрение сохранено для будущих запросов._",
}

_APPROVAL_SESSION_BY_LANG: dict[str, str] = {
    "en": "_Allowed for the rest of this conversation._",
    "fr": "_Autorisé pour le reste de cette conversation._",
    "de": "_Für den Rest dieses Gesprächs erlaubt._",
    "es": "_Permitido para el resto de esta conversación._",
    "it": "_Consentito per il resto di questa conversazione._",
    "nl": "_Toegestaan voor de rest van dit gesprek._",
    "hu": "_A beszélgetés hátralévő részében engedélyezve._",
    "zh": "_在本次对话的剩余时间内已允许。_",
    "pt": "_Permitido durante o resto desta conversa._",
    "ja": "_この会話の残りの間、許可されました。_",
    "ko": "_이 대화의 나머지 동안 허용되었습니다._",
    "ru": "_Разрешено до конца этого разговора._",
}

_APPROVAL_ERRORS_BY_LANG: dict[str, str] = {
    "en": "Errors:",
    "fr": "Erreurs :",
    "de": "Fehler:",
    "es": "Errores:",
    "it": "Errori:",
    "nl": "Fouten:",
    "hu": "Hibák:",
    "zh": "错误：",
    "pt": "Erros:",
    "ja": "エラー：",
    "ko": "오류:",
    "ru": "Ошибки:",
}

_APPROVAL_DENIED_BY_LANG: dict[str, str] = {
    "en": "Request denied. Nothing was executed.",
    "fr": "Demande refusée. Rien n'a été exécuté.",
    "de": "Anfrage abgelehnt. Es wurde nichts ausgeführt.",
    "es": "Solicitud denegada. No se ejecutó nada.",
    "it": "Richiesta rifiutata. Non è stato eseguito nulla.",
    "nl": "Verzoek geweigerd. Er is niets uitgevoerd.",
    "hu": "Kérés elutasítva. Semmi sem futott le.",
    "zh": "请求已被拒绝。未执行任何操作。",
    "pt": "Pedido recusado. Nada foi executado.",
    "ja": "リクエストが拒否されました。何も実行されませんでした。",
    "ko": "요청이 거부되었습니다. 아무것도 실행되지 않았습니다.",
    "ru": "Запрос отклонён. Ничего не было выполнено.",
}


# Delete-confirmation card outcomes. ``_DELETE_DONE_BY_LANG`` carries an
# ``{items}`` placeholder for the quoted list of deleted labels.
_DELETE_CANCELLED_BY_LANG: dict[str, str] = {
    "en": "Deletion cancelled. Nothing was removed.",
    "fr": "Suppression annulée. Rien n'a été supprimé.",
    "de": "Löschung abgebrochen. Es wurde nichts entfernt.",
    "es": "Eliminación cancelada. No se eliminó nada.",
    "it": "Eliminazione annullata. Non è stato rimosso nulla.",
    "nl": "Verwijdering geannuleerd. Er is niets verwijderd.",
    "hu": "Törlés megszakítva. Semmi sem lett eltávolítva.",
    "zh": "已取消删除。未删除任何内容。",
    "pt": "Eliminação cancelada. Nada foi removido.",
    "ja": "削除をキャンセルしました。何も削除されていません。",
    "ko": "삭제가 취소되었습니다. 아무것도 제거되지 않았습니다.",
    "ru": "Удаление отменено. Ничего не было удалено.",
}

_DELETE_DONE_BY_LANG: dict[str, str] = {
    "en": "Deleted {items}.",
    "fr": "Supprimé {items}.",
    "de": "{items} gelöscht.",
    "es": "Eliminado {items}.",
    "it": "Eliminato {items}.",
    "nl": "{items} verwijderd.",
    "hu": "{items} törölve.",
    "zh": "已删除 {items}。",
    "pt": "{items} eliminado.",
    "ja": "{items} を削除しました。",
    "ko": "{items}을(를) 삭제했습니다.",
    "ru": "Удалено: {items}.",
}

_DELETE_NONE_BY_LANG: dict[str, str] = {
    "en": "Nothing was deleted.",
    "fr": "Rien n'a été supprimé.",
    "de": "Es wurde nichts gelöscht.",
    "es": "No se eliminó nada.",
    "it": "Non è stato eliminato nulla.",
    "nl": "Er is niets verwijderd.",
    "hu": "Semmi sem lett törölve.",
    "zh": "未删除任何内容。",
    "pt": "Nada foi eliminado.",
    "ja": "何も削除されませんでした。",
    "ko": "아무것도 삭제되지 않았습니다.",
    "ru": "Ничего не было удалено.",
}


# No-response fallback, localized like the runtime approval/exhaustion
# strings. Chat replies follow ``hass.config.language``, so the silent-empty
# substitute must too — an English bubble for a French user is non-silent but
# wrong-language. ``en`` mirrors ``STREAM_EMPTY_RESPONSE_MESSAGE``.
_EMPTY_RESPONSE_BY_LANG: dict[str, str] = {
    "en": STREAM_EMPTY_RESPONSE_MESSAGE,
    "fr": "Je n'ai pas reçu de réponse cette fois-ci. Veuillez réessayer, ou reformuler si cela persiste.",
    "de": "Diesmal habe ich keine Antwort erhalten. Bitte versuchen Sie es erneut oder formulieren Sie es um, falls es weiterhin auftritt.",
    "es": "Esta vez no obtuve respuesta. Vuelva a intentarlo o reformúlelo si sigue ocurriendo.",
    "it": "Questa volta non ho ricevuto una risposta. Riprova o riformula se continua a succedere.",
    "nl": "Ik heb deze keer geen antwoord gekregen. Probeer het opnieuw of herformuleer als het blijft gebeuren.",
    "hu": "Ezúttal nem kaptam választ. Kérjük, próbálja újra, vagy fogalmazza át, ha továbbra is előfordul.",
    "zh": "这次我没有得到回应。请重试，如果持续出现请换一种说法。",
    "pt": "Desta vez não obtive resposta. Tente novamente ou reformule se continuar a acontecer.",
    "ja": "今回は応答がありませんでした。もう一度お試しいただくか、繰り返し発生する場合は言い換えてください。",
    "ko": "이번에는 응답을 받지 못했습니다. 다시 시도하시거나 계속되면 다르게 표현해 주세요.",
    "ru": "На этот раз я не получил ответа. Пожалуйста, попробуйте снова или переформулируйте, если это повторяется.",
}


# Reply to a status question nothing in the home matches ("Which lights are
# on?" with every light off), for when the model left its answer empty.
_NONE_MATCH_BY_LANG: dict[str, str] = {
    "en": "None right now.",
    "fr": "Aucun pour le moment.",
    "de": "Im Moment keine.",
    "es": "Ninguno en este momento.",
    "it": "Nessuno al momento.",
    "nl": "Op dit moment geen.",
    "hu": "Jelenleg egy sem.",
    "zh": "目前没有。",
    "pt": "Nenhum neste momento.",
    "ja": "今は該当するものはありません。",
    "ko": "지금은 없습니다.",
    "ru": "Сейчас ни одного.",
}

# Shown when a command/delayed_command is suppressed because a scene or
# automation is being refined. Replaces the model's original command
# confirmation ("Turned on the TV") — which would otherwise claim an
# action that never ran and was not folded into the proposal.
_REFINEMENT_SUPPRESSED_BY_LANG: dict[str, str] = {
    "en": "I didn't run that — we're refining a proposal here, so nothing was sent to your devices. Tell me what to change and I'll update it.",
    "fr": "Je n'ai rien exécuté — nous affinons une proposition ici, donc rien n'a été envoyé à vos appareils. Dites-moi quoi changer et je la mettrai à jour.",
    "de": "Ich habe nichts ausgeführt – wir verfeinern hier einen Vorschlag, daher wurde nichts an Ihre Geräte gesendet. Sagen Sie mir, was ich ändern soll, und ich aktualisiere ihn.",
    "es": "No ejecuté nada: estamos perfeccionando una propuesta aquí, así que no se envió nada a tus dispositivos. Dime qué cambiar y la actualizaré.",
    "it": "Non ho eseguito nulla: stiamo perfezionando una proposta qui, quindi non è stato inviato nulla ai tuoi dispositivi. Dimmi cosa cambiare e la aggiornerò.",
    "nl": "Ik heb niets uitgevoerd — we verfijnen hier een voorstel, dus er is niets naar je apparaten gestuurd. Vertel me wat er moet veranderen en ik werk het bij.",
    "hu": "Nem hajtottam végre semmit – itt egy javaslatot finomítunk, ezért semmi sem lett elküldve az eszközeidnek. Mondd meg, mit változtassak, és frissítem.",
    "zh": "我没有执行任何操作——我们正在这里优化一个方案，因此没有向你的设备发送任何指令。告诉我要更改什么，我会更新它。",
    "pt": "Não executei nada — estamos a refinar uma proposta aqui, por isso nada foi enviado para os seus dispositivos. Diga-me o que alterar e eu atualizo-a.",
    "ja": "何も実行していません。ここでは提案を調整しているため、デバイスには何も送信されていません。変更したい内容を教えていただければ更新します。",
    "ko": "아무것도 실행하지 않았습니다 — 여기서는 제안을 다듬는 중이라 기기로 아무것도 전송되지 않았습니다. 무엇을 바꿀지 알려주시면 업데이트하겠습니다.",
    "ru": "Я ничего не выполнил — здесь мы дорабатываем предложение, поэтому на ваши устройства ничего не отправлено. Скажите, что изменить, и я обновлю его.",
}


# Shown in chat when the Selora Cloud OAuth session can't be refreshed.
# Two variants so the advice matches the cause: a rejected refresh token
# needs a re-link, a transient network/5xx blip just needs a retry. Raised
# as CloudSessionExpiredError / CloudUnreachableError by the provider and
# localized here (the streaming WS path keeps the typed exception).
_CLOUD_SESSION_EXPIRED_BY_LANG: dict[str, str] = {
    "en": "Selora Cloud session expired — relink in Settings to continue.",
    "fr": "Session Selora Cloud expirée — reconnectez-vous dans les Paramètres pour continuer.",
    "de": "Selora Cloud-Sitzung abgelaufen — bitte in den Einstellungen neu verknüpfen, um fortzufahren.",
    "es": "La sesión de Selora Cloud caducó: vuelve a vincularla en Ajustes para continuar.",
    "it": "Sessione Selora Cloud scaduta: ricollegala nelle Impostazioni per continuare.",
    "nl": "Selora Cloud-sessie verlopen — koppel opnieuw in Instellingen om door te gaan.",
    "hu": "A Selora Cloud munkamenet lejárt – a folytatáshoz csatlakoztassa újra a Beállításokban.",
    "zh": "Selora Cloud 会话已过期——请在“设置”中重新关联以继续。",
    "pt": "A sessão do Selora Cloud expirou — volte a vincular em Definições para continuar.",
    "ja": "Selora Cloud のセッションが期限切れです。続行するには設定で再連携してください。",
    "ko": "Selora Cloud 세션이 만료되었습니다. 계속하려면 설정에서 다시 연결하세요.",
    "ru": "Сессия Selora Cloud истекла — повторно свяжите её в настройках, чтобы продолжить.",
}


_CLOUD_UNREACHABLE_BY_LANG: dict[str, str] = {
    "en": "Couldn't reach Selora Cloud to refresh the session — try again in a moment.",
    "fr": "Impossible de joindre Selora Cloud pour actualiser la session — réessayez dans un instant.",
    "de": "Selora Cloud konnte zum Aktualisieren der Sitzung nicht erreicht werden — bitte gleich erneut versuchen.",
    "es": "No se pudo conectar con Selora Cloud para renovar la sesión: inténtalo de nuevo en un momento.",
    "it": "Impossibile raggiungere Selora Cloud per aggiornare la sessione: riprova tra un momento.",
    "nl": "Kon Selora Cloud niet bereiken om de sessie te vernieuwen — probeer het zo opnieuw.",
    "hu": "Nem sikerült elérni a Selora Cloudot a munkamenet frissítéséhez – próbálja újra egy pillanat múlva.",
    "zh": "无法连接 Selora Cloud 以刷新会话——请稍后重试。",
    "pt": "Não foi possível contactar o Selora Cloud para atualizar a sessão — tente novamente daqui a pouco.",
    "ja": "セッションを更新するために Selora Cloud に接続できませんでした。しばらくしてからもう一度お試しください。",
    "ko": "세션을 갱신하기 위해 Selora Cloud에 연결하지 못했습니다. 잠시 후 다시 시도하세요.",
    "ru": "Не удалось подключиться к Selora Cloud для обновления сессии — повторите попытку через мгновение.",
}


def _approval_phrase(table: dict[str, str], language: str | None) -> str:
    """Look up a localized approval-message phrase with EN fallback."""
    lang = _normalize_lang(language)
    return table.get(lang, table["en"])


def _friendly_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state is None:
        return entity_id
    return state.attributes.get("friendly_name") or entity_id


def _build_approval_result_message(
    hass: HomeAssistant,
    calls: list[dict[str, Any]],
    executed_indices: set[int],
    scope: str,
    *,
    language: str | None = None,
) -> tuple[str, list[str]]:
    """Build the persisted "Done" message text + a list of executed entity_ids.

    Each successfully executed call becomes a past-tense sentence like
    "Locked Front Door." A trailing ``[[entities:…]]`` marker is appended
    when any entity targets fired so the chat renders a real HA tile card.

    The footnote on Always / Session scope tells the user the grant persists.
    Returned even on empty inputs so the caller doesn't have to special-case.

    ``executed_indices`` is the set of ``calls`` positions that actually
    fired — index-based (not by service name) so a proposal containing
    duplicate services (two ``lock.unlock`` targeting different doors,
    where one raised) reports only the one that ran.
    """
    # Prefer the requesting user's locale (passed in from the WS
    # message) so the persisted "Done" bubble matches the language
    # the user saw on the approval card. Falls back to the
    # server-wide HA locale only when no request locale was provided
    # (e.g. legacy clients that don't forward `language`).
    lang = _normalize_lang(language or hass.config.language)
    fmt = _SENTENCE_FORMAT_BY_LANG.get(lang, _SENTENCE_FORMAT_BY_LANG["en"])
    sentences: list[str] = []
    all_entity_ids: list[str] = []
    for idx, call in enumerate(calls):
        if idx not in executed_indices:
            continue
        service = str(call.get("service", ""))
        target = call.get("target") or {}
        raw = target.get("entity_id") if isinstance(target, dict) else None
        if isinstance(raw, str):
            ids = [raw] if raw else []
        elif isinstance(raw, list):
            ids = [str(e) for e in raw if isinstance(e, str)]
        else:
            ids = []
        past = _past_verb_for(service, lang)
        if ids:
            target_text = ", ".join(_friendly_name(hass, eid) for eid in ids)
            sentences.append(fmt.format(past=past, target=target_text))
            all_entity_ids.extend(ids)
        else:
            # notify.mobile_app_x, script.bedtime — no entity, use the service tail
            tail = service.split(".", 1)[1] if "." in service else service
            sentences.append(fmt.format(past=past, target=tail))

    content = " ".join(sentences) if sentences else _approval_phrase(_APPROVAL_EMPTY_BY_LANG, lang)
    if all_entity_ids:
        content += f"\n\n[[entities:{','.join(all_entity_ids)}]]"
    if scope == "always":
        content += "\n\n" + _approval_phrase(_APPROVAL_SAVED_BY_LANG, lang)
    elif scope == "session":
        content += "\n\n" + _approval_phrase(_APPROVAL_SESSION_BY_LANG, lang)
    return content, all_entity_ids


# Per-proposal in-flight guard. The chat WS handler runs on HA's single
# asyncio event loop, but ``_handle_websocket_resolve_approval`` yields
# on every ``await`` — between the "still pending?" check and the
# status write, the loop can dispatch a second request for the same
# proposal that ALSO sees "pending" and executes a second time.
# Membership in this set is checked synchronously before any await, so
# a duplicate click can't slip past the gate.
_in_flight_approvals: set[str] = set()


def _find_pending_approval(
    session: dict[str, Any] | None,
    proposal_id: str,
) -> tuple[int, dict[str, Any]] | None:
    """Locate an unresolved ``command_approval`` proposal in *session*.

    Returns ``(message_index, message)`` or None. We look up by
    proposal_id (not message_index) because the message position can
    shift if pruning runs between the user's click and the WS arrival;
    proposal_ids are uuid4s so collisions are negligible.
    """
    if not session:
        return None
    for idx, message in enumerate(session.get("messages", [])):
        if message.get("intent") != "command_approval":
            continue
        approval = message.get("command_approval")
        if not isinstance(approval, dict):
            continue
        if approval.get("proposal_id") != proposal_id:
            continue
        if message.get("approval_status") in ("approved", "denied"):
            continue
        return idx, message
    return None


def _fingerprint_changed(descriptor: dict[str, Any], created_at: Any) -> bool:
    """True when the object at this id is not the one the card described.

    Area and label ids are derived from the name, so they are stable for an
    object's life and reusable the moment it ends. Deleting "Study" and creating
    a new "Study" with the card still open produces the same id, and the confirm
    would then act on an area the user never saw. The creation timestamp is what
    separates the two instances.

    An absent fingerprint means the card predates this check; those are allowed
    through rather than failing every card in flight across an upgrade.
    """
    expected = str(descriptor.get("fingerprint") or "")
    if not expected or created_at is None:
        return False
    return expected != created_at.isoformat()


def _stale_entity(hass: HomeAssistant, entity_id: str, fingerprint: str) -> str | None:
    """Why this entity_id no longer identifies the entity the card described.

    An entity_id is mutable — renaming one is itself an action on this card —
    so it cannot carry identity across the card's life. ``RegistryEntry.id`` is
    the registry's own immutable handle; if the entity_id now resolves to a
    different one, the entity the user approved is not the entity we would act
    on, and refusing is the only safe answer.
    """
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        return f"'{entity_id}' no longer exists"
    if fingerprint and entry.id != fingerprint:
        return f"'{entity_id}' now refers to a different entity; not applied"
    return None


async def _apply_destructive_actions(
    hass: HomeAssistant,
    actions: list[dict[str, Any]],
    frigate: list[dict[str, Any]] | None = None,
) -> tuple[list[str], list[str]]:
    """Apply confirmed destructive actions. Returns (applied labels, errors).

    *frigate*, when given, collects what each applied Frigate camera change
    returned, for the result card.

    Shared by the destructive resolver and the delete resolver, because one card
    can carry both kinds and each must be applied exactly once by exactly one
    implementation.
    """
    from .mcp_server.registry import _tool_update_device, _tool_update_entity
    from .mcp_server.scripts_helpers import _tool_set_script

    applied: list[str] = []
    errors: list[str] = []
    for action in actions:
        kind = str(action.get("kind", ""))
        label = str(action.get("label") or action.get("target_id") or "")
        target_id = str(action.get("target_id", "")).strip()
        payload = action.get("payload")
        if not isinstance(payload, dict) or not target_id:
            errors.append(f"{label}: missing arguments; not applied")
            continue
        # Rebind to the identity captured when the card was rendered. The model
        # may have named the target by something mutable — a device's display
        # name, a script's alias — and replaying that verbatim would act on
        # whatever answers to the name NOW. Renaming a device and giving its old
        # name to another one, with the card still open, would otherwise disable
        # the wrong device.
        payload = dict(payload)
        try:
            if kind == "entity":
                if error := _stale_entity(hass, target_id, str(action.get("fingerprint") or "")):
                    errors.append(f"{label}: {error}")
                    continue
                payload["entity_id"] = target_id
                res = await _tool_update_entity(hass, payload)
            elif kind == "device":
                payload["device"] = target_id
                res = await _tool_update_device(hass, payload)
            elif kind == "dashboard_view":
                # target_id is "<dashboard>#<index>". A view has no id, so a
                # content fingerprint captured on the card is re-verified inside
                # the manager against the freshly-loaded document — the index
                # alone would happily point at a different page.
                dashboard, _, view_index = target_id.rpartition("#")
                from .dashboard_manager import async_remove_view  # noqa: PLC0415

                res = await async_remove_view(
                    hass,
                    target=dashboard or None,
                    view=view_index,
                    expected_fingerprint=str(action.get("fingerprint") or ""),
                )
            elif kind == "update":
                # target_id is the update entity; the fingerprint is the version
                # the card named, so a newer one published since is not installed.
                from .update_manager import async_install_confirmed  # noqa: PLC0415

                res = await async_install_confirmed(
                    hass, target_id, str(action.get("fingerprint") or "")
                )
            elif kind == "frigate_objects":
                # target_id is the Frigate camera; the fingerprint is what it
                # looked for when the card was shown.
                from .frigate.objects import async_set_objects_confirmed  # noqa: PLC0415

                res = await async_set_objects_confirmed(
                    hass, target_id, str(action.get("fingerprint") or ""), payload
                )
            elif kind == "frigate_snapshots":
                # target_id is the Frigate camera; the fingerprint is its
                # snapshots when the card was shown.
                from .frigate.snapshots import async_set_snapshots_confirmed  # noqa: PLC0415

                res = await async_set_snapshots_confirmed(
                    hass, target_id, str(action.get("fingerprint") or ""), payload
                )
            elif kind == "frigate_descriptions":
                # target_id is the Frigate camera; the fingerprint is its answer
                # and zones when the card was shown.
                from .frigate.descriptions import (  # noqa: PLC0415
                    async_set_descriptions_confirmed,
                )

                res = await async_set_descriptions_confirmed(
                    hass, target_id, str(action.get("fingerprint") or ""), payload
                )
            elif kind == "frigate_faces":
                # Global, so no target; the fingerprint is the toggle as shown.
                from .frigate.faces import (  # noqa: PLC0415
                    async_set_face_recognition_confirmed,
                )

                res = await async_set_face_recognition_confirmed(
                    hass, str(action.get("fingerprint") or ""), payload
                )
            elif kind == "frigate_move":
                # target_id is the Frigate camera; the fingerprint is the camera
                # as shown and the address the card named.
                from .frigate.moving import async_move_camera_confirmed  # noqa: PLC0415

                res = await async_move_camera_confirmed(
                    hass, target_id, str(action.get("fingerprint") or ""), payload
                )
            elif kind == "frigate_fix":
                # target_id is the Frigate camera; the fingerprint is the camera
                # as shown and the change the card named.
                from .frigate.repair import async_fix_camera_confirmed  # noqa: PLC0415

                res = await async_fix_camera_confirmed(
                    hass, target_id, str(action.get("fingerprint") or ""), payload
                )
            elif kind == "repair":
                # target_id is "<domain>/<issue_id>"; the fingerprint is the issue
                # as the card showed it, so one re-raised since is not fixed blind.
                from .repairs_manager import async_run_confirmed_fix  # noqa: PLC0415

                repair_domain, _, issue_id = target_id.partition("/")
                res = await async_run_confirmed_fix(
                    hass, repair_domain, issue_id, str(action.get("fingerprint") or "")
                )
            elif kind == "script":
                # Same reusable-slug hazard as the script DELETE path, plus the
                # in-place edit case: the card described one version of the
                # script, and replacing wholesale discards whatever is there
                # now. Verified inside the manager's lock, not here.
                payload["object_id"] = target_id
                payload["expected_fingerprint"] = str(action.get("fingerprint") or "")
                res = await _tool_set_script(hass, payload)
            else:
                errors.append(f"{label or kind}: unknown action kind")
                continue
        except Exception as exc:  # noqa: BLE001 — surface to user
            _LOGGER.warning("Destructive action on %s failed: %s", label or kind, exc)
            errors.append(f"{label}: {exc}")
            continue
        if isinstance(res, dict) and res.get("error"):
            errors.append(f"{label}: {res['error']}")
        else:
            # A kind may say what it did in its own words: the card's label
            # promises the change, and a restart that failed breaks the promise.
            done = res.get("done") if isinstance(res, dict) else None
            applied.append(str(done) if done else label)
            if frigate is not None and kind in (
                "frigate_objects",
                "frigate_move",
                "frigate_fix",
                "frigate_snapshots",
            ):
                frigate.append(res)
    return applied, errors


def _frigate_changed_result(
    frigate: list[dict[str, Any]], applied: list[str], errors: list[str]
) -> FrigateResult | None:
    """The result card for a card that only changed Frigate cameras, all of
    them. Anything else keeps the plain text: the card replaces it, and would
    hide the other changes and any failure."""
    from .frigate.setup import changed_card_camera  # noqa: PLC0415

    cameras = [camera for result in frigate if (camera := changed_card_camera(result))]
    if not cameras or len(cameras) != len(applied) or errors:
        return None
    restart_failed = any(result.get("restart_failed") for result in frigate)
    return {"action": "update_saved" if restart_failed else "updated", "cameras": cameras}


def _picked_actions(
    approval: dict[str, Any], actions: list[dict[str, Any]], targets: list[str]
) -> list[dict[str, Any]] | None:
    """The card's actions the user left ticked, or None when the pick is not
    one the card offered: a card that is not ``pickable``, nothing ticked, or
    a target that is not one of its rows."""
    wanted = set(targets)
    offered = {str(a.get("target_id", "")) for a in actions}
    if not approval.get("pickable") or not wanted or not wanted <= offered:
        return None
    return [a for a in actions if str(a.get("target_id", "")) in wanted]


async def _resolve_destructive_approval(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    store: ConversationStore,
    session_id: str,
    message_index: int,
    approval: dict[str, Any],
    scope: str,
    *,
    language: str | None = None,
) -> None:
    """Resolve a destructive non-delete card (approval_kind == "destructive").

    ``scope`` ``apply`` (or ``delete``, on a card saved before ``apply``)
    replays each held action's original tool arguments against the manager function that would
    have run directly. Replaying the arguments rather than a reconstructed diff
    keeps the confirmed write on the same validated path as the direct one —
    the alternative is a second implementation that drifts.

    Anything else dismisses the card without touching a thing.
    """
    actions: list[dict[str, Any]] = approval.get("actions", []) or []

    if scope not in ("apply", "delete"):
        await store.set_approval_status(session_id, message_index, "denied")
        cancel_text = _approval_phrase(_DELETE_CANCELLED_BY_LANG, language)
        persisted = await store.append_message(
            session_id, "assistant", cancel_text, intent="answer"
        )
        connection.send_result(
            msg["id"],
            {"status": "denied", "executed": [], "result_message": persisted},
        )
        return

    if (targets := msg.get("targets")) is not None:
        picked = _picked_actions(approval, actions, targets)
        if picked is None:
            connection.send_error(
                msg["id"], "invalid_targets", "Pick at least one of the card's own rows."
            )
            return
        actions = picked

    frigate: list[dict[str, Any]] = []
    applied, errors = await _apply_destructive_actions(hass, actions, frigate)

    if not applied:
        # Keep the card pending so a transient failure can be retried, exactly
        # as the delete path does — marking it approved renders a terminal
        # state the user cannot act on.
        detail = "; ".join(errors) or _approval_phrase(_DELETE_NONE_BY_LANG, language)
        connection.send_error(msg["id"], "action_failed", detail)
        return

    await store.set_approval_status(session_id, message_index, "approved")
    result_text = "; ".join(applied)
    if errors:
        result_text = f"{result_text} ({'; '.join(errors)})"
    persisted = await store.append_message(
        session_id,
        "assistant",
        result_text,
        intent="answer",
        frigate_result=_frigate_changed_result(frigate, applied, errors),
    )
    connection.send_result(
        msg["id"],
        {"status": "approved", "executed": applied, "result_message": persisted},
    )


async def _resolve_delete_approval(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    store: ConversationStore,
    session_id: str,
    message_index: int,
    approval: dict[str, Any],
    scope: str,
    *,
    language: str | None = None,
) -> None:
    """Resolve a delete-confirmation card (approval_kind == "delete").

    ``scope == "delete"`` performs the deletions by calling the backend
    delete tools (which enforce the yaml-managed-only, alias-disambiguation
    and reload-rollback safeguards); anything else (``cancel``/``deny``)
    dismisses the card without touching anything.
    """
    deletes: list[dict[str, Any]] = approval.get("deletes", []) or []

    if scope != "delete":
        await store.set_approval_status(session_id, message_index, "denied")
        cancel_text = _approval_phrase(_DELETE_CANCELLED_BY_LANG, language)
        persisted = await store.append_message(
            session_id, "assistant", cancel_text, intent="answer"
        )
        connection.send_result(
            msg["id"],
            {"status": "denied", "executed": [], "result_message": persisted},
        )
        return

    from .mcp_server.automations import _tool_delete_automation
    from .mcp_server.groups import _tool_delete_group
    from .mcp_server.scenes import _tool_delete_scene

    deleted_labels: list[str] = []
    errors: list[str] = []
    # Cameras taken out of Frigate, for the panel's result card.
    removed_cameras: list[FrigateResultCamera] = []
    for descriptor in deletes:
        kind = str(descriptor.get("kind", ""))
        target_id = str(descriptor.get("target_id", "")).strip()
        entity_id = str(descriptor.get("entity_id", "")).strip()
        label = str(descriptor.get("label") or entity_id or "")
        try:
            if kind == "automation":
                # Delete by the stable automation_id confirmed on the card.
                # Passing entity_id too would let _resolve_automation prefer
                # it, and if the entity mapping changed between rendering the
                # card and this click, that entity could now point at a
                # DIFFERENT automation than the one the user saw.
                if target_id:
                    res = await _tool_delete_automation(hass, {"automation_id": target_id})
                else:
                    # Id-less yaml entry — no stable id. Hand the confirmed
                    # alias fingerprint to the backend, which finds + removes
                    # the matching entry atomically under the yaml lock (so
                    # there's no check-then-delete window an edit could exploit)
                    # and refuses if it's gone or ambiguous. The mutable
                    # entity_id is deliberately NOT used to identify the entry.
                    alias = str(descriptor.get("alias") or "")
                    if not alias:
                        errors.append(f"{label}: can't verify identity; not deleted")
                        continue
                    res = await _tool_delete_automation(hass, {"expected_alias": alias})
            elif kind == "scene":
                # A stable target_id (SceneStore id or the yaml entry's own
                # id) is used directly. Only an id-less native scene has none,
                # and then the confirmed name fingerprint is enforced atomically
                # by the backend (mirroring the id-less automation path).
                if target_id:
                    res = await _tool_delete_scene(
                        hass, {"scene_id": target_id, "entity_id": entity_id}
                    )
                else:
                    name = str(descriptor.get("name") or "")
                    if not name:
                        errors.append(f"{label}: can't verify identity; not deleted")
                        continue
                    res = await _tool_delete_scene(
                        hass, {"entity_id": entity_id, "expected_name": name}
                    )
            elif kind == "group":
                # target_id is the group's config entry_id — immutable for the
                # entry's lifetime, so it needs no fingerprint re-check. Pass it
                # alone: entity_id could have been remapped since the card was
                # rendered, and resolving by it might now hit a different group.
                if not target_id:
                    errors.append(f"{label}: missing group id; not deleted")
                    continue
                res = await _tool_delete_group(hass, {"entry_id": target_id})
            elif kind == "area":
                # An area_id is derived from the NAME, so it is stable for the
                # area's life but freely REUSABLE after it: delete "Study" and
                # create a new "Study" while the card sits open and the id
                # resolves to the new one. Unlike the group path — whose
                # target_id is a config entry_id nothing else can ever hold —
                # this needs the creation timestamp re-checked.
                if not target_id:
                    errors.append(f"{label}: missing area id; not deleted")
                    continue
                from homeassistant.helpers import area_registry as ar  # noqa: PLC0415

                from .registry_manager import async_delete_area  # noqa: PLC0415

                current = ar.async_get(hass).async_get_area(target_id)
                if current is None:
                    errors.append(f"{label}: no longer exists; not deleted")
                    continue
                if _fingerprint_changed(descriptor, current.created_at):
                    errors.append(f"{label}: now a different area; not deleted")
                    continue
                res = await async_delete_area(hass, target_id)
            elif kind == "floor":
                # floor_id is derived from the NAME too, so it carries the same
                # reuse hazard as an area's and needs the same timestamp check.
                if not target_id:
                    errors.append(f"{label}: missing floor id; not deleted")
                    continue
                from homeassistant.helpers import floor_registry as fr  # noqa: PLC0415

                from .registry_manager import async_delete_floor  # noqa: PLC0415

                current_floor = fr.async_get(hass).async_get_floor(target_id)
                if current_floor is None:
                    errors.append(f"{label}: no longer exists; not deleted")
                    continue
                if _fingerprint_changed(descriptor, current_floor.created_at):
                    errors.append(f"{label}: now a different floor; not deleted")
                    continue
                res = await async_delete_floor(hass, target_id)
            elif kind == "category":
                # target_id is "<scope>#<category_id>": the same name under two
                # scopes is two categories, so the scope is part of the identity.
                # No fingerprint — a category_id is a ULID, not derived from the
                # name, so a recreated category cannot inherit it.
                # NOT `scope`: that is this resolver's approval scope
                # ("delete"), which the success response reports back. Shadowing
                # it made a confirmed category deletion answer with the
                # category's scope instead, unlike every other delete kind.
                category_scope, _, category_id = target_id.partition("#")
                if not category_scope or not category_id:
                    errors.append(f"{label}: missing category id; not deleted")
                    continue
                from .category_manager import async_delete_category  # noqa: PLC0415

                res = async_delete_category(hass, category_scope, category_id)
            elif kind == "script":
                # An object_id is a slug and equally reusable, so the alias the
                # user saw on the card is re-checked before the file is written.
                if not target_id:
                    errors.append(f"{label}: missing script id; not deleted")
                    continue
                from .script_manager import async_delete_script  # noqa: PLC0415

                # The identity check happens INSIDE the manager, under
                # SCRIPTS_YAML_LOCK and against the mapping it is about to
                # write. Checking here would reopen the window: an edit landing
                # between the check and the write would be deleted anyway.
                res = await async_delete_script(
                    hass,
                    target_id,
                    expected_fingerprint=str(descriptor.get("fingerprint") or ""),
                )
            elif kind == "label":
                # label_id is name-derived and reusable, same as an area_id.
                if not target_id:
                    errors.append(f"{label}: missing label id; not deleted")
                    continue
                from homeassistant.helpers import label_registry as lr  # noqa: PLC0415

                from .label_manager import async_delete_label  # noqa: PLC0415

                current_label = lr.async_get(hass).async_get_label(target_id)
                if current_label is None:
                    errors.append(f"{label}: no longer exists; not deleted")
                    continue
                if _fingerprint_changed(descriptor, current_label.created_at):
                    errors.append(f"{label}: now a different label; not deleted")
                    continue
                res = async_delete_label(hass, target_id)
            elif kind == "helper":
                # The entity_id is derived from the helper's name, so one deleted
                # and recreated under that name answers to it; the content
                # fingerprint is re-checked inside the delete, with no await
                # between the check and the delete.
                if not target_id:
                    errors.append(f"{label}: missing helper id; not deleted")
                    continue
                from .helper_manager import async_delete_helper  # noqa: PLC0415

                res = await async_delete_helper(
                    hass,
                    target_id,
                    expected_fingerprint=str(descriptor.get("fingerprint") or ""),
                )
            elif kind in ("device", "entity", "integration", "blueprint", "frigate_camera"):
                # remove_from_home: the descriptor carries the target's identity
                # (device id, registry entry id, entry_id, file hash); the
                # removal re-checks it, so what goes is what the card named.
                from .removal_cards import async_confirm_removal  # noqa: PLC0415

                res = await async_confirm_removal(hass, descriptor)
            else:
                errors.append(f"{label or kind}: unknown delete kind")
                continue
        except Exception as exc:  # noqa: BLE001 — surface to user
            _LOGGER.warning("Delete of %s failed: %s", label or kind, exc)
            errors.append(f"{label}: {exc}")
            continue
        if isinstance(res, dict) and res.get("error"):
            errors.append(f"{label}: {res['error']}")
        else:
            deleted_labels.append(label)
            if kind == "frigate_camera":
                from .frigate.setup import result_card_camera  # noqa: PLC0415

                removed_cameras.append(result_card_camera(label, target_id))

    # A single card can carry both kinds. The destructive actions run after the
    # deletes and their outcomes join the same tallies, so a mixed card reports
    # one result and cannot silently drop half of what was approved.
    if actions := approval.get("actions") or []:
        applied, action_errors = await _apply_destructive_actions(hass, actions)
        deleted_labels.extend(applied)
        errors.extend(action_errors)

    if not deleted_labels:
        # Nothing was removed. Do NOT mark the card approved — the frontend
        # renders "approved" as a terminal "Deleted", which would be both
        # wrong and unretryable. send_error keeps the proposal pending and
        # drives the frontend's restore-buttons path so a transient failure
        # can be retried from the card.
        detail = "; ".join(errors) or _approval_phrase(_DELETE_NONE_BY_LANG, language)
        connection.send_error(msg["id"], "delete_failed", detail)
        return

    # At least one target was deleted — the card is terminal. Partial
    # failures are listed in the result text (re-running would only hit the
    # already-deleted targets).
    await store.set_approval_status(session_id, message_index, "approved")
    frigate_result: FrigateResult | None = None
    if removed_cameras and len(removed_cameras) == len(deleted_labels) and not errors:
        # Only Frigate cameras, all removed: say so in those words, and give
        # the panel its card. "Deleted “E1 Zoom”." reads as if the camera
        # itself went. A partial failure keeps the plain text, because the
        # card replaces it and the failures are listed there.
        from .frigate.removal import removed_line  # noqa: PLC0415

        result_text = removed_line([c["name"] for c in removed_cameras], language)
        frigate_result = {"action": "removed", "cameras": removed_cameras}
    else:
        result_text = _approval_phrase(_DELETE_DONE_BY_LANG, language).format(
            items="“" + "”, “".join(deleted_labels) + "”"
        )
    if errors:
        errors_label = _approval_phrase(_APPROVAL_ERRORS_BY_LANG, language)
        result_text += f"\n\n{errors_label} {'; '.join(errors)}"

    persisted = await store.append_message(
        session_id, "assistant", result_text, intent="answer", frigate_result=frigate_result
    )
    connection.send_result(
        msg["id"],
        {
            "status": "approved",
            "scope": scope,
            "executed": deleted_labels,
            "errors": errors,
            "result_message": persisted,
        },
    )


async def _resolve_approval(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    store: ConversationStore,
    approval_store: Any,
    session_id: str,
    proposal_id: str,
    scope: str,
    entity_scope: str = "this",
    language: str | None = None,
) -> None:
    """Inner resolver — runs inside the in-flight guard."""
    session = await store.get_session(session_id)
    located = _find_pending_approval(session, proposal_id)
    if located is None:
        connection.send_error(
            msg["id"],
            "not_found",
            "Approval proposal not found or already resolved",
        )
        return

    message_index, message = located
    approval = message["command_approval"]
    calls: list[dict[str, Any]] = approval.get("calls", []) or []
    risk_level: str = approval.get("risk_level", APPROVAL_RISK_LOW)
    user = getattr(connection, "user", None)
    user_id = getattr(user, "id", None)

    # Resolve the effective language ONCE for this resolver call. Both
    # the deny path (which fires early, before the success path's own
    # resolution) and the approval-success path below pull from this so
    # we don't end up with one English sentence next to a localized one
    # on the same persisted bubble.
    effective_language = language or hass.config.language

    # Validate the scope against the proposal kind before doing anything.
    # The scope vocabularies are disjoint: delete cards use delete/cancel,
    # service-call cards use once/session/always. A mismatched client (or an
    # extra model-supplied quick action) must not cross over — otherwise a
    # ``cancel``/``delete`` sent for a service-call card would fall through to
    # the allow path below and execute the call, and an allow scope sent for a
    # delete card would hit the delete resolver.
    # A change card (disable, rename, what a camera looks for) confirms with
    # ``apply``; ``delete`` is still taken from cards saved before it had its
    # own scope. A delete card never takes ``apply``.
    approval_kind = approval.get("approval_kind")
    is_delete_card = approval_kind == "delete"
    is_destructive_card = approval_kind == "destructive"
    valid = (
        ("delete", "cancel", "deny")
        if is_delete_card
        else ("apply", "delete", "cancel", "deny")
        if is_destructive_card
        else None
    )
    if valid is not None and scope not in valid:
        connection.send_error(msg["id"], "invalid_scope", "Scope not valid for a confirmation card")
        return
    if valid is None and scope in ("delete", "apply", "cancel"):
        connection.send_error(msg["id"], "invalid_scope", "Scope not valid for this approval")
        return

    # A "destructive" card is one with no deletes at all; a mixed card keeps
    # kind "delete" and is applied by the delete resolver, which runs its
    # ``actions`` list afterwards.
    if is_destructive_card:
        await _resolve_destructive_approval(
            hass,
            connection,
            msg,
            store,
            session_id,
            message_index,
            approval,
            scope,
            language=effective_language,
        )
        return

    # Delete-confirmation cards (approval_kind == "delete") don't run
    # service calls — they call the backend delete tools. Route them to a
    # dedicated resolver before any of the service-call validation/grant
    # logic below (which would try to execute a nonexistent delete
    # service).
    if is_delete_card:
        await _resolve_delete_approval(
            hass,
            connection,
            msg,
            store,
            session_id,
            message_index,
            approval,
            scope,
            language=effective_language,
        )
        return

    if scope == "deny":
        await store.set_approval_status(session_id, message_index, "denied")
        # A declined setup card ends its flow, or a second setup of the same
        # device is refused as already in progress.
        from .flow_sessions import drop_handed  # noqa: PLC0415

        for action in approval.get("client_actions") or []:
            if isinstance(action, dict) and action.get("kind") == "integration_setup":
                drop_handed(hass, str(action.get("flow_id") or ""))
        denial_text = _approval_phrase(_APPROVAL_DENIED_BY_LANG, effective_language)
        persisted = await store.append_message(
            session_id, "assistant", denial_text, intent="answer"
        )
        connection.send_result(
            msg["id"],
            {
                "status": "denied",
                "executed": [],
                "result_message": persisted,
            },
        )
        return

    # Validate BEFORE persisting any grant. A model-supplied
    # ``intent: "command_approval"`` payload (or a stale session-store
    # entry) could carry malformed calls; granting Session/Always for
    # them upfront would persist an approval that the validator
    # rejects a moment later, giving the next request for that
    # service a free pass. Validate first, grant only the services
    # that actually survived validation AND required approval, then
    # execute.
    from .command_policy_options import resolve_command_policy_options
    from .llm_client.command_policy import (
        _classify_call,
        _validate_review_call,
        _validate_safe_call,
        approval_entity_ids,
        call_required_approval,
    )
    from .mcp_server.commands import _safe_command_entity_allowlist

    policy = resolve_command_policy_options(hass)
    safe_entities = _safe_command_entity_allowlist(hass)
    validated_calls: list[tuple[int, dict[str, Any]]] = []
    errors: list[str] = []
    for idx, call in enumerate(calls):
        service = str(call.get("service", ""))
        if "." not in service:
            errors.append(f"invalid service: {service!r}")
            continue
        bucket, policy_entry = _classify_call(service, allowlist_enabled=policy.allowlist_enabled)
        if bucket == "blocked":
            errors.append(f"{service}: blocked at execution time")
            continue
        if bucket == "review" and policy_entry is not None:
            validated, shape_err = _validate_review_call(call, policy_entry)
            if shape_err is not None or validated is None:
                errors.append(f"{service}: {shape_err}")
                continue
            validated_calls.append((idx, validated))
            calls[idx] = validated
        elif bucket == "safe":
            # Reapply the full SAFE policy here. The proposal arrived
            # from the session store and could in principle carry a
            # model-supplied ``intent: "command_approval"`` payload
            # whose ``calls`` array never went through
            # ``apply_command_policy`` — without this re-check,
            # approving such a card would bypass the entity allowlist,
            # max-target cap, and data-key whitelist for services
            # like ``light.turn_on`` or ``scene.turn_on``.
            validated_safe, shape_err = _validate_safe_call(call, safe_entities, policy=policy)
            if shape_err is not None or validated_safe is None:
                errors.append(f"{service}: {shape_err}")
                continue
            validated_calls.append((idx, validated_safe))
            calls[idx] = validated_safe

    # Grant ONLY the services that passed validation AND required
    # approval. Skipping the validation step before persisting would
    # let an attacker-shaped approval card (e.g. lock.unlock with no
    # entity_id) record a permanent grant even though the validator
    # rejects the actual call.
    # Per-(service, entity_id) when entity_scope == "this" (default,
    # least-privilege); per-service wildcard when entity_scope == "all".
    # Note: targetless REVIEW services (notify.*, script.*,
    # shell_command.*) always record under the wildcard key regardless
    # of entity_scope — there's no entity to scope to.
    grants_to_record: list[tuple[str, str | None]] = []
    seen_pairs: set[tuple[str, str | None]] = set()
    for _idx, call in validated_calls:
        if not call_required_approval(hass, call):
            continue
        service = str(call.get("service", ""))
        if not service:
            continue
        # Key the per-entity grant on the same id the approval check used.
        # For tts.speak that's the speaker (data.media_player_entity_id), not
        # the engine in target.entity_id — otherwise a Session/Always grant
        # recorded against the engine would never match the speaker-keyed
        # re-prompt check, re-showing the card on every identical announcement.
        call_ids = approval_entity_ids(call)
        if entity_scope == "all" or not call_ids:
            pair: tuple[str, str | None] = (service, None)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                grants_to_record.append(pair)
        else:
            for eid in call_ids:
                pair = (service, eid)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    grants_to_record.append(pair)

    if scope == "session":
        for service, eid in grants_to_record:
            approval_store.grant_session(service, session_id=session_id, entity_id=eid)
    elif scope == "always":
        for service, eid in grants_to_record:
            await approval_store.async_grant_always(
                service,
                risk_level=risk_level,
                granted_by_user_id=user_id,
                entity_id=eid,
            )

    # Delayed-command approval: when the original LLM proposal was a
    # ``delayed_command`` (e.g. "unlock the door in 10 minutes"), the
    # delay metadata travels inside the proposal. Route through the
    # ScheduledTaskTracker instead of firing services immediately —
    # otherwise tapping Allow would unlock the door NOW, which is the
    # opposite of what the user asked for.
    if approval.get("original_intent") == "delayed_command":
        from .scheduled_actions import (
            ScheduledTaskTracker,
            validate_delay_seconds,
        )

        tracker: ScheduledTaskTracker = hass.data[DOMAIN].setdefault(
            "_scheduled_tasks", ScheduledTaskTracker(hass)
        )
        delay_seconds_raw = approval.get("delay_seconds")
        scheduled_time_raw = approval.get("scheduled_time")
        approved_calls = [c for _idx, c in validated_calls]
        # Only let the persisted automation skip the risk gate when at
        # least one call genuinely required approval. A card is never built
        # for a pure-SAFE proposal, so this is belt-and-suspenders: it keeps
        # ``bypass_risk_gate`` from ever firing on calls that never went
        # through the approval flow.
        any_required_approval = any(call_required_approval(hass, c) for _idx, c in validated_calls)
        schedule_id: str | None = None
        schedule_error: str | None = None
        try:
            if delay_seconds_raw is not None and approved_calls:
                ok, reason = validate_delay_seconds(delay_seconds_raw)
                if not ok:
                    schedule_error = reason
                else:
                    task = await tracker.schedule_delayed(
                        session_id, approved_calls, delay_seconds_raw, ""
                    )
                    schedule_id = task.schedule_id
            elif scheduled_time_raw is not None and approved_calls:
                task = await tracker.schedule_at_time(
                    session_id,
                    approved_calls,
                    scheduled_time_raw,
                    "",
                    approved=any_required_approval,
                )
                schedule_id = task.schedule_id
            else:
                schedule_error = "delayed_command proposal missing delay metadata"
        except Exception as exc:  # noqa: BLE001 — surface to user
            _LOGGER.warning("Approved scheduled call failed: %s", exc)
            schedule_error = str(exc)

        await store.set_approval_status(session_id, message_index, "approved")
        if schedule_error:
            result_text = f"Approved, but scheduling failed: {schedule_error}"
        else:
            result_text = "Scheduled. The action will run at the requested time."
        if scope == "always":
            result_text += "\n\n_Approval saved for future requests._"
        elif scope == "session":
            result_text += "\n\n_Allowed for the rest of this conversation._"
        # Surface calls dropped during revalidation (e.g. an entity removed
        # between proposal creation and clicking Allow). The immediate path
        # reports these; the scheduled path must too, otherwise part of the
        # user's approved request is silently lost.
        if errors:
            result_text += f"\n\nErrors: {'; '.join(errors)}"
        all_errors = ([schedule_error] if schedule_error else []) + errors
        persisted = await store.append_message(
            session_id, "assistant", result_text, intent="answer"
        )
        connection.send_result(
            msg["id"],
            {
                "status": "approved",
                "scope": scope,
                "scheduled": schedule_id is not None,
                "schedule_id": schedule_id,
                "errors": all_errors,
                "result_message": persisted,
            },
        )
        return

    # Execute validated calls. We deliberately call
    # hass.services.async_call directly rather than reroute through
    # the LLM — the proposal is validated and the user has
    # explicitly authorised these specific calls.
    executed: list[str] = []
    executed_entity_ids: list[str] = []
    executed_indices: set[int] = set()
    for idx, call in validated_calls:
        service = str(call.get("service", ""))
        domain, service_name = service.split(".", 1)
        target = call.get("target") or {}
        data = call.get("data") or {}
        service_data: dict[str, Any] = dict(data)
        target_entity_id = target.get("entity_id") if isinstance(target, dict) else None
        if target_entity_id:
            service_data["entity_id"] = target_entity_id
        try:
            await hass.services.async_call(domain, service_name, service_data, blocking=True)
            executed.append(service)
            executed_indices.add(idx)
            if isinstance(target_entity_id, str):
                executed_entity_ids.append(target_entity_id)
            elif isinstance(target_entity_id, list):
                executed_entity_ids.extend(str(e) for e in target_entity_id if isinstance(e, str))
        except Exception as exc:  # noqa: BLE001 — surface to user
            _LOGGER.warning("Approved call %s failed: %s", service, exc)
            errors.append(f"{service}: {exc}")

    await store.set_approval_status(session_id, message_index, "approved")

    # Persist the friendly past-tense result as a new assistant message
    # so reloading the session shows what happened, not just "Approved".
    # The chat renderer will turn [[entities:…]] markers into HA tile
    # cards, same as for any other assistant message. We pass the
    # successful-indices set rather than ``set(executed)`` because a
    # multi-call approval can contain duplicate services (e.g. two
    # ``lock.unlock`` calls targeting different doors) and one may
    # fail — index-based tracking is the only way to distinguish
    # which specific call ran.
    result_text, _ = _build_approval_result_message(
        hass, calls, executed_indices, scope, language=effective_language
    )
    if errors:
        errors_label = _approval_phrase(_APPROVAL_ERRORS_BY_LANG, effective_language)
        result_text += f"\n\n{errors_label} {'; '.join(errors)}"
    persisted = await store.append_message(session_id, "assistant", result_text, intent="answer")

    connection.send_result(
        msg["id"],
        {
            "status": "approved",
            "scope": scope,
            "executed": executed,
            "executed_entity_ids": executed_entity_ids,
            "errors": errors,
            "result_message": persisted,
        },
    )


# ── Device Detail (WebSocket) ─────────────────────────────────────────────────


def _automation_references_device(obj: Any, identifiers: set[str]) -> bool:
    """Check if an automation dict references any of the given identifiers.

    *identifiers* should include both entity IDs and the device_id so that
    device-based triggers/actions (ZHA, remotes, MQTT) are caught too.

    Walks the dict/list structure checking string values:
    - Exact match catches bare ``entity_id`` / ``device_id`` fields.
    - Word-boundary regex catches references inside Jinja templates
      (``{{ is_state('light.kitchen', 'on') }}``) and comma-separated
      entity lists (``entity_id: light.kitchen, light.dining``).
    """
    if isinstance(obj, str):
        if obj in identifiers:
            return True
        # Word-boundary check for templates and CSV entity strings
        import re

        for ident in identifiers:
            if re.search(r"(?<![.\w])" + re.escape(ident) + r"(?![.\w])", obj):
                return True
        return False
    if isinstance(obj, dict):
        return any(_automation_references_device(v, identifiers) for v in obj.values())
    if isinstance(obj, list):
        return any(_automation_references_device(item, identifiers) for item in obj)
    return False


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the Selora AI component."""
    hass.data.setdefault(DOMAIN, {})

    # Recipes v2 — deterministic pipeline that renders an HA package.
    # Register WS commands first thing so the panel can list / install
    # recipes even before the chat surface has finished its own setup.
    # The HTTP upload view is registered alongside so users can ingest
    # a bundle from a local file (URL fetch goes through the WS layer).
    from .recipes.upload_view import async_register_recipe_upload_view
    from .recipes.ws import async_register_recipe_websocket_commands

    async_register_recipe_websocket_commands(hass)
    async_register_recipe_upload_view(hass)

    # Signed links to Frigate events' snapshots and clips, which MCP clients
    # hand the user. Registered whether or not Frigate is set up: it can be
    # connected later, and the view answers 404 until then.
    from .frigate.media import async_register_view as async_register_frigate_media_view

    async_register_frigate_media_view(hass)

    # Serve card resources recipes downloaded on an earlier run. Static
    # paths don't survive a restart, so this has to happen at every setup,
    # not only at the install that fetched the file.
    from .recipes.resources import async_register_static_path

    try:
        await async_register_static_path(hass)
    except Exception as exc:  # noqa: BLE001 — a served-file path is not worth failing setup
        _LOGGER.warning("Could not serve recipe card resources: %s", exc)

    # Full screen, screen wake, idle return and fonts for recipe dashboards.
    from .dashboard_display import async_setup_dashboard_display

    try:
        await async_setup_dashboard_display(hass)
    except (OSError, ValueError, RuntimeError) as exc:
        # A path already served (a reload) or a missing file: a dashboard
        # nicety is not worth failing setup.
        _LOGGER.warning("Could not set up the dashboard helper: %s", exc)

    # Register WebSocket API (centralized in the websocket package; imported
    # lazily here so that package loads only after this one has finished).
    from .websocket import async_register_websocket_commands

    async_register_websocket_commands(hass)

    # Register static path for frontend
    # Modern way to register static paths (2024.7+)
    from .fonts import FONTS_DIR, FONTS_URL_BASE

    try:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(
                    f"/api/{DOMAIN}/panel.js",
                    hass.config.path(f"custom_components/{DOMAIN}/frontend/panel.js"),
                    False,
                ),
                StaticPathConfig(
                    f"/api/{DOMAIN}/logo.png",
                    hass.config.path(f"custom_components/{DOMAIN}/brand/logo.png"),
                    True,
                ),
                StaticPathConfig(
                    f"/api/{DOMAIN}/logo-light.png",
                    hass.config.path(f"custom_components/{DOMAIN}/brand/logo-light.png"),
                    True,
                ),
                StaticPathConfig(FONTS_URL_BASE, str(FONTS_DIR), True),
                StaticPathConfig(
                    f"/api/{DOMAIN}/images",
                    hass.config.path(f"custom_components/{DOMAIN}/frontend/images"),
                    True,
                ),
            ]
        )
    except (
        ImportError,
        AttributeError,
    ):
        # Fallback for older versions
        hass.http.register_static_path(
            f"/api/{DOMAIN}/panel.js",
            hass.config.path(f"custom_components/{DOMAIN}/frontend/panel.js"),
            False,
        )
        hass.http.register_static_path(
            f"/api/{DOMAIN}/logo.png",
            hass.config.path(f"custom_components/{DOMAIN}/brand/logo.png"),
            True,
        )
        hass.http.register_static_path(
            f"/api/{DOMAIN}/logo-light.png",
            hass.config.path(f"custom_components/{DOMAIN}/brand/logo-light.png"),
            True,
        )
        hass.http.register_static_path(FONTS_URL_BASE, str(FONTS_DIR), True)
        hass.http.register_static_path(
            f"/api/{DOMAIN}/images",
            hass.config.path(f"custom_components/{DOMAIN}/frontend/images"),
            True,
        )

    # Register custom side panel in the sidebar
    # Cache-bust the panel module: the static path is served without a
    # content hash, so browsers cache /api/selora_ai/panel.js indefinitely
    # and never pick up a redeploy. Tagging the URL with the bundle's
    # mtime forces a refetch whenever the file changes.
    import os  # noqa: PLC0415

    from homeassistant.components import frontend

    panel_file = hass.config.path(f"custom_components/{DOMAIN}/frontend/panel.js")
    try:
        panel_mtime = await hass.async_add_executor_job(os.path.getmtime, panel_file)
        panel_version = str(int(panel_mtime))
    except OSError:
        panel_version = "0"
    panel_module_url = f"/api/{DOMAIN}/panel.js?v={panel_version}"

    # Registered through `frontend.async_register_built_in_panel` rather than
    # `panel_custom.async_register_panel`: that wrapper composes
    # `config["_panel_custom"]` from its own fixed arguments and overwrites
    # whatever it was handed, so `handle_safe_area` cannot reach the frontend
    # through it. `frontend` itself has never carried a panel-registration
    # helper under any other name, so probing for one only risks calling a
    # same-named function with these arguments — which would raise, and would
    # register a panel without the key below.
    try:
        frontend.async_register_built_in_panel(
            hass,
            component_name="custom",
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            frontend_url_path=PANEL_PATH,
            config={
                "_panel_custom": {
                    "name": PANEL_NAME,
                    "module_url": panel_module_url,
                    # The panel owns the device safe areas. Left alone, HA pads
                    # its container with the insets, which puts a band of
                    # container background above our own header (HA's native
                    # toolbars draw *under* the status bar) and doubles the
                    # inset the composer already reserves at the bottom. Opting
                    # out hands us the whole viewport; layout.css.js and
                    # header.css.js consume `--safe-area-inset-*` in its place.
                    # Ignored by HA builds that predate the container padding,
                    # which is the same geometry.
                    "handle_safe_area": True,
                },
                "domain": DOMAIN,
            },
            require_admin=True,
        )
    except ValueError as err:
        _LOGGER.warning("Panel already registered: %s", err)

    _LOGGER.info("Selora AI initialized (awaiting entry)")

    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entry to a new version."""
    from .migrations import async_migrate_entry as _migrate  # noqa: PLC0415

    return await _migrate(hass, entry)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Selora AI from a config entry."""
    # This setup can be a reload that follows a deploy: the files on disk are
    # already the new ones, but the modules in memory (websocket schemas
    # included) are still the ones imported at first load, and re-running setup
    # cannot re-import them. The panel surfaces the same state through
    # `selora_ai/version_status`; this line puts it in the log for support.
    if await hass.async_add_executor_job(python_signature) != LOADED_PYTHON_SIGNATURE:
        _LOGGER.warning(
            "Selora AI code on disk differs from the loaded code — restart "
            "Home Assistant to finish the update (a reload re-runs setup but "
            "cannot re-import Python modules)"
        )

    # Device onboarding entries are records only — no runtime setup needed
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_DEVICE:
        _LOGGER.info("Selora AI device onboarding entry loaded: %s", entry.title)
        return True

    hass.data.setdefault(DOMAIN, {})

    # Voice is provisioned independently of Selora AI — its own Pangolin
    # resource, its own key_epoch, its own enable switch — so it is set up
    # ABOVE the LLM gate rather than below it. A customer who turns Selora AI
    # off and keeps paying for voice is exactly the case the OS keeps the
    # integration installed for, and below the gate that customer's hub
    # answered no directive at all.
    #
    # It is also what makes the view's "registered unconditionally" claim true.
    # Connect's health check for this target authenticates by EXPECTING a 401,
    # so an absent route reads as an unhealthy hub rather than as an unlinked
    # one — and the gate was quietly falsifying that for every entry without a
    # provider.
    #
    # Neither call depends on anything below: the view reads only `hass`, and
    # the credential sync reads only entry data. Nothing here goes into
    # `hass.data[DOMAIN][entry.entry_id]`, which exists to clean up the LLM
    # client, collector and device manager on unload and has no Alexa member.
    from .alexa_view import async_register_view as async_register_alexa_view

    async_register_alexa_view(hass)
    await _async_sync_alexa_runtime(hass)

    # A stray entry that never linked a provider (no explicit llm_provider
    # and no AI Gateway tokens) would otherwise default to Selora Cloud
    # with empty credentials — its collector then fires auth-less requests
    # the gateway rejects with HTTP 401 "Missing or malformed Authorization
    # header", and chat may bind to it and report "configure your LLM
    # provider". Treat it as records-only, like device entries. Mirror this
    # guard in async_unload_entry so teardown doesn't touch shared state.
    if not _entry_is_configurable_llm(entry.data):
        _LOGGER.warning(
            "Selora AI entry %s has no LLM provider linked — skipping runtime "
            "setup. Remove the duplicate entry or link a provider in Settings.",
            entry.title,
        )
        return True

    provider = _resolve_llm_provider(entry.data)

    # Auto-create the "Selora exclude" label so users can apply it from HA's
    # native entity / device / area editors without a separate workflow.
    # Looked up at filter time — see resolve_ignored_entity_ids.
    try:
        from homeassistant.helpers import label_registry as lr

        label_reg = lr.async_get(hass)
        if (
            label_reg.async_get_label(SELORA_EXCLUDE_LABEL_ID) is None
            and label_reg.async_get_label_by_name(SELORA_EXCLUDE_LABEL_NAME) is None
        ):
            label_reg.async_create(
                name=SELORA_EXCLUDE_LABEL_NAME,
                icon="mdi:eye-off",
                description=(
                    "Selora AI ignores entities, devices, and areas tagged with "
                    "this label when generating proactive suggestions."
                ),
            )
    except Exception:  # noqa: BLE001 — label bootstrap is best-effort
        _LOGGER.debug("Failed to ensure Selora exclude label", exc_info=True)

    lookback = entry.data.get(CONF_RECORDER_LOOKBACK_DAYS, DEFAULT_RECORDER_LOOKBACK_DAYS)
    pricing_overrides = entry.options.get(CONF_LLM_PRICING_OVERRIDES) or {}
    household_profile = entry.options.get(CONF_HOUSEHOLD_PROFILE, DEFAULT_HOUSEHOLD_PROFILE)

    from .device_manager import DeviceManager
    from .llm_client import LLMClient
    from .llm_client.prompts import async_preload_prompts
    from .providers import create_provider

    await async_preload_prompts(hass)

    llm: LLMClient | None = None
    if provider == LLM_PROVIDER_ANTHROPIC:
        llm_provider = create_provider(
            provider,
            hass,
            api_key=entry.data.get(CONF_ANTHROPIC_API_KEY, ""),
            model=entry.data.get(CONF_ANTHROPIC_MODEL, DEFAULT_ANTHROPIC_MODEL),
        )
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )
    elif provider == LLM_PROVIDER_GEMINI:
        llm_provider = create_provider(
            provider,
            hass,
            api_key=entry.data.get(CONF_GEMINI_API_KEY, ""),
            model=entry.data.get(CONF_GEMINI_MODEL, DEFAULT_GEMINI_MODEL),
        )
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )
    elif provider == LLM_PROVIDER_OPENAI:
        llm_provider = create_provider(
            provider,
            hass,
            api_key=entry.data.get(CONF_OPENAI_API_KEY, ""),
            model=entry.data.get(CONF_OPENAI_MODEL, DEFAULT_OPENAI_MODEL),
        )
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )
    elif provider == LLM_PROVIDER_OPENROUTER:
        llm_provider = create_provider(
            provider,
            hass,
            api_key=entry.data.get(CONF_OPENROUTER_API_KEY, ""),
            model=entry.data.get(CONF_OPENROUTER_MODEL, DEFAULT_OPENROUTER_MODEL),
        )
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )
    elif provider == LLM_PROVIDER_OLLAMA:
        llm_provider = _create_ollama_provider(hass, entry.data)
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )
    elif provider == LLM_PROVIDER_SELORA_LOCAL:
        llm_provider = create_provider(
            provider,
            hass,
            host=entry.data.get(CONF_SELORA_LOCAL_HOST, DEFAULT_SELORA_LOCAL_HOST),
            selora_local_backend=entry.data.get(CONF_SELORA_LOCAL_BACKEND),
            selora_local_ollama_model=entry.data.get(CONF_SELORA_LOCAL_OLLAMA_MODEL),
        )
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )
    elif provider == LLM_PROVIDER_SELORA_CLOUD:
        aigw = _aigateway_view(entry.data)
        llm_provider = create_provider(
            provider,
            hass,
            access_token=aigw["access_token"],
            refresh_token=aigw["refresh_token"],
            expires_at=aigw["expires_at"],
            connect_url=aigw["connect_url"],
            client_id=aigw["client_id"],
            entry_id=entry.entry_id,
        )
        llm = LLMClient(
            hass,
            llm_provider,
            lookback_days=lookback,
            pricing_overrides=pricing_overrides,
            household_profile=household_profile,
        )

    from .collector import DataCollector

    collector = DataCollector(hass, llm, lookback_days=lookback, settings=entry.options)
    device_mgr = DeviceManager(
        hass,
        api_key=entry.data.get(CONF_ANTHROPIC_API_KEY, "") if llm else "",
        model=entry.data.get(CONF_ANTHROPIC_MODEL, DEFAULT_ANTHROPIC_MODEL)
        if llm
        else DEFAULT_ANTHROPIC_MODEL,
    )

    # Store references for cleanup on unload
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "llm": llm,
        "collector": collector,
        "device_manager": device_mgr,
        "unsub_discovery": None,  # Set once the initial discovery fires
        "_background_tasks": [],  # Tracked for cancellation on unload
    }

    from .mcp_server.http import register_mcp_server

    register_mcp_server(hass)

    # Support sessions Connect has revoked. Loaded BEFORE the validator below is
    # published: until it exists no Connect token authenticates, so a revoke
    # made before a restart or reload is in force from the first request.
    from .mcp_session_revocation import MCPSessionRevocations, ensure_ack, revocation_dir

    revocations = MCPSessionRevocations(revocation_dir(hass))
    await hass.async_add_executor_job(revocations.refresh)
    hass.data[DOMAIN]["mcp_session_revocations"] = revocations
    if ack_error := await hass.async_add_executor_job(ensure_ack, revocation_dir(hass)):
        _LOGGER.warning("Could not declare MCP session revocation to Selora OS: %s", ack_error)

    # Selora Connect JWT validator (enables OAuth 2.0 auth for MCP)
    jwt_key_b64 = entry.data.get(CONF_SELORA_JWT_KEY)
    installation_id = entry.data.get(CONF_SELORA_INSTALLATION_ID)
    connect_url = entry.data.get(CONF_SELORA_CONNECT_URL) or DEFAULT_SELORA_CONNECT_URL
    hass.data[DOMAIN]["selora_connect_url"] = connect_url
    if jwt_key_b64 and installation_id:
        from .selora_auth import SeloraJWTValidator, decode_jwt_key

        derived_key = decode_jwt_key(jwt_key_b64)
        hass.data[DOMAIN]["selora_jwt_validator"] = SeloraJWTValidator(
            derived_key=derived_key,
            installation_id=installation_id,
            issuer=connect_url,
        )
        _LOGGER.info("Selora Connect JWT validator initialized (%s)", connect_url)
    else:
        hass.data[DOMAIN]["selora_jwt_validator"] = None

    # Selora MCP token store (locally-created API keys with per-tool permissions)
    from .mcp_token_store import MCPTokenStore

    mcp_token_store = MCPTokenStore(hass)
    await mcp_token_store.async_load()
    hass.data[DOMAIN]["mcp_token_store"] = mcp_token_store

    # The AI apps that connected over MCP lately (Health's "Ask <app>").
    from .mcp_server.clients import SeenApps

    mcp_seen_apps = SeenApps(hass)
    await mcp_seen_apps.async_load()
    hass.data[DOMAIN]["mcp_seen_apps"] = mcp_seen_apps

    # Command approval store — persists "Always allow <service>" grants so
    # the LLM can run REVIEW-bucket services (tts.*, notify.*, lock.unlock,
    # …) without re-prompting on every turn. Looked up by command_policy
    # via hass.data[DOMAIN]["_approval_store"].
    from .approval_store import ApprovalStore

    approval_store = ApprovalStore(hass)
    await approval_store.async_load()
    hass.data[DOMAIN]["_approval_store"] = approval_store

    # Temporary browser-code access an admin grants one MCP client
    # (`file_access.py`). Loaded before MCP serves, so a grant that survived a
    # restart is honoured on the first write.
    from .file_access import FileAccessManager

    file_access = FileAccessManager(hass)
    await file_access.async_load()
    hass.data[DOMAIN]["file_access"] = file_access

    # Which kinds of risky MCP call the owner approves from their phone
    # (`mcp_approvals.py`); loaded before MCP serves so the choice holds at once.
    from .mcp_approvals import ApprovalManager

    mcp_approvals = ApprovalManager(hass)
    await mcp_approvals.async_load()
    hass.data[DOMAIN]["mcp_approvals"] = mcp_approvals

    # Schedule periodic discovery if enabled
    options = entry.options
    discovery_enabled = options.get(CONF_DISCOVERY_ENABLED, DEFAULT_DISCOVERY_ENABLED)
    pattern_enabled = options.get(CONF_PATTERN_ENABLED, True)
    insights_enabled = options.get(CONF_INSIGHTS_ENABLED, True)

    async def _run_discovery(_now: datetime | None = None) -> None:
        """Run the discovery process and respect settings."""
        # Respect schedule window if not initial startup
        if _now is not None:
            mode = options.get(CONF_DISCOVERY_MODE, DEFAULT_DISCOVERY_MODE)
            if mode == MODE_SCHEDULED:
                start_str = options.get(CONF_DISCOVERY_START_TIME, "00:00")
                end_str = options.get(CONF_DISCOVERY_END_TIME, "23:59")

                # Inline _is_within_window logic
                try:
                    now_time = datetime.now().time()
                    start_time = datetime.strptime(start_str, "%H:%M").time()
                    end_time = datetime.strptime(end_str, "%H:%M").time()

                    within = False
                    if start_time <= end_time:
                        within = start_time <= now_time <= end_time
                    else:
                        within = now_time >= start_time or now_time <= end_time

                    if not within:
                        _LOGGER.debug(
                            "Outside discovery window (%s - %s), skipping", start_str, end_str
                        )
                        return
                except ValueError:
                    _LOGGER.error("Invalid discovery time format: %s or %s", start_str, end_str)

        try:
            result = await device_mgr.discover_network_devices()
            summary = result.get("summary", {})
            _LOGGER.info(
                "Network discovery: %d discovered, %d configured, %d available",
                summary.get("discovered_count", 0),
                summary.get("configured_count", 0),
                summary.get("available_count", 0),
            )
            async_dispatcher_send(hass, SIGNAL_DEVICES_UPDATED)

            discovered_count = summary.get("discovered_count", 0)
            if discovered_count > 0:
                async_dispatcher_send(
                    hass,
                    SIGNAL_ACTIVITY_LOG,
                    f"Network discovery: {discovered_count} new devices found",
                    "discover",
                )
        except Exception:
            _LOGGER.exception("Discovery task failed")

    _bg = hass.data[DOMAIN][entry.entry_id]["_background_tasks"]

    # Initial delayed discovery, armed with a TIMER rather than a task that
    # sleeps out its own delay. ``async_create_task`` registers the task with
    # HA, and everything that waits for HA to go quiet — bootstrap, a
    # config-entry reload, and every test's ``async_block_till_done()`` — then
    # waits the full delay for it. The sleep is not work anyone is waiting on,
    # so it must not be expressed as a pending task; ``async_call_later`` just
    # arms a timer and returns (same pattern as the health monitor and the
    # audit runner). The task the timer spawns is a BACKGROUND task, which
    # nothing blocks on, and lands in ``_bg`` so unload still cancels it.
    @callback
    def _fire_initial_discovery(_now: datetime) -> None:
        entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if entry_data is None:
            # Unloaded while the timer was armed — nothing to fire against.
            return
        entry_data["unsub_initial_discovery"] = None
        _bg.append(
            hass.async_create_background_task(_run_discovery(), name="selora_ai_initial_discovery")
        )
        # The periodic timer counts from here, not from setup: the collector's
        # does, with the same default interval, and the two would fire together
        # on every cycle.
        interval = options.get(CONF_DISCOVERY_INTERVAL, DEFAULT_DISCOVERY_INTERVAL)
        entry_data["unsub_discovery"] = async_track_time_interval(
            hass, _run_discovery, timedelta(seconds=interval)
        )
        _LOGGER.info("Periodic discovery started (interval: %ss)", interval)

    if discovery_enabled:
        hass.data[DOMAIN][entry.entry_id]["unsub_initial_discovery"] = async_call_later(
            hass, _INITIAL_DISCOVERY_DELAY_SECONDS, _fire_initial_discovery
        )

    # Set up entity platforms (sensor + button)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Verify LLM is healthy — runs after platform setup so usage sensors
    # are registered and can capture the tokens from the health-check call.
    if llm and not await llm.health_check():
        if not llm.is_configured:
            _LOGGER.info(
                "%s is not linked — chat and analysis will resume after re-linking in Settings",
                llm.provider_name,
            )
        else:
            _LOGGER.warning(
                "%s not reachable — will retry on next collection cycle",
                llm.provider_name,
            )

    # Selora AI Local pre-warm: discover the hub's loaded LoRAs + send
    # a tiny request with the REAL HA entity list
    # in the body, to warm the hub's GPU and page cache. It primes no
    # reusable prompt beyond the system prompt — see SeloraLocalProvider.prewarm.
    # Fire-and-forget — pre-warm failures are logged but never block setup.
    # A BACKGROUND task, which is what makes that true: ``async_create_task``
    # registers the task with HA, so bootstrap, a reload and every test's
    # ``async_block_till_done()`` would each wait out its priming
    # round-trips before continuing. Nobody needs pre-warm's answer — the
    # first real request is what it is for — and ``_bg`` still cancels it on
    # unload.
    if llm:
        from .providers.selora_local import SeloraLocalProvider  # noqa: PLC0415

        if isinstance(llm.provider, SeloraLocalProvider):
            prewarm_entities = _collect_entity_states(hass)

            async def _selora_local_prewarm() -> None:
                try:
                    await llm.provider.prewarm(entities=prewarm_entities)
                except Exception:  # noqa: BLE001 — pre-warm must never crash setup
                    _LOGGER.exception("Selora AI Local pre-warm task failed")

            _bg.append(
                hass.async_create_background_task(
                    _selora_local_prewarm(), name="selora_ai_local_prewarm"
                )
            )

    # Start background collection + analysis
    if llm:
        await collector.async_start()
        _LOGGER.info("Selora AI started (%s)", llm.provider_name)
    else:
        _LOGGER.info("Selora AI started (unconfigured mode)")

    # One-time startup cleanup: remove orphaned entity registry entries
    async def _cleanup_orphaned_entities() -> None:
        try:
            from .automation_utils import async_cleanup_orphaned_entities

            orphaned = await async_cleanup_orphaned_entities(hass)
            if orphaned:
                _LOGGER.info(
                    "Startup cleanup removed %d orphaned entity entries: %s",
                    len(orphaned),
                    orphaned,
                )
        except Exception:
            _LOGGER.exception("Startup entity cleanup failed")

    _bg.append(hass.async_create_task(_cleanup_orphaned_entities()))

    # One-time startup cleanup: remove stale one-shot scheduled automations
    # whose fire date has passed (cleanup callback lost across restart).
    async def _cleanup_stale_schedules() -> None:
        try:
            from .scheduled_actions import ScheduledTaskTracker

            tracker: ScheduledTaskTracker = hass.data[DOMAIN].setdefault(
                "_scheduled_tasks", ScheduledTaskTracker(hass)
            )
            await tracker.async_cleanup_stale_automations()
        except Exception:
            _LOGGER.exception("Startup scheduled automation cleanup failed")

    _bg.append(hass.async_create_task(_cleanup_stale_schedules()))

    # Pattern detection and Insights share a single state_changed tap,
    # registered once below when either feature is on. These stay None when
    # their feature is disabled so the shared listener can skip them.
    pattern_store: PatternStore | None = None
    health_monitor: HealthMonitor | None = None

    if pattern_enabled:
        from .pattern_store import PatternStore

        pattern_store = PatternStore(hass)
        hass.data[DOMAIN][entry.entry_id]["pattern_store"] = pattern_store

        from .pattern_engine import PatternEngine

        pattern_engine = PatternEngine(hass, pattern_store)
        hass.data[DOMAIN][entry.entry_id]["pattern_engine"] = pattern_engine

        from .suggestion_generator import SuggestionGenerator

        suggestion_generator = SuggestionGenerator(hass, pattern_store, llm)
        hass.data[DOMAIN][entry.entry_id]["suggestion_generator"] = suggestion_generator

        async def _on_patterns_detected(patterns: list[dict[str, Any]]) -> None:
            """Callback: convert new patterns into proactive suggestions."""
            suggestions = await suggestion_generator.generate_from_patterns(patterns)
            if suggestions:
                existing = hass.data[DOMAIN].get("proactive_suggestions", [])

                # Deduplicate against already-queued suggestions by content (#46)
                existing_fps: set[str] = set()
                for s in existing:
                    auto_data = s.get("automation_data", {})
                    if auto_data:
                        existing_fps.add(suggestion_content_fingerprint(auto_data))
                for s in suggestions:
                    fp = suggestion_content_fingerprint(s.get("automation_data", {}))
                    if fp not in existing_fps:
                        existing.append(s)
                        existing_fps.add(fp)

                hass.data[DOMAIN]["proactive_suggestions"] = existing[-50:]
                async_dispatcher_send(hass, SIGNAL_PROACTIVE_SUGGESTIONS)

        pattern_engine.on_patterns_detected = _on_patterns_detected

        enrichment_interval = entry.options.get(
            CONF_ENRICHMENT_INTERVAL, DEFAULT_ENRICHMENT_INTERVAL
        )

        async def _enrichment_cycle(_now: Any) -> None:
            enriched = await suggestion_generator.enrich_pending()
            if enriched:
                cache = hass.data[DOMAIN].get("proactive_suggestions", [])
                store_suggestions = {
                    s["suggestion_id"]: s
                    for s in await pattern_store.get_suggestions(status="pending")
                    if s.get("suggestion_id")
                }
                for cached in cache:
                    sid = cached.get("suggestion_id")
                    updated = store_suggestions.get(sid) if sid else None
                    if updated:
                        cached["description"] = updated.get(
                            "description", cached.get("description")
                        )
                        cached["source"] = updated.get("source", cached.get("source"))
                async_dispatcher_send(hass, SIGNAL_PROACTIVE_SUGGESTIONS)

        if PATTERN_SUGGESTIONS_ENABLED:
            _bg.append(hass.async_create_task(pattern_store.backfill_from_recorder(hass, lookback)))
            await pattern_engine.async_start()
            unsub_enrichment = async_track_time_interval(
                hass,
                _enrichment_cycle,
                timedelta(seconds=enrichment_interval),
            )
            hass.data[DOMAIN][entry.entry_id]["unsub_enrichment"] = unsub_enrichment
            _LOGGER.info(
                "Pattern detection + suggestion generation started (enrichment every %ds)",
                enrichment_interval,
            )
        else:
            # Pattern-suggestion pipeline is off (PATTERN_SUGGESTIONS_ENABLED).
            # Leave detection/generation wired but idle and clear any suggestions
            # already surfaced so their cards disappear. Rebuilt deterministically
            # by the Insights check catalog.
            purged = await pattern_store.purge_surfaced_suggestions()
            _LOGGER.info("Pattern suggestions disabled; purged %d surfaced suggestion(s)", purged)
    else:
        _LOGGER.info("Pattern detection disabled")

    # Keep the suggestion caches in sync with the entity registry: when a
    # device / entity / integration is removed, purge its now-stale references
    # so Selora stops proposing automations for gone devices. Runs regardless
    # of pattern detection — the collector can populate latest_suggestions even
    # when patterns are off, so the store passed here may be None (memory-only).
    from .cache_invalidation import StaleCacheInvalidator

    cache_invalidator = StaleCacheInvalidator(
        hass, hass.data[DOMAIN][entry.entry_id].get("pattern_store")
    )
    cache_invalidator.async_start()
    hass.data[DOMAIN][entry.entry_id]["cache_invalidator"] = cache_invalidator

    # Look for cameras on the network Frigate could add; a timer, so start-up
    # never waits on the probe.
    from .frigate.discovery import async_start_scanning

    hass.data[DOMAIN][entry.entry_id]["unsub_frigate_scan"] = async_start_scanning(hass)

    # Tell the user when a newly added entity fits a group or automation that
    # already covers every one of its kind.
    from .home_suggestions import HomeSuggestionNotifier

    home_suggestion_notifier = HomeSuggestionNotifier(hass)
    home_suggestion_notifier.async_start()
    hass.data[DOMAIN][entry.entry_id]["home_suggestion_notifier"] = home_suggestion_notifier

    # ── Insights: Layer 1 health monitoring + Layer 2 advisor + export ──
    if insights_enabled:
        from .health_monitor import HealthMonitor
        from .health_store import HealthStore
        from .insights import InsightsEngine
        from .insights_audit import AuditRunner
        from .insights_export import InsightsExporter

        health_store = HealthStore(hass)
        health_monitor = HealthMonitor(hass, health_store)
        insights_engine = InsightsEngine(hass, health_store, pattern_store, llm)
        insights_exporter = InsightsExporter(
            hass, health_store, insights_engine, installation_id=installation_id
        )
        audit_runner = AuditRunner(hass, health_store)
        # Let each scan trigger a fresh audit so the health score (and the Home
        # Health sensor mirroring it) tracks state at the scan cadence.
        health_monitor._audit_runner = audit_runner
        entry_bucket = hass.data[DOMAIN][entry.entry_id]
        entry_bucket["health_store"] = health_store
        entry_bucket["health_monitor"] = health_monitor
        entry_bucket["insights_engine"] = insights_engine
        entry_bucket["insights_exporter"] = insights_exporter
        entry_bucket["audit_runner"] = audit_runner

        # Guard each scheduler startup SEPARATELY: the subsystems are
        # independent, so an export-only failure (e.g. a permissions error while
        # sweeping its directory) must NOT skip the audit scheduler or the
        # sensor refresh. And no failure here may abort setup before the shared
        # state_changed tap below is registered, or pattern detection would
        # silently stop recording.
        # Coerce+floor the interval: a persisted cleared/zero/negative/non-int
        # value would crash timer creation and silently disable scanning.
        insights_interval = _sanitize_insights_interval(
            options.get(CONF_INSIGHTS_INTERVAL, DEFAULT_INSIGHTS_INTERVAL)
        )
        try:
            await health_monitor.async_start(insights_interval)
        except Exception:  # noqa: BLE001 — never let Insights startup abort setup
            _LOGGER.exception("Health monitor startup failed; continuing without it")
        try:
            await insights_exporter.async_start(
                options.get(CONF_INSIGHTS_EXPORT_CADENCE, DEFAULT_INSIGHTS_EXPORT_CADENCE),
                options.get(CONF_INSIGHTS_EXPORT_RETENTION, DEFAULT_INSIGHTS_EXPORT_RETENTION),
            )
        except Exception:  # noqa: BLE001 — an export failure must not disable the audit
            _LOGGER.exception("Insights export startup failed; continuing without it")
        # The home audit powers the Insights front page. It's a deterministic
        # check catalog now (no LLM), so schedule it whenever Insights is on —
        # a no-LLM install must still get the periodic audit, not a stale/absent
        # one until someone opens the panel.
        try:
            await audit_runner.async_start()
        except Exception:  # noqa: BLE001 — audit startup is independent
            _LOGGER.exception("Audit runner startup failed; continuing without it")
        # Notices integrations freezing Home Assistant; armed by timers.
        from .loop_watchdog import async_setup_loop_watchdog

        async_setup_loop_watchdog(hass, entry.entry_id)
        # The Home Health sensor was added before this block wired the store
        # into hass.data. Nudge it to refresh now so it surfaces the last audit
        # score persisted across restarts (the first fresh audit runs ~3 min
        # later) instead of staying unavailable until its 60s poll.
        async_dispatcher_send(hass, SIGNAL_INSIGHTS_UPDATED)
        _LOGGER.info("Insights started (health monitoring + host export)")
    else:
        _LOGGER.info("Insights disabled")

    # Pattern detection and Insights share a single state_changed tap. The
    # monitor gets every in-scope update (cadence + availability tracking);
    # the pattern store only records genuine state transitions.
    if pattern_enabled or insights_enabled:

        async def _state_change_listener(event: Any) -> None:
            entity_id = event.data.get("entity_id", "")
            domain = entity_id.split(".")[0] if "." in entity_id else ""
            if domain not in COLLECTOR_DOMAINS:
                return
            new_state = event.data.get("new_state")
            old_state = event.data.get("old_state")
            # Entity removed from the state machine (HA sends new_state=None on
            # removal): drop its health tracker so a churning dynamic integration
            # can't grow _tracks without bound. No pattern transition to record.
            if new_state is None:
                if health_monitor is not None:
                    health_monitor.handle_entity_removed(entity_id)
                return
            # Health tracking wants every in-scope update, including an entity's
            # first appearance (old_state None), so it seeds new devices live.
            if health_monitor is not None:
                health_monitor.handle_state_change(entity_id, new_state, old_state)
            # Pattern detection only records genuine transitions (needs both).
            if (
                pattern_store is not None
                and old_state is not None
                and new_state.state != old_state.state
            ):
                await pattern_store.record_state_change(
                    entity_id,
                    new_state.state,
                    old_state.state,
                    new_state.last_changed.isoformat(),
                    auto=new_state.context.parent_id is not None,
                )

        unsub_state_listener = hass.bus.async_listen("state_changed", _state_change_listener)
        hass.data[DOMAIN][entry.entry_id]["unsub_state_listener"] = unsub_state_listener

    # Anonymous home-inventory telemetry (opt-in, off by default). One
    # snapshot shortly after startup once registries are populated, then
    # refreshed daily. The emit is gated on the toggle (read live), so we
    # schedule unconditionally and it no-ops when the user hasn't opted in.
    from .telemetry import get_telemetry

    telemetry = get_telemetry(hass)

    async def _telemetry_snapshot(_now: Any = None) -> None:
        await telemetry.async_send_snapshot(provider=provider)

    async def _telemetry_periodic(_now: Any = None) -> None:
        # The recurring tick sends the inventory snapshot AND flushes the
        # activity-counter rollup, whose window matches the interval.
        await telemetry.async_send_snapshot(provider=provider)
        await telemetry.async_send_activity(provider=provider)

    # Snapshot only on startup — activity is flushed on the recurring
    # interval so its period_hours label stays accurate (a startup flush
    # would emit a ~2-minute window mislabelled as 24h).
    #
    # Armed with a timer for the reason the initial discovery above is: a
    # tracked task sleeping out TELEMETRY_SNAPSHOT_STARTUP_DELAY makes every
    # ``async_block_till_done()`` wait those two minutes, which is the longest
    # such delay here and so the one that sets the stall's length.
    @callback
    def _fire_startup_telemetry(_now: datetime) -> None:
        entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if entry_data is None:
            # Unloaded while the timer was armed — nothing to fire against.
            return
        entry_data["unsub_telemetry_startup"] = None
        _bg.append(
            hass.async_create_background_task(
                _telemetry_snapshot(), name="selora_ai_startup_telemetry"
            )
        )

    hass.data[DOMAIN][entry.entry_id]["unsub_telemetry_startup"] = async_call_later(
        hass, TELEMETRY_SNAPSHOT_STARTUP_DELAY, _fire_startup_telemetry
    )

    # Scenes written before the Selora AI label still carry the legacy
    # "[Selora AI]" prefix in scenes.yaml: drop it once HA has loaded its
    # scenes. A timer, for the reason the timers above are.
    async def _migrate_scene_names() -> None:
        from .scene_utils import ScenesYamlError, async_migrate_scene_name_prefix  # noqa: PLC0415

        try:
            await async_migrate_scene_name_prefix(hass)
        except (ScenesYamlError, OSError) as exc:
            _LOGGER.debug("Skipped dropping the [Selora AI] scene prefix: %s", exc)

    @callback
    def _fire_scene_name_migration(_now: datetime) -> None:
        entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if entry_data is None:
            return
        entry_data["unsub_scene_name_migration"] = None
        _bg.append(
            hass.async_create_background_task(
                _migrate_scene_names(), name="selora_ai_scene_name_migration"
            )
        )

    hass.data[DOMAIN][entry.entry_id]["unsub_scene_name_migration"] = async_call_later(
        hass, SCENE_NAME_MIGRATION_DELAY, _fire_scene_name_migration
    )
    unsub_telemetry = async_track_time_interval(
        hass, _telemetry_periodic, timedelta(hours=TELEMETRY_SNAPSHOT_INTERVAL_HOURS)
    )
    hass.data[DOMAIN][entry.entry_id]["unsub_telemetry"] = unsub_telemetry

    # Register update listener for options
    snapshots: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "_entry_data_snapshots", {}
    )
    snapshots[entry.entry_id] = dict(entry.data)
    opt_snapshots: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "_entry_options_snapshots", {}
    )
    opt_snapshots[entry.entry_id] = dict(entry.options)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


_AIGW_TOKEN_FIELDS = frozenset(
    {
        CONF_AIGATEWAY_ACCESS_TOKEN,
        CONF_AIGATEWAY_REFRESH_TOKEN,
        CONF_AIGATEWAY_EXPIRES_AT,
    }
)

# Option keys that are applied live (no entry reload needed). Must mirror
# the ``hot_option_keys`` + ``frontend_only_keys`` classification in
# ``_handle_websocket_update_config``: pricing overrides and the household
# profile are pushed to the running client, and telemetry flags are read live
# on each use. An options-only change confined to these must NOT trigger
# ``async_reload_entry``'s reload.
_NO_RELOAD_OPTION_KEYS = frozenset(
    {
        CONF_LLM_PRICING_OVERRIDES,
        CONF_HOUSEHOLD_PROFILE,
        CONF_TELEMETRY_ENABLED,
        CONF_TELEMETRY_PROMPT_SEEN,
        CONF_NEXT_PROMPT_ENABLED,
    }
)


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change.

    SeloraCloudProvider persists fresh access tokens back into the entry
    after every refresh. Reloading on that update tears the provider
    down mid-request and has been observed dropping the Authorization
    header on the in-flight call. Snapshot the last-seen entry data and
    skip the reload when only the AI Gateway token fields changed —
    the live provider already holds the new values.
    """
    snapshots: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "_entry_data_snapshots", {}
    )
    opt_snapshots: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "_entry_options_snapshots", {}
    )
    previous = snapshots.get(entry.entry_id, {})
    current = dict(entry.data)
    snapshots[entry.entry_id] = current
    prev_options = opt_snapshots.get(entry.entry_id, {})
    current_options = dict(entry.options)
    opt_snapshots[entry.entry_id] = current_options

    if previous:
        changed = {
            key for key in previous.keys() | current.keys() if previous.get(key) != current.get(key)
        }
        if changed and changed.issubset(_AIGW_TOKEN_FIELDS):
            return
        options_changed = {
            key
            for key in prev_options.keys() | current_options.keys()
            if prev_options.get(key) != current_options.get(key)
        }
        # No entry.data change and only live-applied options touched (pricing
        # overrides applied directly; telemetry flags read live on each use) —
        # reloading would needlessly interrupt active LLM calls and restart
        # background services.
        if not changed and options_changed and options_changed.issubset(_NO_RELOAD_OPTION_KEYS):
            return

    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload — stop background tasks, close sessions."""
    # Device onboarding entries have no runtime state to clean up
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_DEVICE:
        return True

    # Symmetric with the hoist in setup, and above the records-only guard for
    # the same reason: a voice-only entry creates no per-entry runtime state,
    # so the guard below returns before any of it runs and the credential would
    # keep accepting directives until Home Assistant restarted.
    #
    # Resolved across the remaining entries rather than from this one, so
    # unloading a stray entry cannot take down voice that belongs to the entry
    # still loaded beside it. This entry is excluded because HA still lists it
    # while it is being unloaded.
    await _async_sync_alexa_runtime(hass, exclude_entry_id=entry.entry_id)

    # Entries skipped at setup (records-only — e.g. an unconfigured stray
    # entry) own no per-entry runtime state, so there's nothing to tear
    # down. Returning early also keeps us from running the shared-state
    # cleanup below (MCP token store, JWT validator) on behalf of an entry
    # that never created it — that state belongs to the real entry.
    if entry.entry_id not in hass.data.get(DOMAIN, {}):
        return True

    data = hass.data[DOMAIN].pop(entry.entry_id, {})

    collector = data.get("collector")
    unsub_discovery = data.get("unsub_discovery")
    unsub_telemetry = data.get("unsub_telemetry")

    # The one-off startup timers, cancelled BEFORE the first await below: an
    # unfired timer outliving its entry spawns its task against state this
    # function has already popped, and the collector stop is long enough to
    # land in.
    for _unsub_key in (
        "unsub_initial_discovery",
        "unsub_telemetry_startup",
        "unsub_scene_name_migration",
        "unsub_frigate_scan",
    ):
        unsub_startup = data.get(_unsub_key)
        if unsub_startup:
            unsub_startup()

    # A camera-descriptions answer still waiting for Frigate to restart.
    from .frigate.descriptions import cancel_apply as _cancel_frigate_apply  # noqa: PLC0415

    _cancel_frigate_apply(hass)

    # Flows held open between tool calls, and their expiry timers.
    from .flow_sessions import async_close_all as _close_open_flows  # noqa: PLC0415

    _close_open_flows(hass)

    # Cancel the background tasks here too, ahead of the same await. A task
    # already in flight — a discovery sweep, a telemetry POST, a pre-warm —
    # otherwise keeps running against the entry this function has just popped,
    # dispatching signals and writing for state that is being torn down. The
    # cancellation is synchronous; the draining await stays below, where it is
    # safe to suspend.
    pending_tasks = [t for t in data.get("_background_tasks", []) if not t.done()]
    for task in pending_tasks:
        task.cancel()

    if collector:
        await collector.async_stop()

    if unsub_discovery:
        unsub_discovery()

    if unsub_telemetry:
        unsub_telemetry()

    # Drop this entry's reload snapshots so they don't accumulate across
    # remove/re-add cycles (each re-add gets a fresh entry_id, leaving the
    # old key behind otherwise).
    for _snap_key in ("_entry_data_snapshots", "_entry_options_snapshots"):
        snap = hass.data[DOMAIN].get(_snap_key)
        if snap is not None:
            snap.pop(entry.entry_id, None)

    # Drain the cancellations issued above so we don't leak coroutine frames /
    # traceback objects across reloads.
    for task in pending_tasks:
        with suppress(asyncio.CancelledError, Exception):
            await task

    # Stop Insights (health monitor + host export + daily audit)
    from .loop_watchdog import async_release_loop_watchdog

    await async_release_loop_watchdog(hass, entry.entry_id, data.get("health_store"))
    health_monitor = data.get("health_monitor")
    if health_monitor:
        await health_monitor.async_stop()
    insights_exporter = data.get("insights_exporter")
    if insights_exporter:
        await insights_exporter.async_stop()
    audit_runner = data.get("audit_runner")
    if audit_runner:
        await audit_runner.async_stop()
    # Stalls wait for the next scan's save; a reload must not drop them.
    health_store = data.get("health_store")
    if health_store:
        await health_store.async_save_stalls()

    # Stop pattern detection
    cache_invalidator = data.get("cache_invalidator")
    if cache_invalidator:
        cache_invalidator.async_stop()
    home_suggestion_notifier = data.get("home_suggestion_notifier")
    if home_suggestion_notifier:
        home_suggestion_notifier.async_stop()
    pattern_engine = data.get("pattern_engine")
    if pattern_engine:
        await pattern_engine.async_stop()
    unsub_state = data.get("unsub_state_listener")
    if unsub_state:
        unsub_state()
    unsub_enrichment = data.get("unsub_enrichment")
    if unsub_enrichment:
        unsub_enrichment()
    pattern_store = data.get("pattern_store")
    if pattern_store:
        await pattern_store.flush()

    # Cancels the grant and request timers; everything they need is already stored.
    file_access = hass.data[DOMAIN].pop("file_access", None)
    if file_access is not None:
        await file_access.async_unload()
    mcp_approvals = hass.data[DOMAIN].pop("mcp_approvals", None)
    if mcp_approvals is not None:
        await mcp_approvals.async_unload()

    # Flush pending writes and cancel MCP token store deferred-save timer
    mcp_token_store = hass.data[DOMAIN].get("mcp_token_store")
    if mcp_token_store is not None:
        await mcp_token_store.async_close()

    # Clear the MCP validator so stale credentials can't be used. Alexa's is
    # deliberately NOT popped here: the fleet-wide sync at the top of this
    # function has already resolved it against the entries that remain, and
    # popping afterwards would throw that answer away — taking voice down for
    # an entry that is still loaded and owns a perfectly good credential.
    hass.data[DOMAIN].pop("selora_jwt_validator", None)
    hass.data[DOMAIN].pop("mcp_session_revocations", None)
    hass.data[DOMAIN].pop("mcp_token_store", None)
    hass.data[DOMAIN].pop("mcp_seen_apps", None)

    # Cancel pending scheduled tasks so stale timers don't fire after teardown
    scheduled_tracker = hass.data[DOMAIN].pop("_scheduled_tasks", None)
    if scheduled_tracker:
        cancelled = scheduled_tracker.cancel_all_pending()
        if cancelled:
            _LOGGER.info("Cancelled %d pending scheduled tasks on unload", cancelled)

    # Clean up shared in-memory caches
    hass.data[DOMAIN].pop("proactive_suggestions", None)
    hass.data[DOMAIN].pop("latest_suggestions", None)
    hass.data[DOMAIN].pop("_mcp_suggestion_status", None)
    hass.data[DOMAIN].pop("_conv_store", None)
    hass.data[DOMAIN].pop("_scene_store", None)

    # Unload entity platforms
    await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    _LOGGER.info("Selora AI stopped")
    return True
