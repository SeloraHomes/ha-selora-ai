"""Selora AI websocket handlers: scenes.

Extracted from __init__.py. Handlers reach shared integration
helpers via ``from .. import`` (safe: this module is imported
lazily at registration time, after the package has loaded).
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import decorators
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
import voluptuous as vol

from .. import (
    _async_apply_scene_entity,
    _find_active_scenes,
    _get_scene_store,
    _require_admin,
    _require_session_owner,
    scene_acceptance_resumes,
)
from ..const import (
    DOMAIN,
    SCENE_ID_PREFIX,
    SCENE_LEGACY_NAME_PREFIX,
    SIGNAL_SCENE_DELETED,
)
from ..conversation_store import ConversationStore

if TYPE_CHECKING:
    from ..types import ScenesYamlEntry

_LOGGER = logging.getLogger(__name__)

# Human-readable messages for async_remove_yaml_scene_by_entity error codes.
_DELETE_SCENE_ERRORS = {
    "not_found": "Scene not found",
    "not_yaml_managed": "Scene is not yaml-managed; delete it from Home Assistant instead.",
    "not_found_in_yaml": "Scene not found in scenes.yaml",
    "no_identifier": "Scene has no 'id' or 'name' in scenes.yaml; cannot identify it safely.",
    "ambiguous_name": "Multiple scenes share this name; add an 'id' to delete it safely.",
}


def _ha_scene_entry(
    hass: HomeAssistant, entries: list[ScenesYamlEntry], refine_id: str
) -> ScenesYamlEntry | None:
    """Return the scenes.yaml entry of a Home Assistant scene a proposal refines.

    A scene Home Assistant's own editor wrote is an entry of the same file,
    changed in place on accept like a rename (``async_edit_scene_yaml``).
    Selora's scenes are left out: they are refined through the session that
    made them. How *refine_id* is matched: ``find_scene_entry``.
    """
    from ..scene_utils import find_scene_entry  # noqa: PLC0415

    return find_scene_entry(hass, entries, refine_id, include_selora=False)


def _scene_name_pattern(name: str) -> re.Pattern[str] | None:
    """Match a user naming the scene *name*: the whole name, as words.

    A short name must be quoted: a scene called "On" is not named by
    "turn on the lights".
    """
    words = name.split()
    if not words:
        return None
    body = r"\s+".join(re.escape(w) for w in words)
    if len(name.strip()) < 5:
        return re.compile(rf"[\"'“”«»]\s*{body}\s*[\"'“”«»]", re.IGNORECASE)
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)


def _session_owns_ha_scene(
    session: dict[str, Any] | None,
    msgs: list[dict[str, Any]],
    proposal: dict[str, Any],
    entry: dict[str, Any],
) -> bool:
    """Whether this session is about *entry*, so a proposal may replace it.

    The refine target comes from the model, and a mistaken or injected reply
    must not overwrite a scene the conversation never touched. A Home
    Assistant scene qualifies when the session saved it, loaded it from the
    Scenes tab (the refining card names it), or the user named it.
    """
    scene_id = entry["id"]
    if scene_id in {s[0] for s in _find_active_scenes(session, msgs)}:
        return True
    named = _scene_name_pattern(str(entry.get("name") or ""))
    by_id = re.compile(rf"(?<!\w){re.escape(scene_id)}(?!\w)")
    for m in msgs:
        if m is proposal:
            continue
        if m.get("role") == "user":
            text = str(m.get("content") or "")
            if by_id.search(text) or (named and named.search(text)):
                return True
        elif m.get("refine_scene_id") == scene_id and m.get("scene_status") == "refining":
            return True
    return False


def _delete_scene_error(code: str | None, detail: str | None) -> str:
    """Map an entity-delete error code (+ optional detail) to a message."""
    if code == "reload_failed":
        return f"Scene reload failed: {detail}" if detail else "Scene reload failed"
    if code == "yaml_read_failed":
        return f"Failed to read scenes.yaml: {detail}" if detail else "Failed to read scenes.yaml"
    return _DELETE_SCENE_ERRORS.get(code or "", "Scene deletion failed")


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/set_scene_status",
        vol.Required("session_id"): str,
        vol.Required("message_index"): int,
        vol.Required("status"): str,
    }
)
async def _handle_websocket_set_scene_status(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Update the acceptance status of a scene proposal in a session."""
    if not _require_admin(connection, msg):
        return
    if not await _require_session_owner(hass, connection, msg):
        return

    valid_statuses = {"pending", "saved", "declined", "refining"}
    if msg["status"] not in valid_statuses:
        connection.send_error(
            msg["id"], "invalid_status", f"Status must be one of {valid_statuses}"
        )
        return

    store: ConversationStore = hass.data[DOMAIN].setdefault("_conv_store", ConversationStore(hass))
    ok = await store.set_scene_status(msg["session_id"], msg["message_index"], msg["status"])
    if not ok:
        connection.send_error(msg["id"], "not_found", "Session or message not found")
        return
    connection.send_result(msg["id"], {"status": "updated"})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/accept_scene",
        vol.Required("session_id"): str,
        vol.Required("message_index"): int,
    }
)
async def _handle_websocket_accept_scene(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Accept a scene proposal — actually create it in HA now.

    The refinement target is read from the stored proposal, never from the
    websocket payload, so a stale or crafted client cannot steer the accept
    into overwriting an unrelated Selora-managed scene.
    """
    if not _require_admin(connection, msg):
        return
    if not await _require_session_owner(hass, connection, msg):
        return

    store: ConversationStore = hass.data[DOMAIN].setdefault("_conv_store", ConversationStore(hass))
    session = await store.get_session(msg["session_id"])
    if not session:
        connection.send_error(msg["id"], "not_found", "Session not found")
        return
    msgs = session.get("messages", [])
    mi = msg["message_index"]
    if mi < 0 or mi >= len(msgs):
        connection.send_error(msg["id"], "not_found", "Message not found")
        return
    chat_msg = msgs[mi]
    scene_data = chat_msg.get("scene")
    if not scene_data:
        connection.send_error(msg["id"], "no_scene", "No scene data on this message")
        return

    # Atomic check-and-reserve. Single-threaded asyncio guarantees no other
    # coroutine can interleave between this check and the in-memory status
    # mutation below — a concurrent accept (double-click, retry, stale tab,
    # second admin tab) will resume after this point and see "accepting",
    # so it cannot also reach the create path. The reservation is purely
    # in-memory; we only persist on success ("saved") or on failure
    # (restored to the original status), so a crash cannot leave a
    # message stuck in "accepting".
    current_status = chat_msg.get("scene_status")
    if chat_msg.get("scene_id") or current_status not in ("pending", "refining"):
        connection.send_error(
            msg["id"],
            "already_handled",
            f"Scene proposal is already {current_status or 'saved'}",
        )
        return
    chat_msg["scene_status"] = "accepting"

    refine_id = chat_msg.get("refine_scene_id")
    if isinstance(refine_id, str) and refine_id and not refine_id.startswith(SCENE_ID_PREFIX):
        await _accept_ha_scene_refinement(
            hass, connection, msg, store, (session, msgs, chat_msg), refine_id, current_status
        )
        return

    try:
        from ..scene_utils import async_create_scene  # noqa: PLC0415

        scenes_ctx = _find_active_scenes(session, msgs)
        # Always pass a concrete set (even empty) so async_create_scene cannot
        # fall back to its allow-any-Selora-scene path when the session has
        # no recorded scenes.
        session_scene_ids = {s[0] for s in scenes_ctx}
        scene_result = await async_create_scene(
            hass,
            scene_data,
            existing_scene_id=chat_msg.get("refine_scene_id"),
            session_scene_ids=session_scene_ids,
            session_id=msg["session_id"],
        )
    except Exception as exc:  # noqa: BLE001
        _LOGGER.error("Failed to create scene on accept: %s", exc)
        chat_msg["scene_status"] = current_status
        connection.send_error(msg["id"], "create_failed", str(exc))
        return

    if scene_result is not None:
        try:
            scene_store = _get_scene_store(hass)
            await scene_store.async_add_scene(
                scene_result["scene_id"],
                scene_result["name"],
                scene_result["entity_count"],
                session_id=msg["session_id"],
                entity_id=scene_result.get("entity_id"),
                content_hash=scene_result.get("content_hash"),
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Failed to record scene %s in store", scene_result["scene_id"])

    await store.set_scene_status(
        msg["session_id"],
        mi,
        "saved",
        scene_id=scene_result["scene_id"],
        entity_id=scene_result.get("entity_id"),
    )
    connection.send_result(
        msg["id"],
        {
            "scene_id": scene_result["scene_id"],
            "entity_id": scene_result.get("entity_id"),
            # A refinement rewrites the scene the session already saved, so the
            # panel can say which of the two it did.
            "replaced": scene_result.get("replaced", False),
            # Whether the panel continues the turn that proposed it.
            "resumes": scene_acceptance_resumes(chat_msg),
        },
    )


async def _accept_ha_scene_refinement(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    store: ConversationStore,
    turn: tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]],
    refine_id: str,
    previous_status: str | None,
) -> None:
    """Accept a proposal that refines a scene Home Assistant's editor wrote.

    Changed in place, as the panel's rename and MCP ``update_scene`` change
    one: rebuilt through ``async_create_scene`` it would lose the icon and the
    per-entity metadata the editor stores, and a new Selora scene beside it
    would leave the user with two scenes of the same name. The entity_id
    survives, so what activates the scene keeps working. The scene is not
    recorded in the scene store: that lists the scenes Selora manages.
    """
    from ..scene_utils import (  # noqa: PLC0415
        SceneRenameError,
        ScenesYamlError,
        _get_scenes_path,
        _read_scenes_yaml,
        async_edit_scene_yaml,
        async_propagate_scene_edit,
    )

    session, msgs, chat_msg = turn
    scene_data = chat_msg.get("scene") or {}
    name = scene_data.get("name")
    entities = scene_data.get("entities")
    try:
        # A proposal is the whole scene. The editor reads a missing field as
        # "leave it", which would save a partial proposal as accepted.
        if not isinstance(name, str) or not name.strip():
            raise SceneRenameError("The proposal has no scene name.")
        if not isinstance(entities, dict) or not entities:
            raise SceneRenameError("The proposal has no devices.")
        entries = await hass.async_add_executor_job(_read_scenes_yaml, _get_scenes_path(hass))
        entry = _ha_scene_entry(hass, entries, refine_id)
        if entry is None:
            raise SceneRenameError(
                f"Cannot change scene {refine_id!r}: it is not in scenes.yaml. "
                "A scene from an integration is changed in that integration."
            )
        if not _session_owns_ha_scene(session, msgs, chat_msg, entry):
            raise SceneRenameError(
                f"Cannot change scene {entry.get('name') or refine_id!r}: "
                "this conversation is not about it."
            )
        scene_id = entry["id"]
        result = await async_edit_scene_yaml(
            hass,
            scene_id,
            name=name,
            entities=entities,
            session_id=msg["session_id"],
        )
    except (SceneRenameError, ScenesYamlError, OSError) as exc:
        _LOGGER.error("Failed to change scene %s on accept: %s", refine_id, exc)
        chat_msg["scene_status"] = previous_status
        connection.send_error(msg["id"], "create_failed", str(exc))
        return
    except Exception as exc:  # noqa: BLE001 — the reservation must be released, whatever failed
        _LOGGER.exception("Unexpected error changing scene %s on accept", refine_id)
        chat_msg["scene_status"] = previous_status
        connection.send_error(msg["id"], "create_failed", str(exc))
        return

    await async_propagate_scene_edit(hass, scene_id, result, tracked=False)
    await store.set_scene_status(
        msg["session_id"],
        msg["message_index"],
        "saved",
        scene_id=scene_id,
        entity_id=result.get("entity_id"),
    )
    connection.send_result(
        msg["id"],
        {
            "scene_id": scene_id,
            "entity_id": result.get("entity_id"),
            "replaced": True,
            "resumes": scene_acceptance_resumes(chat_msg),
        },
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/preview_scene_write",
        vol.Required("session_id"): str,
        vol.Required("message_index"): int,
    }
)
async def _handle_websocket_preview_scene_write(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return what accepting a scene proposal would overwrite and write.

    Read-only counterpart to ``accept_scene``, for the card's "what changed"
    panel. Both sides are dumped the same way so a diff between them holds only
    real changes:

    - ``current_yaml`` is the entry read from scenes.yaml, so a scene edited in
      the Scenes tab or in HA itself compares against what is really there;
    - ``proposed_yaml`` is the stored proposal put through the writer's own
      entry construction — the sanitized name included — so the id line does
      not read as a change. A name still carrying the legacy ``[Selora AI]``
      prefix shows it dropped: accepting writes the name without it.

    The target is resolved here exactly as ``accept_scene`` resolves it, from
    the stored proposal and the session's own scenes: a preview that answered a
    different question from the write would be worse than no preview. Both
    sides come back empty when accepting would CREATE — there is nothing to
    diff against — rather than as an error, since that is an ordinary proposal
    and not a failure.
    """
    if not _require_admin(connection, msg):
        return
    if not await _require_session_owner(hass, connection, msg):
        return

    import yaml as pyyaml  # noqa: PLC0415

    from ..scene_utils import (  # noqa: PLC0415
        _SCENES_YAML_LOCK,
        ScenesYamlError,
        _get_scenes_path,
        _read_scenes_yaml,
    )
    from ..scene_validation import sanitize_scene_name  # noqa: PLC0415

    store: ConversationStore = hass.data[DOMAIN].setdefault("_conv_store", ConversationStore(hass))
    session = await store.get_session(msg["session_id"])
    if not session:
        connection.send_error(msg["id"], "not_found", "Session not found")
        return
    msgs = session.get("messages", [])
    mi = msg["message_index"]
    if mi < 0 or mi >= len(msgs):
        connection.send_error(msg["id"], "not_found", "Message not found")
        return
    chat_msg = msgs[mi]
    scene_data = chat_msg.get("scene")
    if not isinstance(scene_data, dict) or not scene_data:
        connection.send_error(msg["id"], "no_scene", "No scene data on this message")
        return

    nothing_to_diff = {"current_yaml": "", "proposed_yaml": ""}

    existing_scene_id = chat_msg.get("refine_scene_id")
    if not isinstance(existing_scene_id, str) or not existing_scene_id:
        connection.send_result(msg["id"], nothing_to_diff)
        return
    selora_target = existing_scene_id.startswith(SCENE_ID_PREFIX)
    session_scene_ids = {s[0] for s in _find_active_scenes(session, msgs)}
    if selora_target and existing_scene_id not in session_scene_ids:
        connection.send_result(msg["id"], nothing_to_diff)
        return

    name = sanitize_scene_name(scene_data.get("name", ""))
    entities = scene_data.get("entities")
    if not name or not isinstance(entities, dict) or not entities:
        connection.send_result(msg["id"], nothing_to_diff)
        return

    scenes_path = _get_scenes_path(hass)
    try:
        # Under the writer's lock: a torn read during an overlapping write
        # would describe a state that never existed on disk.
        async with _SCENES_YAML_LOCK:
            existing = await hass.async_add_executor_job(_read_scenes_yaml, scenes_path)
    except ScenesYamlError as exc:
        connection.send_error(msg["id"], "yaml_read_failed", str(exc))
        return
    except OSError as exc:
        connection.send_error(msg["id"], "yaml_read_failed", str(exc))
        return

    if not selora_target:
        # A Home Assistant scene is changed in place: the entry keeps its icon
        # and the metadata of the entities it still holds.
        entry = _ha_scene_entry(hass, existing, existing_scene_id)
        if entry is None or not _session_owns_ha_scene(session, msgs, chat_msg, entry):
            connection.send_result(msg["id"], nothing_to_diff)
            return
        proposed_entry = {**entry, "name": name, "entities": entities}
        if isinstance(entry.get("metadata"), dict):
            proposed_entry["metadata"] = {
                k: v for k, v in entry["metadata"].items() if k in entities
            }
    else:
        entry = next((s for s in existing if s.get("id") == existing_scene_id), None)
        if entry is None:
            # Deleted between the proposal and the card: accepting appends a
            # new scene, so there is no earlier document to compare against.
            connection.send_result(msg["id"], nothing_to_diff)
            return

        # The entry the writer would put in its place, field for field.
        proposed_entry = {
            "id": existing_scene_id,
            "name": name,
            "entities": entities,
        }

    try:
        current_yaml = pyyaml.dump(entry, allow_unicode=True, default_flow_style=False)
        proposed_yaml = pyyaml.dump(proposed_entry, allow_unicode=True, default_flow_style=False)
    except pyyaml.YAMLError as exc:
        _LOGGER.exception("Error in preview_scene_write")
        connection.send_error(msg["id"], "unknown_error", str(exc))
        return

    connection.send_result(
        msg["id"], {"current_yaml": current_yaml, "proposed_yaml": proposed_yaml}
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/apply_scene_states",
        vol.Required("entities"): dict,
    }
)
async def _handle_websocket_apply_scene_states(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Apply a set of entity states live, without saving.

    Used by the panel's "Test" button to preview an edited scene on the
    real devices. Applies each entity with direct per-domain services
    (not scene.apply) so optional attributes the scene omits (e.g. a
    fan's direction) don't trigger service calls with None values.
    """
    if not _require_admin(connection, msg):
        return

    entities: dict[str, Any] = msg["entities"]
    if not entities:
        connection.send_error(msg["id"], "no_entities", "No entities to apply")
        return

    _LOGGER.debug("Applying scene states for test: %s", entities)
    errors: list[str] = []
    for entity_id, state in entities.items():
        if not isinstance(state, dict) or "state" not in state:
            continue
        try:
            await _async_apply_scene_entity(hass, entity_id, state)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.error("Failed to apply %s: %s", entity_id, exc)
            errors.append(f"{entity_id}: {exc}")

    if errors:
        connection.send_error(msg["id"], "apply_failed", "; ".join(errors))
        return

    connection.send_result(msg["id"], {"ok": True})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/save_scene_edits",
        vol.Required("scene_id"): str,
        vol.Required("entities"): dict,
    }
)
async def _handle_websocket_save_scene_edits(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Persist user edits to a saved Selora scene's desired states.

    The panel lets users adjust each entity's target state directly on the
    scene card; this rewrites the matching ``scenes.yaml`` entry, refreshes
    the scene store, and updates any session that references the scene.

    The scene name is taken from the stored record (never the payload) and
    the target is restricted to an existing Selora-managed scene, so a
    crafted client cannot create or retarget an arbitrary scene.
    """
    if not _require_admin(connection, msg):
        return

    scene_id = msg["scene_id"]
    scene_store = _get_scene_store(hass)
    record = await scene_store.async_get_scene(scene_id)
    if record is None or record.get("deleted_at") is not None:
        connection.send_error(msg["id"], "not_found", "Scene not found")
        return

    # A name from before the label may still carry the legacy prefix; the
    # writer stores names without it.
    raw_name = record.get("name") or ""
    name = raw_name.removeprefix(SCENE_LEGACY_NAME_PREFIX).strip() or raw_name

    from ..scene_utils import async_create_scene, validate_scene_payload  # noqa: PLC0415

    ok, reason, normalized = validate_scene_payload(
        {"name": name, "entities": msg["entities"]}, hass
    )
    if not ok or normalized is None:
        connection.send_error(msg["id"], "invalid_scene", reason)
        return

    try:
        result = await async_create_scene(
            hass,
            normalized,
            existing_scene_id=scene_id,
            # Trusted admin edit of a known Selora scene — bypass the
            # session-membership gate (None) but keep the prefix check.
            session_scene_ids=None,
        )
    except Exception as exc:  # noqa: BLE001
        _LOGGER.error("Failed to save scene edits for %s: %s", scene_id, exc)
        connection.send_error(msg["id"], "save_failed", str(exc))
        return

    try:
        await scene_store.async_add_scene(
            result["scene_id"],
            result["name"],
            result["entity_count"],
            entity_id=result.get("entity_id"),
            content_hash=result.get("content_hash"),
        )
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Failed to update scene %s in store after edit", scene_id)

    try:
        store: ConversationStore = hass.data[DOMAIN].setdefault(
            "_conv_store", ConversationStore(hass)
        )
        await store.update_scene_in_sessions(scene_id, result["name"], result["scene_yaml"])
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Failed to propagate scene %s edits to sessions", scene_id)

    connection.send_result(
        msg["id"],
        {
            "scene_id": result["scene_id"],
            "entity_id": result.get("entity_id"),
            "entity_count": result["entity_count"],
            "scene_yaml": result["scene_yaml"],
            "entities": normalized["entities"],
        },
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/rename_scene",
        vol.Required("scene_id"): str,
        vol.Required("name"): str,
    }
)
async def _handle_websocket_rename_scene(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Rename a scene in ``scenes.yaml`` — Selora's own, or Home Assistant's.

    A scene the Home Assistant scene editor wrote is an ordinary entry in the
    same file, and this panel already DELETES those; refusing to rename one was
    the stricter half of an inconsistent pair. What the two classes do not
    share is their record: a Selora scene is tracked in the scene store, an HA
    one is not, so the store write below is conditional. Writing a record for
    an HA scene would list it as Selora-managed, which is the ownership claim
    the display prefix is withheld to avoid.

    A **Selora** id still has to name a live store record. Its scenes are
    addressed by an id we mint, so one that resolves to nothing — or to a
    deleted scene — is a stale or crafted target rather than a rename.
    Everything else is bounded by the file: the writer rewrites the entry whose
    ``id`` matches and refuses when there is none, which is the same blast
    radius the delete handler already accepts for a yaml-managed scene.

    The store and every session that references the scene are refreshed after
    the write. Without that the panel's list and the chat history keep serving
    the old name — the store until a reconcile happens to run, a session
    forever, since nothing re-reads a scene block that is already recorded.
    """
    if not _require_admin(connection, msg):
        return

    scene_id = msg["scene_id"]
    scene_store = _get_scene_store(hass)
    record = await scene_store.async_get_scene(scene_id)
    tracked = record is not None and record.get("deleted_at") is None
    if scene_id.startswith(SCENE_ID_PREFIX) and not tracked:
        connection.send_error(msg["id"], "not_found", "Scene not found")
        return

    from ..scene_utils import (  # noqa: PLC0415
        SceneRenameError,
        ScenesYamlError,
        async_rename_scene_yaml,
    )

    try:
        result = await async_rename_scene_yaml(hass, scene_id, msg["name"])
    except (SceneRenameError, ScenesYamlError) as exc:
        connection.send_error(msg["id"], "rename_failed", str(exc))
        return
    except Exception as exc:  # noqa: BLE001 — an unexpected failure is an error, not a dropped request
        _LOGGER.exception("Error renaming scene %s", scene_id)
        connection.send_error(msg["id"], "rename_failed", str(exc))
        return

    from ..scene_utils import async_propagate_scene_edit  # noqa: PLC0415

    await async_propagate_scene_edit(hass, scene_id, result, tracked=tracked)

    connection.send_result(
        msg["id"],
        {
            "scene_id": scene_id,
            "name": result["name"],
            "entity_id": result.get("entity_id"),
        },
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/restore_scene_version",
        vol.Required("scene_id"): str,
        vol.Required("version_id"): str,
    }
)
async def _handle_websocket_restore_scene_version(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Put a scene back as one of its kept versions was.

    Changed in place, as any edit of a scenes.yaml scene is: its name, the
    states it sets and its icon come from the version, everything else in the
    entry stays. The restore is itself a new version, so it can be undone the
    same way. A device the version names that has since gone is refused, as
    for any edit.
    """
    if not _require_admin(connection, msg):
        return

    from ..helpers import get_scene_version_store  # noqa: PLC0415
    from ..scene_utils import (  # noqa: PLC0415
        SceneRenameError,
        ScenesYamlError,
        async_edit_scene_yaml,
        async_propagate_scene_edit,
    )

    scene_id = msg["scene_id"]
    version = await get_scene_version_store(hass).get_version(scene_id, msg["version_id"])
    data = (version or {}).get("data") or {}
    if not isinstance(data.get("entities"), dict) or not data.get("name"):
        connection.send_error(msg["id"], "not_found", "Version not found")
        return
    icon = data.get("icon")
    try:
        result = await async_edit_scene_yaml(
            hass,
            scene_id,
            name=str(data["name"]),
            entities=data["entities"],
            icon=icon if isinstance(icon, str) and icon else None,
            clear_icon=not icon,
            version_action="restored",
        )
    except (SceneRenameError, ScenesYamlError) as exc:
        connection.send_error(msg["id"], "restore_failed", str(exc))
        return
    except Exception as exc:  # noqa: BLE001 — an unexpected failure is an error, not a dropped request
        _LOGGER.exception("Error restoring scene %s", scene_id)
        connection.send_error(msg["id"], "restore_failed", str(exc))
        return

    record = await _get_scene_store(hass).async_get_scene(scene_id)
    tracked = record is not None and record.get("deleted_at") is None
    await async_propagate_scene_edit(hass, scene_id, result, tracked=tracked)
    connection.send_result(msg["id"], {"scene_id": scene_id, "name": result["name"]})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/get_scenes",
    }
)
async def _handle_websocket_get_scenes(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return all Selora-managed scenes (force-reconciles with scenes.yaml).

    Each scene record is enriched with the parsed ``entities`` map and a
    rendered ``yaml`` string so the panel can display rich entity state
    targets and the YAML view without a second round-trip.
    """
    if not _require_admin(connection, msg):
        return

    store = _get_scene_store(hass)
    await store.async_reconcile_yaml(force=True)
    scenes = await store.async_list_scenes()

    from ..recipes.attribution import async_build_recipe_attribution  # noqa: PLC0415

    attribution = await async_build_recipe_attribution(hass)

    def _recipe_fields(scene_id: str, name: str) -> dict[str, str]:
        ref = attribution["scenes_by_id"].get(scene_id) or attribution["scenes_by_name"].get(name)
        return {
            "recipe_slug": ref["slug"] if ref else "",
            "recipe_title": ref["title"] if ref else "",
        }

    from ..scene_utils import _get_scenes_path, _read_scenes_yaml  # noqa: PLC0415

    scenes_path = _get_scenes_path(hass)
    try:
        yaml_entries = await hass.async_add_executor_job(_read_scenes_yaml, scenes_path)
    except Exception as exc:  # noqa: BLE001 — best-effort enrichment, never block the list
        _LOGGER.warning("Failed to read scenes.yaml for enrichment: %s", exc)
        yaml_entries = []

    yaml_by_id: dict[str, dict[str, Any]] = {
        entry["id"]: entry
        for entry in yaml_entries
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }

    import yaml as pyyaml  # noqa: PLC0415

    from ..const import SCENE_ID_PREFIX  # noqa: PLC0415
    from ..scene_utils import (  # noqa: PLC0415
        resolve_scene_entity_id,
        resolve_yaml_scene_entity_id,
    )

    enriched: list[dict[str, Any]] = []
    for record in scenes:
        entry = yaml_by_id.get(record["scene_id"])
        if entry is None:
            enriched.append(
                {
                    **record,
                    "entities": {},
                    "yaml": "",
                    "source": "selora",
                    "deletable": True,
                    "renamable": True,
                    "rename_blocked": "",
                }
            )
            continue
        entities = entry.get("entities") or {}
        if not isinstance(entities, dict):
            entities = {}
        try:
            yaml_text = pyyaml.dump(
                {"name": entry.get("name", record["name"]), "entities": entities},
                default_flow_style=False,
                allow_unicode=True,
                sort_keys=False,
            )
        except Exception:  # noqa: BLE001 — fall back to empty YAML, never block the list
            yaml_text = ""
        enriched.append(
            {
                **record,
                "entities": entities,
                "yaml": yaml_text,
                "source": "selora",
                "deletable": True,
                "renamable": True,
                "rename_blocked": "",
            }
        )

    # Include non-Selora scenes from yaml (e.g. hand-crafted or other-integration scenes)
    covered_scene_ids: set[str] = {r["scene_id"] for r in enriched}
    for entry in yaml_entries:
        if not isinstance(entry, dict):
            continue
        sid = entry.get("id")
        if not isinstance(sid, str) or sid.startswith(SCENE_ID_PREFIX):
            continue
        if sid in covered_scene_ids:
            continue
        covered_scene_ids.add(sid)
        raw_name = entry.get("name", "")
        if not isinstance(raw_name, str):
            raw_name = str(raw_name)
        name = raw_name.strip() or sid
        entities = entry.get("entities") or {}
        if not isinstance(entities, dict):
            entities = {}
        entity_id = resolve_scene_entity_id(hass, sid, raw_name)
        try:
            yaml_text = pyyaml.dump(
                {"name": name, "entities": entities},
                default_flow_style=False,
                allow_unicode=True,
                sort_keys=False,
            )
        except Exception:  # noqa: BLE001
            yaml_text = ""
        enriched.append(
            {
                "scene_id": sid,
                "name": name,
                "entity_id": entity_id,
                "entity_count": len(entities),
                "session_id": None,
                "created_at": None,
                "updated_at": None,
                "deleted_at": None,
                "entities": entities,
                "yaml": yaml_text,
                "source": "home_assistant",
                # Present in scenes.yaml → removable via the YAML writer.
                "deletable": True,
                # And renameable: the entry carries an id, which HA registers
                # as the scene's unique_id, so rewriting `name` moves nothing.
                "renamable": True,
                "rename_blocked": "",
            }
        )

    # Map id-less scenes.yaml entries to their loaded entity_id. These have no
    # usable `id` (so they're skipped by the id loop above) but are still
    # yaml-managed and deletable by name — the panel deletes them by entity_id.
    idless_yaml_by_entity: dict[str, dict[str, Any]] = {}
    for entry in yaml_entries:
        if not isinstance(entry, dict):
            continue
        sid = entry.get("id")
        if isinstance(sid, str) and sid:
            continue  # id-bearing entries are handled above
        eid = resolve_yaml_scene_entity_id(hass, entry)
        if eid:
            idless_yaml_by_entity[eid] = entry

    # Include any remaining HA scene states not covered by yaml-by-id above.
    covered_entity_ids: set[str] = {r["entity_id"] for r in enriched if r.get("entity_id")}
    for state in hass.states.async_all("scene"):
        if state.entity_id in covered_entity_ids:
            continue
        object_id = state.entity_id.removeprefix("scene.")
        if object_id.startswith(SCENE_ID_PREFIX):
            continue
        name = state.attributes.get("friendly_name") or state.name or object_id
        # An id-less yaml entry is removable (by entity_id); anything else here
        # is HA UI storage or another integration and cannot be removed.
        idless_entry = idless_yaml_by_entity.get(state.entity_id)
        entities = (idless_entry or {}).get("entities") or {}
        if not isinstance(entities, dict):
            entities = {}
        yaml_text = ""
        if idless_entry is not None:
            try:
                yaml_text = pyyaml.dump(
                    {"name": name, "entities": entities},
                    default_flow_style=False,
                    allow_unicode=True,
                    sort_keys=False,
                )
            except Exception:  # noqa: BLE001 — fall back to empty YAML, never block the list
                yaml_text = ""
        enriched.append(
            {
                "scene_id": object_id,
                "name": name,
                "entity_id": state.entity_id,
                "entity_count": len(entities),
                "session_id": None,
                "created_at": None,
                "updated_at": None,
                "deleted_at": None,
                "entities": entities,
                "yaml": yaml_text,
                "source": "home_assistant",
                "deletable": idless_entry is not None,
                # Neither shape can be renamed from here, and the panel says
                # which one it is rather than leaving the row's menu short an
                # item with no explanation. An id-less entry is deletable but
                # NOT renameable: with no id there is no unique_id, so HA
                # derives the entity_id from the name — renaming it moves the
                # entity and silently breaks every automation, script and
                # dashboard pointing at the old one. Adding an `id:` to the
                # entry is what makes it renameable.
                "renamable": False,
                "rename_blocked": "no_yaml_id" if idless_entry is not None else "integration",
            }
        )

    # Every scenes.yaml scene with an id has a version history (version_watch).
    from ..helpers import get_scene_version_store  # noqa: PLC0415

    version_counts = await get_scene_version_store(hass).version_counts()
    for item in enriched:
        item.update(_recipe_fields(item.get("scene_id", ""), item.get("name", "")))
        scene_id = item.get("scene_id", "")
        item["versioned"] = scene_id in yaml_by_id
        item["version_count"] = version_counts.get(scene_id, 0)

    connection.send_result(msg["id"], {"scenes": enriched})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/load_scene_to_session",
        vol.Required("scene_id"): str,
    }
)
async def _handle_websocket_load_scene_to_session(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Open a chat session pre-loaded with the scene's current entities for refinement.

    Inserts an assistant message showing the scene as a refining card.
    Subsequent selora_ai/chat messages refine it via the existing chat handler.
    """
    if not _require_admin(connection, msg):
        return

    scene_id = msg["scene_id"]

    # Resolve scene data — store first, then yaml, then HA states
    from ..const import SCENE_ID_PREFIX  # noqa: PLC0415
    from ..scene_utils import _get_scenes_path, _read_scenes_yaml  # noqa: PLC0415

    store = _get_scene_store(hass)
    await store.async_reconcile_yaml(force=True)
    record = await store.async_get_scene(scene_id)

    name: str = scene_id
    entities: dict[str, Any] = {}
    yaml_text: str = ""
    is_selora = scene_id.startswith(SCENE_ID_PREFIX)

    scenes_path = _get_scenes_path(hass)
    try:
        yaml_entries = await hass.async_add_executor_job(_read_scenes_yaml, scenes_path)
    except Exception:  # noqa: BLE001
        yaml_entries = []

    yaml_by_id: dict[str, dict[str, Any]] = {
        e["id"]: e for e in yaml_entries if isinstance(e, dict) and isinstance(e.get("id"), str)
    }

    if record:
        name = record.get("name") or scene_id
        entry = yaml_by_id.get(scene_id)
        if entry:
            entities = entry.get("entities") or {}
            if not isinstance(entities, dict):
                entities = {}
    else:
        # HA-owned scene — try yaml then HA state
        entry = yaml_by_id.get(scene_id)
        if entry:
            raw_name = entry.get("name", "")
            name = (raw_name.strip() if isinstance(raw_name, str) else scene_id) or scene_id
            entities = entry.get("entities") or {}
            if not isinstance(entities, dict):
                entities = {}
        else:
            state = hass.states.get(f"scene.{scene_id}")
            if state:
                name = state.attributes.get("friendly_name") or scene_id

    import yaml as pyyaml  # noqa: PLC0415

    if entities:
        try:
            yaml_text = pyyaml.dump(
                {"name": name, "entities": entities},
                default_flow_style=False,
                allow_unicode=True,
                sort_keys=False,
            )
        except Exception:  # noqa: BLE001
            yaml_text = ""

    conv_store: ConversationStore = hass.data[DOMAIN].setdefault(
        "_conv_store", ConversationStore(hass)
    )
    session = await conv_store.create_session(owner=connection.user.id)
    session_id = session["id"]

    await conv_store.update_session_title(session_id, f"Refining: {name}")

    await conv_store.append_message(
        session_id,
        "assistant",
        f"I've loaded the scene **{name}** for refinement. What changes would you like to make?",
        intent="scene",
        scene={"name": name, "entities": entities},
        scene_yaml=yaml_text or None,
        scene_id=scene_id if is_selora else None,
        # A Home Assistant scene in scenes.yaml is refined in place too, so
        # the proposal that follows knows which scene it replaces.
        refine_scene_id=scene_id if is_selora or scene_id in yaml_by_id else None,
        scene_status="refining",
    )

    connection.send_result(
        msg["id"],
        {
            "session_id": session_id,
            "scene_id": scene_id,
            "name": name,
        },
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/delete_scene",
        vol.Required("scene_id"): str,
        vol.Optional("entity_id"): str,
    }
)
async def _handle_websocket_delete_scene(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a scene — Selora-managed or any yaml-managed HA scene.

    Selora scenes and id-bearing ``scenes.yaml`` entries are removed by
    ``scene_id``. Id-less yaml entries (no ``id`` field) have no usable id,
    so they are removed by ``entity_id`` via the shared entity/name resolver
    — the same path the MCP ``delete_scene`` tool uses.
    """
    if not _require_admin(connection, msg):
        return

    scene_id = msg["scene_id"]
    entity_id = msg.get("entity_id", "")
    store = _get_scene_store(hass)
    await store.async_reconcile_yaml(force=True)

    # Id-less scenes.yaml rows are listed with scene_id set to their entity
    # object_id, which is NOT a yaml `id`. If an unrelated entry happens to carry
    # that string as its `id`, removing by id would delete that other scene and
    # report success. Whenever the caller told us which entity they picked, verify
    # the id doesn't point somewhere else — checked regardless of whether the
    # store tracks scene_id, so this can't be defeated by a record existing for
    # the colliding id. The check reports only positive collision evidence, so a
    # scene whose entity isn't loaded still takes the id path below.
    found = removed = False
    take_id_path = True
    if entity_id:
        from ..scene_utils import async_yaml_scene_id_conflicts_with_entity  # noqa: PLC0415

        take_id_path = not await async_yaml_scene_id_conflicts_with_entity(
            hass, scene_id, entity_id
        )

    if take_id_path:
        try:
            from ..scene_utils import async_remove_scene_yaml  # noqa: PLC0415

            found, removed = await store.async_delete_with_yaml(
                scene_id,
                lambda sid: async_remove_scene_yaml(hass, sid, trash=True),
            )
        except Exception as exc:  # noqa: BLE001 — propagate failure and undo soft-delete
            _LOGGER.warning("Failed to delete scene %s: %s", scene_id, exc)
            await store.async_restore(scene_id)
            connection.send_error(msg["id"], "delete_failed", str(exc))
            return

    if not found and not removed:
        # scene_id matched neither the store nor a scenes.yaml `id`. An id-less
        # yaml scene has no usable id, so fall back to entity-based removal when
        # the panel supplied an entity_id; otherwise it's genuinely not ours
        # (another integration or HA UI storage).
        if not entity_id:
            connection.send_error(msg["id"], "not_found", "Scene not found")
            return
        from ..scene_utils import async_remove_yaml_scene_by_entity  # noqa: PLC0415

        ok, code, detail = await async_remove_yaml_scene_by_entity(hass, entity_id, trash=True)
        if not ok:
            connection.send_error(
                msg["id"], code or "delete_failed", _delete_scene_error(code, detail)
            )
            return
        # Removed from yaml; fall through to session cleanup + dispatch.
    elif not removed:
        # The YAML entry is already gone (external edit, another tool, or
        # stale backfill record).  Force a scene.reload so HA unloads the
        # entity if it's still active from a prior load.
        _LOGGER.info("Scene %s already absent from scenes.yaml — reloading scenes", scene_id)
        try:
            await hass.services.async_call("scene", "reload", blocking=True)
        except Exception as exc:  # noqa: BLE001 — HA may still have the scene loaded
            _LOGGER.warning("scene.reload failed after confirming %s removal: %s", scene_id, exc)
            await store.async_restore(scene_id)
            connection.send_error(msg["id"], "reload_failed", f"Scene reload failed: {exc}")
            return

    # Purge the deleted scene from all persisted session data (indexes +
    # message fields) and notify in-memory Assist indexes via dispatcher.
    conv_store: ConversationStore = hass.data[DOMAIN].setdefault(
        "_conv_store", ConversationStore(hass)
    )
    await conv_store.remove_scene_from_sessions(scene_id)
    async_dispatcher_send(hass, SIGNAL_SCENE_DELETED, scene_id)

    connection.send_result(msg["id"], {"success": True})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/activate_scene",
        vol.Required("scene_id"): str,
    }
)
async def _handle_websocket_activate_scene(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Activate a Selora-managed scene by calling scene.turn_on."""
    if not _require_admin(connection, msg):
        return

    scene_id = msg["scene_id"]

    store = _get_scene_store(hass)
    await store.async_reconcile_yaml(force=True)
    record = await store.async_get_scene(scene_id)
    if record is None:
        connection.send_error(msg["id"], "not_found", "Scene not tracked by Selora")
        return
    if record.get("deleted_at") is not None:
        connection.send_error(msg["id"], "deleted", "Scene has been deleted")
        return

    # Always resolve the entity_id from the registry — the cached value may
    # be stale after a scene.reload reassigns slugs due to name collisions.
    from ..scene_utils import resolve_scene_entity_id  # noqa: PLC0415

    entity_id = resolve_scene_entity_id(hass, scene_id, record.get("name"))
    if entity_id is None:
        # Fall back to the cached entity_id only if it still has a state
        cached = record.get("entity_id")
        if cached and hass.states.get(cached) is not None:
            entity_id = cached

    if entity_id is None:
        # Scene may exist in YAML but HA hasn't loaded it yet — reload and retry
        try:
            await hass.services.async_call("scene", "reload", blocking=True)
        except Exception:  # noqa: BLE001 — best-effort reload
            _LOGGER.debug("scene.reload failed before activation of %s", scene_id)
        entity_id = resolve_scene_entity_id(hass, scene_id, record.get("name"))

    if entity_id is None:
        connection.send_error(msg["id"], "not_found", "Scene entity not found in Home Assistant")
        return

    try:
        await hass.services.async_call("scene", "turn_on", {"entity_id": entity_id}, blocking=True)
        connection.send_result(msg["id"], {"success": True, "entity_id": entity_id})
    except Exception as exc:  # noqa: BLE001 — HA service handlers may raise beyond HA's hierarchy
        _LOGGER.error("Failed to activate scene %s: %s", scene_id, exc)
        connection.send_error(msg["id"], "activation_failed", str(exc))


def async_register(hass: HomeAssistant) -> None:
    """Register the scenes websocket commands."""
    from homeassistant.components import websocket_api

    websocket_api.async_register_command(hass, _handle_websocket_set_scene_status)
    websocket_api.async_register_command(hass, _handle_websocket_accept_scene)
    websocket_api.async_register_command(hass, _handle_websocket_preview_scene_write)
    websocket_api.async_register_command(hass, _handle_websocket_save_scene_edits)
    websocket_api.async_register_command(hass, _handle_websocket_rename_scene)
    websocket_api.async_register_command(hass, _handle_websocket_restore_scene_version)
    websocket_api.async_register_command(hass, _handle_websocket_apply_scene_states)
    websocket_api.async_register_command(hass, _handle_websocket_get_scenes)
    websocket_api.async_register_command(hass, _handle_websocket_load_scene_to_session)
    websocket_api.async_register_command(hass, _handle_websocket_delete_scene)
    websocket_api.async_register_command(hass, _handle_websocket_activate_scene)
