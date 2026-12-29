"""Provider-agnostic tool definitions for LLM tool calling.

Each tool is defined once as a ToolDef and can be serialised to
Anthropic tool_use format or OpenAI/Ollama function-calling format
via to_anthropic() / to_openai().
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolParam:
    """A single parameter for a tool."""

    name: str
    type: str  # JSON Schema type: "string", "boolean", "integer", etc.
    description: str
    required: bool = False
    enum: tuple[str, ...] | None = None
    # Element type for ``type="array"`` params. Required in practice: Gemini's
    # function-declaration schema rejects an ARRAY without ``items``, so a bare
    # array param would break tool calling on that provider only.
    items_type: str | None = None

    def to_schema(self) -> dict[str, Any]:
        """Render this parameter as a JSON Schema property."""
        prop: dict[str, Any] = {"type": self.type, "description": self.description}
        if self.enum:
            prop["enum"] = list(self.enum)
        if self.type == "array":
            prop["items"] = {"type": self.items_type or "string"}
        return prop


@dataclass(frozen=True)
class ToolDef:
    """A tool the LLM can invoke during chat."""

    name: str
    description: str
    params: tuple[ToolParam, ...] = field(default_factory=tuple)
    requires_admin: bool = False
    # Skip this tool for providers with tight context windows
    # (provider.is_low_context). Used to keep the selora_local prompt small.
    large_context_only: bool = False
    # Only offered where the Selora panel is the surface. The work is performed
    # BY the panel, so Assist — which renders no `command_approval` card and has
    # no way to resolve one — would let the model call it and produce a proposal
    # nothing can act on. A description saying "panel only" does not stop that;
    # withholding the schema does.
    panel_only: bool = False

    def to_anthropic(self) -> dict[str, Any]:
        """Anthropic tool_use format: {name, description, input_schema}."""
        properties: dict[str, Any] = {}
        required: list[str] = []
        for p in self.params:
            properties[p.name] = p.to_schema()
            if p.required:
                required.append(p.name)
        schema: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            schema["required"] = required
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": schema,
        }

    def to_openai(self) -> dict[str, Any]:
        """OpenAI / Ollama tools format: {type, function: {name, description, parameters}}."""
        properties: dict[str, Any] = {}
        required: list[str] = []
        for p in self.params:
            properties[p.name] = p.to_schema()
            if p.required:
                required.append(p.name)
        parameters: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = required
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }


# ── Tool Definitions ────────────────────────────────────────────────────────

TOOL_GET_HOME_SNAPSHOT = ToolDef(
    name="get_home_snapshot",
    description=(
        "Return current Home Assistant entity states grouped by area. "
        "Use this to understand what devices and entities exist in the home, "
        "their current states, and which areas they are assigned to. Unfiltered, "
        "so a real home's snapshot is cut short: for a question about states "
        "(what's on, open, unavailable) call search_entities with the state "
        "filter instead."
    ),
)

TOOL_DISCOVER_DEVICES = ToolDef(
    name="discover_network_devices",
    description=(
        "Discover network devices and integration status. Returns three lists: "
        "discovered (devices Home Assistant found on the network, Bluetooth or USB "
        "that are not set up yet, each with a flow_id, domain and title), configured "
        "(already set up), and available (known integrations not yet found). Use "
        "this to help users understand what devices are on their network and what "
        "can be set up."
    ),
)

TOOL_ADD_INTEGRATION = ToolDef(
    name="add_integration",
    description=(
        "Add an installed integration, as Settings → Devices & services → Add "
        "integration does — also a second entry of one the home already has "
        "(another team, account or location). Call first with just `domain`: it "
        "returns the setup form's fields (or the choices, when it starts with a "
        "menu — then pass `type`) and a flow_id. Call again with that flow_id "
        "and `fields` holding the values; each further step comes back the same "
        "way until status is added. Ask the user for values you do not know "
        "rather than guessing, and never pick a choice they did not name: when "
        "the device they mean is not offered, or is already set up, say so and "
        "add nothing. A step's `title` and `description` are what Home "
        "Assistant's own dialog says: tell the user what they say. For a "
        "device in the discovered list, pass its "
        "domain and flow_id on the first call: that continues Home Assistant's "
        "own setup for it, keeping what the discovery found (its address). A "
        "step that asks for a password, API key or other login, or a sign-in "
        "in the browser, goes to the user on a setup card in the chat: never "
        "ask them for those values. So does a later step with no fields, which "
        "asks them to do something on the device (press its button, allow "
        "access in its app) or whether to go on without it: the answer asks "
        "you for `steps` to show on the card. A custom integration is "
        "installed from HACS first. Helpers use create_helper. A camera at a "
        "network address, ONVIF or not, is add_cameras_to_frigate when that tool "
        "is offered: its card asks only for the login."
    ),
    params=(
        ToolParam(
            name="domain",
            type="string",
            description="The integration's domain, e.g. 'hue'.",
            required=True,
        ),
        ToolParam(
            name="type",
            type="string",
            description="When the step is a menu: the choice.",
        ),
        ToolParam(
            name="fields",
            type="object",
            description="The step's values, keyed by its field names.",
        ),
        ToolParam(
            name="flow_id",
            type="string",
            description=(
                "A discovered device's flow_id, or one from a previous call to "
                "answer the flow's next step."
            ),
        ),
        ToolParam(
            name="steps",
            type="array",
            items_type="string",
            description=(
                "Only when an answer asks for them, with its flow_id: how the "
                "user does what that step asks on the device, in order."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_IGNORE_DISCOVERED = ToolDef(
    name="ignore_discovered_device",
    description=(
        "Ignore a device Home Assistant discovered, as Ignore on its Discovered "
        "card does: it stops being offered for setup, and Settings → Devices & "
        "services keeps it under Ignored, where the user can bring it back. Only "
        "when the user asks to ignore or hide that device."
    ),
    params=(
        ToolParam(
            name="flow_id",
            type="string",
            description="The device's flow_id, from the discovered list.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_DEVICES = ToolDef(
    name="list_devices",
    description=(
        "List Home Assistant devices tracked by Selora AI with their area, "
        "manufacturer, model, integration, and entity IDs. Use this when the user "
        "asks about their devices, wants to know what's in a room, or asks about "
        "device status. Supports optional area and domain filters."
    ),
    params=(
        ToolParam(
            name="area",
            type="string",
            description="Filter by area name (case-insensitive substring match)",
        ),
        ToolParam(
            name="domain",
            type="string",
            description="Filter by entity domain (e.g. light, climate, lock)",
        ),
    ),
)

TOOL_GET_DEVICE = ToolDef(
    name="get_device",
    description=(
        "Return full detail for a single Home Assistant device: metadata, "
        "hardware connection identifiers, all associated entities, and their "
        "current states and key attributes. Use this when the user asks about a "
        "specific device's state, configuration, or health. Also use it to get "
        "the Zigbee IEEE address (returned as `zha_ieee`) needed to build a "
        "`zha_event` button-press trigger, or a Matter device's node id "
        "(`matter`). Accepts the device's registry id, its name as the user "
        "would say it, or a Matter node ('Node 31')."
    ),
    params=(
        ToolParam(
            name="device_id",
            type="string",
            description=(
                "The HA device registry id (from list_devices, search_entities, "
                "or get_entity_state) OR the device's name, e.g. 'Front Door "
                "Doorbell'"
            ),
            required=True,
        ),
    ),
)

TOOL_GET_DEVICE_TRIGGERS = ToolDef(
    name="get_device_triggers",
    description=(
        "Return the ready-to-use `platform: device` trigger blocks that Home "
        "Assistant offers for a device — button presses, scene-controller "
        "events, etc. ALWAYS call this when building an automation triggered by "
        "a button, remote, or scene controller (ZHA, Z-Wave JS, deCONZ, Shelly, "
        "…): the returned blocks already carry the correct domain, device_id, "
        "type, and subtype, so drop one straight into the automation's triggers "
        "list instead of hand-assembling an event trigger or guessing a raw "
        "node/IEEE id. An empty list means the device exposes no device "
        "triggers — fall back to an event or state trigger. Accepts either the "
        "device's registry id or its name, so you never need to ask the user "
        "for one."
    ),
    params=(
        ToolParam(
            name="device_id",
            type="string",
            description=(
                "The HA device registry id (from list_devices, search_entities, "
                "or get_entity_state) OR the device's name, e.g. 'Front Door "
                "Doorbell'"
            ),
            required=True,
        ),
    ),
)

TOOL_GET_ENTITY_STATE = ToolDef(
    name="get_entity_state",
    description=(
        "Return current state, all attributes, aliases and voice-assistant exposure "
        "for a single Home Assistant entity. "
        "Prefer this over get_home_snapshot for targeted state questions "
        "('is the kitchen light on?', 'what's the thermostat set to?'). "
        "Requires the full entity_id (e.g. 'light.kitchen')."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="Full entity_id (e.g. 'light.kitchen')",
            required=True,
        ),
    ),
)

TOOL_FIND_ENTITIES_BY_AREA = ToolDef(
    name="find_entities_by_area",
    description=(
        "Return entities located in a given area, optionally filtered by domain. "
        "Use this to pick the right entity_id before issuing a command "
        "(e.g. 'find lights in the kitchen'). Entity area is resolved via the "
        "entity registry first, then via its device. Area is a case-insensitive "
        "substring match."
    ),
    params=(
        ToolParam(
            name="area",
            type="string",
            description="Area name (case-insensitive substring match)",
            required=True,
        ),
        ToolParam(
            name="domain",
            type="string",
            description="Optional domain filter (e.g. 'light', 'climate')",
        ),
    ),
)

TOOL_VALIDATE_ACTION = ToolDef(
    name="validate_action",
    description=(
        "Validate a Home Assistant service call against Selora's safe-command "
        "policy WITHOUT executing it. Returns 'valid' (bool), 'errors', and "
        "'allowed_data_keys'. Call this before emitting a command if you are "
        "unsure about the service name, target domain, or which data parameters "
        "are accepted."
    ),
    params=(
        ToolParam(
            name="service",
            type="string",
            description="Service in '<domain>.<verb>' form (e.g. 'light.turn_on')",
            required=True,
        ),
        ToolParam(
            name="entity_id",
            type="string",
            description="Target entity_id (single string).",
            required=True,
        ),
        ToolParam(
            name="data",
            type="object",
            description=(
                "Optional service data payload — e.g. {'brightness_pct': 80} "
                "for light.turn_on, {'temperature': 21, 'hvac_mode': 'heat'} "
                "for climate.set_temperature, {'percentage': 50} for "
                "fan.set_percentage, {'position': 50} for cover.set_cover_position."
            ),
        ),
    ),
)

TOOL_EXECUTE_COMMAND = ToolDef(
    name="execute_command",
    description=(
        "Execute a Home Assistant service call within the safe-command "
        "allowlist (light, switch, fan, media_player, climate, cover, "
        "input_boolean, scene). Validates against the same policy as "
        "validate_action before invoking hass.services. Returns post-execution "
        "state. Prefer this over emitting JSON command intents when you have a "
        "known entity_id. Include the 'data' object for parameterized commands "
        "(brightness, temperature, volume, position, etc.). A scene is "
        "activated with 'scene.turn_on' on its entity_id; to create or change one "
        "use propose_scene, never this. A response whose tool calls are ALL execute_command ENDS "
        "your turn: the confirmation is written from the results and you are not "
        "called again. So when the request covers several devices ('all the "
        "lights', 'turn them off'), put EVERY call it needs in this one response — "
        "one call per service, with all its devices in entity_ids (light.turn_off "
        "for every light, switch.turn_off for every switch) — never one device now "
        "and the rest later."
    ),
    params=(
        ToolParam(
            name="service",
            type="string",
            description="Service in '<domain>.<verb>' form (e.g. 'light.turn_on')",
            required=True,
        ),
        ToolParam(
            name="entity_id",
            type="string",
            description="One target entity_id. For several, use entity_ids.",
        ),
        ToolParam(
            name="entity_ids",
            type="array",
            items_type="string",
            description=(
                "Every target entity_id for this service, up to 50. A call that "
                "needs approval (locks, garage doors, alarms) takes at most 3."
            ),
        ),
        ToolParam(
            name="data",
            type="object",
            description=(
                "Service data payload. Required for parameterized commands. "
                "Examples: {'brightness_pct': 50} for dimming, "
                "{'temperature': 21} or {'temperature': 21, 'hvac_mode': 'heat'} "
                "for thermostats, {'percentage': 75} for fans, "
                "{'volume_level': 0.4} for media players, "
                "{'position': 30} for cover.set_cover_position. "
                "Omit when no parameters are needed (e.g. plain turn_on/turn_off)."
            ),
        ),
    ),
    requires_admin=True,
)

TOOL_LIST_DASHBOARDS = ToolDef(
    name="list_dashboards",
    description=(
        "List every Lovelace dashboard. Returns {url_path, title, editable}; "
        "url_path is null for the default dashboard. Call this first to learn "
        "the url_path to pass as dashboard_target when EDITING one that exists. "
        "It is not a picker for a request to CREATE a dashboard: finding a "
        "plausible existing board here and adding a page to it is not what was "
        "asked for — use create_dashboard. editable false means it can be "
        "read but not changed — a YAML dashboard, or one Home Assistant is still "
        "generating because nobody has taken control of it yet — so do not offer "
        "to edit it."
    ),
    params=(),
)

TOOL_INSERT_DASHBOARD_CARD = ToolDef(
    name="insert_dashboard_card",
    description=(
        "Add a Lovelace card to a dashboard view. Use when the user wants a "
        "tap target / card for an entity (e.g. a helper a recipe created). "
        "Compose a standard card config in 'card' (type + entity + any "
        "options). Call list_dashboards first to choose 'dashboard_target'. "
        "Idempotent: re-calling with the same 'tag' replaces the prior card "
        "rather than duplicating it. Appends to the END of the view — use "
        "move_dashboard_card to reposition it, and group_dashboard_cards to put "
        "cards side by side."
    ),
    params=(
        ToolParam(
            name="card",
            type="object",
            description=(
                "Complete Lovelace card config. Must include 'type' "
                "(e.g. 'button', 'entity', 'entities') and the relevant "
                "entity/entities. Example: "
                "{'type': 'button', 'entity': 'input_boolean.baby_sleeping', "
                "'name': 'Baby sleeping', 'icon': 'mdi:sleep'}."
            ),
            required=True,
        ),
        ToolParam(
            name="dashboard_target",
            type="string",
            description=(
                "url_path of the target dashboard from list_dashboards. "
                "Omit for the default dashboard."
            ),
        ),
        ToolParam(
            name="view",
            type="string",
            description=(
                "View to append to — a view title/path, or a numeric index "
                "as a string ('0' = first view). Omit for the first view."
            ),
        ),
        ToolParam(
            name="section",
            type="string",
            description=(
                "On a sections page: the section index to append to, or 'new' "
                "for a new section at the end. Omit for the first section."
            ),
        ),
        ToolParam(
            name="tag",
            type="string",
            description=(
                "Ownership tag so the card can be replaced/removed later. "
                "Use the recipe slug when placing a recipe's card."
            ),
        ),
    ),
    requires_admin=True,
)

TOOL_SEARCH_ENTITIES = ToolDef(
    name="search_entities",
    description=(
        "Fuzzy-search entities by free-text query across entity_id, friendly "
        "name, aliases, area, and the entity's DEVICE — its name, manufacturer "
        "and model — so a brand or model query ('IKEA', 'Aqara', 'TRADFRI') "
        "finds the entities that device owns even though the brand appears in "
        "no entity name. Returns ranked matches (with total_scored so you can "
        "gauge confidence). Use this when the user names a device — or a "
        "SCENE — informally and you need to resolve it to an entity_id before "
        "issuing a command or building an automation. To resolve a named scene "
        "('Stores at 50%'), search with domain='scene' and use the top match's "
        "entity_id verbatim; NEVER guess a scene.<slug> id — a wrong id fails "
        "validation. Every filter (domain, device_class, area, state, label) may "
        "be used ALONE, with no query: domain='camera' lists every camera, "
        "state='unavailable' every entity that dropped off, device_class='battery' "
        "every battery entity — which is how you find battery levels at all, "
        "since they are diagnostic and never appear in the home snapshot. "
        "EVERY domain the home "
        "has is searchable here — cameras, `update.*`, scenes, automations — "
        "not only the controllable ones the in-prompt entity list carries, so "
        "this is how you answer 'all my cameras'. A result carrying "
        "`omitted` is PARTIAL — say so, or raise `limit`, rather than reading "
        "the rows you got as the whole home. An empty result is a "
        "failed name lookup, NOT proof the device is absent: retry with one "
        "distinctive word, the product name rather than the brand, or a "
        "device_class, before telling the user they have no such entity. "
        "If the top match looks weak (low score, several close candidates), "
        "broaden the query or ask the user which one. Each match also carries "
        "the entity's `device_id`, so this is the cheap way to reach "
        "get_device / get_device_triggers without listing every device. "
        "A Matter node reference ('Node 31', '@1:1f', '0x1F') resolves "
        "exactly to that node's device (`matter_nodes`), never by name."
    ),
    params=(
        ToolParam(
            name="query",
            type="string",
            description=(
                "Free-text search query (e.g. 'kitchen island light', 'IKEA'). "
                "Required unless domain or device_class is given."
            ),
        ),
        ToolParam(
            name="domain",
            type="string",
            description=(
                "Optional ENTITY domain filter (e.g. 'light', 'media_player', "
                "'binary_sensor', 'camera', 'scene'). Usable on its own, with "
                "no query, to list every entity of that domain — 'all my "
                "cameras' is domain='camera'. Not a device or integration "
                "name — 'device' matches nothing. Omit it to search every "
                "domain."
            ),
        ),
        ToolParam(
            name="device_class",
            type="string",
            description=(
                "Optional device-class filter (e.g. 'battery', 'temperature', "
                "'motion', 'door'). Usable on its own to list every entity of "
                "that class."
            ),
        ),
        ToolParam(
            name="area",
            type="string",
            description="Area or floor (name or id): its entities, by their own or device's area.",
        ),
        ToolParam(
            name="state",
            type="string",
            description="Current state(s), comma-separated: 'unavailable', 'on', 'open,unlocked'.",
        ),
        ToolParam(name="label", type="string", description="Label name or id."),
        ToolParam(
            name="limit",
            type="integer",
            description=(
                "Max matches to return. Defaults to 10 for a query (max 25); "
                "a device_class-only listing returns every match by default "
                "(max 50). `omitted` in the result reports anything left out."
            ),
        ),
    ),
    large_context_only=True,
)

TOOL_GET_ENTITY_HISTORY = ToolDef(
    name="get_entity_history",
    description=(
        "Read the recorder for up to 10 entities. source='history' (default): "
        "state changes in a range ('when did the door last open?'), newest "
        "`limit` returned, `older` counts the rest, next_page leads on. "
        "source='summary': the range as totals — time and share in each state, "
        "change count, a sensor's min/max/mean ('how long was the heating on "
        "today?'). source='statistics': "
        "long-term per-period mean/min/max or change (energy used per day, "
        "monthly averages), for entities with a state_class. source='logbook': "
        "one timeline of what happened and what caused it (an automation, a "
        "person, another entity) — 'why did the light turn on?'; with no "
        "entity, the whole home over at most 2 days; pages with next_page's start and end."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="Full entity_id (e.g. 'binary_sensor.front_door').",
        ),
        ToolParam(
            name="entity_ids",
            type="array",
            items_type="string",
            description="Several entity_ids, read in one call.",
        ),
        ToolParam(
            name="hours",
            type="number",
            description="Hours back from now, when no start is given (default 6).",
        ),
        ToolParam(
            name="start",
            type="string",
            description=(
                "ISO date or datetime; local time if no offset. History and the "
                "logbook reach 31 days, statistics 400."
            ),
        ),
        ToolParam(name="end", type="string", description="ISO date or datetime; default now."),
        ToolParam(
            name="source",
            type="string",
            description="history (default), summary, statistics or logbook.",
            enum=("history", "summary", "statistics", "logbook"),
        ),
        ToolParam(
            name="period",
            type="string",
            description="Statistics bucket (default hour).",
            enum=("5minute", "hour", "day", "week", "month"),
        ),
        ToolParam(
            name="statistic_types",
            type="array",
            items_type="string",
            description=(
                "Statistics values: mean, min, max, change, state, sum. Default: "
                "change for meters, mean/min/max for measurements."
            ),
        ),
        ToolParam(
            name="limit",
            type="integer",
            description="Rows per entity, or states per summary (default 50, max 200).",
        ),
        ToolParam(
            name="offset", type="integer", description="Skip this many newest rows (paging)."
        ),
    ),
    large_context_only=True,
)

TOOL_EVAL_TEMPLATE = ToolDef(
    name="eval_template",
    description=(
        "Evaluate a Home Assistant Jinja template using HA's sandbox. Use for "
        "time math, sun position, presence checks, and predicates that can't be "
        "derived from snapshots."
    ),
    params=(
        ToolParam(
            name="template",
            type="string",
            description="Jinja template (e.g. \"{{ states('sun.sun') }}\").",
            required=True,
        ),
    ),
    large_context_only=True,
)


TOOL_LIST_SUGGESTIONS = ToolDef(
    name="list_suggestions",
    description=(
        "List pending automation suggestions that Selora AI has generated "
        "based on observed device usage patterns. Use this when the user asks "
        "for ideas, suggestions, or what automations they could set up. "
        "Returns descriptions, confidence scores, and evidence summaries."
    ),
    params=(
        ToolParam(
            name="status",
            type="string",
            description="Filter by status. Default: pending.",
            enum=("pending", "accepted", "dismissed", "snoozed"),
        ),
    ),
)


TOOL_ACCEPT_SUGGESTION = ToolDef(
    name="accept_suggestion",
    description=(
        "Accept a pending automation suggestion and create the automation in Home Assistant. "
        "The automation is created disabled and tagged with the `selora_ai` label so the user can "
        "review and enable it. Use this when the user confirms they want a suggested automation set up."
    ),
    params=(
        ToolParam(
            name="suggestion_id",
            type="string",
            description="The suggestion_id from list_suggestions to accept.",
            required=True,
        ),
    ),
    requires_admin=True,
)

TOOL_DISMISS_SUGGESTION = ToolDef(
    name="dismiss_suggestion",
    description=(
        "Dismiss a pending automation suggestion the user does not want. "
        "Use when the user says no, declines, or indicates they are not interested."
    ),
    params=(
        ToolParam(
            name="suggestion_id",
            type="string",
            description="The suggestion_id from list_suggestions to dismiss.",
            required=True,
        ),
        ToolParam(
            name="reason",
            type="string",
            description="Brief reason for dismissal (e.g. 'not useful', 'already have this').",
        ),
    ),
    requires_admin=True,
)

TOOL_DELETE_AUTOMATION = ToolDef(
    name="delete_automation",
    description=(
        "Delete a yaml-managed Home Assistant automation. Use when the user "
        "asks to delete, remove, or get rid of an automation. Identify the "
        "target by its entity_id (e.g. 'automation.evening_lights') — resolve "
        "the name to an entity_id with search_entities first if the user names "
        "it informally — or by its automation_id. "
        "This does NOT delete immediately: it surfaces a confirmation card the "
        "user must tap to approve, so do not ask 'are you sure?' in prose — "
        "just call the tool and the card handles confirmation. Only "
        "yaml-managed automations can be deleted; storage/UI-managed ones must "
        "be removed from the Home Assistant UI."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="Automation entity_id (e.g. 'automation.evening_lights').",
        ),
        ToolParam(
            name="automation_id",
            type="string",
            description="The automation id from automations.yaml, if known.",
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
)

# Picking the wrong one of two same-named automations is how the trash fills in
# the first place, so chat never restores on its own: the user picks from a card
# that shows what each match does (trash.py, panel/restore-card.js).
TOOL_RESTORE_DELETED = ToolDef(
    name="restore_deleted",
    description=(
        "Find automations or scenes in Recently deleted so the user can restore one. "
        "Nothing is restored by this call: each match is shown to the user as a card "
        "with what it does, its YAML and a Restore button, and they pick. Pass the "
        "words the user used for its name as query; leave it out for the most "
        "recently deleted. Then tell them to pick from the card — when there are "
        "several, say what tells them apart (when each was deleted, what it does). "
        "Never say it was restored. Deletes made in Home Assistant itself are not "
        "in Recently deleted."
    ),
    params=(
        ToolParam(name="query", type="string", description="Words from its name."),
        ToolParam(
            name="kind",
            type="string",
            description="Only automations or only scenes.",
            enum=("automation", "scene"),
        ),
        ToolParam(
            name="trash_id",
            type="string",
            description="One item's trash_id, from an earlier result.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
    # The card is the restore; Assist has none to show.
    panel_only=True,
)

# A name or description is the one change to an automation that cannot alter
# what it does, so it needs neither a regenerated proposal nor a review card.
TOOL_RENAME_AUTOMATION = ToolDef(
    name="rename_automation",
    description=(
        "Change ONLY an automation's name and/or description, immediately — no "
        "proposal, no card. Use it whenever the user asks to rename an automation or "
        "reword its description, including while refining one; any change to what it "
        "does (triggers, conditions, actions, mode) goes through propose_automation. Identify it "
        "by automation_id or entity_id. Only automations in automations.yaml can be "
        "changed, and a name another automation already has is refused. The result's "
        "previous holds the old values, in this tool's terms."
    ),
    params=(
        ToolParam(
            name="automation_id",
            type="string",
            description="The automation id from automations.yaml, if known.",
        ),
        ToolParam(
            name="entity_id",
            type="string",
            description="Automation entity_id (e.g. 'automation.evening_lights').",
        ),
        ToolParam(name="new_name", type="string", description="The new name (alias)."),
        ToolParam(name="description", type="string", description="The new description."),
        ToolParam(
            name="clear",
            type="array",
            description="['description'] removes the description.",
            items_type="string",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_SCENE = ToolDef(
    name="delete_scene",
    description=(
        "Delete a yaml-managed Home Assistant scene. Use when the user asks to "
        "delete, remove, or get rid of a scene. Identify the target by its "
        "entity_id (e.g. 'scene.movie_night') — resolve the name to an "
        "entity_id with search_entities using domain='scene' first if the user "
        "names it informally — or by a Selora scene_id. "
        "This does NOT delete immediately: it surfaces a confirmation card the "
        "user must tap to approve, so do not ask 'are you sure?' in prose — "
        "just call the tool and the card handles confirmation. "
        "To create or change a scene, or take a device out of one, use "
        "propose_scene instead. Only yaml-managed scenes can be deleted; "
        "storage/UI-managed ones must be removed from the Home Assistant UI."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="Scene entity_id (must start with 'scene.').",
        ),
        ToolParam(
            name="scene_id",
            type="string",
            description="The Selora SceneStore scene_id, if known.",
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
)

_PROPOSAL_MESSAGE = ToolParam(
    name="message",
    type="string",
    description=(
        "One or two sentences for the user, in their language, saying what the "
        "proposal does for them. The card shows the details: never list them."
    ),
)

TOOL_PROPOSE_SCENE = ToolDef(
    name="propose_scene",
    description=(
        "Propose a new scene, or a new version of an existing one, as a card the "
        "user accepts. Nothing is saved or switched on until they accept, so call "
        "it as soon as the scene is clear — do not describe it and wait, and do "
        "not run the devices to show it. To change a scene (add, remove or adjust "
        "a device, rename it), call get_scene first and pass its scene_id with "
        "the WHOLE new set of entities: a device you leave out is removed. Each "
        "entity needs a 'state' ('on', 'off', …). A light's 'brightness' is "
        "0-255: for a percentage write 'brightness_pct' (0-100). Only light, "
        "switch, media_player, climate, fan and cover entities, and no "
        "configuration switches. The turn ends at the card."
    ),
    params=(
        ToolParam(
            name="name",
            type="string",
            description="The scene's name, short (2-4 words). Keep the current name when changing one.",
            required=True,
        ),
        ToolParam(
            name="entities",
            type="object",
            description=(
                "entity_id -> state, e.g. {'light.kitchen': {'state': 'on', "
                "'brightness_pct': 40}, 'light.hall': {'state': 'off'}}."
            ),
            required=True,
        ),
        ToolParam(
            name="scene_id",
            type="string",
            description=(
                "The scene this changes: its scene_id or entity_id. Omit to create a new scene."
            ),
        ),
        _PROPOSAL_MESSAGE,
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do once the user accepts, in one short "
                "phrase — 'add a tile for it to the Office dashboard'. The turn "
                "ENDS at the card and the scene does not exist until then, so "
                "this is the only thing that brings you back. Leave it out when "
                "the scene IS the request."
            ),
        ),
    ),
)

TOOL_PROPOSE_AUTOMATION = ToolDef(
    name="propose_automation",
    description=(
        "Propose a new automation, or a new version of an existing one, as a card "
        "the user accepts. Nothing is saved or run until they accept, so call it "
        "as soon as the rule is clear — do not describe it and wait, and do not "
        "run its actions now. To change an automation, start from its current "
        "configuration (get_automation, or the YAML you were given), change only "
        "what was asked, keep its alias, and pass its automation_id. A rejected "
        "proposal comes back with the reason: fix it and call again. The turn "
        "ends at the card."
    ),
    params=(
        ToolParam(
            name="automation",
            type="object",
            description=(
                "The whole automation as Home Assistant stores it: alias (max 4 "
                "words), description, triggers, conditions, actions, and mode "
                "when it matters."
            ),
            required=True,
        ),
        ToolParam(
            name="automation_id",
            type="string",
            description="The automation this changes, from automations.yaml. Omit to create one.",
        ),
        _PROPOSAL_MESSAGE,
    ),
)

# ── Group helpers ───────────────────────────────────────────────────────────
#
# A group gives an automation ONE entity_id that fans out to many devices, so
# the automation never has to be rewritten when membership changes. These four
# tools are the reason the model can offer that instead of pasting a long
# entity list into every automation it writes.

# The tools that propose a change for the user to accept, rather than make it.
PROPOSAL_TOOL_NAMES: frozenset[str] = frozenset(
    {TOOL_PROPOSE_SCENE.name, TOOL_PROPOSE_AUTOMATION.name}
)

TOOL_LIST_GROUPS = ToolDef(
    name="list_groups",
    description=(
        "List the home's existing groups with their members, live state, and "
        "entity_id. Call this BEFORE creating a group so you extend an existing "
        "one instead of making a near-duplicate, and to get the entity_id or "
        "entry_id that update_group / delete_group need. "
        "'read_only_yaml_groups' in the result are group.* entities defined in "
        "YAML — they can be referenced in automations but NOT edited here. "
        "'members' is capped for very large groups: 'member_count' is always the "
        "true total, and 'members_omitted' says how many were left out."
    ),
    params=(
        ToolParam(
            name="group_type",
            type="string",
            description=(
                "Optional filter by member domain, e.g. 'light', 'switch', 'cover', "
                "'lock', 'media_player', 'binary_sensor', 'sensor'."
            ),
        ),
    ),
)

# How a sensor group combines its members — group_manager.SENSOR_STATISTICS,
# kept literal here so the registry imports no manager.
_GROUP_STATISTICS = (
    "last",
    "first_available",
    "max",
    "mean",
    "median",
    "min",
    "product",
    "range",
    "stdev",
    "sum",
)

TOOL_CREATE_GROUP = ToolDef(
    name="create_group",
    description=(
        "Create a group: one entity_id that controls many devices at once. "
        "Returns the new entity_id (e.g. 'light.evening_lights') — target THAT "
        "in automations and scenes instead of listing every member, so the user "
        "can later add or remove devices without the automation changing. "
        "Prefer this when the user asks to control several devices together as a "
        "unit, or when an automation would otherwise repeat the same 4+ entity "
        "list. Do NOT create a group just to run a one-off command on several "
        "devices — execute_command already accepts multiple entity_ids. "
        "All members must share ONE domain (a group is per-domain), except that "
        "sensor/number/input_number combine into a numeric group; for a mixed "
        "request create one group per domain. Resolve names to real entity_ids "
        "with search_entities or find_entities_by_area first — unknown "
        "entity_ids are rejected."
    ),
    params=(
        ToolParam(
            name="name",
            type="string",
            description="Human-readable group name, e.g. 'Downstairs Lights'.",
            required=True,
        ),
        ToolParam(
            name="entities",
            type="array",
            description=(
                "Member entity_ids. Must all exist and share one domain "
                "(e.g. ['light.lamp', 'light.ceiling'])."
            ),
            required=True,
            items_type="string",
        ),
        ToolParam(
            name="requires_all_members",
            type="boolean",
            description=(
                "Light/switch/binary_sensor groups only: when true the group reads "
                "'on' only if EVERY member is on. Default false (on if any member is)."
            ),
        ),
        ToolParam(
            name="hide_members",
            type="boolean",
            description=(
                "Hide the individual member entities in the Home Assistant UI so only "
                "the group shows. Default false — only set it if the user asks."
            ),
        ),
        ToolParam(
            name="statistic",
            type="string",
            description=(
                "ONLY for numeric groups whose members are sensor/number/input_number "
                "entities: how their values combine into one number. Omit entirely for "
                "light, switch, cover, lock, fan and every other type — those have no "
                "numeric state. Omit to use the mean. A group replacing several members "
                "in a threshold trigger needs max for 'any above' and min for 'any "
                "below': the mean crosses only when the average does, so one room "
                "spiking no longer fires."
            ),
            enum=_GROUP_STATISTICS,
        ),
    ),
    requires_admin=True,
)

TOOL_UPDATE_GROUP = ToolDef(
    name="update_group",
    description=(
        "Change which devices belong to an existing group, rename it, hide its "
        "members, or change how a sensor group combines them. Use "
        "this — not create_group — when the user wants to add or remove a device "
        "from a group they already have. Identify the group by entity_id "
        "(preferred), entry_id, or group_name. Use add_entities / "
        "remove_entities for a delta; use entities only to replace the whole "
        "member list. New members must match the group's existing domain. "
        "Every automation targeting the group picks the change up immediately, "
        "with no automation edit needed."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="The group's entity_id, e.g. 'light.evening_lights'.",
        ),
        ToolParam(
            name="entry_id",
            type="string",
            description="The group's config entry_id, as returned by list_groups.",
        ),
        ToolParam(
            name="group_name",
            type="string",
            description="The group's current name, if you have no id for it.",
        ),
        ToolParam(
            name="new_name",
            type="string",
            description="Rename the group to this.",
        ),
        ToolParam(
            name="add_entities",
            type="array",
            description="entity_ids to ADD to the current members.",
            items_type="string",
        ),
        ToolParam(
            name="remove_entities",
            type="array",
            description="entity_ids to REMOVE from the current members.",
            items_type="string",
        ),
        ToolParam(
            name="entities",
            type="array",
            description=(
                "Replace the ENTIRE member list with these entity_ids. Prefer "
                "add_entities/remove_entities unless the user restated the whole list."
            ),
            items_type="string",
        ),
        ToolParam(
            name="requires_all_members",
            type="boolean",
            description=(
                "Light/switch/binary_sensor groups only: require EVERY member to be on "
                "for the group to read 'on'."
            ),
        ),
        ToolParam(
            name="hide_members",
            type="boolean",
            description="Hide the members so only the group shows; false shows them again.",
        ),
        ToolParam(
            name="statistic",
            type="string",
            description=(
                "Sensor groups only: how the members are combined. A group standing in "
                "for its members in an 'any above' trigger needs max ('any below': min)."
            ),
            enum=_GROUP_STATISTICS,
        ),
    ),
    requires_admin=True,
)

TOOL_DELETE_GROUP = ToolDef(
    name="delete_group",
    description=(
        "Delete a group. The member devices are NOT affected — only the grouping "
        "is removed. Identify it by entity_id (preferred), entry_id, or "
        "group_name. Only helper groups can be deleted; YAML-defined group.* "
        "entities cannot. "
        "This does NOT delete immediately: it surfaces a confirmation card the "
        "user must tap to approve, so do not ask 'are you sure?' in prose — just "
        "call the tool and the card handles confirmation, including warning the "
        "user when automations still target the group."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="The group's entity_id, e.g. 'light.evening_lights'.",
        ),
        ToolParam(
            name="entry_id",
            type="string",
            description="The group's config entry_id, as returned by list_groups.",
        ),
        ToolParam(
            name="group_name",
            type="string",
            description="The group's name, if you have no id for it.",
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
)


# ── Registry management (areas, floors, entities, devices) ──────────────────
#
# Every tool below is ``large_context_only``. Two reasons, and the second is
# the load-bearing one: the low-context path in ``architect_chat`` sets
# ``tool_executor = None`` outright, so Selora AI Local never receives a tool
# schema at all — but ``_get_tools_for_provider`` is also reachable from the
# Assist conversation path, and a 1.7B model handed a registry-editing schema
# will call it. Config surgery is not something the on-device model should be
# offered; it has no way to confirm and no way to undo.

TOOL_LIST_AREAS = ToolDef(
    name="list_areas",
    description=(
        "List every area and floor in the home with how many entities and devices "
        "each holds. Use this before assigning something to an area, to check the "
        "area exists and to get its exact name."
    ),
    params=(
        ToolParam(
            name="include_entities",
            type="boolean",
            description="Include each area's entity_ids (capped per area). Off by default — counts only.",
        ),
    ),
    large_context_only=True,
)

TOOL_ASSIGN_AREA = ToolDef(
    name="assign_area",
    description=(
        "Put one or more entities and/or devices into an area. This is how you answer "
        "'assign the living room lights to the Living Room' or 'move the hallway sensor "
        "upstairs'. Resolve entity_ids with search_entities first. Prefer assigning the "
        "DEVICE when the user names a physical thing — its entities follow it."
    ),
    params=(
        ToolParam(
            name="area",
            type="string",
            description="Target area name or area_id. Must already exist — create it with create_area.",
            required=True,
        ),
        ToolParam(
            name="entity_ids",
            type="array",
            items_type="string",
            description="Entity ids to place in the area.",
        ),
        ToolParam(
            name="device_ids",
            type="array",
            items_type="string",
            description="Device ids to place in the area. Their entities move too.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_CREATE_AREA = ToolDef(
    name="create_area",
    description=(
        "Create a new area (room). If an area with that name already exists this "
        "reports it instead of creating a duplicate. Naming a floor that does not "
        "exist creates the floor too."
    ),
    params=(
        ToolParam(
            name="name",
            type="string",
            description="Area name as the user would say it, e.g. 'Living Room'.",
            required=True,
        ),
        ToolParam(
            name="floor",
            type="string",
            description="Floor name or floor_id, e.g. 'Upstairs'. Created if new.",
        ),
        ToolParam(name="icon", type="string", description="Optional mdi icon, e.g. 'mdi:sofa'."),
        ToolParam(
            name="aliases",
            type="array",
            items_type="string",
            description="Alternative names Assist should also recognise for this area.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_UPDATE_AREA = ToolDef(
    name="update_area",
    description=(
        "Rename an area, move it to a floor, or change its icon or aliases. "
        "Does not move entities — use assign_area for that."
    ),
    params=(
        ToolParam(
            name="area",
            type="string",
            description="The area to change, by name or area_id.",
            required=True,
        ),
        ToolParam(name="new_name", type="string", description="New name for the area."),
        ToolParam(
            name="floor", type="string", description="Floor name or floor_id. Created if new."
        ),
        ToolParam(name="icon", type="string", description="Optional mdi icon."),
        ToolParam(
            name="aliases",
            type="array",
            items_type="string",
            description=(
                "Replacement alias list for the area. Send an empty array to "
                "remove all aliases; omit the argument to leave them unchanged."
            ),
        ),
        ToolParam(
            name="temperature_sensor",
            type="string",
            description="Temperature sensor shown for the area (a sensor.* entity).",
        ),
        ToolParam(
            name="humidity_sensor",
            type="string",
            description="Humidity sensor shown for the area (a sensor.* entity).",
        ),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description=(
                "Settings to remove: 'icon', 'floor' (take the area off its floor), "
                "'temperature_sensor', 'humidity_sensor'."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_AREA = ToolDef(
    name="delete_area",
    description=(
        "Delete an area. Entities and devices in it are NOT deleted — they become "
        "unassigned — but automations targeting the area silently stop matching. "
        "The user gets a confirmation card showing what is affected."
    ),
    params=(
        ToolParam(
            name="area",
            type="string",
            description="The area to delete, by name or area_id.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_FLOORS = ToolDef(
    name="list_floors",
    description=(
        "Every floor of the home with the areas standing on it, ordered by level. "
        "Also names any areas that have no floor. Call this before create_floor so "
        "you do not add a second floor for a storey that already exists."
    ),
    params=(),
    large_context_only=True,
)

TOOL_CREATE_FLOOR = ToolDef(
    name="create_floor",
    description=(
        "Create a floor. A floor groups areas; it holds no entities itself. If one "
        "with the name already exists this reports it rather than making a second."
    ),
    params=(
        ToolParam(name="name", type="string", description="Floor name.", required=True),
        ToolParam(
            name="level",
            type="integer",
            description="Storey number — 0 ground, 1 first, -1 basement. Orders the list.",
        ),
        ToolParam(name="icon", type="string", description="mdi icon."),
        ToolParam(name="aliases", type="array", description="Alternative names for voice."),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_UPDATE_FLOOR = ToolDef(
    name="update_floor",
    description=(
        "Rename a floor or change its level, icon, or aliases. Areas on it keep "
        "their place — a rename does not move anything."
    ),
    params=(
        ToolParam(
            name="floor",
            type="string",
            description="The floor to change, by name or floor_id.",
            required=True,
        ),
        ToolParam(name="new_name", type="string", description="New name."),
        ToolParam(name="level", type="integer", description="New storey number."),
        ToolParam(name="icon", type="string", description="New mdi icon."),
        ToolParam(name="aliases", type="array", description="Replaces the alias list."),
        ToolParam(
            name="clear",
            type="array",
            description=(
                "Fields to REMOVE from the floor: 'icon' and/or 'level'. Use this "
                "rather than passing an empty string, which is read as 'not set'."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_FLOOR = ToolDef(
    name="delete_floor",
    description=(
        "Delete a floor. The areas on it are NOT deleted — they simply stop having "
        "a floor. The user gets a confirmation card naming them."
    ),
    params=(
        ToolParam(
            name="floor",
            type="string",
            description="The floor to delete, by name or floor_id.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_BLUEPRINTS = ToolDef(
    name="list_blueprints",
    description=(
        "Blueprints installed on this home — parameterised automation, script and "
        "template blueprints. Returns each one's domain, path and the names of the "
        "inputs it asks for. Only a blueprint whose domain is 'automation' can be "
        "turned into an automation: call get_blueprint for its input details, then "
        "create_automation with use_blueprint. A script or template blueprint is "
        "readable here but cannot be used that way."
    ),
    params=(
        ToolParam(
            name="domain",
            type="string",
            description="Limit to one kind. Omit for all.",
            enum=("automation", "script", "template"),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GET_BLUEPRINT = ToolDef(
    name="get_blueprint",
    description=(
        "One blueprint's inputs in full — name, description, selector and default "
        "for each, and whether it is required. Read this before create_automation "
        "(automation-domain blueprints only): use_blueprint.input must name inputs "
        "the blueprint declares, and the selector says what shape each value takes."
    ),
    params=(
        ToolParam(
            name="domain",
            type="string",
            description="automation, script, or template.",
            required=True,
            enum=("automation", "script", "template"),
        ),
        ToolParam(
            name="path",
            type="string",
            description="The blueprint path from list_blueprints.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_CATEGORIES = ToolDef(
    name="list_categories",
    description=(
        "Categories file automations, scripts, scenes and helpers into named lists "
        "on their Home Assistant pages. Returns them with how many entities each "
        "holds, plus the scopes already in use. Omit scope to see every scope."
    ),
    params=(
        ToolParam(
            name="scope",
            type="string",
            description="Limit to one list. Omit to see all of them.",
            enum=("automation", "script", "scene", "helper"),
        ),
    ),
    large_context_only=True,
)

TOOL_CREATE_CATEGORY = ToolDef(
    name="create_category",
    description=(
        "Create a category within one list, or change one: a name already taken "
        "there is that category — renamed with new_name, its icon set or removed "
        "with clear=['icon']; what is in it stays."
    ),
    params=(
        ToolParam(
            name="scope",
            type="string",
            description=(
                "Which list the category belongs to. A scope no Home Assistant page "
                "reads gives a category that exists but appears nowhere."
            ),
            required=True,
            enum=("automation", "script", "scene", "helper"),
        ),
        ToolParam(name="name", type="string", description="Category name.", required=True),
        ToolParam(name="icon", type="string", description="mdi icon."),
        ToolParam(name="new_name", type="string", description="Rename the existing one to this."),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description="Remove from the existing one: icon.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_ASSIGN_CATEGORY = ToolDef(
    name="assign_category",
    description=(
        "File entities under a category within one list, or omit category to take "
        "them out of it. An entity holds one category per list; other lists are "
        "left alone. Create the category first if it does not exist."
    ),
    params=(
        ToolParam(
            name="entity_ids",
            type="array",
            description="Entities to file.",
            required=True,
        ),
        ToolParam(
            name="scope",
            type="string",
            description=(
                "Which list the category belongs to. A scope no Home Assistant page "
                "reads gives a category that exists but appears nowhere."
            ),
            required=True,
            enum=("automation", "script", "scene", "helper"),
        ),
        ToolParam(
            name="category",
            type="string",
            description="Category name or id. Omit to remove them from their category.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_CATEGORY = ToolDef(
    name="delete_category",
    description=(
        "Delete a category. Entities filed under it are NOT deleted — they simply "
        "stop being categorised. The user gets a confirmation card."
    ),
    params=(
        ToolParam(
            name="scope",
            type="string",
            description=(
                "Which list the category belongs to. A scope no Home Assistant page "
                "reads gives a category that exists but appears nowhere."
            ),
            required=True,
            enum=("automation", "script", "scene", "helper"),
        ),
        ToolParam(
            name="category",
            type="string",
            description="The category to delete, by name or id.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_UPDATE_ENTITY = ToolDef(
    name="update_entity",
    description=(
        "Change one entity's registry settings: friendly name, Assist aliases, icon, "
        "whether it is hidden or disabled, and which voice assistants (Assist, Alexa, "
        "Google) can see it. Use new_name "
        "to rename what the user sees — that is what 'rename this to X' means. "
        "new_entity_id changes the underlying id and is refused when automations, "
        "scripts, scenes, or groups reference it."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="The entity to change.",
            required=True,
        ),
        ToolParam(name="new_name", type="string", description="New friendly (display) name."),
        ToolParam(
            name="aliases",
            type="array",
            items_type="string",
            description=(
                "Replacement alias list — alternative names Assist should recognise. "
                "Send an empty array to remove all aliases; omit it to leave them unchanged."
            ),
        ),
        ToolParam(name="icon", type="string", description="Optional mdi icon."),
        ToolParam(
            name="hidden",
            type="boolean",
            description="Hide the entity from dashboards and Assist without disabling it.",
        ),
        ToolParam(
            name="disabled",
            type="boolean",
            description="Disable the entity — it stops updating and leaves the state machine.",
        ),
        ToolParam(
            name="expose_to_assist",
            type="boolean",
            description="Whether Home Assistant's Assist voice agent can control this entity.",
        ),
        ToolParam(
            name="expose_to_alexa",
            type="boolean",
            description="Whether Alexa can see it (needs a linked Alexa skill).",
        ),
        ToolParam(
            name="expose_to_google",
            type="boolean",
            description="Whether Google Assistant can see it (needs Home Assistant Cloud).",
        ),
        ToolParam(
            name="new_entity_id",
            type="string",
            description="Rename the entity_id itself. Same domain only; refused if anything references it.",
        ),
        ToolParam(
            name="show_as",
            type="string",
            description=(
                "Show a cover, or a binary sensor within its kind, as another class: "
                "a door as a window, motion as occupancy."
            ),
        ),
        ToolParam(
            name="settings",
            type="object",
            description=(
                "Display settings, null resets one: sensor/number unit_of_measurement, "
                "sensor display_precision (0-6), weather *_unit, calendar color, "
                "device_tracker associated_zone."
            ),
        ),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description=(
                "Settings to reset: 'name' and 'icon' (back to the integration's), "
                "'area' (follow its device's again), 'show_as'."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_UPDATE_DEVICE = ToolDef(
    name="update_device",
    description=(
        "Rename a device, move it to an area, or disable it. Renaming a device does "
        "not rename its entities. Moving a device carries its entities with it, except "
        "any that were individually assigned elsewhere."
    ),
    params=(
        ToolParam(
            name="device",
            type="string",
            description="Device id, or the device's current name.",
            required=True,
        ),
        ToolParam(name="new_name", type="string", description="New name for the device."),
        ToolParam(name="area", type="string", description="Area name or area_id to move it to."),
        ToolParam(
            name="disabled",
            type="boolean",
            description="Disable the device and all its entities.",
        ),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description=(
                "Settings to reset: 'name' (back to the integration's), 'area' "
                "(none; its entities that follow it lose theirs)."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_SERVICES = ToolDef(
    name="list_services",
    description=(
        "List the services Home Assistant can call, and the fields each accepts. "
        "Pass a domain (e.g. 'light', 'vacuum', 'media_player') to get that domain's "
        "services with their fields — without one you get domain names only. Use this "
        "when you are unsure a service exists or what arguments it takes."
    ),
    params=(
        ToolParam(
            name="domain",
            type="string",
            description="Service domain to expand, e.g. 'climate'. Omit for the domain list.",
        ),
    ),
    large_context_only=True,
)


# ── Scripts, labels, helpers, diagnostics ───────────────────────────────────

TOOL_LIST_SCRIPTS = ToolDef(
    name="list_scripts",
    description=(
        "List the home's scripts — named, reusable action sequences with no trigger. "
        "Use this before writing an automation that repeats steps another script "
        "already performs, or when the user asks what scripts they have."
    ),
    large_context_only=True,
)

TOOL_GET_SCRIPT = ToolDef(
    name="get_script",
    description=(
        "Return one script's full configuration, including its action sequence. "
        "Call this before set_script when editing — set_script REPLACES the whole "
        "script, so you need the current sequence to preserve the parts being kept. "
        "The sequence is returned whole or not at all: if 'editable' is false the "
        "script is too large to return, and you must NOT replace it — say so and "
        "point the user at Settings → Automations & scenes → Scripts."
    ),
    params=(
        ToolParam(
            name="script",
            type="string",
            description="Script entity_id, object_id, or its exact name.",
            required=True,
        ),
    ),
    large_context_only=True,
)

TOOL_SET_SCRIPT = ToolDef(
    name="set_script",
    description=(
        "Create a script, or replace an existing one entirely. A script is the right "
        "answer when several automations need the same steps, or the user wants a "
        "button they can press ('Movie Night', 'Leaving the House'). The sequence uses "
        "the same action syntax as an automation's actions. This REPLACES the script's "
        "sequence — call get_script first when editing. Settings not passed are "
        "kept; remove one with `clear`. `fields` are the inputs callers pass (use "
        "them as {{ name }} in the sequence); changing them names the callers to check."
    ),
    params=(
        ToolParam(
            name="alias",
            type="string",
            description="The script's display name, e.g. 'Movie Night'.",
            required=True,
        ),
        ToolParam(
            name="sequence",
            type="array",
            items_type="object",
            description="Ordered list of action steps, same syntax as automation actions.",
            required=True,
        ),
        ToolParam(
            name="object_id",
            type="string",
            description="Existing script's object_id when editing. Omit to create; derived from alias.",
        ),
        ToolParam(name="description", type="string", description="What the script does."),
        ToolParam(
            name="mode",
            type="string",
            description="Run mode when re-triggered while already running.",
            enum=("single", "restart", "queued", "parallel"),
        ),
        ToolParam(name="icon", type="string", description="Optional mdi icon."),
        ToolParam(
            name="fields",
            type="object",
            description=(
                "Inputs, replacing the script's own: {name: {name, description, "
                "required, default, example, selector}}, e.g. {'minutes': "
                "{'required': true, 'selector': {'number': {'min': 1, 'max': 60}}}}."
            ),
        ),
        ToolParam(
            name="variables",
            type="object",
            description="Variables set at the start of every run (templates allowed).",
        ),
        ToolParam(
            name="max",
            type="integer",
            description="queued/parallel mode: most runs at once (default 10).",
        ),
        ToolParam(
            name="max_exceeded",
            type="string",
            description="Log level when max is exceeded, or 'silent'.",
        ),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description=(
                "Settings to REMOVE: description, icon, mode, fields, variables, max, max_exceeded."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_SCRIPT = ToolDef(
    name="delete_script",
    description=(
        "Delete a script. Automations and other scripts that call it will break, so "
        "the user gets a confirmation card naming what depends on it."
    ),
    params=(
        ToolParam(
            name="script",
            type="string",
            description="Script entity_id, object_id, or exact name.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_LABELS = ToolDef(
    name="list_labels",
    description=(
        "List the home's labels with how many entities, devices, and areas carry each. "
        "A label is a cross-cutting tag ('holiday', 'kids', 'battery-powered') that "
        "automations can target directly — the way to group things that span rooms "
        "and domains, where an area or a group helper cannot."
    ),
    large_context_only=True,
)

TOOL_CREATE_LABEL = ToolDef(
    name="create_label",
    description=(
        "Create a label, or change one: a name already taken is that label — "
        "renamed with new_name, its icon, colour or description set, or removed "
        "with clear; assignments are kept. You do not need to call this before "
        "assign_labels — that creates unknown labels itself."
    ),
    params=(
        ToolParam(name="name", type="string", description="Label name.", required=True),
        ToolParam(name="icon", type="string", description="Optional mdi icon."),
        ToolParam(name="color", type="string", description="Optional HA colour name, e.g. 'blue'."),
        ToolParam(name="description", type="string", description="Optional description."),
        ToolParam(name="new_name", type="string", description="Rename the existing label to this."),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description="Remove from the existing label: icon, color, description.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_ASSIGN_LABELS = ToolDef(
    name="assign_labels",
    description=(
        "Add and/or remove labels on entities, devices, and areas. Labels not yet in "
        "use are created. This applies deltas — labels already on the target that you "
        "do not name are left alone."
    ),
    params=(
        ToolParam(
            name="add_labels",
            type="array",
            items_type="string",
            description="Label names to add. Created if they do not exist.",
        ),
        ToolParam(
            name="remove_labels",
            type="array",
            items_type="string",
            description="Label names to remove.",
        ),
        ToolParam(
            name="entity_ids", type="array", items_type="string", description="Entities to label."
        ),
        ToolParam(
            name="device_ids", type="array", items_type="string", description="Devices to label."
        ),
        ToolParam(
            name="areas",
            type="array",
            items_type="string",
            description="Area names or area_ids to label.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_LABEL = ToolDef(
    name="delete_label",
    description=(
        "Delete a label. It is stripped from everything carrying it, and automations "
        "targeting it stop matching. The user gets a confirmation card."
    ),
    params=(
        ToolParam(
            name="label",
            type="string",
            description="Label name or label_id.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase — 'recreate it with the new schedule'. The turn ENDS at "
                "the card, so this is the only thing that brings you back; set it "
                "whenever the deletion is a step rather than the whole request. "
                "It is shown on the card, so the user approves the plan and not "
                "just the deletion. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_LIST_HELPERS = ToolDef(
    name="list_helpers",
    description=(
        "List the home's helper entities — input_boolean, input_number, timer, "
        "counter, schedule, zone, person, and the config-entry helpers. Use this to find an existing "
        "toggle or counter to wire an automation to — and check here before "
        "create_helper, so you reuse one that already does the job."
    ),
    params=(
        ToolParam(
            name="domain",
            type="string",
            description="Restrict to one helper domain, e.g. 'input_boolean'.",
        ),
    ),
    large_context_only=True,
)

# ``create_helper`` is ``panel_only`` in chat for the reason ``create_dashboard``
# is: a storage helper is proposed and the panel creates it after a tap. MCP
# creates it directly — see ``TOOL_CREATE_HELPER_DIRECT``.
TOOL_CREATE_HELPER = ToolDef(
    name="create_helper",
    description=(
        "Create any Home Assistant helper. Two kinds, one tool:\n"
        "- A storage helper — domain input_boolean (toggle), input_select "
        "(dropdown), input_number, input_text, input_datetime, input_button, "
        "counter, timer, schedule (weekly on/off time blocks), zone (a place "
        "people are tracked in: work, school), or person (someone tracked by "
        "device_trackers; linking a login is done in Settings → People) "
        "— with the flat parameters below. CALL IT rather than "
        "telling the user to make the helper in Settings: it returns a card with "
        "a Create button and the user's browser creates it, so do NOT say it "
        "exists until the result comes back, and say what is left in "
        "`remaining_intent` — you are brought back the moment it exists.\n"
        "- A config-entry helper — domain template (a template sensor, "
        "binary_sensor, switch, select, alarm_control_panel …), utility_meter, "
        "threshold, derivative, min_max and the other helper integrations. It is "
        "created immediately through Home Assistant's own setup flow, so you can "
        "use its entity_ids in this same reply. Call it first with just `domain` "
        "(and `type` when the integration offers several): it returns the "
        "choices or the form's fields. Then call again with `fields`; a setup "
        "with more steps returns the next one with a flow_id to pass back. A template "
        "alarm panel with no state template holds its own state; give it an "
        "action (a 0-second delay is enough) for each arming mode it should offer "
        "and for trigger.\n"
        "Call list_helpers first so you do not duplicate one the home already has."
    ),
    params=(
        ToolParam(
            name="domain",
            type="string",
            description=(
                "A storage helper domain (input_boolean, input_select, input_number, "
                "input_text, input_datetime, input_button, counter, timer, schedule, zone, person) "
                "or a helper "
                "integration (template, utility_meter, threshold, derivative, …)."
            ),
            required=True,
        ),
        ToolParam(
            name="type",
            type="string",
            description="Config-entry helpers: which kind, from the choices a first call returns.",
        ),
        ToolParam(
            name="fields",
            type="object",
            description="Config-entry helpers: the form's values, keyed by the field names a call without them returns.",
        ),
        ToolParam(
            name="flow_id",
            type="string",
            description=(
                "Config-entry helpers: the flow_id a previous call returned, to answer "
                "the next step of the same setup."
            ),
        ),
        ToolParam(name="name", type="string", description="Storage helpers: display name."),
        ToolParam(name="icon", type="string", description="mdi icon, e.g. 'mdi:shield-home'."),
        ToolParam(
            name="options",
            type="array",
            items_type="string",
            description="input_select only: the choices, at least one, no duplicates.",
        ),
        ToolParam(
            name="initial",
            type="string",
            description=(
                "Starting value: one of the options (input_select), on/off "
                "(input_boolean), a number (input_number, counter), text (input_text), "
                "or a date/time string (input_datetime)."
            ),
        ),
        ToolParam(
            name="min",
            type="number",
            description=(
                "input_number: lowest value. input_text: shortest length. counter: minimum."
            ),
        ),
        ToolParam(
            name="max",
            type="number",
            description=(
                "input_number: highest value. input_text: longest length. counter: maximum."
            ),
        ),
        ToolParam(name="step", type="number", description="input_number / counter: increment."),
        ToolParam(
            name="mode",
            type="string",
            description="input_number: 'slider' or 'box'. input_text: 'text' or 'password'.",
        ),
        ToolParam(
            name="unit_of_measurement",
            type="string",
            description="input_number / input_text: unit shown beside the value.",
        ),
        ToolParam(name="pattern", type="string", description="input_text: regex to accept."),
        ToolParam(name="has_date", type="boolean", description="input_datetime: holds a date."),
        ToolParam(name="has_time", type="boolean", description="input_datetime: holds a time."),
        ToolParam(name="duration", type="string", description="timer: default 'HH:MM:SS'."),
        ToolParam(
            name="restore",
            type="boolean",
            description="counter / timer: keep the value across restarts.",
        ),
        ToolParam(name="latitude", type="number", description="zone: centre latitude."),
        ToolParam(name="longitude", type="number", description="zone: centre longitude."),
        ToolParam(
            name="radius", type="number", description="zone: radius in meters (default 100)."
        ),
        ToolParam(
            name="passive",
            type="boolean",
            description="zone: only for automations — nobody is shown as in it.",
        ),
        ToolParam(
            name="device_trackers",
            type="array",
            items_type="string",
            description="person: the device_tracker entities that say where they are.",
        ),
        ToolParam(
            name="schedule",
            type="object",
            description=(
                "schedule: the weekly blocks when it is on, by day — {'monday': "
                "[{'from': '07:00:00', 'to': '09:00:00'}], 'saturday': []}. On an "
                "update, days left out are kept and [] empties one."
            ),
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user taps Create, in one short "
                "phrase — 'build the arm/disarm automations around it'. The turn ends "
                "at the card, and this is what brings you back once the helper "
                "exists. Leave it out when the helper IS the whole request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
    panel_only=True,
)

# The same tool where no panel can show a Create button — MCP — and both kinds
# are created on the spot. Its description says so; its parameters are the
# chat tool's own, minus the resumption trigger, so the two cannot drift.
TOOL_CREATE_HELPER_DIRECT = ToolDef(
    name="create_helper",
    description=(
        "Create any Home Assistant helper, immediately — no YAML, no restart. Two "
        "kinds, one tool:\n"
        "- A storage helper — domain input_boolean (toggle), input_select "
        "(dropdown), input_number, input_text, input_datetime, input_button, "
        "counter, timer, schedule (weekly on/off time blocks), zone (a place "
        "people are tracked in: work, school), or person (someone tracked by "
        "device_trackers; linking a login is done in Settings → People) "
        "— with the flat parameters below. The result gives its "
        "entity_id.\n"
        "- A config-entry helper — domain template (a template sensor, "
        "binary_sensor, switch, select, alarm_control_panel …), utility_meter, "
        "threshold, derivative, min_max and the other helper integrations — "
        "through Home Assistant's own setup flow. Call it first with just "
        "`domain` (and `type` when the integration offers several): it returns "
        "the choices or the form's fields. Then call again with `fields`; a setup "
        "with more steps returns the next one with a flow_id to pass back. A "
        "template alarm panel with no state template holds its own state; give it "
        "an action (a 0-second delay is enough) for each arming mode it should "
        "offer and for trigger.\n"
        "Call list_helpers first so you do not duplicate one the home already has."
    ),
    params=tuple(p for p in TOOL_CREATE_HELPER.params if p.name != "remaining_intent"),
    requires_admin=True,
    large_context_only=True,
)

_HELPER_SETTING_PARAMS = tuple(
    p
    for p in TOOL_CREATE_HELPER.params
    if p.name not in ("domain", "type", "fields", "flow_id", "remaining_intent")
)

TOOL_UPDATE_HELPER = ToolDef(
    name="update_helper",
    description=(
        "Change a helper created in the Home Assistant UI — input_boolean, "
        "input_select, input_number, input_text, input_datetime, input_button, "
        "counter, timer, schedule, zone or person: its name, icon, a dropdown's "
        "options, a number's range, a timer's duration, a zone's place and radius, a "
        "person's device_trackers and so on. Pass only what changes; every other setting "
        "is kept. Takes effect immediately. Template and other integration-backed "
        "helpers are changed in Settings. Call list_helpers for the entity_id."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="The helper's entity_id, e.g. 'input_select.house_mode'.",
            required=True,
        ),
        *_HELPER_SETTING_PARAMS,
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description=(
                "Optional settings to REMOVE, e.g. ['icon']. Use this rather than "
                "passing an empty string, which is read as 'not set'."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_DELETE_HELPER = ToolDef(
    name="delete_helper",
    description=(
        "Delete a helper created in the Home Assistant UI — input_boolean, "
        "input_select, input_number, input_text, input_datetime, input_button, "
        "counter, timer, schedule, zone or person. Automations, scripts and dashboard cards using it stop "
        "working, and the confirmation card names how many do. The user gets a "
        "confirmation card. Call list_helpers for the entity_id."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="The helper's entity_id, e.g. 'input_boolean.guest_mode'.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase. The turn ends at the card, so this is the only thing "
                "that brings you back. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GET_LOGS = ToolDef(
    name="get_logs",
    description=(
        "Return recent errors and warnings from Home Assistant's system log, "
        "deduplicated with a repeat count. Use this when the user reports something "
        "broken, an integration is misbehaving, or a device went unavailable."
    ),
    params=(
        ToolParam(
            name="level",
            type="string",
            description="Only entries at this level.",
            enum=("CRITICAL", "ERROR", "WARNING"),
        ),
        ToolParam(
            name="contains",
            type="string",
            description="Only entries whose message or logger name contains this text.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_CHECK_SYSTEM = ToolDef(
    name="check_system",
    description=(
        "What in the home needs attention, in one call: integrations not working "
        "(with why), open repairs (title, description, whether it has a fix), updates "
        "waiting, whether automatic backups are working, and Zigbee / Z-Wave / Matter "
        "devices offline. Call it when the user "
        "asks if anything is wrong, why something stopped working, or what needs "
        "updating — before get_logs."
    ),
    params=(),
    requires_admin=True,
    large_context_only=True,
)

TOOL_RELOAD_INTEGRATION = ToolDef(
    name="reload_integration",
    description=(
        "Reload an integration — the usual fix for one stuck in setup_retry or showing "
        "stale devices — and return the state it came back in. The entry_id comes from "
        "check_system. Selora AI does not reload itself."
    ),
    params=(
        ToolParam(
            name="entry_id",
            type="string",
            description="The integration's entry_id.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

_REPAIR_PARAMS = (
    ToolParam(name="domain", type="string", description="From check_system.", required=True),
    ToolParam(name="issue_id", type="string", description="From check_system.", required=True),
)

TOOL_FIX_REPAIR = ToolDef(
    name="fix_repair",
    description=(
        "Run a fixable repair's own fix (one check_system lists as fixable). The user "
        "gets a confirmation card describing the fix; nothing changes until they "
        "confirm. A fix that asks for choices is done in Settings → Repairs instead."
    ),
    params=(
        *_REPAIR_PARAMS,
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short phrase. "
                "Leave it out when the fix IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_IGNORE_REPAIR = ToolDef(
    name="ignore_repair",
    description=(
        "Ignore a repair, as the Repairs page's Ignore does — or show it again with "
        "ignore=false. Takes effect immediately."
    ),
    params=(
        *_REPAIR_PARAMS,
        ToolParam(name="ignore", type="boolean", description="false shows it again."),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_REMOVE_FROM_HOME = ToolDef(
    name="remove_from_home",
    description=(
        "Remove a device, an entity, an integration, a blueprint or a camera from "
        "Frigate for good. The user "
        "gets a confirmation card naming what goes and what uses it; nothing is "
        "removed until they confirm. A device's integration has to agree, and an "
        "entity only goes once its integration no longer provides it — disable one "
        "still provided with update_entity instead. A blueprint in use is refused."
    ),
    params=(
        ToolParam(
            name="kind",
            type="string",
            description="What to remove.",
            enum=("device", "entity", "integration", "blueprint", "frigate_camera"),
            required=True,
        ),
        ToolParam(
            name="id",
            type="string",
            description=(
                "device_id, entity_id, the integration's entry_id (from check_system), "
                "the blueprint's path (from list_blueprints), or for a Frigate camera its "
                "name or its camera.* entity (a Frigate camera's entity or device is "
                "removed from Frigate whatever the kind)."
            ),
            required=True,
        ),
        ToolParam(
            name="domain",
            type="string",
            description="Blueprints only: automation, script or template.",
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short phrase. "
                "Leave it out when removing IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_INSTALL_UPDATE = ToolDef(
    name="install_update",
    description=(
        "Install an update check_system lists (Home Assistant itself, an app, a HACS "
        "repository, device firmware). The user gets a confirmation card naming the "
        "versions, whether a backup is made first, and whether Home Assistant "
        "restarts; nothing is installed until they confirm. One call per update."
    ),
    params=(
        ToolParam(
            name="entity_id",
            type="string",
            description="The update.* entity, from check_system.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short phrase. "
                "Leave it out when installing IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_FIND_CAMERA_EVENTS = ToolDef(
    name="find_camera_events",
    description=(
        "What Frigate's cameras saw: the people, cars, animals and other objects "
        "it tracked, newest first, with camera, zones, local start time and "
        "duration, and a name when it recognised a face or plate (sub_label). "
        "'Was anyone at the door this afternoon?', 'when did the car leave?', "
        "'when did the bus pass?', 'how many people came by yesterday?' (total, "
        "by_object, by_camera count the whole range). The answer to anything a "
        "camera saw or did not see, and when: not the history of Frigate's count "
        "or occupancy sensors, which hold neither times of objects nor what a "
        "camera is not looking for. The user sees each event's snapshot on a card under "
        "your reply, so describe what happened, with no links and no device tiles. "
        "When your answer keeps only some of the listed events (what someone "
        "wore, a colour: what a description says and a label cannot), pick "
        "those with show_camera_events; after a query the card shows none until "
        "you do, so give query only for such a description. "
        "Opening one there offers Frigate's own pages, the event and the camera's "
        "Zones: for a parked car or other detections to ignore, point the user to "
        "Zones. "
        "An empty events list means nothing was tracked, not that nobody was there; "
        "watching says what each camera looks for, and not_recorded what it "
        "could not have seen: say so rather than 'nothing found'."
    ),
    params=(
        ToolParam(
            name="cameras",
            type="array",
            items_type="string",
            description="Frigate camera names, their names, or camera entities; default all.",
        ),
        ToolParam(
            name="objects",
            type="array",
            items_type="string",
            description="Frigate labels: person, car, dog, cat, bird, package…; default all.",
        ),
        ToolParam(name="zones", type="array", items_type="string", description="Frigate zones."),
        ToolParam(
            name="names",
            type="array",
            items_type="string",
            description="Only events Frigate recognised as these faces or plates.",
        ),
        ToolParam(
            name="hours",
            type="number",
            description="Hours back from now, when no start is given (default 24).",
        ),
        ToolParam(
            name="start",
            type="string",
            description="ISO date or datetime; local time if no offset. Up to 31 days.",
        ),
        ToolParam(name="end", type="string", description="ISO date or datetime; default now."),
        ToolParam(
            name="query",
            type="string",
            description=(
                "Describe what to find ('a delivery van', 'someone in a red coat'); "
                "needs Frigate's semantic search. Also give objects when it names "
                "one ('white car': car): without semantic search the other filters "
                "still apply."
            ),
        ),
        ToolParam(name="limit", type="integer", description="Events listed (default 10, max 25)."),
    ),
    requires_admin=True,
    large_context_only=True,
)

# The card under the reply draws what find_camera_events listed. Only the
# model, reading the descriptions, knows which of them answer the question, so
# a search by description draws only the events it names here.
TOOL_SHOW_CAMERA_EVENTS = ToolDef(
    name="show_camera_events",
    description=(
        "The events from find_camera_events that answer the user, for the card "
        "under your reply: only ids whose description or label you checked says "
        "what was asked. A label answers on its own ('anyone at the door?': "
        "every person is confirmed, described or not); a description is needed "
        "only for what a label cannot say (a backpack, a colour). The rest stay "
        "folded as not confirmed, for the user to open. Empty ids when none is "
        "confirmed. Call it with your answer. The card shows each event's snapshot "
        "with its camera and time, so never list the events or their times: answer "
        "in a sentence or two (what was seen, how often, the latest when asked when)."
    ),
    params=(
        ToolParam(
            name="ids",
            type="array",
            items_type="string",
            description="Event ids from find_camera_events.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
    # Nothing but the panel's card reads it.
    panel_only=True,
)

TOOL_GET_FRIGATE_STATUS = ToolDef(
    name="get_frigate_status",
    description=(
        "Frigate's cameras and how each is set up: whether it detects and records, "
        "what it looks for, how long recordings are kept, its zones, where its video "
        "comes from (no logins) and its live frame rates; plus Frigate's version, "
        "detectors, the labels its model can detect, optional features (semantic "
        "search, GenAI descriptions, faces, plates) and storage. 'Which cameras does "
        "Frigate have?', 'is the garage camera recording?', 'what can Frigate "
        "detect?'. Not what a camera saw: that is find_camera_events."
    ),
    params=(
        ToolParam(
            name="camera",
            type="string",
            description="Only this camera: its Frigate name, friendly name or camera entity.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_ADD_CAMERAS_TO_FRIGATE = ToolDef(
    name="add_cameras_to_frigate",
    description=(
        "Add cameras to Frigate, the video recorder that detects people and objects: "
        "cameras Home Assistant has, and cameras on the network it does not (those "
        "go straight to Frigate, which brings them into Home Assistant). Without "
        "entity_ids or hosts, every camera Frigate does not have yet. Not for a "
        "camera already in Frigate: its recording, detection and snapshots are "
        "switches on its device, changed with execute_command, what it looks "
        "for is set_camera_objects, and a new address is move_frigate_camera. "
        "The user gets a card "
        "naming each camera, what it tracks and records, and that Frigate restarts; "
        "a network camera's login is typed into the card, so never ask for a "
        "password in chat. Call again with other arguments to change the card. "
        "A skipped camera's how_to_fix is what the user can change: tell them."
    ),
    params=(
        ToolParam(
            name="entity_ids",
            type="array",
            items_type="string",
            description="Only these camera.* entities.",
        ),
        ToolParam(
            name="hosts",
            type="array",
            items_type="string",
            description=(
                "Only the cameras at these network addresses (IP or hostname), with "
                "the port as host:port when the user gave one."
            ),
        ),
        ToolParam(
            name="stream_urls",
            type="array",
            items_type="string",
            description=(
                "Stream addresses the user gave (rtsp://, rtsps://), for a camera without "
                "ONVIF: the main stream first, then a substream if they gave one. Never "
                "include a password."
            ),
        ),
        ToolParam(
            name="name",
            type="string",
            description="What the user calls the one camera they named by address or stream.",
        ),
        ToolParam(
            name="objects",
            type="array",
            items_type="string",
            description="Objects to detect, as Frigate labels (person, car, dog, cat). Default person.",
        ),
        ToolParam(
            name="record",
            type="boolean",
            description="Keep recordings of what is detected. Default true.",
        ),
        ToolParam(
            name="record_days",
            type="integer",
            description="Days to keep those recordings. Default: Frigate's.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_MOVE_FRIGATE_CAMERA = ToolDef(
    name="move_frigate_camera",
    description=(
        "Point a camera already in Frigate at its new network address, when the "
        "router gave it another IP: 'the Wyze is at 192.168.2.205 now'. It keeps "
        "the camera's name, history, entities and login; never add it to Frigate "
        "again instead. The user gets a card naming the camera, the old and new "
        "address, and that Frigate restarts. Never ask for or pass a password."
    ),
    params=(
        ToolParam(
            name="camera",
            type="string",
            description="The Frigate camera: its name, its friendly name, or its camera entity.",
            required=True,
        ),
        ToolParam(
            name="host",
            type="string",
            description="Its new IP address or hostname.",
            required=True,
        ),
        ToolParam(
            name="port",
            type="integer",
            description="Only when the stream's port changed too.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_FIX_FRIGATE_CAMERA = ToolDef(
    name="fix_frigate_camera",
    description=(
        "Fix how Frigate analyses a camera that costs the hub too much: detection "
        "reading the camera's main stream (it moves to the camera's substream) or "
        "running above 720p (it is scaled down). Use it when the user asks to fix a "
        "camera that is slow, drops frames, or that Health or a suggestion flagged. "
        "The user gets a card naming the change and that Frigate restarts. "
        "how_to_fix is what only the user can change (the camera's own settings, a "
        "motion mask, its network): tell them."
    ),
    params=(
        ToolParam(
            name="camera",
            type="string",
            description="The Frigate camera: its name, its friendly name, or its camera entity.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_SET_CAMERA_OBJECTS = ToolDef(
    name="set_camera_objects",
    description=(
        "Change what a camera already in Frigate looks for (person, car, dog, cat, "
        "package…): 'detect cars on the driveway camera'. Frigate records events only "
        "for these. Not the camera's Detect switch, which turns all detection on or "
        "off and chooses no object. 'Look for cars' adds (add): use objects only when "
        "the user gives the whole list or says 'only'. The user gets a card naming the "
        "camera, what it starts and stops looking for, and that Frigate restarts; "
        "nothing changes until they confirm."
    ),
    params=(
        ToolParam(
            name="camera",
            type="string",
            description="The Frigate camera: its name, its friendly name, or its camera entity.",
            required=True,
        ),
        ToolParam(
            name="add",
            type="array",
            items_type="string",
            description="Frigate labels to look for as well.",
        ),
        ToolParam(
            name="remove",
            type="array",
            items_type="string",
            description="Frigate labels to stop looking for.",
        ),
        ToolParam(
            name="objects",
            type="array",
            items_type="string",
            description=(
                "The whole list instead, replacing what it looks for now: anything not "
                "in it is no longer looked for. Only when the user gave the whole list."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_SET_CAMERA_SNAPSHOTS = ToolDef(
    name="set_camera_snapshots",
    description=(
        "Turn on or off a Frigate camera's snapshots (the still it keeps of each "
        "person, car or animal it tracks), and how long they are kept. Its "
        "Snapshots switch cannot turn them on when they are off in its "
        "configuration; this can. The user gets a card, and Frigate restarts."
    ),
    params=(
        ToolParam(
            name="camera",
            type="string",
            description="The Frigate camera: its name, its friendly name, or its camera entity.",
            required=True,
        ),
        ToolParam(
            name="enabled",
            type="boolean",
            description="The user's answer.",
            required=True,
        ),
        ToolParam(
            name="retain_days",
            type="integer",
            description="Days to keep them, only when the user gave a number.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GET_CAMERA_DESCRIPTIONS = ToolDef(
    name="get_camera_descriptions",
    description=(
        "Which Frigate cameras Selora AI describes (written descriptions of the "
        "people and vehicles they see, searchable later), which were never asked "
        "about, each camera's zones, area and share of events, and the budget: "
        "the rules, and when known how many objects are left today and why "
        "descriptions are paused. Call it before asking which cameras to describe, "
        "and for 'how much of my camera budget is left?' or 'why wasn't that car "
        "described?'. Follow its how_to_ask."
    ),
    params=(),
    requires_admin=True,
    large_context_only=True,
)

TOOL_SET_CAMERA_DESCRIPTIONS = ToolDef(
    name="set_camera_descriptions",
    description=(
        "Record the user's answer for one Frigate camera: describe true only when "
        "they said yes, never from your own guess; false when they said no. A no "
        "to a camera that was off is saved at once; turning one on or off gets a "
        "card naming the camera, and Frigate restarts."
    ),
    params=(
        ToolParam(
            name="camera",
            type="string",
            description="The Frigate camera: its name, its friendly name, or its camera entity.",
            required=True,
        ),
        ToolParam(
            name="describe",
            type="boolean",
            description="The user's answer.",
            required=True,
        ),
        ToolParam(
            name="zones",
            type="array",
            items_type="string",
            description="Describe only objects entering these zones, the ones the user chose.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GET_FACE_RECOGNITION = ToolDef(
    name="get_face_recognition",
    description=(
        "Whether Frigate recognizes the faces of people the household knows, who "
        "is in its Face Library and with how many photos, and what setting it up "
        "takes. Call it for 'who's at the door?' set-up questions, before offering "
        "to turn it on, and when someone asks how to add a person."
    ),
    params=(),
    requires_admin=True,
    large_context_only=True,
)

TOOL_SET_FACE_RECOGNITION = ToolDef(
    name="set_face_recognition",
    description=(
        "Turn Frigate's face recognition on or off, only when the user said so. "
        "The user gets a card, and Frigate restarts. People are then added on a "
        "card under the reply, never with photos in chat."
    ),
    params=(
        ToolParam(
            name="enabled",
            type="boolean",
            description="The user's answer.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GET_AUTOMATION_TRACES = ToolDef(
    name="get_automation_traces",
    description=(
        "Return the most recent runs of one automation or script: what triggered "
        "it, and the step each run stopped at — that step's configuration and its "
        "result (a condition that returned false, an action that errored). This is "
        "how to answer 'why didn't my automation run?' or 'why did my script stop?' "
        "— do not guess from the YAML when a trace exists."
    ),
    params=(
        ToolParam(
            name="automation",
            type="string",
            description="Automation or script entity_id, or its exact name.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)


# A name is a claim, not a behaviour. An automation called "Goodnight Scene" is
# not the Goodnight scene, and either one's name or description can disagree
# with what it does. Each description names the question it answers so the
# model reaches for the read instead of reasoning from names.
TOOL_GET_AUTOMATION = ToolDef(
    name="get_automation",
    description=(
        "Return one automation's full configuration — triggers, conditions, actions, "
        "description — and when it last triggered. Read it before saying what an "
        "automation does or why it stopped: its name and description are labels "
        "and can be wrong. An automation is only ever an automation.* entity; a "
        "scene or script with a similar name is a different thing."
    ),
    params=(
        ToolParam(
            name="automation",
            type="string",
            description="Automation entity_id or its exact name.",
            required=True,
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GET_SCENE = ToolDef(
    name="get_scene",
    description=(
        "Return the entities a scene sets and the state it sets each one to. A scene "
        "changes ONLY those entities, so this answers 'why didn't my scene turn X "
        "off?'. A scene is only ever a scene.* entity — an automation or script "
        "named after it is a different thing."
    ),
    params=(
        ToolParam(
            name="scene",
            type="string",
            description="Scene entity_id or its exact name.",
            required=True,
        ),
    ),
    large_context_only=True,
)

TOOL_FIND_REFERENCES = ToolDef(
    name="find_references",
    description=(
        "List the automations, scripts and scenes that use an entity or a device — "
        "as a trigger, condition, target or member. Answers 'what does this button "
        "do?', 'what turns this light off?' and 'what breaks if I remove this?'. "
        "For a button or remote, pass its device_id or one of its entities; the "
        "device's own triggers are included."
    ),
    params=(
        ToolParam(
            name="target",
            type="string",
            description="An entity_id, or a device_id from search_entities / list_devices.",
            required=True,
        ),
    ),
    large_context_only=True,
)

# ── Dashboards ──────────────────────────────────────────────────────────────
#
# ``create_dashboard`` is ``panel_only`` in chat: it proposes, and the panel
# creates the dashboard under the user's own credentials after a tap. MCP
# derives the same tool but creates on the spot, through the collection
# ``dashboard_manager._dashboards_collection`` recovers in-process; a chat turn
# without a panel (Assist, MCP ``selora_chat``) is offered neither.
#
# Which means ``add_dashboard_view`` must NOT describe itself as the way to get
# a new dashboard, in either direction. Claiming to be the substitute had a
# request for a dashboard answered by appending a page to an unrelated one;
# denying that a dashboard can be created at all does the same thing, because
# the denial contradicts the tool sitting next to it and the model routes
# around both by adding the page anyway. It says what it does, and points at
# ``create_dashboard`` for the rest.
#
# The guard has to be about WHICH dashboard, not about whether a dashboard was
# asked for. A newly created dashboard has no pages, so giving it its first one
# is this tool's job — and the resumed turn that does it is replaying a request
# that opens "create a new X dashboard", which a guard phrased around the ASK
# matches perfectly. It matched: told to move two cards onto a dashboard it had
# just made, the model read the guard as forbidding the view, found
# ``create_dashboard`` already done, and asked the user to make the page by hand.


TOOL_GET_DASHBOARD = ToolDef(
    name="get_dashboard",
    description=(
        "Read a dashboard: its views (pages) with card counts, and — when you name "
        "a view — the cards on it. ALWAYS call this before adding, moving, or "
        "changing a card: it is the only way to learn which views exist and what is "
        "already there, and every edit tool addresses cards by the index this "
        "returns. Each card summary names the entity domains that card shows, so you "
        "can pick out the media or lighting cards from this one call — do not fetch "
        "cards one by one to find out what they are. On a small view each card also "
        "comes with its full 'config': edit from that directly. Also the tool for answering "
        "questions about a user's dashboard or advising on how to organise it. "
        "Works on YAML dashboards too (read-only)."
    ),
    params=(
        ToolParam(
            name="dashboard_target",
            type="string",
            description=(
                "url_path from list_dashboards. Omit for the default dashboard. A "
                "dashboard the user names ('my Pool dashboard') is usually its own "
                "dashboard, not a view of the default one."
            ),
        ),
        ToolParam(
            name="view",
            type="string",
            description=(
                "A view index ('0'), path, or title. Omit to get the view list without cards."
            ),
        ),
    ),
    large_context_only=True,
)

TOOL_GET_DASHBOARD_CARD = ToolDef(
    name="get_dashboard_card",
    description=(
        "Return one card's complete configuration plus its fingerprint. Call this "
        "before update_dashboard_card — that tool REPLACES a card outright, so you "
        "need the current config to keep the parts you are not changing. It is NOT "
        "needed to move or remove a card: those address it by the index "
        "get_dashboard already gave you, nor when get_dashboard returned the card's "
        "'config'. For several cards, request them all in ONE response."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="view", type="string", description="View index, path, or title.", required=True
        ),
        ToolParam(
            name="card_index",
            type="integer",
            description="The card's index, from get_dashboard.",
            required=True,
        ),
    ),
    large_context_only=True,
)

TOOL_CREATE_DASHBOARD = ToolDef(
    name="create_dashboard",
    description=(
        "Create a whole new dashboard, with its own sidebar entry. THIS is the "
        "tool for 'create a dashboard' / 'make me a new dashboard' — do not add a "
        "page to an existing dashboard instead, which is not what was asked for "
        "and leaves the user hunting for it. CALL IT when asked for a dashboard: "
        "calling it IS how the user is asked, because the Create button rides on "
        "the card it returns. Do NOT describe the dashboard you would make and "
        "wait to be told to go ahead — that promises a card the user never gets "
        "and creates nothing. The create happens in their browser under their own "
        "account, so do NOT say the dashboard exists until the result comes back, "
        "and do not call add_dashboard_view or insert_dashboard_card for it in this "
        "reply — it does not exist yet. Say what still has to go on it in "
        "`remaining_intent` and you will be brought back to do it the moment it "
        "does. When you are brought back it DOES exist and it has no pages, so "
        "the first thing to do then is add_dashboard_view — build the dashboard "
        "out yourself, never ask the user to add the page. This tool "
        "is only ever offered where the panel is connected, so if you can see it "
        "the user is in the panel and the card will reach them — never tell them "
        "to open the panel, or to go to Settings, and never doubt that this works. "
        "Use add_dashboard_view for a page on a dashboard that already exists."
    ),
    params=(
        ToolParam(name="title", type="string", description="Dashboard title.", required=True),
        ToolParam(
            name="url_path",
            type="string",
            description="URL slug. Derived from the title when omitted.",
        ),
        ToolParam(name="icon", type="string", description="mdi icon for the sidebar."),
        ToolParam(
            name="require_admin",
            type="boolean",
            description="Hide it from non-admin users. Default false.",
        ),
        ToolParam(
            name="show_in_sidebar",
            type="boolean",
            description="Show it in the sidebar. Default true.",
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user taps Create, in one short "
                "phrase — 'add the Office lights, climate and sensors'. Setting it "
                "is what makes the rest of the request happen: the turn ends at the "
                "card, and this is the only thing that brings you back once the "
                "dashboard exists. Leave it out when creating the dashboard IS the "
                "whole request. It is shown on the card, so the user approves the "
                "plan and not just the first step."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
    panel_only=True,
)

TOOL_DELETE_DASHBOARD = ToolDef(
    name="delete_dashboard",
    description=(
        "Delete a whole dashboard and everything on it. The user is shown a "
        "confirmation card naming how many views and cards go with it, and it "
        "happens in their browser under their own account — so do NOT say it is "
        "gone until the result comes back, and do not ask 'are you sure?' in "
        "prose, the card is the asking. The default dashboard cannot be deleted "
        "and a YAML dashboard has to be removed from configuration.yaml. To "
        "remove one PAGE rather than the whole dashboard, use "
        "remove_dashboard_view."
    ),
    params=(
        ToolParam(
            name="dashboard_target",
            type="string",
            description="url_path from list_dashboards.",
            required=True,
        ),
        ToolParam(
            name="remaining_intent",
            type="string",
            description=(
                "What you still have to do AFTER the user confirms, in one short "
                "phrase. The turn ends at the card, so this is the only thing "
                "that brings you back. Leave it out when deleting IS the request."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
    panel_only=True,
)

TOOL_UPDATE_DASHBOARD = ToolDef(
    name="update_dashboard",
    description=(
        "Change a whole dashboard's settings: its title (the name in the sidebar), "
        "its sidebar icon, whether it shows in the sidebar, and whether it is "
        "admin-only. Takes effect immediately; every setting can be changed back. "
        "Its URL cannot be changed. To rename a PAGE on a dashboard, use "
        "update_dashboard_view."
    ),
    params=(
        ToolParam(
            name="dashboard_target",
            type="string",
            description="url_path from list_dashboards. Omit for the default dashboard.",
        ),
        ToolParam(name="title", type="string", description="New dashboard title."),
        ToolParam(name="icon", type="string", description="New mdi icon for the sidebar."),
        ToolParam(
            name="show_in_sidebar",
            type="boolean",
            description="Whether it appears in the sidebar.",
        ),
        ToolParam(
            name="require_admin",
            type="boolean",
            description="Whether only administrators can see it.",
        ),
        ToolParam(
            name="clear",
            type="array",
            items_type="string",
            description=(
                "Settings to REMOVE: only 'icon'. Use this rather than passing an "
                "empty string, which is read as 'not set'."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_ADD_DASHBOARD_VIEW = ToolDef(
    name="add_dashboard_view",
    description=(
        "Add a view (a PAGE) to a dashboard that already exists. A page is not a "
        "dashboard: do not add one to some OTHER dashboard when the user asked "
        "for a dashboard of their own — that is create_dashboard, and they will "
        "not find the page where they expect. But a dashboard that was just "
        "created has no pages at all, so giving it its first one is exactly this "
        "tool's job — CALL IT rather than asking the user to add a page "
        "themselves. Always name which dashboard you added the page to and give "
        "the url from the result, or they will go looking in the wrong place. "
        "PASS `cards` when you already know what goes on the page — a page and "
        "its contents are one request, and building them in one call is "
        "all-or-nothing: an entity that does not resolve refuses the whole "
        "thing, instead of leaving an empty page behind for the user to "
        "delete. Resolve the entity_ids first (search_entities), then create "
        "the page complete. Without `cards` the view is EMPTY and shows "
        "nothing until insert_dashboard_card or move_dashboard_card puts "
        "something on it."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="title",
            type="string",
            description="The page title shown in the tab bar.",
            required=True,
        ),
        ToolParam(name="path", type="string", description="URL slug for the view, e.g. 'garage'."),
        ToolParam(name="icon", type="string", description="Optional mdi icon for the tab."),
        ToolParam(
            name="layout",
            type="string",
            description=(
                "masonry (default), sections, panel (ONE card fills the whole page, "
                "full width — for a full-screen page, put the tiles in one 'grid' "
                "card) or sidebar."
            ),
            enum=("masonry", "sections", "panel", "sidebar"),
        ),
        ToolParam(
            name="sections",
            type="boolean",
            description="Same as layout='sections'.",
        ),
        ToolParam(
            name="cards",
            type="array",
            description=(
                "Lovelace card objects to create the page WITH, in order (e.g. "
                "[{'type': 'picture-entity', 'entity': 'camera.front_gate', "
                "'camera_view': 'live'}]). "
                "Every card is validated before anything is written, so one "
                "bad entity_id or card type refuses the view rather than "
                "leaving an empty page. Omit for an empty page."
            ),
            items_type="object",
        ),
        ToolParam(
            name="options",
            type="object",
            description=(
                "Page options: theme (installed theme name), background (CSS "
                "background or {image, opacity, size}), subview (bool) + back_path, "
                "visible (true/false or user names), badges (entity ids or badge "
                "objects), and for a sections page max_columns (1-10) and "
                "dense_section_placement (bool)."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_UPDATE_DASHBOARD_VIEW = ToolDef(
    name="update_dashboard_view",
    description=(
        "Rename a view, change its URL path, icon or options, or switch its layout "
        "(cards are carried over; a panel page holds one card). With `section`, "
        "options and clear apply to that section of a sections page instead "
        "(column_span 1-4, visibility conditions). Pass "
        "the view's fingerprint from get_dashboard so the edit cannot land on a "
        "different page if the dashboard changed meanwhile."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="view", type="string", description="View index, path, or title.", required=True
        ),
        ToolParam(name="title", type="string", description="New page title."),
        ToolParam(name="path", type="string", description="New URL slug."),
        ToolParam(name="icon", type="string", description="New mdi icon."),
        ToolParam(
            name="layout",
            type="string",
            description="New layout: masonry, sections, panel (one card, full width) or sidebar.",
            enum=("masonry", "sections", "panel", "sidebar"),
        ),
        ToolParam(
            name="clear",
            type="array",
            description=(
                "Fields to REMOVE: 'title', 'icon', 'path' or any option name. Use this "
                "rather than passing an empty string, which is read as 'not set'."
            ),
        ),
        ToolParam(
            name="options",
            type="object",
            description=(
                "Page options: theme (installed theme name), background (CSS "
                "background or {image, opacity, size}), subview (bool) + back_path, "
                "visible (true/false or user names), badges (entity ids or badge "
                "objects), and for a sections page max_columns (1-10) and "
                "dense_section_placement (bool)."
            ),
        ),
        ToolParam(
            name="section",
            type="integer",
            description="Section index (from get_dashboard) whose options to change.",
        ),
        ToolParam(
            name="expected_fingerprint",
            type="string",
            description="The view's fingerprint from get_dashboard.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_REMOVE_DASHBOARD_VIEW = ToolDef(
    name="remove_dashboard_view",
    description=(
        "Delete a whole view and every card on it. The user gets a confirmation card "
        "showing how many cards go with it."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="view", type="string", description="View index, path, or title.", required=True
        ),
        ToolParam(
            name="expected_fingerprint",
            type="string",
            description="The view's fingerprint from get_dashboard.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_UPDATE_DASHBOARD_CARD = ToolDef(
    name="update_dashboard_card",
    description=(
        "Replace one card with a new config. This REPLACES it outright — call "
        "get_dashboard_card first and send back the whole card with your changes "
        "applied. Pass the fingerprint you were given so the edit cannot land on a "
        "different card if the dashboard changed meanwhile. Changing several cards: "
        "send every edit in ONE response — they run in order, each checked by its "
        "own fingerprint. A removal shifts the cards after it down by one, so put "
        "the updates first and the removals last, highest index first. A card "
        "inside a stack or grid is "
        "changed or removed by updating that container."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="view", type="string", description="View index, path, or title.", required=True
        ),
        ToolParam(
            name="card_index",
            type="integer",
            description="Card index from get_dashboard.",
            required=True,
        ),
        ToolParam(
            name="card",
            type="object",
            description="The complete replacement card config, including 'type'.",
            required=True,
        ),
        ToolParam(
            name="expected_fingerprint",
            type="string",
            description="The fingerprint from get_dashboard/get_dashboard_card.",
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_REMOVE_DASHBOARD_CARD = ToolDef(
    name="remove_dashboard_card",
    description=(
        "Remove one card from a view. The removed card's config comes back in the "
        "result, so it can be put straight back if the user changes their mind. "
        "Removes only a card get_dashboard lists; one nested in a stack or grid "
        "(see its 'holds') goes by updating that container without it."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="view", type="string", description="View index, path, or title.", required=True
        ),
        ToolParam(
            name="card_index",
            type="integer",
            description="Card index from get_dashboard.",
            required=True,
        ),
        ToolParam(
            name="expected_fingerprint",
            type="string",
            description="The fingerprint from get_dashboard/get_dashboard_card.",
        ),
        ToolParam(
            name="with_held_cards",
            type="boolean",
            description=(
                "Leave unset. Only after a refusal listed the cards a stack or "
                "grid holds, and only if the user asked to remove every one of "
                "them, not one card inside it."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)


TOOL_MOVE_DASHBOARD_CARD = ToolDef(
    name="move_dashboard_card",
    description=(
        "Move one card or several — to another position in the same view, to a "
        "different page, or to a DIFFERENT DASHBOARD. This is the ONLY way to "
        "reorder ('keep the garage door at the top') and the only way to move a "
        "card between views or dashboards ('move all the media to the "
        "Entertainment page', 'move my Oral-B cards to the Oral-B dashboard') — do "
        "NOT try to do that by reading a card and re-adding it elsewhere, which "
        "retypes the card and loses whatever you did not copy, and do NOT report "
        "that a move is unsafe or impossible. For SEVERAL cards pass from_indices "
        "in ONE call: taking a card out shifts every later index in that view, so "
        "one call per card works from indices that no longer mean what you read. "
        "Indices come from get_dashboard, whose card summaries name the entity "
        "domains each card shows — that is how you tell which are the media ones "
        "without fetching them. The cards are moved untouched, so nothing about "
        "what they show can change. If the destination dashboard has no pages "
        "yet, call add_dashboard_view first."
    ),
    params=(
        ToolParam(
            name="dashboard_target",
            type="string",
            description="url_path of the dashboard the card is on now, or omit for the default.",
        ),
        ToolParam(
            name="view",
            type="string",
            description="The view the card is on now — index, path, or title.",
            required=True,
        ),
        ToolParam(
            name="from_index",
            type="integer",
            description="The card's current index. Use from_indices to move more than one.",
        ),
        ToolParam(
            name="from_indices",
            type="array",
            items_type="integer",
            description=(
                "Indices of ALL the cards to move, when moving more than one. They keep "
                "their order and land together. Pass this instead of from_index — not "
                "both."
            ),
        ),
        ToolParam(
            name="to_index",
            type="integer",
            description=(
                "The index to move it to. 0 is the top. Required to reorder within "
                "one view; for a move to another page or dashboard, omit it to put "
                "the card at the end."
            ),
        ),
        ToolParam(
            name="to_dashboard",
            type="string",
            description=(
                "url_path of the dashboard to move it TO, when that is a different "
                "one. Pass 'lovelace' for the default dashboard. Omit to stay on "
                "the same dashboard."
            ),
        ),
        ToolParam(
            name="to_view",
            type="string",
            description=(
                "The view to move it to — index, path, or title. Omit to stay on "
                "the same view, or, when moving to another dashboard, to use that "
                "dashboard's first page."
            ),
        ),
        ToolParam(
            name="expected_fingerprint",
            type="string",
            description=(
                "The fingerprint from get_dashboard, so the move cannot hit a different "
                "card. Single-card moves only — with from_indices, pass "
                "expected_view_fingerprint, which pins every index at once."
            ),
        ),
        ToolParam(
            name="expected_view_fingerprint",
            type="string",
            description="The fingerprint of the view the card is on now, from get_dashboard.",
        ),
        ToolParam(
            name="expected_to_view_fingerprint",
            type="string",
            description=(
                "The DESTINATION view's fingerprint from get_dashboard, when moving to "
                "another page or dashboard. to_index is relative to that page, so pass "
                "this or the move can land at an index that has since shifted."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)

TOOL_GROUP_DASHBOARD_CARDS = ToolDef(
    name="group_dashboard_cards",
    description=(
        "Move existing cards into a container card so they sit together — this "
        "is how cards end up side by side, since a masonry view has no rows. "
        'Give the container card config you want, e.g. {"type": "grid", '
        '"columns": 3} or {"type": "horizontal-stack"}; its \'cards\' is '
        "filled in for you. The cards themselves are moved untouched."
    ),
    params=(
        ToolParam(
            name="dashboard_target", type="string", description="url_path, or omit for the default."
        ),
        ToolParam(
            name="view", type="string", description="View index, path, or title.", required=True
        ),
        ToolParam(
            name="card_indices",
            type="array",
            items_type="integer",
            description="Indices of the cards to group, from get_dashboard.",
            required=True,
        ),
        ToolParam(
            name="container",
            type="object",
            description="The container card config. Its 'cards' is set for you.",
            required=True,
        ),
        ToolParam(
            name="expected_view_fingerprint",
            type="string",
            description=(
                "The view's fingerprint from get_dashboard. Every card index above is "
                "relative to the view as you read it, so pass this."
            ),
        ),
    ),
    requires_admin=True,
    large_context_only=True,
)


# Single registry of all chat tools
CHAT_TOOLS: tuple[ToolDef, ...] = (
    TOOL_GET_HOME_SNAPSHOT,
    TOOL_DISCOVER_DEVICES,
    TOOL_ADD_INTEGRATION,
    TOOL_IGNORE_DISCOVERED,
    TOOL_LIST_DEVICES,
    TOOL_GET_DEVICE,
    TOOL_GET_DEVICE_TRIGGERS,
    TOOL_GET_ENTITY_STATE,
    TOOL_FIND_ENTITIES_BY_AREA,
    TOOL_VALIDATE_ACTION,
    TOOL_EXECUTE_COMMAND,
    TOOL_LIST_DASHBOARDS,
    TOOL_INSERT_DASHBOARD_CARD,
    TOOL_SEARCH_ENTITIES,
    TOOL_GET_ENTITY_HISTORY,
    TOOL_EVAL_TEMPLATE,
    TOOL_LIST_SUGGESTIONS,
    TOOL_ACCEPT_SUGGESTION,
    TOOL_DISMISS_SUGGESTION,
    TOOL_DELETE_AUTOMATION,
    TOOL_RENAME_AUTOMATION,
    TOOL_RESTORE_DELETED,
    TOOL_DELETE_SCENE,
    TOOL_PROPOSE_SCENE,
    TOOL_PROPOSE_AUTOMATION,
    TOOL_LIST_GROUPS,
    TOOL_CREATE_GROUP,
    TOOL_UPDATE_GROUP,
    TOOL_DELETE_GROUP,
    TOOL_LIST_AREAS,
    TOOL_ASSIGN_AREA,
    TOOL_CREATE_AREA,
    TOOL_UPDATE_AREA,
    TOOL_DELETE_AREA,
    TOOL_LIST_FLOORS,
    TOOL_CREATE_FLOOR,
    TOOL_UPDATE_FLOOR,
    TOOL_DELETE_FLOOR,
    TOOL_LIST_BLUEPRINTS,
    TOOL_GET_BLUEPRINT,
    TOOL_LIST_CATEGORIES,
    TOOL_CREATE_CATEGORY,
    TOOL_ASSIGN_CATEGORY,
    TOOL_DELETE_CATEGORY,
    TOOL_UPDATE_ENTITY,
    TOOL_UPDATE_DEVICE,
    TOOL_LIST_SERVICES,
    TOOL_LIST_SCRIPTS,
    TOOL_GET_SCRIPT,
    TOOL_SET_SCRIPT,
    TOOL_DELETE_SCRIPT,
    TOOL_LIST_LABELS,
    TOOL_CREATE_LABEL,
    TOOL_ASSIGN_LABELS,
    TOOL_DELETE_LABEL,
    TOOL_LIST_HELPERS,
    TOOL_CREATE_HELPER,
    TOOL_UPDATE_HELPER,
    TOOL_DELETE_HELPER,
    TOOL_GET_LOGS,
    TOOL_GET_AUTOMATION_TRACES,
    TOOL_GET_AUTOMATION,
    TOOL_GET_SCENE,
    TOOL_FIND_REFERENCES,
    TOOL_GET_DASHBOARD,
    TOOL_GET_DASHBOARD_CARD,
    TOOL_CREATE_DASHBOARD,
    TOOL_DELETE_DASHBOARD,
    TOOL_UPDATE_DASHBOARD,
    TOOL_ADD_DASHBOARD_VIEW,
    TOOL_UPDATE_DASHBOARD_VIEW,
    TOOL_REMOVE_DASHBOARD_VIEW,
    TOOL_UPDATE_DASHBOARD_CARD,
    TOOL_REMOVE_DASHBOARD_CARD,
    TOOL_MOVE_DASHBOARD_CARD,
    TOOL_GROUP_DASHBOARD_CARDS,
    TOOL_CHECK_SYSTEM,
    TOOL_RELOAD_INTEGRATION,
    TOOL_FIX_REPAIR,
    TOOL_IGNORE_REPAIR,
    TOOL_REMOVE_FROM_HOME,
    TOOL_INSTALL_UPDATE,
    TOOL_GET_FRIGATE_STATUS,
    TOOL_ADD_CAMERAS_TO_FRIGATE,
    TOOL_FIND_CAMERA_EVENTS,
    TOOL_SHOW_CAMERA_EVENTS,
    TOOL_SET_CAMERA_OBJECTS,
    TOOL_SET_CAMERA_SNAPSHOTS,
    TOOL_MOVE_FRIGATE_CAMERA,
    TOOL_FIX_FRIGATE_CAMERA,
    TOOL_GET_CAMERA_DESCRIPTIONS,
    TOOL_SET_CAMERA_DESCRIPTIONS,
    TOOL_GET_FACE_RECOGNITION,
    TOOL_SET_FACE_RECOGNITION,
)

# Tools that only talk to Frigate. Offered only while Frigate is set up
# (``frigate.client.frigate_available``): in a home without it each one would
# only answer "Frigate is not set up", and the model offered them anyway.
FRIGATE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        TOOL_GET_FRIGATE_STATUS.name,
        TOOL_ADD_CAMERAS_TO_FRIGATE.name,
        TOOL_FIND_CAMERA_EVENTS.name,
        TOOL_SHOW_CAMERA_EVENTS.name,
        TOOL_SET_CAMERA_OBJECTS.name,
        TOOL_SET_CAMERA_SNAPSHOTS.name,
        TOOL_MOVE_FRIGATE_CAMERA.name,
        TOOL_FIX_FRIGATE_CAMERA.name,
        TOOL_GET_CAMERA_DESCRIPTIONS.name,
        TOOL_SET_CAMERA_DESCRIPTIONS.name,
        TOOL_GET_FACE_RECOGNITION.name,
        TOOL_SET_FACE_RECOGNITION.name,
    }
)

# Name → ToolDef lookup for admin checks in the executor
TOOL_MAP: dict[str, ToolDef] = {t.name: t for t in CHAT_TOOLS}

# Tools needed to resolve + execute a plain device-control command.
# Used to trim the tool schema on command-intent turns so the model
# isn't handed device-discovery / suggestion / history tools it can't
# use for "lock the door" — smaller schema = less prefill latency.
# The delete tools are included because "get rid of the Movie Night scene"
# classifies as a command intent, and without them the trimmed schema would
# hide the very operation the request needs.
# The group tools are included for the same reason, and it bites harder there:
# _classify_chat_intent FALLS THROUGH to "command" for anything that isn't a
# question or an automation pattern, so "group my bedroom lights" and "add the
# lamp to the downstairs group" both arrive here. Omitting them would make
# group management invisible on exactly the phrasings that ask for it.
COMMAND_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "execute_command",
        "find_entities_by_area",
        "search_entities",
        "get_entity_state",
        "validate_action",
        "delete_automation",
        # "Call it Kitchen and Office Lights" after a save is command-shaped;
        # without this the trimmed schema leaves only a regenerated proposal.
        "rename_automation",
        # "Bring back the garage automation" is command-shaped too.
        "restore_deleted",
        "delete_scene",
        # "remove the kitchen light" from a scene, "turn off the heat pump"
        # while editing an automation: command-shaped edits. An edit passes
        # the whole subject, so the reads that fetch it come along.
        "propose_scene",
        "get_scene",
        "propose_automation",
        "get_automation",
        "list_groups",
        "create_group",
        "update_group",
        "delete_group",
        # Same reason the automation/scene deletes are here: "get rid of the
        # Movie Night script" and "drop the holiday label" fall through
        # ``_classify_chat_intent`` to ``command``, and the config detector
        # only claims the phrasings that name the noun explicitly. Without
        # these two the trimmed schema hides the delete on exactly the
        # wording that asks for it.
        "delete_script",
        "delete_label",
        "delete_area",
        # And create_area, for the same reason in the other direction:
        # "make me an Office area" is command-shaped, and a user who is told
        # Selora cannot create areas will not try again. The intent detector
        # is what usually routes this to the config lane, but it is one regex
        # and it has been wrong here before — being in both lanes means a
        # phrasing it misses costs a slightly larger schema, not the feature.
        "create_area",
        # Same reasoning: "add a guest mode toggle" is command-shaped.
        "list_helpers",
        "create_helper",
        "update_helper",
        "delete_helper",
        # Health and removal: "remove sensor.old", "fix the Hue repair" and
        # "reload Hue" fall through to these lanes; reload needs check_system's
        # entry_id.
        "check_system",
        "reload_integration",
        "fix_repair",
        "ignore_repair",
        "remove_from_home",
        "install_update",
        "add_cameras_to_frigate",
        "set_camera_objects",
        "set_camera_snapshots",
        "move_frigate_camera",
        "fix_frigate_camera",
        "get_camera_descriptions",
        "set_camera_descriptions",
        "get_face_recognition",
        "set_face_recognition",
        "delete_floor",
        "delete_category",
        # Dashboard tools sit in BOTH lanes, deliberately.
        #
        # "Add a thermostat card to my dashboard" classifies as a command;
        # "reorganise my dashboard" classifies as config; "what's on my
        # dashboard?" is a question. The same seven tools serve all three, and
        # this family has no lane of its own to fall back to — before this they
        # were in NO lane, so a command-classified turn could not see
        # insert_dashboard_card at all and the request simply failed.
        #
        # Duplicating them is the cheap fix and the robust one: the alternative
        # is another vocabulary heuristic deciding which lane a dashboard
        # request belongs to, and that decision has been wrong repeatedly.
        "list_dashboards",
        "get_dashboard",
        "get_dashboard_card",
        "insert_dashboard_card",
        "create_dashboard",
        "delete_dashboard",
        "update_dashboard",
        "add_dashboard_view",
        "update_dashboard_view",
        "remove_dashboard_view",
        "update_dashboard_card",
        "remove_dashboard_card",
        "move_dashboard_card",
        "group_dashboard_cards",
    }
)

# Tools for a turn that reconfigures the home rather than operating it —
# "put the lamp in the Study", "call this one the Reading Lamp", "hide that
# sensor from Assist".
#
# This is a SECOND lane rather than more entries in COMMAND_TOOL_NAMES, and
# the reason is that the two sets barely overlap. Config phrasings fall
# through ``_classify_chat_intent`` to ``command`` exactly the way group
# phrasings do, so without a lane of their own the registry tools would be
# invisible on the requests that need them — but folding them INTO the command
# lane would hand every "turn off the kitchen light" turn eight registry-editing
# tools it can never use, and the command lane exists precisely to keep that
# schema small. A config turn does not need execute_command; a command turn
# does not need update_entity. What both need is entity resolution, so the
# search/read tools appear in both.
CONFIG_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "search_entities",
        "get_entity_state",
        "find_entities_by_area",
        "list_devices",
        "get_device",
        "list_areas",
        "list_floors",
        "list_blueprints",
        "get_blueprint",
        "list_categories",
        "create_category",
        "assign_category",
        "delete_category",
        "create_floor",
        "update_floor",
        "delete_floor",
        "assign_area",
        "create_area",
        "update_area",
        "delete_area",
        "update_entity",
        "update_device",
        # "Rename the porch automation" reads as a registry rename.
        "rename_automation",
        "restore_deleted",
        "list_services",
        "list_labels",
        "create_label",
        "assign_labels",
        "delete_label",
        "list_helpers",
        "create_helper",
        "update_helper",
        "delete_helper",
        # Health and removal: "remove sensor.old", "fix the Hue repair" and
        # "reload Hue" fall through to these lanes; reload needs check_system's
        # entry_id.
        "check_system",
        "reload_integration",
        "fix_repair",
        "ignore_repair",
        "remove_from_home",
        "install_update",
        "add_cameras_to_frigate",
        "set_camera_objects",
        "set_camera_snapshots",
        "move_frigate_camera",
        "fix_frigate_camera",
        "get_camera_descriptions",
        "set_camera_descriptions",
        "get_face_recognition",
        "set_face_recognition",
        "list_scripts",
        "get_script",
        "set_script",
        "delete_script",
        # Dashboard tools sit in BOTH lanes, deliberately.
        #
        # "Add a thermostat card to my dashboard" classifies as a command;
        # "reorganise my dashboard" classifies as config; "what's on my
        # dashboard?" is a question. The same seven tools serve all three, and
        # this family has no lane of its own to fall back to — before this they
        # were in NO lane, so a command-classified turn could not see
        # insert_dashboard_card at all and the request simply failed.
        #
        # Duplicating them is the cheap fix and the robust one: the alternative
        # is another vocabulary heuristic deciding which lane a dashboard
        # request belongs to, and that decision has been wrong repeatedly.
        "list_dashboards",
        "get_dashboard",
        "get_dashboard_card",
        "insert_dashboard_card",
        "create_dashboard",
        "delete_dashboard",
        "update_dashboard",
        "add_dashboard_view",
        "update_dashboard_view",
        "remove_dashboard_view",
        "update_dashboard_card",
        "remove_dashboard_card",
        "move_dashboard_card",
        "group_dashboard_cards",
    }
)

# intent hint → the tool subset that turn is trimmed to. An intent absent from
# this map (or ``None``) gets the full schema.
#
# Scripts and diagnostics deliberately have NO lane. A script request is
# automation-shaped ("make me a Movie Night routine") and a diagnostic one is a
# question ("why didn't it run?"); both classify to intents that already get the
# full schema, so giving them a lane would only create a way to accidentally
# trim a tool out of a turn that needs it.
TOOL_LANES: dict[str, frozenset[str]] = {
    "command": COMMAND_TOOL_NAMES,
    "config": CONFIG_TOOL_NAMES,
}


def get_tools_for_provider(provider: str) -> list[dict[str, Any]]:
    """Return tool definitions formatted for the given LLM provider.

    .. deprecated::
        Use ``LLMClient._get_tools_for_provider()`` or
        ``provider.format_tool()`` instead. Kept for backward compatibility.
    """
    if provider == "anthropic":
        return [t.to_anthropic() for t in CHAT_TOOLS]
    return [t.to_openai() for t in CHAT_TOOLS]
