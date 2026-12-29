"""Execute tool calls from the LLM using existing Selora AI components.

Dispatches tool names to handlers that wrap DeviceManager and MCP server
functions. No logic is duplicated — all tool execution calls existing code.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
import logging
import re
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import HomeAssistant

from .const import MAX_TOOL_RESULT_CHARS
from .device_manager import DeviceManager
from .helpers import caller_scope, sanitize_untrusted_text
from .tool_registry import PROPOSAL_TOOL_NAMES, TOOL_MAP

if TYPE_CHECKING:
    from .types import ChatProposal, ExecuteCommandArgs

_LOGGER = logging.getLogger(__name__)


class ToolExecutor:
    """Dispatch tool calls to existing Selora AI components."""

    def __init__(
        self,
        hass: HomeAssistant,
        device_manager: DeviceManager,
        *,
        is_admin: bool,
        session_id: str | None = None,
    ) -> None:
        self._hass = hass
        self._device_manager = device_manager
        self._is_admin = is_admin
        # Threaded through to ``_tool_execute_command`` /
        # ``_tool_validate_action`` so they can honour the user's
        # Session-scope and Always-scope approval grants. Without this
        # the tool path would always answer ``requires_approval`` for
        # a REVIEW service even after the user clicked Allow — every
        # turn would surface another approval card.
        self._session_id = session_id
        # Per-request log of tools that successfully dispatched. The
        # streaming chat handler reads this after the LLM stream ends
        # to suppress duplicate execute_command JSON blocks.
        self.call_log: list[dict[str, Any]] = []
        # A camera search that found nothing ends on the card asking to make
        # a camera look for it, except the search written from the message
        # (``camera_question``): a question it misread must not get one.
        self.offer_camera_card = True
        # Whether the user asked about the cameras (set per turn from
        # ``camera_question.points_at_cameras``). When not — the model also
        # searches "was the dog fed?" — the card follows its answer instead
        # of standing in for it.
        self.camera_question = True
        # Listing marker → every entity id it stands for, this turn.
        self.listings: dict[str, list[str]] = {}

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool call and return a JSON-serialisable result."""
        arguments = self.logged_arguments(tool_name, arguments)
        tool_def = TOOL_MAP.get(tool_name)
        if tool_def is None:
            _LOGGER.warning("Unknown tool requested by LLM: %s", tool_name)
            return {"error": f"Unknown tool: {tool_name}"}

        if tool_def.requires_admin and not self._is_admin:
            _LOGGER.warning("Non-admin attempted write tool: %s", tool_name)
            return {"error": f"Tool '{tool_name}' requires admin privileges"}

        handler = self._handlers.get(tool_name)
        if handler is None:
            return {"error": f"No handler for tool: {tool_name}"}

        try:
            # Some tools (the dashboard reads) are non-admin but must still
            # respect a per-dashboard require_admin flag, and the handler
            # signature carries no identity.
            with caller_scope(self._is_admin):
                result = await handler(arguments)
        except Exception as exc:
            _LOGGER.exception("Tool %s execution failed", tool_name)
            err_result = {"error": f"Tool execution failed: {exc}"}
            self.call_log.append({"tool": tool_name, "arguments": arguments, "result": err_result})
            return err_result

        # A proposal is never trimmed: it becomes the card, and the turn ends
        # there, so it never goes back to the model. Trimmed, a long
        # automation would lose actions and nobody would see it.
        sized = result if "proposal" in result else _truncate_result(result)
        truncated = _attach_remaining_intent(sized, arguments)
        self.call_log.append({"tool": tool_name, "arguments": arguments, "result": truncated})
        return truncated

    @staticmethod
    def logged_arguments(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The arguments as the tool log records them.

        The log's readers (approval cards, duplicate guards) read an
        ``execute_command`` target from ``entity_id`` alone, so ``entity_ids``
        is folded into it here; every other key is kept as sent.
        """
        if tool_name != "execute_command":
            return arguments
        rest = {k: v for k, v in arguments.items() if k not in ("entity_id", "entity_ids")}
        return {**rest, **execute_command_arguments(arguments)}

    @property
    def _handlers(self) -> dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]]:
        """Map tool names to handler coroutines."""
        return {
            "get_home_snapshot": self._get_home_snapshot,
            "discover_network_devices": self._discover_network_devices,
            "add_integration": self._add_integration,
            "ignore_discovered_device": self._ignore_discovered_device,
            "list_devices": self._list_devices,
            "get_device": self._get_device,
            "get_device_triggers": self._get_device_triggers,
            "get_entity_state": self._get_entity_state,
            "find_entities_by_area": self._find_entities_by_area,
            "validate_action": self._validate_action,
            "execute_command": self._execute_command,
            "list_dashboards": self._list_dashboards,
            "insert_dashboard_card": self._insert_dashboard_card,
            "search_entities": self._search_entities,
            "get_entity_history": self._get_entity_history,
            "eval_template": self._eval_template,
            "list_suggestions": self._list_suggestions,
            "accept_suggestion": self._accept_suggestion,
            "dismiss_suggestion": self._dismiss_suggestion,
            "delete_automation": self._delete_automation,
            "rename_automation": self._rename_automation,
            "restore_deleted": self._restore_deleted,
            "delete_scene": self._delete_scene,
            "propose_scene": self._propose_scene,
            "propose_automation": self._propose_automation,
            "list_groups": self._list_groups,
            "create_group": self._create_group,
            "update_group": self._update_group,
            "delete_group": self._delete_group,
            "list_areas": self._list_areas,
            "assign_area": self._assign_area,
            "create_area": self._create_area,
            "update_area": self._update_area,
            "delete_area": self._delete_area,
            "list_floors": self._list_floors,
            "create_floor": self._create_floor,
            "update_floor": self._update_floor,
            "delete_floor": self._delete_floor,
            "list_blueprints": self._list_blueprints,
            "get_blueprint": self._get_blueprint,
            "list_categories": self._list_categories,
            "create_category": self._create_category,
            "assign_category": self._assign_category,
            "delete_category": self._delete_category,
            "update_entity": self._update_entity,
            "update_device": self._update_device,
            "list_services": self._list_services,
            "list_scripts": self._list_scripts,
            "get_script": self._get_script,
            "set_script": self._set_script,
            "delete_script": self._delete_script,
            "list_labels": self._list_labels,
            "create_label": self._create_label,
            "assign_labels": self._assign_labels,
            "delete_label": self._delete_label,
            "list_helpers": self._list_helpers,
            "get_logs": self._get_logs,
            "check_system": self._check_system,
            "reload_integration": self._reload_integration,
            "fix_repair": self._fix_repair,
            "ignore_repair": self._ignore_repair,
            "remove_from_home": self._remove_from_home,
            "install_update": self._install_update,
            "add_cameras_to_frigate": self._add_cameras_to_frigate,
            "set_camera_objects": self._set_camera_objects,
            "set_camera_snapshots": self._set_camera_snapshots,
            "get_camera_descriptions": self._get_camera_descriptions,
            "set_camera_descriptions": self._set_camera_descriptions,
            "get_face_recognition": self._get_face_recognition,
            "set_face_recognition": self._set_face_recognition,
            "move_frigate_camera": self._move_frigate_camera,
            "fix_frigate_camera": self._fix_frigate_camera,
            "find_camera_events": self._find_camera_events,
            "show_camera_events": self._show_camera_events,
            "get_frigate_status": self._get_frigate_status,
            "get_automation_traces": self._get_automation_traces,
            "get_automation": self._get_automation,
            "get_scene": self._get_scene,
            "find_references": self._find_references,
            "get_dashboard": self._get_dashboard,
            "get_dashboard_card": self._get_dashboard_card,
            "create_dashboard": self._create_dashboard,
            "create_helper": self._create_helper,
            "update_helper": self._update_helper,
            "delete_helper": self._delete_helper,
            "delete_dashboard": self._delete_dashboard,
            "update_dashboard": self._update_dashboard,
            "add_dashboard_view": self._add_dashboard_view,
            "update_dashboard_view": self._update_dashboard_view,
            "remove_dashboard_view": self._remove_dashboard_view,
            "update_dashboard_card": self._update_dashboard_card,
            "remove_dashboard_card": self._remove_dashboard_card,
            "move_dashboard_card": self._move_dashboard_card,
            "group_dashboard_cards": self._group_dashboard_cards,
        }

    # ── Read tools ──────────────────────────────────────────────────

    async def _get_home_snapshot(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_get_home_snapshot

        return await _tool_get_home_snapshot(self._hass)

    async def _discover_network_devices(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .integration_manager import async_list_discovered

        result = dict(await self._device_manager.discover_network_devices())
        # Named and sanitized as the Discovered cards are: a device's
        # advertised name is untrusted text.
        result["discovered"] = await async_list_discovered(self._hass)
        return result

    async def _list_devices(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_list_devices

        return await _tool_list_devices(self._hass, arguments)

    async def _get_device(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_get_device

        return await _tool_get_device(self._hass, arguments)

    async def _get_device_triggers(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_get_device_triggers

        return await _tool_get_device_triggers(self._hass, arguments)

    async def _get_entity_state(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_get_entity_state

        return await _tool_get_entity_state(self._hass, arguments)

    async def _find_entities_by_area(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_find_entities_by_area

        return await _tool_find_entities_by_area(self._hass, arguments)

    async def _validate_action(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.commands import _tool_validate_action

        return await _tool_validate_action(self._hass, arguments, session_id=self._session_id)

    async def _execute_command(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.commands import _tool_execute_command

        return await _tool_execute_command(
            self._hass, execute_command_arguments(arguments), session_id=self._session_id
        )

    async def _list_dashboards(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        # Every dashboard, not just the writable ones: this is how a caller
        # discovers the url_path for the read tools, which handle YAML boards
        # fine. `editable` is what keeps it usable as a placement picker.
        from .dashboard_manager import list_dashboards

        return {"dashboards": await list_dashboards(self._hass)}

    async def _insert_dashboard_card(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_insert_card

        return await async_insert_card(self._hass, arguments)

    async def _search_entities(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_search_entities

        result = await _tool_search_entities(self._hass, arguments)
        # A listing (filters, no name) hands the reply a marker that stands
        # for ALL its matches, past the rows this result carries: the chat
        # swaps it for a tile marker after the turn (``expand_search_markers``),
        # so the model neither copies hundreds of ids nor shows only the first
        # rows. The ids are taken now, from the same states the model counts.
        if result.get("matches") and not str(arguments.get("query") or "").strip():
            uncapped = {k: v for k, v in arguments.items() if k != "limit"}
            every = await _tool_search_entities(
                self._hass, uncapped, ceiling=MAX_SEARCH_MARKER_TILES
            )
            # Past the tile cap the marker would stand for less than it
            # claims; without one the model narrows or says what it left out.
            if not every.get("omitted"):
                marker = search_marker(len(self.listings) + 1)
                self.listings[marker] = [m["entity_id"] for m in every.get("matches") or []]
                result["tiles"] = marker
        return result

    async def _get_entity_history(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_get_entity_history

        return await _tool_get_entity_history(self._hass, arguments)

    async def _eval_template(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.entities import _tool_eval_template

        return await _tool_eval_template(self._hass, arguments)

    async def _list_groups(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.groups import _tool_list_groups

        return await _tool_list_groups(self._hass, arguments)

    _VALID_SUGGESTION_STATUSES = frozenset({"pending", "accepted", "dismissed", "snoozed"})

    async def _list_suggestions(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Return pending automation suggestions from the pattern store."""
        from . import _get_pattern_store
        from .types import SuggestionDict

        store = _get_pattern_store(self._hass)
        if store is None:
            return {"suggestions": [], "message": "No suggestion data available yet."}

        status = str(arguments.get("status", "pending")).strip()
        if status not in self._VALID_SUGGESTION_STATUSES:
            return {
                "error": f"Invalid status '{status}'. Must be one of: {', '.join(sorted(self._VALID_SUGGESTION_STATUSES))}"
            }

        suggestions: list[SuggestionDict] = await store.get_suggestions(status=status)

        # Return a concise view for the LLM to present conversationally
        result = []
        for s in suggestions[:10]:  # Cap at 10 to keep token usage bounded
            result.append(
                {
                    "suggestion_id": s.get("suggestion_id", ""),
                    "description": s.get("description", ""),
                    "confidence": round(s.get("confidence", 0), 2),
                    "evidence_summary": s.get("evidence_summary", ""),
                }
            )

        return {
            "suggestions": result,
            "total": len(suggestions),
        }

    # ── Write tools (admin-only, checked in execute()) ──────────────

    async def _accept_suggestion(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Accept a PatternStore suggestion and create the automation in HA."""
        from . import _get_pattern_store
        from .automation_utils import assess_automation_risk, async_create_automation

        suggestion_id = str(arguments.get("suggestion_id", "")).strip()
        if not suggestion_id:
            return {"error": "suggestion_id is required"}

        store = _get_pattern_store(self._hass)
        if store is None:
            return {"error": "Suggestion store not available yet"}

        suggestions = await store.get_suggestions(status="pending")
        target = next((s for s in suggestions if s.get("suggestion_id") == suggestion_id), None)
        if target is None:
            return {"error": f"Suggestion {suggestion_id} not found or not pending"}

        automation_data = target.get("automation_data", {})
        if not automation_data:
            return {"error": "Suggestion does not include automation data"}

        created = await async_create_automation(
            self._hass,
            automation_data,
            version_message=f"Created from suggestion {suggestion_id}",
        )
        if not created["success"]:
            return {"error": "Failed to create automation from suggestion"}

        await store.update_suggestion_status(suggestion_id, status="accepted")

        return {
            "suggestion_id": suggestion_id,
            "status": "accepted",
            "automation_id": created.get("automation_id", ""),
            "risk_assessment": assess_automation_risk(automation_data),
        }

    async def _dismiss_suggestion(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dismiss a PatternStore suggestion the user doesn't want."""
        from datetime import UTC, datetime

        from . import _get_pattern_store

        suggestion_id = str(arguments.get("suggestion_id", "")).strip()
        reason = str(arguments.get("reason", "")).strip() or "user-declined"
        if not suggestion_id:
            return {"error": "suggestion_id is required"}

        store = _get_pattern_store(self._hass)
        if store is None:
            return {"error": "Suggestion store not available yet"}

        updated = await store.update_suggestion_status(
            suggestion_id,
            status="dismissed",
            dismissed_at=datetime.now(UTC).isoformat(),
            dismissal_reason=reason,
        )
        if not updated:
            return {"error": f"Suggestion {suggestion_id} not found"}

        return {
            "suggestion_id": suggestion_id,
            "status": "dismissed",
            "reason": reason,
        }

    async def _restore_deleted(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """The matches, as a card the user restores from — never a restore itself."""
        from .trash import async_restore_candidates

        result = await async_restore_candidates(self._hass, arguments)
        if result["candidates"]:
            result["note"] = (
                "Shown to the user as a card: each match's flow, its YAML and a "
                "Restore button. Nothing is restored until they press it."
            )
        return result

    async def _rename_automation(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Change an automation's name/description in place — no card, no proposal."""
        from .mcp_server.automations import _tool_rename_automation

        return await _tool_rename_automation(self._hass, arguments, session_id=self._session_id)

    async def _delete_automation(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card.

        The tool never deletes directly — it returns a ``requires_approval``
        result carrying a ``delete`` descriptor. The tool loop short-circuits
        on ``requires_approval`` and the synthesizer turns it into a
        ``command_approval`` card; the actual delete runs only when the user
        taps Delete (``_resolve_approval`` in ``__init__``).
        """
        from .mcp_server.automations import _preview_delete_automation

        return await _preview_delete_automation(self._hass, arguments)

    async def _delete_scene(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card.

        See :meth:`_delete_automation` — deletion is deferred to the user's
        tap on the confirmation card.
        """
        from .mcp_server.scenes import _preview_delete_scene

        return await _preview_delete_scene(self._hass, arguments)

    async def _propose_scene(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Check a scene proposal and hand it to the card, or say what is wrong.

        Nothing is written: the turn ends at the card (``requires_approval``)
        and Accept writes it. A mistake goes back to the model, which can fix
        it in the same turn.
        """
        from .scene_utils import async_resolve_scene_ref, validate_scene_payload

        scene = {"name": arguments.get("name"), "entities": arguments.get("entities")}
        is_valid, reason, normalized = validate_scene_payload(scene, self._hass)
        if not is_valid or normalized is None:
            return {"error": reason}
        proposal: ChatProposal = {"kind": "scene", "scene": normalized}
        if ref := _opt_str(arguments.get("scene_id")):
            scene_id, error = await async_resolve_scene_ref(self._hass, ref)
            if error:
                return {"error": error}
            proposal["refine_scene_id"] = scene_id
        return _proposal_result(proposal, arguments)

    async def _propose_automation(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Check an automation proposal and hand it to the card, or say what is wrong.

        Rejected with the same ground truth the correction round gives
        (``build_service_feedback``), so the model fixes it in this turn.
        """
        from .automation_utils import build_service_feedback, validate_automation_payload

        automation = arguments.get("automation")
        is_valid, reason, normalized = validate_automation_payload(automation, self._hass)
        if not is_valid or normalized is None:
            rejected = automation if isinstance(automation, dict) else None
            return {"error": build_service_feedback(self._hass, reason, rejected)}
        proposal: ChatProposal = {"kind": "automation", "automation": normalized}
        if automation_id := _opt_str(arguments.get("automation_id")):
            proposal["refine_automation_id"] = automation_id
        return _proposal_result(proposal, arguments)

    async def _create_group(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Create a group helper (executes immediately — creation is reversible)."""
        from .mcp_server.groups import _tool_create_group

        return await _tool_create_group(self._hass, arguments)

    async def _update_group(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Change a group's members or name (executes immediately)."""
        from .mcp_server.groups import _tool_update_group

        return await _tool_update_group(self._hass, arguments)

    async def _delete_group(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card.

        See :meth:`_delete_automation` — deletion is deferred to the user's
        tap on the confirmation card.
        """
        from .mcp_server.groups import _preview_delete_group

        return await _preview_delete_group(self._hass, arguments)

    # ── Registry tools ──────────────────────────────────────────────

    async def _list_floors(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import floor_overview

        return floor_overview(self._hass)

    async def _create_floor(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import async_create_floor

        return async_create_floor(
            self._hass,
            name=str(arguments.get("name", "")),
            level=_opt_level(arguments.get("level")),
            icon=_opt_str(arguments.get("icon")),
            aliases=_opt_list(arguments.get("aliases")),
        )

    async def _update_floor(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import async_update_floor

        return async_update_floor(
            self._hass,
            floor=str(arguments.get("floor", "")),
            new_name=_opt_str(arguments.get("new_name")),
            level=_opt_level(arguments.get("level")),
            icon=_opt_str(arguments.get("icon")),
            aliases=_opt_list(arguments.get("aliases")),
            clear=_opt_list(arguments.get("clear")),
        )

    async def _delete_floor(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card.

        See :meth:`_delete_area` — deletion waits for the user's tap.
        """
        from .mcp_server.registry import _preview_delete_floor

        return await _preview_delete_floor(self._hass, arguments)

    async def _list_blueprints(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .blueprint_manager import async_list_blueprints

        return await async_list_blueprints(self._hass, _opt_str(arguments.get("domain")))

    async def _get_blueprint(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .blueprint_manager import async_get_blueprint

        return await async_get_blueprint(
            self._hass,
            str(arguments.get("domain", "")),
            str(arguments.get("path", "")),
        )

    async def _list_categories(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .category_manager import category_overview

        return category_overview(self._hass, _opt_str(arguments.get("scope")))

    async def _create_category(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .category_manager import async_create_category

        return async_create_category(self._hass, **category_kwargs(arguments))

    async def _assign_category(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .category_manager import async_assign_category

        return await async_assign_category(
            self._hass,
            entity_ids=_as_list(arguments.get("entity_ids")),
            scope=str(arguments.get("scope", "")),
            category=_opt_str(arguments.get("category")),
        )

    async def _delete_category(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card."""
        from .mcp_server.registry import _preview_delete_category

        return await _preview_delete_category(self._hass, arguments)

    async def _list_areas(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import area_overview

        return area_overview(self._hass, include_entities=bool(arguments.get("include_entities")))

    async def _list_services(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import list_services

        return list_services(self._hass, arguments.get("domain"))

    async def _assign_area(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import async_assign_area

        return await async_assign_area(
            self._hass,
            area=str(arguments.get("area", "")),
            entity_ids=_as_list(arguments.get("entity_ids")),
            device_ids=_as_list(arguments.get("device_ids")),
        )

    async def _create_area(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import async_create_area

        return async_create_area(
            self._hass,
            name=str(arguments.get("name", "")),
            floor=_opt_str(arguments.get("floor")),
            icon=_opt_str(arguments.get("icon")),
            aliases=_opt_list(arguments.get("aliases")),
        )

    async def _update_area(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .mcp_server.registry import _update_area_kwargs
        from .registry_manager import async_update_area

        return async_update_area(self._hass, **_update_area_kwargs(arguments))

    async def _delete_area(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card.

        See :meth:`_delete_automation` — deletion is deferred to the user's
        tap on the confirmation card.
        """
        from .mcp_server.registry import _preview_delete_area

        return await _preview_delete_area(self._hass, arguments)

    async def _update_entity(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Metadata edits execute; a disable or an entity_id rename asks first.

        See :meth:`_delete_automation` — the irreversible cases are deferred to
        the user's tap on the confirmation card.
        """
        from .mcp_server.previews import _preview_update_entity

        return await _preview_update_entity(self._hass, arguments)

    async def _update_device(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Rename and area moves execute; a disable asks first."""
        from .mcp_server.previews import _preview_update_device

        return await _preview_update_device(self._hass, arguments)

    # ── Scripts ─────────────────────────────────────────────────────

    async def _list_scripts(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .script_manager import async_list_scripts

        return await async_list_scripts(self._hass)

    async def _get_script(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .script_manager import async_get_script

        return await async_get_script(self._hass, str(arguments.get("script", "")))

    async def _set_script(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Creating a script executes; replacing an existing one asks first."""
        from .mcp_server.previews import _preview_set_script

        sequence = arguments.get("sequence")
        if not isinstance(sequence, list):
            return {"error": "sequence must be a list of action steps."}
        return await _preview_set_script(self._hass, arguments)

    async def _delete_script(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card.

        See :meth:`_delete_automation` — deletion is deferred to the user's
        tap on the confirmation card.
        """
        from .mcp_server.scripts_helpers import _preview_delete_script

        return await _preview_delete_script(self._hass, arguments)

    # ── Labels ──────────────────────────────────────────────────────

    async def _list_labels(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .label_manager import label_overview

        return label_overview(self._hass)

    async def _create_label(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .label_manager import async_create_label

        return async_create_label(self._hass, **label_kwargs(arguments))

    async def _assign_labels(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .label_manager import async_assign_labels

        return await async_assign_labels(
            self._hass,
            add_labels=_as_list(arguments.get("add_labels")),
            remove_labels=_as_list(arguments.get("remove_labels")),
            entity_ids=_as_list(arguments.get("entity_ids")),
            device_ids=_as_list(arguments.get("device_ids")),
            areas=_as_list(arguments.get("areas")),
        )

    async def _delete_label(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a delete target and surface a confirmation card."""
        from .mcp_server.scripts_helpers import _preview_delete_label

        return await _preview_delete_label(self._hass, arguments)

    # ── Helpers and diagnostics ─────────────────────────────────────

    async def _list_helpers(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .registry_manager import helper_overview

        return await helper_overview(self._hass, _opt_str(arguments.get("domain")))

    async def _check_system(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .system_check import async_check_system

        return await async_check_system(self._hass)

    async def _reload_integration(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .integration_manager import async_reload_integration

        return await async_reload_integration(self._hass, str(arguments.get("entry_id") or ""))

    async def _fix_repair(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .repairs_manager import async_preview_fix

        return await async_preview_fix(
            self._hass, str(arguments.get("domain") or ""), str(arguments.get("issue_id") or "")
        )

    async def _install_update(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .update_manager import async_preview_install

        return await async_preview_install(self._hass, str(arguments.get("entity_id") or ""))

    async def _set_camera_objects(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.objects import async_preview_set_objects

        return await async_preview_set_objects(self._hass, arguments)

    async def _set_camera_snapshots(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.snapshots import async_preview_set_snapshots

        return await async_preview_set_snapshots(self._hass, arguments)

    async def _get_camera_descriptions(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.descriptions import async_camera_descriptions

        return await async_camera_descriptions(self._hass)

    async def _set_camera_descriptions(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.descriptions import async_preview_set_descriptions

        return await async_preview_set_descriptions(self._hass, arguments)

    async def _get_face_recognition(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.faces import async_face_recognition

        return await async_face_recognition(self._hass)

    async def _set_face_recognition(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.faces import async_preview_set_face_recognition

        return await async_preview_set_face_recognition(self._hass, arguments)

    async def _move_frigate_camera(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.moving import async_preview_move_camera

        return await async_preview_move_camera(self._hass, arguments)

    async def _fix_frigate_camera(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.repair import async_preview_fix_camera

        return await async_preview_fix_camera(self._hass, arguments)

    async def _add_cameras_to_frigate(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.setup import async_preview_add_cameras

        return await async_preview_add_cameras(self._hass, arguments)

    async def _find_camera_events(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.events import async_find_events, async_offer_card

        result = await async_find_events(self._hass, arguments)
        # Nothing found because no camera looks for it: the turn ends on the
        # change card, and the model is told so rather than asking in prose.
        if self.offer_camera_card and (proposed := await async_offer_card(self._hass, result)):
            if not self.camera_question:
                for call in proposed:
                    call["after_answer"] = True
            self.call_log.extend(proposed)
            result["offer"] = (
                f"{result['offer']} A card under your reply already asks the user "
                "to confirm it: say what was not found and why, and do not ask, "
                "mention the card or call set_camera_objects."
            )
        return result

    async def _show_camera_events(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.events import show_events

        return show_events(arguments)

    async def _get_frigate_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .frigate.status import async_frigate_status

        return await async_frigate_status(self._hass, arguments)

    async def _remove_from_home(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .removal_cards import async_preview_removal

        return await async_preview_removal(
            self._hass,
            str(arguments.get("kind") or ""),
            str(arguments.get("id") or ""),
            _opt_str(arguments.get("domain")),
        )

    async def _ignore_repair(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .repairs_manager import async_ignore_repair

        return async_ignore_repair(
            self._hass,
            str(arguments.get("domain") or ""),
            str(arguments.get("issue_id") or ""),
            ignore=_opt_bool(arguments.get("ignore")) is not False,
        )

    async def _get_logs(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .diagnostics_tools import get_logs

        return get_logs(
            self._hass,
            level=_opt_str(arguments.get("level")),
            contains=_opt_str(arguments.get("contains")),
        )

    async def _get_automation_traces(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .diagnostics_tools import get_automation_traces

        return await get_automation_traces(self._hass, str(arguments.get("automation", "")))

    async def _get_automation(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .config_inspect import get_automation_config

        return await get_automation_config(self._hass, str(arguments.get("automation", "")))

    async def _get_scene(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .config_inspect import get_scene_config

        return await get_scene_config(self._hass, str(arguments.get("scene", "")))

    async def _find_references(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .config_inspect import find_references

        return find_references(self._hass, str(arguments.get("target", "")))

    # ── Dashboards ──────────────────────────────────────────────────

    async def _get_dashboard(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_get_dashboard

        return await async_get_dashboard(
            self._hass,
            _opt_str(arguments.get("dashboard_target")),
            arguments.get("view"),
        )

    async def _get_dashboard_card(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_get_card

        return await async_get_card(
            self._hass,
            _opt_str(arguments.get("dashboard_target")),
            arguments.get("view"),
            _as_index(arguments.get("card_index")),
        )

    async def _create_dashboard(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Propose a dashboard for the PANEL to create. Creates nothing here."""
        from .dashboard_manager import async_propose_dashboard

        return await async_propose_dashboard(
            self._hass,
            title=str(arguments.get("title", "")),
            url_path=_opt_str(arguments.get("url_path")),
            icon=_opt_str(arguments.get("icon")),
            # `bool("false")` is True, and some providers emit JSON-schema
            # booleans as strings — which would invert the dashboard's
            # visibility. `_opt_bool` returns None for absent, so the documented
            # defaults are applied here rather than by Python truthiness.
            require_admin=_opt_bool(arguments.get("require_admin")) or False,
            show_in_sidebar=_bool_default_true(_opt_bool(arguments.get("show_in_sidebar"))),
        )

    async def _create_helper(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """A storage helper is PROPOSED for the panel; any other runs its flow."""
        from .helper_flow import async_create_flow_helper
        from .helper_manager import CREATABLE_HELPER_DOMAINS, async_propose_helper

        domain = str(arguments.get("domain", "")).strip().lower()
        if domain in CREATABLE_HELPER_DOMAINS:
            return await async_propose_helper(self._hass, domain, create_helper_fields(arguments))
        return await async_create_flow_helper(self._hass, domain, *flow_helper_args(arguments))

    async def _update_helper(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .helper_manager import async_update_helper

        return await async_update_helper(self._hass, **update_helper_kwargs(arguments))

    async def _delete_helper(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a helper deletion and surface a confirmation card."""
        from .helper_manager import async_preview_helper_delete

        return await async_preview_helper_delete(self._hass, str(arguments.get("entity_id", "")))

    async def _delete_dashboard(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Propose deleting a dashboard — the panel performs it, as with create."""
        from .dashboard_manager import async_propose_dashboard_delete

        return await async_propose_dashboard_delete(
            self._hass, str(arguments.get("dashboard_target", ""))
        )

    async def _update_dashboard(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_update_dashboard

        return await async_update_dashboard(self._hass, **update_dashboard_kwargs(arguments))

    async def _add_dashboard_view(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_add_view

        return await async_add_view(self._hass, **add_view_kwargs(arguments))

    async def _update_dashboard_view(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_update_view

        return await async_update_view(self._hass, **update_view_kwargs(arguments))

    async def _remove_dashboard_view(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Resolve a removal target and surface a confirmation card.

        A view takes every card on it, so this defers to the user's tap — see
        :meth:`_delete_automation`.
        """
        from .mcp_server.dashboards import _preview_remove_dashboard_view

        return await _preview_remove_dashboard_view(self._hass, arguments)

    async def _update_dashboard_card(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_update_card

        card = arguments.get("card")
        if not isinstance(card, dict):
            return {"error": "card must be an object with a 'type' field."}
        return await async_update_card(
            self._hass,
            target=_opt_str(arguments.get("dashboard_target")),
            view=arguments.get("view"),
            card_index=_as_index(arguments.get("card_index")),
            card=card,
            expected_fingerprint=_opt_str(arguments.get("expected_fingerprint")),
        )

    async def _remove_dashboard_card(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_remove_card

        return await async_remove_card(
            self._hass,
            target=_opt_str(arguments.get("dashboard_target")),
            view=arguments.get("view"),
            card_index=_as_index(arguments.get("card_index")),
            expected_fingerprint=_opt_str(arguments.get("expected_fingerprint")),
            with_held_cards=_opt_bool(arguments.get("with_held_cards")) is True,
        )

    async def _move_dashboard_card(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_move_card

        return await async_move_card(self._hass, **move_card_kwargs(arguments))

    async def _group_dashboard_cards(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .dashboard_manager import async_group_cards

        raw = arguments.get("card_indices")
        indices = [_as_index(i) for i in raw] if isinstance(raw, list) else []
        container = arguments.get("container")
        return await async_group_cards(
            self._hass,
            target=_opt_str(arguments.get("dashboard_target")),
            view=arguments.get("view"),
            card_indices=indices,
            container=container if isinstance(container, dict) else {},
            expected_view_fingerprint=_opt_str(arguments.get("expected_view_fingerprint")),
        )

    async def _add_integration(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .integration_manager import async_add_integration

        fields = arguments.get("fields")
        return await async_add_integration(
            self._hass,
            str(arguments.get("domain") or ""),
            _opt_str(arguments.get("type")),
            fields if isinstance(fields, dict) else None,
            _opt_str(arguments.get("flow_id")),
            steps if isinstance(steps := arguments.get("steps"), list) else None,
        )

    async def _ignore_discovered_device(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from .integration_manager import async_ignore_discovered

        return await async_ignore_discovered(self._hass, str(arguments.get("flow_id") or ""))


def _as_list(value: Any) -> list[str]:
    """Coerce a tool argument to a list of non-empty strings.

    Models emit a bare string where the schema says array often enough that
    treating it as a one-element list is worth more than the strictness — the
    alternative is refusing "assign_area(entity_ids='light.lamp')" over syntax
    the user never sees.
    """
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def _as_card_list(value: Any) -> list[Any]:
    """Wrap a non-list ``cards`` argument so it is validated, not discarded."""
    if isinstance(value, list):
        return value
    return [value]


def add_view_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``async_add_view`` keyword arguments from raw tool arguments.

    Shared with the MCP surface for the reason ``move_card_kwargs`` is: two
    hand-written copies drift on the next argument added, quietly, in the shape
    where the MCP client rejects what chat accepts. ``cards`` was the next
    argument.
    """
    raw_cards = arguments.get("cards")
    return {
        "target": _opt_str(arguments.get("dashboard_target")),
        "title": str(arguments.get("title", "")),
        "path": _opt_str(arguments.get("path")),
        "icon": _opt_str(arguments.get("icon")),
        "sections": bool(_opt_bool(arguments.get("sections"))),
        "layout": _opt_str(arguments.get("layout")),
        # A single card object is accepted where a list belongs: the parameter
        # names a list, and a model that has one card to place routinely sends
        # it bare. Refusing costs a round to say so.
        #
        # Anything else present is wrapped rather than dropped, so
        # ``async_add_view`` refuses it by name. Nothing validates tool
        # arguments against the schema before dispatch, so reading a malformed
        # value as an omission would create the empty page the all-or-nothing
        # write exists to prevent — quietly, reporting success. Only ``None``
        # is absent here; ``[]`` and ``""`` are filtered as padding one layer
        # down, where "no cards" is a legitimate request.
        "cards": None if raw_cards is None else _as_card_list(raw_cards),
        "options": _opt_options(arguments.get("options")),
    }


def flow_helper_args(arguments: dict[str, Any]) -> tuple[str | None, Any, str | None]:
    """``(type, fields, flow_id)`` for a config-entry helper's flow, shared with MCP.

    Starting a flow, an empty ``fields`` is padding and means "describe the
    form". Continuing one, ``{}`` is the answer to a step with no fields — a
    confirmation — and read as absent the flow could never advance.
    """
    flow_id = _opt_str(arguments.get("flow_id"))
    fields = arguments.get("fields")
    if not isinstance(fields, dict) or (not fields and flow_id is None):
        fields = None
    return _opt_str(arguments.get("type")), fields, flow_id


def label_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``create_label``'s arguments, one reading for chat and MCP."""
    return {
        "name": str(arguments.get("name", "")),
        "icon": _opt_str(arguments.get("icon")),
        "color": _opt_str(arguments.get("color")),
        "description": _opt_str(arguments.get("description")),
        "new_name": _opt_str(arguments.get("new_name")),
        "clear": _opt_list(arguments.get("clear")),
    }


def category_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``create_category``'s arguments, one reading for chat and MCP."""
    return {
        "scope": str(arguments.get("scope", "")),
        "name": str(arguments.get("name", "")),
        "icon": _opt_str(arguments.get("icon")),
        "new_name": _opt_str(arguments.get("new_name")),
        "clear": _opt_list(arguments.get("clear")),
    }


def update_view_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``async_update_view`` keyword arguments, shared with MCP as
    ``add_view_kwargs`` is."""
    return {
        "target": _opt_str(arguments.get("dashboard_target")),
        "view": arguments.get("view"),
        "title": _opt_str(arguments.get("title")),
        "path": _opt_str(arguments.get("path")),
        "icon": _opt_str(arguments.get("icon")),
        "clear": _opt_list(arguments.get("clear")),
        "expected_fingerprint": _opt_str(arguments.get("expected_fingerprint")),
        "layout": _opt_str(arguments.get("layout")),
        "options": _opt_options(arguments.get("options")),
        "section": _opt_index(arguments.get("section")),
    }


def _opt_options(value: Any) -> Any:
    """An options object; some providers send objects as JSON text.

    Only absence and padding (``None``, ``""``, ``{}``) read as not given.
    Anything else malformed is passed on for the manager to refuse by name:
    dropped, it would create the page without the options and report success.
    """
    if value is None or value == "" or value == {}:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def move_card_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``async_move_card`` keyword arguments from raw tool arguments.

    Shared with the MCP surface, which reaches ``move_dashboard_card`` directly:
    a hand-written second copy drifts on the next argument added, quietly, in
    the shape where the MCP client rejects a move chat accepts. Same reason the
    MCP schemas are derived from the chat ``ToolDef``s rather than restated.
    """
    raw_sources = arguments.get("from_indices")
    return {
        "target": _opt_str(arguments.get("dashboard_target")),
        "view": arguments.get("view"),
        # `_opt_index`, not `_as_index`: a move naming `from_indices` sends no
        # `from_index`, and coercing that absence to 0 would move the view's
        # first card alongside the ones that were asked for.
        "from_index": _opt_index(arguments.get("from_index")),
        "from_indices": (
            [_as_index(i) for i in raw_sources] if isinstance(raw_sources, list) else None
        ),
        "to_index": _opt_index(arguments.get("to_index")),
        "to_dashboard": _opt_str(arguments.get("to_dashboard")),
        # Not `_opt_str`: a view reference may be the integer 0, and the
        # destination is "omitted" only when nothing was sent — blanking it
        # would send a move to view 0 onto the source view instead.
        "to_view": _opt_view(arguments.get("to_view")),
        "expected_fingerprint": _opt_str(arguments.get("expected_fingerprint")),
        "expected_view_fingerprint": _opt_str(arguments.get("expected_view_fingerprint")),
        "expected_to_view_fingerprint": _opt_str(arguments.get("expected_to_view_fingerprint")),
    }


def update_dashboard_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``update_dashboard``'s arguments, coerced once for both surfaces.

    Booleans go through ``_opt_bool`` — ``bool("false")`` is True, and some
    providers send booleans as strings — and stay None when absent, which is
    what "leave it as it is" means here.
    """
    return {
        "target": _opt_str(arguments.get("dashboard_target")) or "",
        "title": _opt_str(arguments.get("title")),
        "icon": _opt_str(arguments.get("icon")),
        "require_admin": _opt_bool(arguments.get("require_admin")),
        "show_in_sidebar": _opt_bool(arguments.get("show_in_sidebar")),
        "clear": _opt_list(arguments.get("clear")),
    }


def execute_command_arguments(arguments: dict[str, Any]) -> ExecuteCommandArgs:
    """Fold ``entity_ids`` into the one ``entity_id`` the command path reads.

    Several devices for one service go in one call (``entity_ids``), so a
    request covering several lights fits in the single round a write-only
    response gets — the tool loop confirms from the results and does not ask
    the model again. ``entity_id`` stays for the single-device call; both may
    be given, duplicates are dropped, order is kept.
    """
    ids: list[str] = []
    single = arguments.get("entity_id")
    if isinstance(single, str) and single.strip():
        ids.append(single.strip())
    elif isinstance(single, list):
        ids.extend(str(e).strip() for e in single if str(e).strip())
    several = arguments.get("entity_ids")
    if isinstance(several, list):
        ids.extend(str(e).strip() for e in several if str(e).strip())
    elif isinstance(several, str) and several.strip():
        ids.append(several.strip())
    merged = list(dict.fromkeys(ids))
    # Built from the three keys the command path reads; anything else the
    # model sent is dropped rather than passed along.
    out: ExecuteCommandArgs = {"service": str(arguments.get("service", ""))}
    if merged:
        out["entity_id"] = merged[0] if len(merged) == 1 else merged
    if "data" in arguments:
        out["data"] = arguments["data"]
    return out


# Domains whose services act beyond the entity they name — a scene or script
# sets other devices, so the order the model gave its calls in is the order
# it meant them to land.
_ORDERED_COMMAND_DOMAINS: Final = frozenset({"scene", "script", "automation", "homeassistant"})

# Verbs whose result doesn't depend on the state they find. ``toggle``,
# ``volume_up`` or ``next_track`` do: two of them racing on a member two
# groups share can land as one.
_IDEMPOTENT_COMMAND_VERBS: Final = frozenset(
    {"turn_on", "turn_off", "open_cover", "close_cover", "stop_cover", "set_cover_position"}
)


_NOT_RUN_BESIDE_PROPOSAL: Final = (
    "Not run: this round proposes a scene or automation, and nothing runs "
    "until the user accepts it."
)


def round_runner(
    executor: ToolExecutor, tool_calls: list[dict[str, Any]]
) -> Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]:
    """How to run one round's calls: ``executor.execute``, unless it proposes.

    A proposal ends the turn at its card, and nothing may touch the house
    until the user accepts it, so a round that holds one runs only its
    proposals; a device command the model sent alongside is answered as not
    run, and logged as held so the proposal carries it to after the accept
    (``proposals.proposal_reply``). Its other calls could only be reads,
    whose answer the ended turn never gets to use.
    """
    if not any(call.get("name") in PROPOSAL_TOOL_NAMES for call in tool_calls):
        return executor.execute

    async def run(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name in PROPOSAL_TOOL_NAMES:
            return await executor.execute(name, arguments)
        held: dict[str, Any] = {"error": _NOT_RUN_BESIDE_PROPOSAL, "held_for_proposal": True}
        executor.call_log.append({"tool": name, "arguments": arguments, "result": held})
        return held

    return run


def commands_run_together(tool_calls: list[dict[str, Any]]) -> bool:
    """Whether a round's calls can be dispatched at once rather than in turn.

    Only a round of ``execute_command`` calls that all apply the same verb,
    with the same data, to distinct devices ("turn off" every light, every
    switch): those land the same in any order, so running them one after
    another — each waiting for its devices to report — only adds up the waits.
    The data must match, not just the ids differ, because a group entity can
    share members with another target: two ``turn_on`` calls at different
    brightness would then race on those members. Anything else keeps the
    model's order. Devices that depend on each other (a plug feeding a lamp)
    get no ordering here — nor do they within one call naming both, which
    Home Assistant also runs at once.
    """
    if len(tool_calls) < 2:
        return False
    verbs: set[str] = set()
    payloads: set[str] = set()
    seen: set[str] = set()
    for call in tool_calls:
        if call.get("name") != "execute_command":
            return False
        args = execute_command_arguments(call.get("arguments") or {})
        domain, _, verb = args["service"].strip().partition(".")
        if verb not in _IDEMPOTENT_COMMAND_VERBS or domain in _ORDERED_COMMAND_DOMAINS:
            return False
        verbs.add(verb)
        payloads.add(json.dumps(args.get("data") or {}, sort_keys=True, default=str))
        target = args.get("entity_id")
        ids = [target] if isinstance(target, str) else list(target or [])
        if not ids or seen.intersection(ids):
            return False
        seen.update(ids)
    return len(verbs) == 1 and len(payloads) == 1


def update_helper_kwargs(arguments: dict[str, Any]) -> dict[str, Any]:
    """``update_helper``'s arguments, coerced once for both surfaces.

    The settings share ``create_helper_fields`` with creation; the domain it
    needs (a counter spells ``min`` as ``minimum``) is the entity_id's.
    """
    entity_id = str(arguments.get("entity_id", "")).strip().lower()
    domain = entity_id.split(".", 1)[0]
    clear = _opt_list(arguments.get("clear"))
    # `clear` names settings by the same parameter names, so it is translated
    # the same way — or `clear: ["max"]` on a counter is an unknown setting.
    if clear is not None and domain == "counter":
        clear = [_COUNTER_SPELLING.get(key, key) for key in clear]
    return {
        "entity_id": entity_id,
        "fields": create_helper_fields({**arguments, "domain": domain}),
        "clear": clear,
    }


def create_helper_fields(arguments: dict[str, Any]) -> dict[str, Any]:
    """The tool's arguments in the helper component's own vocabulary.

    Blank values are absent, per the empty-optional rule. ``min``/``max`` are
    ``minimum``/``maximum`` to a counter; one pair of parameters keeps the
    schema small, and only the domain knows which spelling it takes. Values
    are passed through uncoerced: the component's schema does that, and
    ``initial`` means a bool, a number or a string depending on the type.
    """
    domain = str(arguments.get("domain", "")).strip().lower()
    fields: dict[str, Any] = {}
    for key in (
        "name",
        "icon",
        "initial",
        "min",
        "max",
        "step",
        "mode",
        "unit_of_measurement",
        "pattern",
        "has_date",
        "has_time",
        "duration",
        "restore",
        "latitude",
        "longitude",
        "radius",
        "passive",
    ):
        value = arguments.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        fields[key] = value.strip() if isinstance(value, str) else value
    options = _opt_list(arguments.get("options"))
    if options:
        fields["options"] = options
    trackers = _opt_list(arguments.get("device_trackers"))
    if trackers is not None:
        # An empty list is a real setting: a person tracked by nothing.
        fields["device_trackers"] = trackers
    # Passed on even when malformed, for `_expand_schedule` to refuse by name:
    # dropped, the schedule would be created with no time on any day.
    if (schedule := _opt_options(arguments.get("schedule"))) is not None:
        fields["schedule"] = schedule
    for flag in ("has_date", "has_time", "restore", "passive"):
        if flag in fields:
            coerced = _opt_bool(fields[flag])
            if coerced is None:
                fields.pop(flag)
            else:
                fields[flag] = coerced
    if domain == "counter":
        for alias, stored in _COUNTER_SPELLING.items():
            if alias in fields:
                fields[stored] = fields.pop(alias)
    return fields


# The tool's one pair of bound parameters, as a counter stores them.
_COUNTER_SPELLING: Final = {"min": "minimum", "max": "maximum"}


def _as_index(value: Any) -> int:
    """Coerce a card index, tolerating the string a model often sends.

    A JSON-schema integer still arrives as "2" from some providers. Anything
    unparseable becomes -1, which every caller rejects as out of range rather
    than silently addressing card 0.
    """
    if isinstance(value, bool):
        return -1
    if isinstance(value, int):
        return value
    text = str(value or "").strip()
    return int(text) if text.lstrip("-").isdigit() else -1


def _opt_index(value: Any) -> int | None:
    """An index that may legitimately be absent, for an optional destination.

    ``None`` only for an argument that was OMITTED — and that includes the
    ``""`` models routinely emit for an optional param they are not using,
    since a blank string is not an index anyone meant. A value that was sent
    and is unparseable still becomes -1, so it is rejected as out of range
    rather than quietly turning into "wherever the default is".
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _as_index(value)


def _opt_view(value: Any) -> object:
    """A view reference that may be absent, for an optional destination view.

    Not ``_opt_str``: ``resolve_view`` takes an index as well as a name, and 0
    is a perfectly ordinary one — coercing it to a string is harmless, but
    coercing a blank to ``None`` is the point, since an omitted destination
    means "the view it is already on" and an empty string would otherwise
    resolve to nothing and refuse the move.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def _opt_list(value: Any) -> list[str] | None:
    """Absent vs. explicitly-empty, for replacement-list arguments.

    ``None`` means the argument was omitted; ``[]`` means the caller sent a real
    empty array. The distinction is the only way to clear a replacement list:
    treating ``[]`` as absent makes "remove the last alias" a silent no-op, and
    an alias list is documented as a replacement, so an empty one is a request a
    user can genuinely make.

    An empty *string* still counts as absent. That is not an inconsistency: for
    an array-typed parameter a real ``[]`` is a deliberate value, whereas ``""``
    is a type-mismatched filler models routinely emit for params they are not
    using — honouring it would wipe aliases as a side effect of a rename.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return [value.strip()] if value.strip() else None
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return None


def _opt_level(value: Any) -> int | None:
    """A storey number, or None when absent.

    Zero is the ground floor and must survive: the blank-is-absent rule the
    other adapters use would read it as "not set" and leave the floor unordered.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):  # bool is an int subclass; never a storey
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _attach_remaining_intent(result: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    """Carry the model's declaration of what is left onto a card's result.

    Done here, once, rather than in each carded tool's handler. Those handlers
    are the `_preview_delete_*` functions, which MCP calls too — and MCP has no
    panel, so no card, so nothing to resume from. A chat-only concept has no
    business in eight shared preview functions, and eight copies is eight
    chances for the next delete tool to be the one that forgets.

    Only ever on a result that is actually asking for approval: anywhere else
    there is no card to come back from, and a stray `remaining_intent` on an
    immediate write would advertise a continuation that never arrives.
    """
    if not result.get("requires_approval"):
        return result
    declared = _opt_str(arguments.get("remaining_intent"))
    if declared is None:
        return result
    # Sanitized because it is rendered on the card and fed back into a prompt.
    return {**result, "remaining_intent": sanitize_untrusted_text(declared, 200)}


def _proposal_result(proposal: ChatProposal, arguments: dict[str, Any]) -> dict[str, Any]:
    """The result that ends the turn at a proposal card.

    ``requires_approval`` is what stops the tool loop; ``proposal`` is read by
    ``llm_client.proposals``, which builds the scene or automation reply from
    it. The model's message is sanitized: it is shown above the card.
    """
    result: dict[str, Any] = {"requires_approval": True, "proposal": proposal}
    if message := _opt_str(arguments.get("message")):
        result["message"] = sanitize_untrusted_text(message, 500)
    return result


def _opt_str(value: Any) -> str | None:
    """None for an absent or blank argument, the trimmed string otherwise.

    A blank string is treated as absent for the same reason the group tools
    do it: models routinely fill unused optional params with ``""``, and
    honouring that literally would blank the very field the user asked to keep.
    """
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _bool_default_true(value: bool | None) -> bool:
    """A tri-state optional boolean folded to its documented default of True."""
    return True if value is None else value


def _opt_bool(value: Any) -> bool | None:
    """Tri-state coercion — ``False`` is a real request, absent is not.

    Unlike the string case, a literal ``false`` carries intent here ("unhide
    it", "stop exposing it"), so only ``None`` and an empty string mean absent.
    JSON-schema booleans still arrive as the strings "true"/"false" from some
    providers, hence the text branch.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if text in ("true", "yes", "1", "on"):
        return True
    if text in ("false", "no", "0", "off"):
        return False
    return None


# How many tiles one listing marker may expand to. The panel folds a big grid
# into area rows and mounts each on open, so this bounds the stored message,
# not the page.
MAX_SEARCH_MARKER_TILES: Final = 500

SEARCH_MARKER_RE: Final = re.compile(r"\[\[search:(\d{1,3})\]\]")


def search_marker(n: int) -> str:
    """The reply marker standing for the turn's ``n``-th listing search."""
    return f"[[search:{n}]]"


def expand_search_markers(text: str, listings: dict[str, list[str]] | None) -> str:
    """Replace each ``[[search:N]]`` with a tile marker for every match.

    The ids were taken when the listing ran, with no row cap, so the grid
    holds what the model counted, not the first rows it was sent. A marker
    no listing of this turn handed out is dropped: the model may only point
    at a search it ran.
    """
    if not text or "[[search:" not in text:
        return text

    def _tiles(match: re.Match[str]) -> str:
        ids = (listings or {}).get(match.group(0))
        return f"[[entities:{','.join(ids)}]]" if ids else ""

    return SEARCH_MARKER_RE.sub(_tiles, text)


def _truncate_result(result: dict[str, Any]) -> dict[str, Any]:
    """Truncate large tool results semantically to prevent token explosion.

    Instead of cutting JSON at a character boundary (which produces malformed
    data and causes LLM hallucination), we remove entities from the end of
    lists until the result fits within the character limit.
    """
    serialized = json.dumps(result, ensure_ascii=False, default=str)
    if len(serialized) <= MAX_TOOL_RESULT_CHARS:
        return result

    original_len = len(serialized)

    # Semantically trim: remove items from lists until under limit
    trimmed = _semantic_trim(result, MAX_TOOL_RESULT_CHARS)

    _LOGGER.debug(
        "Truncated tool result from %d to %d chars",
        original_len,
        len(json.dumps(trimmed, ensure_ascii=False, default=str)),
    )
    return trimmed


def trim_result_to_chars(result: dict[str, Any], limit: int) -> dict[str, Any]:
    """Drop list items from ``result`` until it serializes within ``limit`` chars.

    The same semantic trim ``_truncate_result`` applies at
    ``MAX_TOOL_RESULT_CHARS``, for a caller with a smaller limit of its own.
    A result with no list left to shorten comes back over the limit; the
    caller has to check. Nested lists are shortened in place.
    """
    return _semantic_trim(result, limit)


def _semantic_trim(data: dict[str, Any], limit: int) -> dict[str, Any]:
    """Recursively trim list values in a dict until serialized size fits."""
    result = dict(data)
    trimmed_count = 0

    # Find dict values that may contain nested lists to trim
    dict_keys = [k for k, v in result.items() if isinstance(v, dict)]

    # First try trimming nested dicts (e.g., areas with entity lists)
    for key in dict_keys:
        inner = result[key]
        if isinstance(inner, dict):
            trimmed_inner = {}
            for sub_key, sub_val in inner.items():
                if isinstance(sub_val, list):
                    trimmed_inner[sub_key] = sub_val
                else:
                    trimmed_inner[sub_key] = sub_val
            result[key] = trimmed_inner

    # Iteratively remove items from the longest list until under limit
    for _ in range(500):  # safety cap
        serialized = json.dumps(result, ensure_ascii=False, default=str)
        if len(serialized) <= limit:
            break

        # Find the longest list anywhere in the result
        longest_key, longest_sub = _find_longest_list(result)
        if longest_key is None:
            break  # No more lists to trim

        if longest_sub is not None:
            # Nested: result[longest_key][longest_sub] is the list
            result[longest_key][longest_sub].pop()
            trimmed_count += 1
            if not result[longest_key][longest_sub]:
                del result[longest_key][longest_sub]
        else:
            # Top-level list
            result[longest_key].pop()
            trimmed_count += 1
            if not result[longest_key]:
                del result[longest_key]

    if trimmed_count > 0:
        # What to DO about it, not just that it happened: told only to "ask
        # the user", the model answered "what's on?" from the partial list.
        result["truncated"] = (
            f"{trimmed_count} items were omitted to fit the response size limit, so "
            "this result is INCOMPLETE — never present it as everything. To answer "
            "exactly, call again with narrower filters (for entities: "
            "search_entities by state, area, domain or device_class)."
        )

    return result


def _find_longest_list(
    data: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Find the key path to the longest list in a (possibly nested) dict."""
    best_key: str | None = None
    best_sub: str | None = None
    best_len = 0

    for key, val in data.items():
        if isinstance(val, list) and len(val) > best_len:
            best_key = key
            best_sub = None
            best_len = len(val)
        elif isinstance(val, dict):
            for sub_key, sub_val in val.items():
                if isinstance(sub_val, list) and len(sub_val) > best_len:
                    best_key = key
                    best_sub = sub_key
                    best_len = len(sub_val)

    return best_key, best_sub
