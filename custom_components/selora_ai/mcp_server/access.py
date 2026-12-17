"""Which MCP tools a credential may call: the admin set and the access checks."""

from __future__ import annotations

import logging

from homeassistant.exceptions import Unauthorized

from ..const import (
    SELORA_JWT_WRITE_SCOPE,
)
from ..selora_auth import SeloraAuthContext
from .names import (
    TOOL_ACCEPT_AUTOMATION,
    TOOL_ACCEPT_SUGGESTION,
    TOOL_ACTIVATE_SCENE,
    TOOL_ADD_CAMERAS_TO_FRIGATE,
    TOOL_ADD_DASHBOARD_RESOURCE,
    TOOL_ADD_DASHBOARD_VIEW,
    TOOL_ADD_FACE_PHOTO,
    TOOL_ADD_INTEGRATION,
    TOOL_ASSIGN_AREA,
    TOOL_ASSIGN_CATEGORY,
    TOOL_ASSIGN_LABELS,
    TOOL_CHAT,
    TOOL_CHECK_SYSTEM,
    TOOL_CREATE_AREA,
    TOOL_CREATE_AUTOMATION,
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
    TOOL_EVAL_TEMPLATE,
    TOOL_EXECUTE_COMMAND,
    TOOL_FIND_CAMERA_EVENTS,
    TOOL_FIND_ENTITIES_BY_AREA,
    TOOL_FIND_REFERENCES,
    TOOL_FIRE_EVENT,
    TOOL_FIX_FRIGATE_CAMERA,
    TOOL_FIX_REPAIR,
    TOOL_GET_APP_LOGS,
    TOOL_GET_APP_OPTIONS,
    TOOL_GET_AUTOMATION,
    TOOL_GET_AUTOMATION_TRACES,
    TOOL_GET_BACKUPS,
    TOOL_GET_BLUEPRINT,
    TOOL_GET_CAMERA_DESCRIPTIONS,
    TOOL_GET_CAMERA_IMAGE,
    TOOL_GET_CONFIG_YAML,
    TOOL_GET_DASHBOARD,
    TOOL_GET_DASHBOARD_CARD,
    TOOL_GET_DEVICE,
    TOOL_GET_DEVICE_TRIGGERS,
    TOOL_GET_DIAGNOSTICS,
    TOOL_GET_ENERGY_PREFS,
    TOOL_GET_ENTITY_HISTORY,
    TOOL_GET_ENTITY_STATE,
    TOOL_GET_FACE_RECOGNITION,
    TOOL_GET_FRIGATE_SNAPSHOT,
    TOOL_GET_FRIGATE_STATUS,
    TOOL_GET_HOME_SNAPSHOT,
    TOOL_GET_LOGS,
    TOOL_GET_NETWORK_HEALTH,
    TOOL_GET_PATTERN,
    TOOL_GET_RELEASE_NOTES,
    TOOL_GET_SCENE,
    TOOL_GET_SCRIPT,
    TOOL_GET_SYSTEM_HEALTH,
    TOOL_GROUP_DASHBOARD_CARDS,
    TOOL_HACS_ADD_REPOSITORY,
    TOOL_HACS_INFO,
    TOOL_HACS_INSTALL,
    TOOL_HACS_REMOVE,
    TOOL_HACS_SEARCH,
    TOOL_HOME_ANALYTICS,
    TOOL_IGNORE_DISCOVERED,
    TOOL_IGNORE_REPAIR,
    TOOL_IMPORT_BLUEPRINT,
    TOOL_INSERT_DASHBOARD_CARD,
    TOOL_INSTALL_APP,
    TOOL_LIST_APPS,
    TOOL_LIST_AREAS,
    TOOL_LIST_ASSIST_PIPELINES,
    TOOL_LIST_AUTOMATIONS,
    TOOL_LIST_BLUEPRINTS,
    TOOL_LIST_CALENDAR_EVENTS,
    TOOL_LIST_CATEGORIES,
    TOOL_LIST_DASHBOARD_RESOURCES,
    TOOL_LIST_DASHBOARDS,
    TOOL_LIST_DEVICES,
    TOOL_LIST_FILES,
    TOOL_LIST_FLOORS,
    TOOL_LIST_GROUPS,
    TOOL_LIST_HELPERS,
    TOOL_LIST_INTEGRATIONS,
    TOOL_LIST_LABELS,
    TOOL_LIST_PATTERNS,
    TOOL_LIST_REPAIRS,
    TOOL_LIST_SCENES,
    TOOL_LIST_SCRIPTS,
    TOOL_LIST_SERVICES,
    TOOL_LIST_SESSIONS,
    TOOL_LIST_SUGGESTIONS,
    TOOL_LIST_UPDATES,
    TOOL_MOVE_DASHBOARD_CARD,
    TOOL_MOVE_FRIGATE_CAMERA,
    TOOL_READ_FILE,
    TOOL_RELOAD_INTEGRATION,
    TOOL_REMOVE_DASHBOARD_CARD,
    TOOL_REMOVE_DASHBOARD_RESOURCE,
    TOOL_REMOVE_DASHBOARD_VIEW,
    TOOL_REMOVE_DEVICE,
    TOOL_REMOVE_ENTITY,
    TOOL_REMOVE_FRIGATE_CAMERA,
    TOOL_REMOVE_INTEGRATION,
    TOOL_RENAME_AUTOMATION,
    TOOL_REQUEST_FILE_ACCESS,
    TOOL_RESTART_HOME_ASSISTANT,
    TOOL_RESTORE_DELETED,
    TOOL_SEARCH_APP_STORE,
    TOOL_SEARCH_ENTITIES,
    TOOL_SET_APP_OPTIONS,
    TOOL_SET_ASSIST_PIPELINE,
    TOOL_SET_CALENDAR_EVENT,
    TOOL_SET_CAMERA_DESCRIPTIONS,
    TOOL_SET_CAMERA_OBJECTS,
    TOOL_SET_CAMERA_SNAPSHOTS,
    TOOL_SET_CONFIG_YAML,
    TOOL_SET_DASHBOARD_STRATEGY,
    TOOL_SET_ENERGY_PREFS,
    TOOL_SET_FACE_RECOGNITION,
    TOOL_SET_INTEGRATION_ENABLED,
    TOOL_SET_INTEGRATION_OPTIONS,
    TOOL_SET_SCRIPT,
    TOOL_TRIGGER_AUTOMATION,
    TOOL_TRIGGER_SCAN,
    TOOL_UPDATE_AREA,
    TOOL_UPDATE_DASHBOARD,
    TOOL_UPDATE_DASHBOARD_CARD,
    TOOL_UPDATE_DASHBOARD_RESOURCE,
    TOOL_UPDATE_DASHBOARD_VIEW,
    TOOL_UPDATE_DEVICE,
    TOOL_UPDATE_ENTITY,
    TOOL_UPDATE_FLOOR,
    TOOL_UPDATE_GROUP,
    TOOL_UPDATE_HELPER,
    TOOL_UPDATE_SCENE,
    TOOL_VALIDATE_ACTION,
    TOOL_VALIDATE_AUTOMATION,
    TOOL_VALIDATE_SCENE,
    TOOL_WRITE_FILE,
)

_LOGGER = logging.getLogger(__name__)


# Tools that require admin / write scope: mutating operations plus
# eval_template, which exposes HA's full Jinja engine — broad state
# enumeration and non-trivial CPU cost make it too powerful for a
# read-only credential.
_ADMIN_TOOLS = frozenset(
    {
        TOOL_CREATE_HELPER,
        TOOL_UPDATE_HELPER,
        TOOL_DELETE_HELPER,
        TOOL_CREATE_AUTOMATION,
        TOOL_ACCEPT_AUTOMATION,
        TOOL_DELETE_AUTOMATION,
        TOOL_RENAME_AUTOMATION,
        TOOL_RESTORE_DELETED,
        TOOL_TRIGGER_AUTOMATION,
        TOOL_CHAT,
        TOOL_ACCEPT_SUGGESTION,
        TOOL_DISMISS_SUGGESTION,
        TOOL_TRIGGER_SCAN,
        TOOL_CREATE_SCENE,
        TOOL_UPDATE_SCENE,
        TOOL_DELETE_SCENE,
        TOOL_ACTIVATE_SCENE,
        TOOL_EXECUTE_COMMAND,
        TOOL_EVAL_TEMPLATE,
        TOOL_CREATE_GROUP,
        TOOL_UPDATE_GROUP,
        TOOL_DELETE_GROUP,
        TOOL_ASSIGN_AREA,
        TOOL_CREATE_AREA,
        TOOL_UPDATE_AREA,
        TOOL_DELETE_AREA,
        # Read-only, but admin-gated to match Home Assistant: it decorates
        # `blueprint/list` with `require_admin`. A blueprint is an automation
        # template with its author's source URL and input defaults — config
        # detail HA does not show a non-admin, so exposing it here would put
        # this tool surface below HA's own authorization boundary.
        TOOL_LIST_BLUEPRINTS,
        TOOL_GET_BLUEPRINT,
        TOOL_CREATE_CATEGORY,
        TOOL_ASSIGN_CATEGORY,
        TOOL_DELETE_CATEGORY,
        TOOL_CREATE_FLOOR,
        TOOL_UPDATE_FLOOR,
        TOOL_DELETE_FLOOR,
        TOOL_UPDATE_ENTITY,
        TOOL_UPDATE_DEVICE,
        TOOL_SET_SCRIPT,
        TOOL_DELETE_SCRIPT,
        TOOL_CREATE_LABEL,
        TOOL_ASSIGN_LABELS,
        TOOL_DELETE_LABEL,
        TOOL_INSERT_DASHBOARD_CARD,
        TOOL_ADD_DASHBOARD_VIEW,
        TOOL_UPDATE_DASHBOARD_VIEW,
        TOOL_REMOVE_DASHBOARD_VIEW,
        TOOL_UPDATE_DASHBOARD_CARD,
        TOOL_REMOVE_DASHBOARD_CARD,
        TOOL_MOVE_DASHBOARD_CARD,
        TOOL_GROUP_DASHBOARD_CARDS,
        TOOL_CREATE_DASHBOARD,
        TOOL_DELETE_DASHBOARD,
        TOOL_UPDATE_DASHBOARD,
        TOOL_ADD_DASHBOARD_RESOURCE,
        TOOL_REMOVE_DASHBOARD_RESOURCE,
        TOOL_UPDATE_DASHBOARD_RESOURCE,
        TOOL_SET_DASHBOARD_STRATEGY,
        TOOL_SET_CONFIG_YAML,
        # Read-only, but admin-gated: configuration.yaml carries the home's
        # integration settings, and inline credentials are masked by pattern,
        # which is a best effort rather than a boundary.
        TOOL_GET_CONFIG_YAML,
        TOOL_WRITE_FILE,
        TOOL_DELETE_FILE,
        TOOL_REQUEST_FILE_ACCESS,
        TOOL_HACS_INSTALL,
        TOOL_HACS_REMOVE,
        TOOL_HACS_ADD_REPOSITORY,
        # Read-only, but admin-gated to match HACS, whose commands are all
        # require_admin.
        TOOL_HACS_SEARCH,
        TOOL_HACS_INFO,
        # Read-only, but admin-gated like configuration YAML: they reach the
        # config folder, and what sits in www/ or custom_templates/ is the
        # user's own.
        TOOL_LIST_FILES,
        TOOL_READ_FILE,
        # Read-only, but admin-gated to match Home Assistant: it guards both
        # ``system_log/list`` and every ``trace/*`` command with
        # ``require_admin``. Logs carry exception text and configuration
        # details, and traces expose what automations do and when they fire —
        # neither is something a read-only credential should be able to mine.
        TOOL_GET_LOGS,
        TOOL_GET_AUTOMATION_TRACES,
        # Read-only too, but a camera shows the inside of the home — more than
        # its states say — and a read-only credential is the one most often
        # handed to an outside assistant. What the cameras saw, likewise.
        TOOL_GET_CAMERA_IMAGE,
        TOOL_FIND_CAMERA_EVENTS,
        TOOL_GET_FRIGATE_SNAPSHOT,
        # Read-only, but it names every camera and where its video comes from.
        TOOL_GET_FRIGATE_STATUS,
        TOOL_ADD_CAMERAS_TO_FRIGATE,
        TOOL_SET_CAMERA_OBJECTS,
        TOOL_SET_CAMERA_SNAPSHOTS,
        TOOL_MOVE_FRIGATE_CAMERA,
        TOOL_FIX_FRIGATE_CAMERA,
        TOOL_REMOVE_FRIGATE_CAMERA,
        # Which cameras send pictures out to be described, and the budget.
        TOOL_GET_CAMERA_DESCRIPTIONS,
        TOOL_SET_CAMERA_DESCRIPTIONS,
        # Who the household is, and their faces.
        TOOL_GET_FACE_RECOGNITION,
        TOOL_SET_FACE_RECOGNITION,
        TOOL_ADD_FACE_PHOTO,
        TOOL_SET_CALENDAR_EVENT,
        TOOL_DELETE_CALENDAR_EVENT,
        TOOL_SET_ENERGY_PREFS,
        TOOL_SET_ASSIST_PIPELINE,
        TOOL_DELETE_ASSIST_PIPELINE,
        TOOL_RELOAD_INTEGRATION,
        TOOL_SET_INTEGRATION_ENABLED,
        TOOL_REMOVE_INTEGRATION,
        TOOL_SET_INTEGRATION_OPTIONS,
        TOOL_ADD_INTEGRATION,
        TOOL_IGNORE_DISCOVERED,
        TOOL_REMOVE_DEVICE,
        TOOL_REMOVE_ENTITY,
        # Read-only, but admin-gated as Home Assistant's update/release_notes is.
        TOOL_GET_RELEASE_NOTES,
        # Read-only, but admin-gated as Home Assistant's backup/info is: names,
        # versions and storage locations of every backup.
        TOOL_GET_BACKUPS,
        TOOL_IGNORE_REPAIR,
        TOOL_FIX_REPAIR,
        # Read-only, but admin-gated as Home Assistant's app pages are; app
        # logs carry whatever the app prints.
        TOOL_LIST_APPS,
        TOOL_GET_APP_LOGS,
        TOOL_SEARCH_APP_STORE,
        TOOL_INSTALL_APP,
        TOOL_GET_APP_OPTIONS,
        TOOL_SET_APP_OPTIONS,
        TOOL_IMPORT_BLUEPRINT,
        TOOL_DELETE_BLUEPRINT,
        # Read-only, but it reads backups and integration titles, which Home
        # Assistant keeps admin-only.
        TOOL_CHECK_SYSTEM,
        TOOL_GET_SYSTEM_HEALTH,
        TOOL_GET_DIAGNOSTICS,
        # Read-only, but admin-gated as zha/devices and zwave_js/network_status are.
        TOOL_GET_NETWORK_HEALTH,
        TOOL_FIRE_EVENT,
        TOOL_RESTART_HOME_ASSISTANT,
    }
)

# Tools that only talk to Frigate: listed only while Frigate is set up
# (``frigate.client.frigate_available``).
FRIGATE_TOOLS = frozenset(
    {
        TOOL_FIND_CAMERA_EVENTS,
        TOOL_GET_FRIGATE_SNAPSHOT,
        TOOL_GET_FRIGATE_STATUS,
        TOOL_ADD_CAMERAS_TO_FRIGATE,
        TOOL_SET_CAMERA_OBJECTS,
        TOOL_SET_CAMERA_SNAPSHOTS,
        TOOL_MOVE_FRIGATE_CAMERA,
        TOOL_FIX_FRIGATE_CAMERA,
        TOOL_REMOVE_FRIGATE_CAMERA,
        TOOL_GET_CAMERA_DESCRIPTIONS,
        TOOL_SET_CAMERA_DESCRIPTIONS,
        TOOL_GET_FACE_RECOGNITION,
        TOOL_SET_FACE_RECOGNITION,
        TOOL_ADD_FACE_PHOTO,
    }
)

# All read-only tools (complement of _ADMIN_TOOLS)
_READ_ONLY_TOOLS = frozenset(
    {
        TOOL_LIST_AUTOMATIONS,
        TOOL_GET_AUTOMATION,
        TOOL_VALIDATE_AUTOMATION,
        TOOL_GET_HOME_SNAPSHOT,
        TOOL_LIST_SESSIONS,
        TOOL_LIST_PATTERNS,
        TOOL_GET_PATTERN,
        TOOL_LIST_SUGGESTIONS,
        TOOL_LIST_DEVICES,
        TOOL_GET_DEVICE,
        TOOL_GET_DEVICE_TRIGGERS,
        TOOL_GET_ENTITY_STATE,
        TOOL_FIND_ENTITIES_BY_AREA,
        TOOL_VALIDATE_ACTION,
        TOOL_SEARCH_ENTITIES,
        TOOL_GET_ENTITY_HISTORY,
        TOOL_HOME_ANALYTICS,
        TOOL_LIST_SCENES,
        TOOL_GET_SCENE,
        TOOL_VALIDATE_SCENE,
        TOOL_LIST_GROUPS,
        TOOL_LIST_AREAS,
        TOOL_LIST_SERVICES,
        TOOL_LIST_SCRIPTS,
        TOOL_GET_SCRIPT,
        TOOL_FIND_REFERENCES,
        TOOL_LIST_LABELS,
        TOOL_LIST_HELPERS,
        TOOL_GET_DASHBOARD,
        TOOL_LIST_CATEGORIES,
        TOOL_LIST_FLOORS,
        TOOL_LIST_DASHBOARDS,
        TOOL_GET_DASHBOARD_CARD,
        TOOL_LIST_DASHBOARD_RESOURCES,
        TOOL_LIST_CALENDAR_EVENTS,
        TOOL_GET_ENERGY_PREFS,
        TOOL_LIST_ASSIST_PIPELINES,
        TOOL_LIST_INTEGRATIONS,
        TOOL_LIST_UPDATES,
        TOOL_LIST_REPAIRS,
    }
)

# Admin tools that change nothing: they need the grant for what they show
# (logs, cameras, files, backups), not for what they do.
_ADMIN_READ_TOOLS = frozenset(
    {
        TOOL_LIST_BLUEPRINTS,
        TOOL_GET_BLUEPRINT,
        TOOL_EVAL_TEMPLATE,
        TOOL_GET_CONFIG_YAML,
        TOOL_HACS_SEARCH,
        TOOL_HACS_INFO,
        TOOL_LIST_FILES,
        TOOL_READ_FILE,
        TOOL_GET_LOGS,
        TOOL_GET_AUTOMATION_TRACES,
        TOOL_GET_CAMERA_IMAGE,
        TOOL_FIND_CAMERA_EVENTS,
        TOOL_GET_FRIGATE_SNAPSHOT,
        TOOL_GET_FRIGATE_STATUS,
        TOOL_GET_CAMERA_DESCRIPTIONS,
        TOOL_GET_FACE_RECOGNITION,
        TOOL_GET_RELEASE_NOTES,
        TOOL_GET_BACKUPS,
        TOOL_LIST_APPS,
        TOOL_GET_APP_LOGS,
        TOOL_SEARCH_APP_STORE,
        TOOL_GET_APP_OPTIONS,
        TOOL_CHECK_SYSTEM,
        TOOL_GET_SYSTEM_HEALTH,
        TOOL_GET_DIAGNOSTICS,
        TOOL_GET_NETWORK_HEALTH,
    }
)


def is_read_tool(tool_name: str) -> bool:
    """True when *tool_name* only reads; anything unknown counts as a change."""
    return tool_name in _READ_ONLY_TOOLS or tool_name in _ADMIN_READ_TOOLS


def _jwt_has_write(auth_ctx: SeloraAuthContext) -> bool:
    """Selora JWT carries write capability via the ``mcp:write`` scope."""
    return SELORA_JWT_WRITE_SCOPE in auth_ctx.scopes


def _check_tool_access(auth_ctx: SeloraAuthContext, tool_name: str) -> None:
    """Raise Unauthorized if *auth_ctx* does not grant access to *tool_name*.

    For MCP tokens with ``allowed_tools`` set, only those tools are accessible.
    For MCP tokens with ``read_only`` permission, only read-only tools are accessible.
    For Selora JWTs, ``_ADMIN_TOOLS`` require the ``mcp:write`` OAuth scope,
    whatever the role. The scope is what the homeowner granted on Connect's
    consent screen; the role says who they are (``owner`` on their own hub),
    and an owner who left "Allow control actions" unchecked holds a read-only
    grant. The admin-only reads in the set (logs, cameras, faces, backups)
    need the scope too: a read-only grant is the one most often handed to an
    outside assistant. The role decides only what HA itself hides from a
    non-admin inside the tools — a dashboard's ``require_admin``.
    For HA tokens, the existing is_admin check applies.
    """
    if auth_ctx.auth_type == "mcp_token":
        if auth_ctx.allowed_tools is not None:
            # Custom permission: explicit tool allowlist
            if tool_name not in auth_ctx.allowed_tools:
                _LOGGER.warning(
                    "MCP token %s allowlist denies tool %s",
                    auth_ctx.token_id,
                    tool_name,
                )
                raise Unauthorized
            return
        if not auth_ctx.is_admin and tool_name in _ADMIN_TOOLS:
            _LOGGER.warning(
                "Read-only MCP token %s refused tool %s",
                auth_ctx.token_id,
                tool_name,
            )
            raise Unauthorized
        return

    if auth_ctx.auth_type == "selora_jwt":
        if tool_name in _ADMIN_TOOLS and not _jwt_has_write(auth_ctx):
            _LOGGER.warning(
                "Selora JWT %s lacks '%s' scope; refused tool %s",
                auth_ctx.user_id,
                SELORA_JWT_WRITE_SCOPE,
                tool_name,
            )
            raise Unauthorized
        return

    # HA token: binary admin check
    if tool_name in _ADMIN_TOOLS and not auth_ctx.is_admin:
        _LOGGER.warning(
            "HA user %s lacks admin; refused tool %s",
            auth_ctx.user_id,
            tool_name,
        )
        raise Unauthorized


def _can_access_tool(auth_ctx: SeloraAuthContext, tool_name: str) -> bool:
    """Return True if *auth_ctx* grants access to *tool_name*."""
    if auth_ctx.auth_type == "mcp_token":
        if auth_ctx.allowed_tools is not None:
            return tool_name in auth_ctx.allowed_tools
        return auth_ctx.is_admin or tool_name not in _ADMIN_TOOLS
    if auth_ctx.auth_type == "selora_jwt":
        if tool_name not in _ADMIN_TOOLS:
            return True
        return _jwt_has_write(auth_ctx)
    return auth_ctx.is_admin or tool_name not in _ADMIN_TOOLS
