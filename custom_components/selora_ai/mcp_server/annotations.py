"""What each MCP tool does to the home, as MCP tool annotations.

Clients decide what to ask the person before a call from these: a read-only
tool can be allowed once for good, a destructive one gets a confirmation.
Without them every tool looks like the worst case (the spec's defaults are
destructive, not idempotent, open world), so an app confirmed each read.

Every tool carries all four hints. A wrong hint is not equally bad both ways:
calling a change read-only would let it run unasked, so a tool is read-only
only by :func:`.access.is_read_tool`, and a change is destructive, not
idempotent and closed-world unless named below.
"""

from __future__ import annotations

from typing import Any, Final

from .access import is_read_tool
from .names import (
    TOOL_ACCEPT_SUGGESTION,
    TOOL_ACTIVATE_SCENE,
    TOOL_ADD_DASHBOARD_RESOURCE,
    TOOL_ADD_DASHBOARD_VIEW,
    TOOL_ADD_FACE_PHOTO,
    TOOL_ADD_INTEGRATION,
    TOOL_ASSIGN_AREA,
    TOOL_ASSIGN_CATEGORY,
    TOOL_ASSIGN_LABELS,
    TOOL_CHAT,
    TOOL_CREATE_AREA,
    TOOL_CREATE_CATEGORY,
    TOOL_CREATE_DASHBOARD,
    TOOL_CREATE_FLOOR,
    TOOL_CREATE_GROUP,
    TOOL_CREATE_HELPER,
    TOOL_CREATE_LABEL,
    TOOL_CREATE_SCENE,
    TOOL_DELETE_AREA,
    TOOL_DELETE_ASSIST_PIPELINE,
    TOOL_DELETE_AUTOMATION,
    TOOL_DELETE_BLUEPRINT,
    TOOL_DELETE_CALENDAR_EVENT,
    TOOL_DELETE_CATEGORY,
    TOOL_DELETE_DASHBOARD,
    TOOL_DELETE_FILE,
    TOOL_DELETE_FLOOR,
    TOOL_DELETE_GROUP,
    TOOL_DELETE_HELPER,
    TOOL_DELETE_LABEL,
    TOOL_DELETE_SCENE,
    TOOL_DELETE_SCRIPT,
    TOOL_DISMISS_SUGGESTION,
    TOOL_EXECUTE_COMMAND,
    TOOL_GET_RELEASE_NOTES,
    TOOL_HACS_ADD_REPOSITORY,
    TOOL_HACS_INFO,
    TOOL_HACS_INSTALL,
    TOOL_HACS_REMOVE,
    TOOL_HACS_SEARCH,
    TOOL_IGNORE_DISCOVERED,
    TOOL_IGNORE_REPAIR,
    TOOL_IMPORT_BLUEPRINT,
    TOOL_INSTALL_APP,
    TOOL_REMOVE_DASHBOARD_RESOURCE,
    TOOL_REMOVE_DEVICE,
    TOOL_REMOVE_ENTITY,
    TOOL_REMOVE_FRIGATE_CAMERA,
    TOOL_REMOVE_INTEGRATION,
    TOOL_RENAME_AUTOMATION,
    TOOL_REQUEST_FILE_ACCESS,
    TOOL_SEARCH_APP_STORE,
    TOOL_SET_CAMERA_DESCRIPTIONS,
    TOOL_SET_CAMERA_OBJECTS,
    TOOL_SET_CAMERA_SNAPSHOTS,
    TOOL_SET_DASHBOARD_STRATEGY,
    TOOL_SET_ENERGY_PREFS,
    TOOL_SET_FACE_RECOGNITION,
    TOOL_SET_INTEGRATION_ENABLED,
    TOOL_TRIGGER_SCAN,
    TOOL_UPDATE_AREA,
    TOOL_UPDATE_DASHBOARD,
    TOOL_UPDATE_DASHBOARD_RESOURCE,
    TOOL_UPDATE_DEVICE,
    TOOL_UPDATE_ENTITY,
    TOOL_UPDATE_FLOOR,
    TOOL_UPDATE_GROUP,
    TOOL_UPDATE_HELPER,
    TOOL_UPDATE_SCENE,
    TOOL_WRITE_FILE,
)

# Changes that only add: a new object beside the existing ones, never one
# replaced or removed. Not here: create_automation (replaces one given an id),
# insert_dashboard_card (a repeated tag replaces its card), import_blueprint
# (overwrite), add_cameras_to_frigate (restarts Frigate).
ADDITIVE_TOOLS: Final = frozenset(
    {
        TOOL_ACCEPT_SUGGESTION,
        TOOL_TRIGGER_SCAN,
        TOOL_CREATE_SCENE,
        TOOL_CREATE_GROUP,
        TOOL_ADD_INTEGRATION,
        TOOL_CREATE_AREA,
        TOOL_CREATE_CATEGORY,
        TOOL_CREATE_FLOOR,
        TOOL_CREATE_LABEL,
        TOOL_ADD_DASHBOARD_VIEW,
        TOOL_CREATE_DASHBOARD,
        TOOL_CREATE_HELPER,
        TOOL_ADD_DASHBOARD_RESOURCE,
        TOOL_REQUEST_FILE_ACCESS,
        TOOL_HACS_ADD_REPOSITORY,
        TOOL_ADD_FACE_PHOTO,
        TOOL_INSTALL_APP,
    }
)

# Changes a client may safely repeat: the same call again leaves the home as
# the first left it. A client may retry these on its own, so a change that
# could create a second object or act on whatever now sits at an index is
# left out: update/remove_dashboard_card/view (by index), set_script without an
# object_id, set_assist_pipeline without a pipeline_id, set_calendar_event
# without a uid, set_config_yaml, set_app_options, set_integration_options
# (flow steps), move_dashboard_card.
IDEMPOTENT_CHANGES: Final = frozenset(
    {
        TOOL_DELETE_AUTOMATION,
        TOOL_DISMISS_SUGGESTION,
        TOOL_UPDATE_SCENE,
        TOOL_DELETE_SCENE,
        TOOL_ACTIVATE_SCENE,
        TOOL_UPDATE_GROUP,
        TOOL_DELETE_GROUP,
        TOOL_IGNORE_REPAIR,
        TOOL_IGNORE_DISCOVERED,
        TOOL_RENAME_AUTOMATION,
        TOOL_ASSIGN_AREA,
        TOOL_UPDATE_AREA,
        TOOL_DELETE_AREA,
        TOOL_ASSIGN_CATEGORY,
        TOOL_DELETE_CATEGORY,
        TOOL_UPDATE_FLOOR,
        TOOL_DELETE_FLOOR,
        TOOL_UPDATE_ENTITY,
        TOOL_UPDATE_DEVICE,
        TOOL_DELETE_SCRIPT,
        TOOL_ASSIGN_LABELS,
        TOOL_DELETE_LABEL,
        TOOL_UPDATE_HELPER,
        TOOL_DELETE_HELPER,
        TOOL_UPDATE_DASHBOARD,
        TOOL_DELETE_DASHBOARD,
        TOOL_REMOVE_DASHBOARD_RESOURCE,
        TOOL_UPDATE_DASHBOARD_RESOURCE,
        TOOL_SET_DASHBOARD_STRATEGY,
        TOOL_WRITE_FILE,
        TOOL_DELETE_FILE,
        TOOL_HACS_REMOVE,
        TOOL_SET_CAMERA_OBJECTS,
        TOOL_SET_CAMERA_SNAPSHOTS,
        TOOL_SET_CAMERA_DESCRIPTIONS,
        TOOL_SET_FACE_RECOGNITION,
        TOOL_REMOVE_FRIGATE_CAMERA,
        TOOL_DELETE_CALENDAR_EVENT,
        TOOL_SET_ENERGY_PREFS,
        TOOL_DELETE_ASSIST_PIPELINE,
        TOOL_SET_INTEGRATION_ENABLED,
        TOOL_REMOVE_INTEGRATION,
        TOOL_REMOVE_DEVICE,
        TOOL_REMOVE_ENTITY,
        TOOL_DELETE_BLUEPRINT,
    }
)

# Tools that reach past the home: the internet, a third-party catalog, or an
# LLM provider. A service call can (notify, TTS, any cloud integration).
OPEN_WORLD_TOOLS: Final = frozenset(
    {
        TOOL_CHAT,
        TOOL_EXECUTE_COMMAND,
        TOOL_HACS_SEARCH,
        TOOL_HACS_INFO,
        TOOL_HACS_INSTALL,
        TOOL_HACS_ADD_REPOSITORY,
        TOOL_SEARCH_APP_STORE,
        TOOL_INSTALL_APP,
        TOOL_IMPORT_BLUEPRINT,
        TOOL_GET_RELEASE_NOTES,
    }
)

_WORDS: Final = {"hacs": "HACS", "yaml": "YAML"}


def tool_title(name: str) -> str:
    """The name a person reads: ``selora_get_config_yaml`` → "Get config YAML"."""
    words = [_WORDS.get(word, word) for word in name.removeprefix("selora_").split("_")]
    words[0] = words[0][:1].upper() + words[0][1:]
    return " ".join(words)


def tool_annotations(name: str) -> dict[str, Any]:
    """All four MCP hints for *name*, and its title."""
    read = is_read_tool(name)
    return {
        "title": tool_title(name),
        "readOnlyHint": read,
        "destructiveHint": not read and name not in ADDITIVE_TOOLS,
        "idempotentHint": read or name in IDEMPOTENT_CHANGES,
        "openWorldHint": name in OPEN_WORLD_TOOLS,
    }
