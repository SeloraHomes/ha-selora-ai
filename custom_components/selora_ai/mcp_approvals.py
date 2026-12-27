"""Approving risky MCP calls from a phone, for owners who opt in.

A form in the app (``mcp_server/confirmations.py``) proves a person answered
only as far as the app is honest about it. An owner who wants more can choose
kinds of action — installing code, unlocking or opening, removing things,
restarting — that then need approval from a Home Assistant login: a push to
the admins' phones opens the panel, where they allow it or not. The app can
cancel, never approve. See ``docs/dev/mcp-approvals.md``.

An approval lets that app do that kind of action for ``GRANT_MINUTES``, so a
burst of related changes is one tap. Requests and grants live in memory: a
restart ends them, and the next call simply asks again. The choice of kinds
is stored.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
import logging
import re
from typing import TYPE_CHECKING, Any, Final
import uuid

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .admin_push import async_admin_phone_services, async_clear, async_push_all, push_data
from .const import DOMAIN, PANEL_PATH
from .helpers import CallerCredential, sanitize_untrusted_text

if TYPE_CHECKING:
    from homeassistant.auth.models import User

_LOGGER = logging.getLogger(__name__)

STORE_KEY: Final = f"{DOMAIN}.mcp_approvals"
STORE_VERSION: Final = 1
EVENT_UPDATED: Final = "selora_ai_mcp_approvals_updated"

CATEGORIES: Final = ("code", "security", "removal", "restart")
GRANT_MINUTES: Final = 10
REQUEST_TTL: Final = timedelta(minutes=10)
# Every request buzzes the admins' phones; a looping agent must not spam them.
_MAX_REQUESTS_PER_HOUR: Final = 6
_SUMMARY_LIMIT: Final = 600

_TOOL_CATEGORY: Final[dict[str, str]] = {
    "selora_hacs_install": "code",
    "selora_hacs_add_repository": "code",
    "selora_install_app": "code",
    "selora_import_blueprint": "code",
    "selora_add_dashboard_resource": "code",
    "selora_update_dashboard_resource": "code",
    "selora_remove_device": "removal",
    "selora_remove_entity": "removal",
    "selora_remove_integration": "removal",
    "selora_delete_blueprint": "removal",
    "selora_remove_frigate_camera": "removal",
    "selora_hacs_remove": "removal",
    "selora_delete_file": "removal",
    "selora_restart_home_assistant": "restart",
}
# Services that leave the home less secure. Locking and arming make it more
# so: asking for them as "unlock, disarm or open" misdescribed the request.
_UNSECURING_SERVICES: Final = frozenset(
    {"lock.unlock", "lock.open", "alarm_control_panel.alarm_disarm"}
)
# For a garage door or gate, every cover service asks except these, which
# can only shut or hold it: tilt, position and any service core adds later
# may open it. Home Assistant maps its generic turn_on and toggle to opening.
_SAFE_COVER_SERVICES: Final = frozenset(
    {"cover.close_cover", "cover.close_cover_tilt", "cover.stop_cover", "cover.stop_cover_tilt"}
)
_GENERIC_OPENING: Final = frozenset({"homeassistant.turn_on", "homeassistant.toggle"})
_OPENING_CLASSES: Final = frozenset({"garage", "gate"})
# What a scene member may be stored as and still leave the home as secure.
_LOCKED_STATES: Final = frozenset({"locked", "locking"})
_DISARMED_STATES: Final = frozenset({"disarmed", "disarming"})
_CLOSED_STATES: Final = frozenset({"closed", "closing"})
_COVER_POSITIONS: Final = ("current_position", "current_tilt_position")
# An update entity's install downloads and runs a new version: a HACS
# integration's code, an app's image, a device's firmware.
_INSTALLING_SERVICES: Final = frozenset({"update.install"})
_EXECUTE_COMMAND: Final = "selora_execute_command"
_ACTIVATE_SCENE: Final = "selora_activate_scene"
# Services that activate a scene they target; core maps its generic turn_on
# to the scene's own.
SCENE_ACTIVATING: Final = frozenset({"scene.turn_on", *_GENERIC_OPENING})

# Notification text by language; the panel has its own copy in translations/.
_TITLE_BY_LANG: Final = {
    "en": "An AI assistant needs your approval",
    "fr": "Un assistant IA demande votre accord",
    "de": "Ein KI-Assistent braucht Ihre Zustimmung",
    "es": "Un asistente de IA necesita tu aprobación",
    "it": "Un assistente IA chiede la tua approvazione",
}
_CATEGORY_BY_LANG: Final[dict[str, dict[str, str]]] = {
    "en": {
        "code": "install code",
        "security": "unlock, disarm or open",
        "removal": "remove something",
        "restart": "restart Home Assistant",
    },
    "fr": {
        "code": "installer du code",
        "security": "déverrouiller, désarmer ou ouvrir",
        "removal": "supprimer un élément",
        "restart": "redémarrer Home Assistant",
    },
    "de": {
        "code": "Code installieren",
        "security": "entriegeln, entschärfen oder öffnen",
        "removal": "etwas entfernen",
        "restart": "Home Assistant neu starten",
    },
    "es": {
        "code": "instalar código",
        "security": "desbloquear, desarmar o abrir",
        "removal": "eliminar algo",
        "restart": "reiniciar Home Assistant",
    },
    "it": {
        "code": "installare codice",
        "security": "sbloccare, disinserire o aprire",
        "removal": "rimuovere qualcosa",
        "restart": "riavviare Home Assistant",
    },
}
_BODY_BY_LANG: Final = {
    "en": "{agent} wants to {category}: {action}",
    "fr": "{agent} veut {category} : {action}",
    "de": "{agent} möchte {category}: {action}",
    "es": "{agent} quiere {category}: {action}",
    "it": "{agent} vuole {category}: {action}",
}
_REVIEW_BY_LANG: Final = {
    "en": "Review the request",
    "fr": "Examiner la demande",
    "de": "Anfrage prüfen",
    "es": "Revisar la solicitud",
    "it": "Esamina la richiesta",
}


class ApprovalError(Exception):
    """A decision that cannot be made, with a code the panel maps to text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _lang(hass: HomeAssistant) -> str:
    from .llm_client.command_policy import _normalize_lang  # noqa: PLC0415

    lang = _normalize_lang(hass.config.language)
    return lang if lang in _TITLE_BY_LANG else "en"


def _targets(arguments: Mapping[str, Any]) -> list[str]:
    raw = arguments.get("entity_id")
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, list):
        return [str(part) for part in raw]
    return []


def _opening_cover(hass: HomeAssistant, entity_id: str, attributes: Mapping[str, Any]) -> bool:
    live = hass.states.get(entity_id)
    device_class = (live.attributes if live is not None else attributes).get("device_class")
    return device_class in _OPENING_CLASSES


def _stored_state(value: Any) -> tuple[str, Mapping[str, Any]]:
    """A scene member's state and attributes, as a scene or ``scene.apply`` holds them."""
    if isinstance(value, Mapping):
        return str(value.get("state") or ""), value
    if isinstance(value, bool):
        return ("on" if value else "off"), {}
    return str(value or ""), {}


def unsecured_by(hass: HomeAssistant, states: Mapping[str, Any]) -> list[str]:
    """The entities that setting *states* would unlock, disarm or open.

    A scene sets each member back to what it stored, so one holding a lock
    as unlocked unlocks it, with no service call naming the lock. A cover
    follows its stored position or tilt before its state, so a garage door
    stored "closed" at 40% opens; only fully closed counts as closed.
    """
    found: list[str] = []
    for entity_id, value in states.items():
        domain = str(entity_id).split(".", 1)[0]
        state, attributes = _stored_state(value)
        if domain == "lock":
            unsecured = state not in _LOCKED_STATES
        elif domain == "alarm_control_panel":
            unsecured = state in _DISARMED_STATES
        elif domain == "cover" and _opening_cover(hass, str(entity_id), attributes):
            unsecured = state not in _CLOSED_STATES or any(
                attributes.get(key) not in (None, 0) for key in _COVER_POSITIONS
            )
        else:
            unsecured = False
        if unsecured:
            found.append(str(entity_id))
    return found


def unsecured_by_scenes(hass: HomeAssistant, scene_ids: list[str]) -> list[str]:
    """The entities that activating *scene_ids* would unlock, disarm or open.

    Only scenes Home Assistant itself stores can be read. An integration's
    own scene (a hub's lighting preset) keeps its contents on the device and
    counts as safe: asking before every one would put a confirmation in front
    of ordinary lighting.
    """
    from .config_inspect import loaded_scene_states  # noqa: PLC0415

    found: list[str] = []
    for scene_id in scene_ids:
        states = loaded_scene_states(hass, scene_id)
        if states is not None:
            found += [eid for eid in unsecured_by(hass, states) if eid not in found]
    return found


def scene_unsecures_reason(hass: HomeAssistant, members: list[str]) -> str:
    """Why activating a scene holding *members* is high risk, naming them."""
    names = []
    for entity_id in members[:_MAX_TARGETS]:
        state = hass.states.get(entity_id)
        name = state.attributes.get("friendly_name") if state is not None else None
        names.append(sanitize_untrusted_text(str(name or entity_id), 80))
    more = len(members) - len(names)
    listed = ", ".join(names) + (f" and {more} more" if more > 0 else "")
    return f"Activates a scene that unlocks, disarms or opens {listed} — physical access risk."


def _activated_scene(hass: HomeAssistant, arguments: Mapping[str, Any]) -> list[str]:
    entity_id = str(arguments.get("entity_id") or "").strip()
    if entity_id:
        return [entity_id]
    from .scene_utils import resolve_scene_entity_id  # noqa: PLC0415

    scene_id = str(arguments.get("scene_id") or "").strip()
    resolved = resolve_scene_entity_id(hass, scene_id) if scene_id else None
    return [resolved] if resolved else []


def category_of(hass: HomeAssistant, tool: str, arguments: Mapping[str, Any]) -> str | None:
    """The kind of action a confirmed call of *tool* is, if it is one owners gate."""
    if tool == _ACTIVATE_SCENE:
        scene = _activated_scene(hass, arguments)
        if str(arguments.get("scene_id") or "").strip() and not all(
            hass.states.get(entity_id) is not None for entity_id in scene or [""]
        ):
            # Not loaded yet: the tool reloads scenes to find it, after this
            # check, so what it holds is unknown here.
            return "security"
        return "security" if _unsecured_members(hass, tool, arguments) else None
    if tool != _EXECUTE_COMMAND:
        return _TOOL_CATEGORY.get(tool)
    service = str(arguments.get("service") or "").strip().lower()
    if service in _INSTALLING_SERVICES:
        return "code"
    if service in _UNSECURING_SERVICES or _unsecured_members(hass, tool, arguments):
        return "security"
    opens_cover = (
        service.startswith("cover.") and service not in _SAFE_COVER_SERVICES
    ) or service in _GENERIC_OPENING
    if opens_cover:
        for entity_id in _targets(arguments):
            state = hass.states.get(entity_id)
            if state is not None and state.attributes.get("device_class") in _OPENING_CLASSES:
                return "security"
    return None


# Arguments that only prove a confirmation matches its preview.
_NOT_DESCRIBED: Final = frozenset(
    {"confirmed", "fingerprint", "confirm_token", "registry_id", "content_hash", "replaces_hash"}
)


def describe(title: str, arguments: Mapping[str, Any]) -> str:
    """The action as the person approving it reads it: the tool and its arguments."""
    parts = [
        f"{key.replace('_', ' ')}: {value if isinstance(value, str) else repr(value)}"
        for key, value in arguments.items()
        if key not in _NOT_DESCRIBED and value not in (None, "", [], {})
    ]
    text = f"{title} ({'; '.join(parts)})" if parts else title
    return sanitize_untrusted_text(text, _SUMMARY_LIMIT)


# Targets named before "and N more": a room's locks are still one glance.
_MAX_TARGETS: Final = 5
# Arguments naming what a non-entity call acts on. Read as the app sent them.
_SUBJECT_ARGS: Final = ("file", "repository", "slug", "camera", "url", "path", "resource")
_SLUG: Final = re.compile(r"[a-z0-9_]+")


async def async_summarize(
    hass: HomeAssistant, tool: str, title: str, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """The call as a person reads it: what it does — a service by Home
    Assistant's own translated name — and on what, each target by its name
    and area. ``describe`` keeps the exact call for anyone who wants it."""
    what = title
    if tool == _EXECUTE_COMMAND:
        what = await _service_name(hass, str(arguments.get("service") or ""))
    targets = [_entity_target(hass, entity_id) for entity_id in _targets(arguments)]
    if isinstance(device_id := arguments.get("device_id"), str) and device_id:
        targets.append(_device_target(hass, device_id))
    if isinstance(entry_id := arguments.get("entry_id"), str) and entry_id:
        targets.append(_entry_target(hass, entry_id))
    for key in _SUBJECT_ARGS:
        if isinstance(value := arguments.get(key), str) and value.strip():
            targets.append({"name": sanitize_untrusted_text(value, 160)})
    # A scene that unlocks something is asked about for that lock: name it
    # first, or the person sees only "Leave" (nothing, for scene.apply), and
    # five scenes would push it past what is shown.
    unsecured = [_entity_target(hass, eid) for eid in _unsecured_members(hass, tool, arguments)]
    named = {target["id"] for target in unsecured}
    targets = unsecured + [t for t in targets if t.get("id") not in named]
    return {
        "what": sanitize_untrusted_text(what, 80),
        "targets": targets[:_MAX_TARGETS],
        "more": max(len(targets) - _MAX_TARGETS, 0),
    }


def _unsecured_members(hass: HomeAssistant, tool: str, arguments: Mapping[str, Any]) -> list[str]:
    """What a scene call would unlock, disarm or open, as `category_of` found it."""
    if tool == _ACTIVATE_SCENE:
        return unsecured_by_scenes(hass, _activated_scene(hass, arguments))
    if tool != _EXECUTE_COMMAND:
        return []
    service = str(arguments.get("service") or "").strip().lower()
    if service in SCENE_ACTIVATING:
        return unsecured_by_scenes(hass, _targets(arguments))
    data = arguments.get("data")
    entities = data.get("entities") if isinstance(data, Mapping) else None
    if service == "scene.apply" and isinstance(entities, Mapping):
        return unsecured_by(hass, entities)
    return []


async def _service_name(hass: HomeAssistant, service: str) -> str:
    domain, _, name = service.strip().lower().partition(".")
    if not (_SLUG.fullmatch(domain) and _SLUG.fullmatch(name)):
        return service
    from homeassistant.helpers.translation import async_get_translations  # noqa: PLC0415

    try:
        strings = await async_get_translations(hass, hass.config.language, "services", [domain])
    except HomeAssistantError:
        strings = {}
    return strings.get(f"component.{domain}.services.{name}.name") or (
        name.replace("_", " ").capitalize()
    )


def _area_name(hass: HomeAssistant, area_id: str | None) -> str | None:
    from homeassistant.helpers import area_registry as ar  # noqa: PLC0415

    area = ar.async_get(hass).async_get_area(area_id) if area_id else None
    return area.name if area is not None else None


def _with_detail(target: dict[str, Any], detail: str | None) -> dict[str, Any]:
    if detail:
        target["detail"] = sanitize_untrusted_text(detail, 80)
    return target


def _entity_target(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    """Its name and area as the person knows them; an entity already gone
    (a removal) is named from its registry entry."""
    from homeassistant.helpers import device_registry as dr  # noqa: PLC0415
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    entity_id = sanitize_untrusted_text(entity_id, 255)
    entry = er.async_get(hass).async_get(entity_id)
    state = hass.states.get(entity_id)
    name = (state.attributes.get("friendly_name") if state else None) or (
        (entry.name or entry.original_name) if entry else None
    )
    area_id = entry.area_id if entry else None
    if entry is not None and area_id is None and entry.device_id:
        device = dr.async_get(hass).async_get(entry.device_id)
        area_id = device.area_id if device else None
    target = {"name": sanitize_untrusted_text(name or entity_id, 120), "id": entity_id}
    return _with_detail(target, _area_name(hass, area_id))


def _device_target(hass: HomeAssistant, device_id: str) -> dict[str, Any]:
    from homeassistant.helpers import device_registry as dr  # noqa: PLC0415

    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return {"name": sanitize_untrusted_text(device_id, 80)}
    name = device.name_by_user or device.name or device_id
    target = {"name": sanitize_untrusted_text(name, 120)}
    return _with_detail(target, _area_name(hass, device.area_id))


def _entry_target(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return {"name": sanitize_untrusted_text(entry_id, 80)}
    return _with_detail({"name": sanitize_untrusted_text(entry.title, 120)}, entry.domain)


def readable(summary: Mapping[str, Any]) -> str:
    """One line of a summary, for the notification: "Unlock Front Door"."""
    names = ", ".join(str(t["name"]) for t in summary.get("targets", []))
    if more := summary.get("more"):
        names = f"{names} +{more}"
    return f"{summary['what']} {names}".strip()


class ApprovalManager:
    """The owner's choice of gated kinds, pending requests and live grants."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self._enabled: set[str] = set()
        self._requests: dict[str, dict[str, Any]] = {}
        self._grants: dict[tuple[str, str], datetime] = {}
        self._asks: dict[str, list[datetime]] = {}
        self._timers: dict[str, Callable[[], None]] = {}
        # request id → the task pushing it, which clearing waits on: a clear
        # that overtook its push would leave the phone's alert up.
        self._pushes: dict[str, asyncio.Task[Any]] = {}
        self._unloaded = False

    async def async_load(self) -> None:
        """Read which kinds the owner gates."""
        data = await self._store.async_load() or {}
        self._enabled = {c for c in data.get("categories") or [] if c in CATEGORIES}

    async def async_unload(self) -> None:
        """Cancel the timers and take down the requests nobody can answer now.

        Requests live in memory, so after a reload their notifications would
        open a request that no longer exists.
        """
        self._unloaded = True
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        pending = [r for r in self._requests.values() if r["status"] == "pending"]
        self._requests.clear()
        for request in pending:
            persistent_notification.async_dismiss(self._hass, self._tag(request))
            await self._clear_phones(request)

    @callback
    def _changed(self) -> None:
        self._hass.bus.async_fire(EVENT_UPDATED, {})

    # ── Settings ─────────────────────────────────────────────────────────

    @property
    def enabled(self) -> list[str]:
        """The gated kinds, in display order."""
        return [c for c in CATEGORIES if c in self._enabled]

    async def async_set_enabled(self, categories: list[str]) -> list[str]:
        """Choose the gated kinds; one turned off drops its grants."""
        self._enabled = {c for c in categories if c in CATEGORIES}
        self._grants = {k: v for k, v in self._grants.items() if k[1] in self._enabled}
        await self._store.async_save({"categories": self.enabled})
        _LOGGER.warning("Selora AI: phone approval now covers %s", self.enabled or "nothing")
        self._changed()
        return self.enabled

    # ── The MCP side ─────────────────────────────────────────────────────

    def needs_approval(
        self, credential: CallerCredential | None, tool: str, arguments: Mapping[str, Any]
    ) -> str | None:
        """The gated kind a confirmed call still needs approving for, else None.

        An installer's support session is exempt: the homeowner lent the hub
        to them as an admin, and every push would land on the homeowner's
        phone in the middle of the install.
        """
        if credential is None or credential.support_session is not None:
            return None
        category = category_of(self._hass, tool, arguments)
        if category is None or category not in self._enabled:
            return None
        expires = self._grants.get((credential.key, category))
        if expires is not None and expires > _now():
            return None
        return category

    async def async_ask(
        self,
        credential: CallerCredential,
        category: str,
        action: str,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Ask the admins, or report the request already asked or answered.

        *action* is the exact call; *summary* (``async_summarize``) is what
        the person reads first."""
        now = _now()
        for request in self._requests.values():
            if request["credential"] != credential.key or request["category"] != category:
                continue
            if request["status"] == "pending":
                return self._pending_result(request)
            if request["status"] == "denied":
                return {
                    "denied": True,
                    "error": (
                        "The owner did not allow this from their phone. Don't ask again "
                        "unless they tell you to."
                    ),
                }
        hour_ago = now - timedelta(hours=1)
        asks = [t for t in self._asks.get(credential.key, []) if t > hour_ago]
        if len(asks) >= _MAX_REQUESTS_PER_HOUR:
            return {
                "error": (
                    "Too many approval requests in the last hour. Ask the user to open the "
                    "Selora AI panel, or try again later."
                )
            }
        self._asks[credential.key] = [*asks, now]

        from .file_access import agent_label  # noqa: PLC0415

        name = sanitize_untrusted_text(credential.name, 80) if credential.name else None
        client = sanitize_untrusted_text(credential.client, 40) if credential.client else None
        request: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "credential": credential.key,
            "agent": client or agent_label(credential.kind, name),
            "agent_kind": credential.kind,
            "agent_name": name,
            "agent_client": client,
            "category": category,
            "action": sanitize_untrusted_text(action, _SUMMARY_LIMIT),
            "summary": summary,
            "minutes": GRANT_MINUTES,
            "created_at": _iso(now),
            "expires_at": _iso(now + REQUEST_TTL),
            "status": "pending",
        }
        self._requests[request["id"]] = request
        self._arm(request["id"], REQUEST_TTL.total_seconds())
        _LOGGER.warning(
            "Selora AI: %s asks for approval to %s: %s",
            request["agent"],
            category,
            request["action"],
        )
        await self._notify(request)
        self._changed()
        return self._pending_result(request)

    async def async_ask_for_call(
        self, credential: CallerCredential, category: str, tool: str, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Ask about one tool call, as both the exact call and its plain
        summary. The one way a call asks: the form path and the plain path
        each built the request themselves, and only one gained the summary."""
        from .mcp_server.annotations import tool_annotations  # noqa: PLC0415

        title = str(tool_annotations(tool).get("title") or tool)
        return await self.async_ask(
            credential,
            category,
            describe(title, arguments),
            await async_summarize(self._hass, tool, title, arguments),
        )

    @staticmethod
    def _pending_result(request: dict[str, Any]) -> dict[str, Any]:
        return {
            "requires_phone_approval": True,
            "status": "pending",
            "request_id": request["id"],
            "expires_at": request["expires_at"],
            "next": (
                "The owner got a notification on their phone. Tell the user to approve it "
                "there or in the Selora AI panel, then call again with the same arguments "
                "and confirmed=true. Nothing you send can approve it."
            ),
        }

    # ── The person's side ────────────────────────────────────────────────

    def snapshot(self) -> dict[str, Any]:
        """Settings, pending requests and live grants, for the panel."""
        now = _now()
        return {
            "categories": list(CATEGORIES),
            "enabled": self.enabled,
            "minutes": GRANT_MINUTES,
            "requests": [
                {k: v for k, v in r.items() if k != "credential"}
                for r in self._requests.values()
                if r["status"] == "pending"
            ],
            "grants": [
                {"category": category, "expires_at": _iso(expires)}
                for (_, category), expires in self._grants.items()
                if expires > now
            ],
        }

    async def async_decide(self, request_id: str, approve: bool, user: User) -> dict[str, Any]:
        """Allow (granting that kind to that app for a while) or refuse a request."""
        request = self._requests.get(request_id)
        if request is None:
            raise ApprovalError("not_found", "That request does not exist any more.")
        if request["status"] != "pending":
            raise ApprovalError("expired", "That request was already answered or has lapsed.")
        self._clear_notifications(request)
        who = sanitize_untrusted_text(user.name or user.id, 80)
        if not approve:
            request["status"] = "denied"
            # Kept until it would have lapsed, so asking again is answered "no"
            # without buzzing the phones again.
            _LOGGER.warning("Selora AI: %s refused %s", who, request["agent"])
            self._changed()
            return {"status": "denied"}
        expires = _now() + timedelta(minutes=GRANT_MINUTES)
        self._grants[(request["credential"], request["category"])] = expires
        self._disarm(request_id)
        del self._requests[request_id]
        _LOGGER.warning(
            "Selora AI: %s let %s %s for %d min",
            who,
            request["agent"],
            request["category"],
            GRANT_MINUTES,
        )
        self._changed()
        return {"status": "approved", "expires_at": _iso(expires)}

    # ── Timers and notifications ─────────────────────────────────────────

    def _arm(self, request_id: str, delay: float) -> None:
        @callback
        def _fire(_now_: datetime) -> None:
            self._timers.pop(request_id, None)
            if self._unloaded or (request := self._requests.pop(request_id, None)) is None:
                return
            if request["status"] == "pending":
                self._clear_notifications(request)
            self._changed()

        self._timers[request_id] = async_call_later(self._hass, delay, _fire)

    def _disarm(self, request_id: str) -> None:
        if (cancel := self._timers.pop(request_id, None)) is not None:
            cancel()

    def _tag(self, request: dict[str, Any]) -> str:
        return f"selora_mcp_approval_{request['id']}"

    async def _notify(self, request: dict[str, Any]) -> None:
        lang = _lang(self._hass)
        link = f"/{PANEL_PATH}?mcp_approval={request['id']}"
        title = _TITLE_BY_LANG[lang]
        body = _BODY_BY_LANG[lang].format(
            agent=request["agent"],
            category=_CATEGORY_BY_LANG[lang][request["category"]],
            action=readable(request["summary"]) if request["summary"] else request["action"],
        )
        persistent_notification.async_create(
            self._hass,
            f"{body}\n\n[{_REVIEW_BY_LANG[lang]}]({link})",
            title=title,
            notification_id=self._tag(request),
        )
        if services := await async_admin_phone_services(self._hass):
            self._pushes[request["id"]] = self._hass.async_create_background_task(
                async_push_all(
                    self._hass,
                    services,
                    push_data(title, body, link, self._tag(request), "selora_mcp_approval"),
                ),
                "selora_mcp_approval_push",
            )

    def _clear_notifications(self, request: dict[str, Any]) -> None:
        persistent_notification.async_dismiss(self._hass, self._tag(request))
        if not self._unloaded:
            self._hass.async_create_background_task(
                self._clear_phones(request), "selora_mcp_approval_clear"
            )

    async def _clear_phones(self, request: dict[str, Any]) -> None:
        if (push := self._pushes.pop(request["id"], None)) is not None:
            await push
        await async_clear(self._hass, self._tag(request))


def manager(hass: HomeAssistant) -> ApprovalManager | None:
    """The running manager, or None before setup."""
    found = hass.data.get(DOMAIN, {}).get("mcp_approvals")
    return found if isinstance(found, ApprovalManager) else None
