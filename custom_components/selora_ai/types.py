"""Shared type definitions for the Selora AI integration.

Provides TypedDict classes for the core data structures that flow between
modules.  Using these instead of ``dict[str, Any]`` enables IDE autocompletion,
catches key typos at type-check time, and documents the expected shape of data.

Convention: all new code must import from here rather than using bare
``dict[str, Any]`` for these structures.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, Required, TypedDict

# ── Automation structures ──────────────────────────────────────────────


class AutomationTrigger(TypedDict, total=False):
    """A single HA automation trigger."""

    platform: Required[str]
    entity_id: str
    to: str
    # NOTE: 'from' is a reserved word; use ``trigger["from"]`` at runtime
    event: str
    at: str
    offset: str


class AutomationAction(TypedDict, total=False):
    """A single HA automation action (service call)."""

    action: str
    service: str  # legacy alias for 'action'
    target: dict[str, Any]
    data: dict[str, Any]


class AutomationCondition(TypedDict, total=False):
    """A single HA automation condition."""

    condition: str
    entity_id: str
    state: str
    weekday: list[str]
    after: str
    before: str


class AutomationDict(TypedDict, total=False):
    """A full HA automation as stored in automations.yaml."""

    id: str
    alias: Required[str]
    description: str
    triggers: list[AutomationTrigger]
    conditions: list[AutomationCondition]
    actions: list[AutomationAction]
    mode: str
    initial_state: bool
    # Passed through as given; HA validates their contents at reload.
    variables: dict[str, Any]
    trigger_variables: dict[str, Any]
    max: int
    max_exceeded: str
    trace: dict[str, Any]
    # Blueprint-based automation: the blueprint supplies triggers and actions,
    # so those keys are absent entirely rather than empty.
    use_blueprint: dict[str, Any]
    # Legacy singular keys (pre-2024 HA format)
    trigger: list[AutomationTrigger] | AutomationTrigger
    condition: list[AutomationCondition] | AutomationCondition
    action: list[AutomationAction] | AutomationAction


class ValidationResult(TypedDict):
    """Return type of validate_automation_payload."""

    is_valid: bool
    reason: str
    normalized: AutomationDict | None


class RiskAssessment(TypedDict):
    """Result of assess_automation_risk."""

    level: str  # "normal" | "elevated"
    flags: list[str]
    summary: str
    reasons: list[str]
    scrutiny_tags: list[str]


class AutomationCreateResult(TypedDict, total=False):
    """Return type of async_create_automation."""

    success: bool
    automation_id: str | None
    risk_level: str
    forced_disabled: bool
    history_restored: bool


# ── Scene structures ─────────────────────────────────────────────────


class ScenePayload(TypedDict):
    """A validated scene payload from the LLM."""

    name: str
    entities: dict[str, dict[str, Any]]


class ScenesYamlEntry(TypedDict, total=False):
    """One scene in scenes.yaml, as Selora or Home Assistant's editor wrote it.

    Entity states are free-form attributes, so their values stay ``Any``.
    """

    id: str
    name: str
    icon: str
    entities: dict[str, dict[str, Any]]
    metadata: dict[str, dict[str, Any]]


class ChatProposal(TypedDict, total=False):
    """A scene or automation a chat tool proposed, checked, for the card.

    Carried on the ``propose_scene`` / ``propose_automation`` result; the reply
    is built from it (``llm_client.proposals``).
    """

    kind: Required[Literal["scene", "automation"]]
    scene: ScenePayload
    refine_scene_id: str
    automation: AutomationDict
    refine_automation_id: str


class SceneRecord(TypedDict):
    """A single Selora-managed scene lifecycle record."""

    scene_id: str
    name: str
    entity_count: int
    entity_id: str | None
    session_id: str | None
    created_at: str
    updated_at: str
    deleted_at: str | None


class SceneStoreData(TypedDict):
    """Top-level data layout for SceneStore."""

    scenes: dict[str, SceneRecord]


class TrashItem(TypedDict):
    """A deleted automation or scene, kept for a restore (trash.py)."""

    trash_id: str
    kind: str  # "automation" | "scene"
    name: str
    # The automations.yaml / scenes.yaml entry exactly as it was removed.
    entry: dict[str, Any]
    deleted_at: str
    # Removed by the stale-automation auto-purge, not by the user: kept under
    # its own count so a purge never pushes out what the user deleted.
    automatic: NotRequired[bool]


class GroupInfo(TypedDict):
    """A Home Assistant group helper, as reported to the LLM.

    Sourced live from the group config entry — Selora keeps no group store, so
    there is nothing to drift out of sync with HA.
    """

    entry_id: str
    name: str
    group_type: str
    entity_id: str | None
    state: str
    members: list[str]
    member_count: int
    # Present only when set, to keep the common result small.
    # members_omitted: how many members were left out of ``members``;
    # ``member_count`` is always the true total.
    members_omitted: NotRequired[int]
    hide_members: NotRequired[bool]
    requires_all_members: NotRequired[bool]
    statistic: NotRequired[str]


# ── Version & lineage structures ──────────────────────────────────────


class LeafChange(TypedDict):
    """One value that differs inside a changed item of a version."""

    path: list[str | int]
    before: Any
    after: Any
    # The entity of the step the value sits in, when it has exactly one.
    entity: NotRequired[str]


class VersionChange(TypedDict, total=False):
    """One thing a version changed relative to the version before it.

    ``kind`` is ``item_changed`` / ``item_added`` / ``item_removed`` /
    ``reordered`` (with ``section`` naming triggers/conditions/actions, or a
    scene's entities) or ``field_changed`` (with ``field`` naming the
    top-level key). A scene's item carries the ``entity`` it sets instead of
    an ``index``.
    """

    kind: Required[str]
    section: str
    index: int
    entity: str
    field: str
    before: Any
    after: Any
    details: list[LeafChange]
    detail_count: int


class Version(TypedDict):
    """A single immutable version snapshot of an automation or a scene."""

    version_id: str
    # The subject's id, under the kind's own key (``VersionKind.id_field``).
    automation_id: NotRequired[str]
    scene_id: NotRequired[str]
    created_at: str
    yaml: str
    data: dict[str, Any]
    message: str
    session_id: str | None
    # How this version came about, as in ``LineageEntry.action``.
    action: NotRequired[str]
    # What this version changed against the one before it; None when there
    # was no earlier version to compare with.
    changes: NotRequired[list[VersionChange] | None]
    # Which revision of the comparison produced ``changes``.
    changes_format: NotRequired[int]
    # One sentence the LLM wrote about this edit, and the base language it
    # was written in (``version_summaries``).
    summary: NotRequired[str]
    summary_language: NotRequired[str]


class LineageEntry(TypedDict):
    """A single lineage event for an automation or a scene."""

    version_id: str
    session_id: str | None
    message_index: int | None
    # "created" | "updated" | "restored" | "refined", or "imported" (first
    # seen in the file) | "edited_outside" (changed by anything but Selora).
    action: str
    timestamp: str


class VersionRecord(TypedDict):
    """Every kept version of one automation or scene."""

    automation_id: NotRequired[str]
    scene_id: NotRequired[str]
    current_version_id: str
    versions: list[Version]
    lineage: list[LineageEntry]
    retired_at: NotRequired[str]
    retired_automatically: NotRequired[bool]


class VersionMetadata(TypedDict):
    """Lightweight metadata returned by get_metadata."""

    automation_id: NotRequired[str]
    scene_id: NotRequired[str]
    version_count: int
    current_version_id: str


# ── Pattern structures ────────────────────────────────────────────────


class StateChange(TypedDict):
    """A single state history entry."""

    state: str
    prev: str
    ts: str
    # Set when an automation or script made the change (its context has a
    # parent), so a co-action of the automation's is not taken for the user's.
    auto: NotRequired[bool]


class RecorderHistoryRecord(TypedDict):
    """A single recorder state-change record as the collector materialises it."""

    entity_id: str
    state: str
    last_changed: str | None


class PatternEvidence(TypedDict, total=False):
    """Evidence payload for a detected pattern."""

    _signature: str
    time_slot: str
    is_weekday: bool
    target_state: str
    occurrences: int
    total_days: int
    timestamps: list[str]
    trigger_entity: str
    trigger_state: str
    response_entity: str
    response_state: str
    avg_delay_seconds: float
    co_occurrences: int
    window_minutes: int
    delay_stddev: float
    directionality: float
    trigger_from: str
    trigger_to: str


class PatternDict(TypedDict, total=False):
    """A detected pattern as stored in PatternStore."""

    pattern_id: str | None
    type: Required[str]  # "time_based" | "correlation" | "sequence"
    entity_ids: Required[list[str]]
    description: str
    evidence: PatternEvidence
    confidence: Required[float]
    detected_at: str
    last_seen: str
    occurrence_count: int
    status: str  # active | dismissed | snoozed | accepted | rejected | quality_rejected
    snooze_until: str | None


# ── Suggestion structures ─────────────────────────────────────────────


class SuggestionDict(TypedDict, total=False):
    """A proactive automation suggestion."""

    suggestion_id: str
    pattern_id: str
    source: str  # "pattern" | "hybrid"
    confidence: float
    automation_data: AutomationDict
    automation_yaml: str
    description: str
    evidence_summary: str
    created_at: str
    status: str  # "pending" | "accepted" | "dismissed" | "snoozed"
    snooze_until: str | None
    dismissed_at: str | None
    dismissal_reason: str | None


class FrigateResultCamera(TypedDict):
    """One camera on a Frigate result card."""

    name: str
    frigate_name: str
    # The entities the Frigate integration makes for it, once Frigate has
    # loaded it; the card waits for the camera one to appear.
    camera_entity: str
    recordings_entity: str
    # What this camera looks for now, when a change set it.
    objects: NotRequired[list[str]]
    # Its substream's size ("3840×2160") when that is too large to analyse
    # cheaply; the card says to lower it in the camera's settings.
    heavy_stream: NotRequired[str]


class FrigateResult(TypedDict):
    """Cameras added to, changed in or removed from Frigate, for the panel's
    result card."""

    # "added" | "saved" (restart failed) | "updated" | "update_saved" (restart
    # failed) | "removed"
    action: str
    cameras: list[FrigateResultCamera]
    objects: NotRequired[list[str]]
    record: NotRequired[bool]
    record_days: NotRequired[int | None]


class CameraIdeaCamera(TypedDict):
    entity_id: str
    name: str


class CameraIdea(TypedDict):
    """An automation or scene a camera's detection could drive
    (frigate/ideas.py). ``kind`` picks the panel's text; ``facts`` are the
    exact entities the request names (trigger, presence, notify, light…)."""

    idea_id: str
    kind: str  # "person_away" | "person_night_light" | "animal" | "vehicle" | "watch_scene"
    camera: CameraIdeaCamera
    facts: dict[str, str]


class HomeSuggestionEntity(TypedDict):
    """An entity a home suggestion is about."""

    entity_id: str
    name: str
    # add_to_frigate only: a camera found on the network, which has no entity
    # (entity_id is empty) and is named by its address.
    address: NotRequired[str]
    # create_scene only: the state the scene sets it to.
    state: NotRequired[str]


class HomeSuggestionCollection(TypedDict):
    """The group or automation a home suggestion changes."""

    source: str  # "group_helper" | "automation" | "frigate" | "camera" | "discovery"
    # (named by the integration that found the device) | "pattern" | "usage"
    name: str
    # The group's entity_id, or the automation's entity_id (its config id when
    # the automation is not loaded).
    ref: str
    # Automations only: the config id the panel loads into the chat to edit.
    automation_id: NotRequired[str]


class HomeSuggestionAutomation(TypedDict):
    """The automation an automation_idea row proposes."""

    alias: str
    description: str
    yaml: str


class HomeSuggestionRecipe(TypedDict):
    """The catalog recipe a recipe row suggests installing."""

    slug: str
    title: str
    description: str


class HomeSuggestionCameraReport(TypedDict):
    """Why a fix_camera row asks to fix a camera, from the last Health audit."""

    issues: list[str]  # the camera check's codes, most telling first
    analysed: list[int] | None  # [width, height] Frigate analyses at
    stream: list[int] | None  # [width, height] of the stream it decodes for that
    records_too: bool  # that stream is also the one recorded: the main stream
    skipped_fps: float | None


class HomeSuggestion(TypedDict):
    """A change Selora proposes from how the home is organised.

    See home_suggestions.py. ``type`` is "add_to_collection" (one entity to
    add), "group_entities" (the automation's trigger entities to group),
    "add_to_frigate" (cameras Frigate does not have yet), "camera_idea" (an
    automation or scene a camera's detection could drive), "describe_cameras"
    (cameras nobody was asked about describing yet), "recognize_faces" (face
    recognition off, or on with nobody to recognize), "set_up_discovered"
    (a device Home Assistant discovered, not set up yet), "automation_idea"
    (a pattern engine suggestion), "create_scene" (devices the user keeps
    setting together), both usage_suggestions.py, or "recipe" (a catalog
    recipe the home has the devices for, recipe_suggestions.py), or
    "fix_camera" (a camera the Health audit found costing the hub or sending
    no picture, frigate/repair.py).
    """

    suggestion_id: str
    type: str
    entities: list[HomeSuggestionEntity]
    collection: HomeSuggestionCollection
    # camera_idea only: the idea, which the panel words from its kind.
    idea: NotRequired[CameraIdea]
    # camera_idea naming several cameras: the same idea for each of them.
    ideas: NotRequired[list[CameraIdea]]
    # recognize_faces only: "off" or "empty" (on, nobody in the Face Library).
    state: NotRequired[str]
    # add_to_collection only: the members of the entity's kind the collection
    # already holds, and the area they all cover (None: the whole home).
    # fix_camera: the cameras falling behind because of this one.
    members: NotRequired[list[HomeSuggestionEntity]]
    area: NotRequired[str | None]
    # set_up_discovered only: the other discovered devices, shown one at a
    # time after this one.
    waiting: NotRequired[int]
    # recipe only: the recipe to install.
    recipe: NotRequired[HomeSuggestionRecipe]
    # How likely the user is to act on it, 0 to 1; the list is sorted by it.
    score: NotRequired[float]
    # automation_idea only: the automation to propose, and what was observed.
    automation: NotRequired[HomeSuggestionAutomation]
    evidence: NotRequired[str]
    # create_scene only: on how many days the user set these together.
    days: NotRequired[int]
    # fix_camera only: what the Health audit found.
    camera_report: NotRequired[HomeSuggestionCameraReport]


# ── Chat attachments ──────────────────────────────────────────────────


class ImageAttachment(TypedDict):
    """A base64-encoded image the user attached to a chat message.

    ``data`` is the raw base64 payload (no ``data:`` URL prefix);
    ``mime_type`` is one of ``CHAT_ATTACHMENT_MIME_TYPES`` in const.py.
    Attachments ride the current turn only — they are never persisted to
    the conversation store or replayed in history.
    """

    mime_type: str
    data: str


# ── LLM usage tracking ────────────────────────────────────────────────


class LLMUsageInfo(TypedDict, total=False):
    """Token usage extracted from a single LLM response.

    Fields are optional so providers that don't expose a dimension (e.g.
    Ollama lacks cost) can omit it. ``input_tokens``/``output_tokens`` are
    the universal pair; the cache fields are Anthropic-specific.
    """

    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    # Backing model reported by the response, used when the provider itself
    # has no fixed model (e.g. a gateway that routes server-side). Falls back
    # to the provider's configured model when absent.
    model: str


class LLMUsageEvent(TypedDict, total=False):
    """One enriched LLM usage record, stored in the ring buffer.

    ``kind`` is the call site (e.g. ``"chat"``, ``"suggestions"``,
    ``"command"``). ``intent`` is the parsed architect intent when
    available (only set for chat after the response is parsed).
    """

    timestamp: Required[str]  # ISO 8601 UTC
    kind: Required[str]
    intent: str
    provider: Required[str]
    model: Required[str]
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cache_creation_input_tokens: int
    cache_read_input_tokens: int


# ── Device structures ─────────────────────────────────────────────────


class DeviceInfo(TypedDict, total=False):
    """Device entry from device_manager discovery."""

    name: str
    integration: str
    area: str | None
    state: str | None
    entity_id: str | None


class DiscoveredFlow(TypedDict, total=False):
    """A pending discovery config flow."""

    flow_id: str
    handler: str
    step_id: str
    context: dict[str, Any]
    known: KnownIntegrationMeta | None


class KnownIntegrationMeta(TypedDict):
    """Metadata from KNOWN_INTEGRATIONS for annotating flows."""

    name: str
    category: str
    discovery: str
    source: str
    brands: tuple[str, ...]


class ConfiguredIntegration(TypedDict, total=False):
    """An already-configured integration entry."""

    domain: str
    title: str
    entry_id: str
    known: KnownIntegrationMeta | None


class AvailableIntegration(TypedDict, total=False):
    """A known integration not yet discovered or configured."""

    domain: str
    name: str
    category: str
    discovery: str
    source: str
    brands: tuple[str, ...]
    notes: str


class NetworkDiscoveryResult(TypedDict):
    """Return type of discover_network_devices."""

    discovered: list[DiscoveredFlow]
    configured: list[ConfiguredIntegration]
    available: list[AvailableIntegration]
    active_initiated: list[dict[str, Any]]
    summary: NetworkDiscoverySummary


class NetworkDiscoverySummary(TypedDict):
    """Summary counts from network discovery."""

    discovered_count: int
    configured_count: int
    available_count: int
    active_initiated_count: int


class FlowResult(TypedDict, total=False):
    """Normalized config flow result."""

    type: str
    flow_id: str
    step_id: str
    title: str
    description_placeholders: dict[str, str]
    errors: dict[str, str]
    entry_id: str


class CleanupResult(TypedDict):
    """Return type of cleanup_mirror_devices."""

    removed_devices: list[str]
    removed_entities: list[str]


# ── Chat / LLM response structures ───────────────────────────────────


class CameraAnswer(TypedDict):
    """A camera-descriptions answer a button carries: sent by the panel, not the model."""

    camera: str  # Frigate's camera name
    describe: bool
    zones: list[str]  # Frigate zone names; empty for the whole frame


class DescribeIntroPoint(TypedDict):
    icon: str  # mdi icon
    text: str


class DescribeIntro(TypedDict):
    """What camera descriptions add, shown before the first camera's question:
    an example picture, its object as Frigate labels it and as Selora AI
    describes it, then what it means for search, privacy and the allowance."""

    title: str
    tagline: str  # the heading's line: short, the lead is for the model
    lead: str
    image: str  # served by the integration
    seen: str
    label: str
    described: str
    example: str
    points: list[DescribeIntroPoint]


class DescribeCard(TypedDict, total=False):
    """A camera-descriptions message, shown as a card in place of its text
    (frigate/descriptions.py): the question about one camera, or once every
    camera has an answer, how it ended."""

    camera: str  # Frigate's camera name
    camera_name: str
    step: str  # "Camera 1 of 3"
    question: str
    intro: DescribeIntro
    done: str  # "saved" | "restarting" | "not_restarted"


class FaceAnswer(TypedDict):
    """The face-recognition question's answer a button carries: sent by the panel, not the model."""

    enable: bool


class FacesIntro(TypedDict):
    """What face recognition gives and needs, shown before the question."""

    title: str
    tagline: str  # the heading's line: short, the lead is for the model
    lead: str
    points: list[DescribeIntroPoint]


class FacesCard(TypedDict, total=False):
    """A face-recognition guide message, shown as a card in place of its text
    (frigate/faces.py): the question, how it was answered, or the card that
    adds people to Frigate's Face Library."""

    intro: FacesIntro
    question: str
    title: str  # the people card's heading
    people: bool  # draw the people card
    hint: str  # what makes a good photo, above the people card
    done: str  # "restarting" | "not_restarted" | "declined"
    status: str  # how the answer went, in words, above the people card


class QuickAction(TypedDict, total=False):
    """A clickable action offered to the user after an AI message.

    Modes:
      - "suggestion": full-width chip (empty-state quick start)
      - "choice": grid card with title + description (AI-suggested options)
      - "confirmation": inline button row (Apply / Modify / Cancel)
    """

    label: Required[str]
    value: str  # text sent as user message when selected
    mode: str  # "suggestion" | "choice" | "confirmation"
    description: str  # subtitle for choice cards
    icon: str  # mdi icon name
    primary: bool  # highlight as primary action (confirmation mode)
    tone: str  # "approve" | "deny": colours a confirmation chip
    inline: bool  # answers the question in its own bubble: drawn there, not above the composer
    camera_answer: CameraAnswer  # answered by selora_ai/frigate/describe_answer, not the model
    face_answer: FaceAnswer  # answered by selora_ai/frigate/faces_answer, not the model


class CommandApprovalProposal(TypedDict, total=False):
    """A pending command waiting on user approval.

    Created by ``command_policy.apply_command_policy`` when one or more
    proposed calls fall in the REVIEW bucket (e.g. ``tts.*``, ``notify.*``,
    ``script.*``, ``lock.unlock``). The chat handler persists this on the
    assistant message; the user grants Once / Session / Always — or Deny —
    and the chat WS handler then executes the calls.
    """

    proposal_id: Required[str]  # uuid, stable across grant scopes
    risk_level: Required[str]  # "low" | "medium" | "high"
    risk_reasons: list[str]  # human-readable reasons displayed above the card
    calls: Required[list[ServiceCallDict]]  # validated service calls to run on approval
    # Scheduling metadata carried through when the LLM proposed a
    # ``delayed_command`` that needed approval. ``original_intent``
    # is "delayed_command"; the resolver dispatches via the
    # ScheduledTaskTracker instead of running calls immediately.
    original_intent: str
    delay_seconds: int | float
    scheduled_time: str


class ArchitectResponse(TypedDict, total=False):
    """Structured response from the LLM architect chat."""

    intent: Required[
        str
    ]  # "command" | "automation" | "clarification" | "answer" | "delayed_command" | "cancel" | "scene" | "command_approval"
    response: Required[str]
    automation: AutomationDict
    automation_yaml: str
    # The automation the model says this proposal edits, quoted from the
    # session's reference context. A claim, not a resolved target — the chat
    # handler checks it against what the session actually saved.
    refine_automation_id: str
    description: str
    risk_assessment: RiskAssessment
    scene: ScenePayload
    scene_yaml: str
    # The scene a scene proposal changes: its scenes.yaml id.
    refine_scene_id: str
    # What the turn still owes once the proposal is accepted.
    remaining_intent: str
    calls: list[ServiceCallDict]
    error: str
    config_issue: bool
    validation_error: str
    tool_calls: list[ToolCallLog]
    quick_actions: list[QuickAction]
    # Delayed/scheduled command fields
    delay_seconds: int | float
    scheduled_time: str
    schedule_id: str
    # Approval flow (set when intent == "command_approval")
    command_approval: CommandApprovalProposal


class ServiceCallDict(TypedDict, total=False):
    """An HA service call from a command intent."""

    service: str
    target: dict[str, Any]
    data: dict[str, Any]


class ExecuteCommandArgs(TypedDict, total=False):
    """The chat ``execute_command`` tool's arguments, as the command path reads them.

    ``entity_id`` is one id or several (``entity_ids`` folded in by
    ``tool_executor.execute_command_arguments``). ``data`` is the model's raw
    payload: the command path checks it is a mapping before using it.
    """

    service: str
    entity_id: str | list[str]
    data: Any


class EntityStateSnapshot(TypedDict):
    """Post-execution entity state captured by ``_tool_execute_command``."""

    entity_id: str
    state: str


class OpenAIChatPayload(TypedDict, total=False):
    """Request body for OpenAI-compatible chat-completion endpoints.

    Used by ``OpenAICompatibleProvider`` and the OpenRouter / Selora
    Cloud subclasses. ``messages`` items vary by role (system / user /
    assistant / tool) and may carry ``tool_calls`` / ``tool_call_id``;
    typing them precisely would explode for marginal gain, so they're
    left as ``dict[str, Any]`` inside the list. The rest of the
    request body is enumerated so the build_payload chain has a
    stable contract.
    """

    model: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    tool_choice: Any  # "auto" | "required" | "none" | {"type":"function",...}
    stream: bool
    reasoning_effort: str
    stream_options: dict[str, Any]
    # Two spellings of the output cap; exactly one is present per request.
    # Which one depends on the backing model, not the endpoint — see
    # providers.openai_compat.TOKEN_CAP_KEYS.
    max_tokens: int
    max_completion_tokens: int
    temperature: float
    reasoning: dict[str, Any]
    provider: dict[str, Any]  # OpenRouter routing prefs (e.g. {"sort": "latency"})


class ToolWriteResult(TypedDict, total=False):
    """Return shape for the write-action tool (execute_command). Used by the tool-loop short-circuit and the
    duplicate-execution guard to detect successful side-effecting
    calls without poking at ``dict[str, Any]``.

    ``execute_command`` populates ``executed``/``service``/``entity_ids``/
    ``states`` on success and ``executed``/``error`` on failure.
    ``requires_approval`` is set when the validator held the call back
    pending user approval.
    """

    # execute_command success
    executed: bool
    service: str
    entity_ids: list[str]
    states: list[EntityStateSnapshot]
    # Targets that did not reach the requested state (see _unconfirmed_targets).
    unconfirmed: list[str]
    # Why some of those did not change, as a reason code, when it is known.
    unconfirmed_reasons: dict[str, str]
    # validator output (rejection / approval gate)
    valid: bool
    errors: list[str]
    requires_approval: bool
    risk_level: str
    approval_reason: str
    # failure path
    error: str


class ToolCallLog(TypedDict, total=False):
    """Log entry for a tool call during chat.

    ``result`` is optional and present when the dispatcher recorded the
    handler's return value (used by the duplicate-execution guard to
    distinguish actual service execution from validation/exec failures).
    """

    tool: str
    arguments: dict[str, Any]
    result: dict[str, Any]


# ── Entity snapshot structures ────────────────────────────────────────


class EntitySnapshot(TypedDict, total=False):
    """An entity state as included in home snapshots."""

    entity_id: str
    state: str
    area_name: str
    floor_name: str
    manufacturer: str
    model: str
    platform: str
    attributes: dict[str, Any]


class SpeakerLocation(TypedDict, total=False):
    """Where the device the user is speaking to sits; keys match EntitySnapshot's."""

    area_name: str
    floor_name: str


class AutomationSnapshot(TypedDict, total=False):
    """An existing automation as included in home snapshots."""

    entity_id: str
    alias: str
    state: str
    last_triggered: Any
    # Every entity it references, whatever defined it — UI, YAML, a recipe
    # package or a blueprint.
    entities: list[str]


class HomeSnapshot(TypedDict, total=False):
    """The home data snapshot sent to the LLM for analysis."""

    devices: list[dict[str, Any]]
    entity_states: list[EntitySnapshot]
    automations: list[AutomationSnapshot]
    recorder_history: list[dict[str, Any]]
    _feedback_summary: str


# ── MCP Token structures ─────────────────────────────────────────────


class MCPTokenMeta(TypedDict, total=False):
    """Metadata for a stored MCP token (excludes the hash)."""

    id: str
    name: str
    token_hash: str
    token_prefix: str
    permission_level: str  # "read_only" | "admin" | "custom"
    allowed_tools: list[str] | None
    created_at: str
    last_used_at: str | None
    expires_at: str | None
    created_by_user_id: str


class SeenMcpApp(TypedDict):
    """An AI app that connected over MCP, as the Health tab offers it."""

    name: str  # friendly name ("Claude", "ChatGPT", "Cursor", …)
    last_seen: str  # ISO-8601


class DeletedHashEntry(TypedDict):
    """A stored deletion hash for suppressing re-suggestions."""

    hash: str
    alias: str
    deleted_at: str


# ── Analytics query results ──────────────────────────────────────────


class EntityActivity(TypedDict):
    """A single entity's activity ranking entry."""

    entity_id: str
    change_count: int
    active_days: int
    domain: str


class UsageWindow(TypedDict):
    """Hourly usage bucket for a single entity."""

    hour: int
    count: int
    primary_state: str


StateTransitionCount = TypedDict(
    "StateTransitionCount",
    {"from": str, "to": str, "count": int},
)


class EntityAnalytics(TypedDict):
    """Per-entity analytics response (usage windows + transitions)."""

    entity_id: str
    usage_windows: list[UsageWindow]
    state_transitions: list[StateTransitionCount]


class AnalyticsSummary(TypedDict):
    """Home-wide analytics summary."""

    total_entities_tracked: int
    total_state_changes: int
    most_active: list[EntityActivity]
    busiest_hour: int | None
    tracking_since: str | None


# ── Pattern Store top-level data ──────────────────────────────────────


class PatternStoreData(TypedDict):
    """Top-level data layout for PatternStore."""

    state_history: dict[str, list[StateChange]]
    patterns: dict[str, PatternDict]
    suggestions: dict[str, SuggestionDict]
    deleted_hashes: dict[str, DeletedHashEntry]
    meta: dict[str, str]


# ── Version store top-level data ──────────────────────────────────────


class VersionStoreData(TypedDict):
    """Top-level data layout for a VersionStore."""

    records: dict[str, VersionRecord]
    session_index: dict[str, list[str]]
    retired: NotRequired[dict[str, VersionRecord]]


# ── History summary ────────────────────────────────────────────────────


class TopState(TypedDict):
    """A state and its occurrence count."""

    state: str
    count: int


class HistorySummary(TypedDict):
    """Per-entity history summary for the automations tab."""

    entity_id: str
    change_count: int
    active_days: int
    first_seen: str | None
    last_seen: str | None
    top_states: list[TopState]


# ── Stale automation ──────────────────────────────────────────────────


class StaleAutomation(TypedDict):
    """A stale Selora automation entry."""

    automation_id: str
    entity_id: str
    alias: str
    last_triggered: str | None


# ── Feedback summary ──────────────────────────────────────────────────


class FeedbackSummary(TypedDict):
    """User accept/decline feedback for the LLM prompt."""

    accepted: list[dict[str, str]]
    declined: list[dict[str, str]]


# ── Conversation / session structures ─────────────────────────────────


class SessionSummary(TypedDict):
    """Session metadata without messages."""

    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int
    # Concatenated message contents (capped) for client-side sidebar search.
    search_text: str


class ChatMessage(TypedDict, total=False):
    """A single chat message in a session."""

    role: Required[str]  # "user" | "assistant"
    content: Required[str]
    timestamp: str
    automation: AutomationDict
    automation_yaml: str
    description: str
    automation_status: str
    intent: str
    calls: list[ServiceCallDict]
    automation_id: str
    # On a pending proposal: the automation accepting it REPLACES, resolved
    # when the turn was generated. Absent means the accept creates one.
    refining_automation_id: str
    risk_assessment: RiskAssessment
    tool_calls: list[ToolCallLog]
    # Agent-activity timeline entries (the "what's happening" steps). See
    # agent_steps.AgentStep — kept as plain dicts here to avoid a cross-module
    # import cycle; the websocket layer owns the canonical shape.
    steps: list[dict[str, Any]]

    # Work the turn still owes once this proposal is accepted — the resumption
    # trigger for a scene or automation card, where a command_approval carries
    # its own on the proposal payload instead.
    remaining_intent: str

    # 1 when this proposal was made during a resumed turn, so it cannot be
    # resumed again. The command_approval payload carries the same field.
    resume_depth: int

    # The user turn this proposal answered. Recorded so resumption need not
    # walk backwards for it, which a pruned session answers wrongly.
    origin_request: str
    devices: list[dict[str, Any]]
    scene: ScenePayload
    scene_yaml: str
    scene_id: str
    scene_status: str  # "pending" | "saved" | "declined" | "refining"
    quick_actions: list[QuickAction]
    command_approval: CommandApprovalProposal
    # "pending" | "approved" | "denied" | "expired" — set on assistant messages
    # whose intent is "command_approval". The chat WS handler updates this
    # when the user clicks one of the approval-row buttons.
    approval_status: str
    # The outcome of adding or removing Frigate cameras, which the panel shows
    # as a card in place of the message text (frigate/setup.py result_for).
    frigate_result: FrigateResult
    # The question about a camera's descriptions, and on the first one what
    # they add, which the panel shows in place of the message text.
    describe_card: DescribeCard
    # The face-recognition guide's question, or its card for adding people.
    faces_card: FacesCard


class SessionGuide(TypedDict):
    """The heading a guided conversation opens with, above its messages."""

    icon: str
    title: str
    subtitle: str
    banner: str  # a name in SESSION_GUIDE_BANNERS


class SessionData(TypedDict):
    """A full chat session with messages."""

    id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[ChatMessage]
    guide: NotRequired[SessionGuide]
    # Home Assistant user id (panel) or ``mcp:<caller>`` (MCP). Absent on
    # sessions stored before owners existed — those are the HA owner's.
    owner: NotRequired[str]


# ── Insights: Layer 1 (health signals) ────────────────────────────────


class HealthSignal(TypedDict):
    """A single deduplicated health observation about a device/entity/integration.

    Produced by ``health_monitor`` (Layer 1), persisted in ``health_store``.
    Deterministic, LLM-free, and safe to hand to the Selora OS host. The
    ``signal_id`` is derived from ``(kind, target)`` so re-detection of the
    same problem upserts one record and bumps ``count`` rather than piling up
    duplicates.
    """

    signal_id: str
    kind: str  # unavailable|flapping|silent|stale|battery_low|integration_error
    severity: str  # info|warning|critical
    target: str  # entity_id | device_id | integration domain
    target_kind: str  # "entity" | "device" | "integration"
    device_id: NotRequired[str | None]  # entity target's device; None otherwise
    area_name: str
    evidence: dict[str, Any]
    first_seen: str  # ISO-8601
    last_seen: str  # ISO-8601
    count: int
    status: str  # active|resolved|acknowledged


class HealthIssue(TypedDict, total=False):
    """One Health-view problem as announced in a health issue event."""

    issue_id: str  # "<check>:<device_id | entity_id | link>", stable per problem
    check: str  # offline_devices | low_batteries | integration_errors | ...
    severity: str
    title: str
    detail: str
    device_id: str | None
    entities: list[str]
    link: str
    since: str  # ISO-8601, when an audit first found it
    active_issues: int  # confirmed issues once this event applied


class HealthIssueRecord(TypedDict):
    """Tracker bookkeeping for one issue, persisted in the health store."""

    # pending: seen, not yet confirmed. announced: raised event fired.
    # baseline: present when its check first succeeded; never announced.
    state: str
    since: str
    missing_since: str | None
    issue: HealthIssue


class HealthEventState(TypedDict):
    """The issue tracker's persisted state (``health_events``)."""

    # check_id -> last_scan it last processed; a check is in it once its
    # standing issues were baselined.
    scans: dict[str, str]
    issues: dict[str, HealthIssueRecord]


class CredentialRecord(TypedDict, total=False):
    """One config entry's credential history (``health_store`` ``credentials``)."""

    domain: str
    fingerprint: str  # truncated SHA-256 of the entry's data, never the data
    since: str  # ISO-8601: when the current credentials appeared
    failed: bool  # HA already asked to sign in again with these credentials
    lifetimes: list[float]  # seconds the last few credentials lasted, oldest first
    # Seconds these credentials lasted before HA asked to sign in again; kept
    # only once new credentials prove the old ones expired.
    pending_lifetime: float


class LoopStall(TypedDict, total=False):
    """One freeze of Home Assistant's event loop (``loop_watchdog``)."""

    at: str  # ISO-8601 UTC, when it began
    seconds: float
    samples: int  # stack samples taken during it; 0 = nobody named
    domain: str  # the integration whose code was running
    custom: bool  # a custom (HACS / hand-installed) integration
    where: str  # "coordinator.py:142 in _fetch", inside that integration
    blocked_in: str  # the innermost frame: the call it was waiting on


class HealthStoreData(TypedDict):
    """Persisted shape of ``health_store``."""

    signals: dict[str, HealthSignal]
    meta: dict[str, Any]  # export_sequence, last_scan, ...


# ── Insights: Layer 2 (advisor) ───────────────────────────────────────


class Insight(TypedDict):
    """A user-facing insight: a reported issue, a suggested fix, or an
    improvement idea. Produced by ``insights`` (Layer 2) from health signals,
    detected patterns, and the home snapshot.
    """

    insight_id: str
    kind: str  # "issue" | "fix" | "improvement"
    severity: str  # info|warning|critical
    title: str
    detail: str
    linked_signals: list[str]  # HealthSignal.signal_id values
    suggested_action: dict[str, Any]  # automation payload / config action / doc link
    source: str  # "deterministic" | "llm"
    created_at: str  # ISO-8601
    status: str  # new|acknowledged|resolved|dismissed


class Finding(TypedDict, total=False):
    """A deterministic Insights check result, rendered as an audit card.

    Produced by ``insights_checks`` with NO model involvement — the message is
    templated and the entities are exact ground truth (contrast the retired
    free-form LLM audit, which speculated). Field names match the audit
    recommendation card so findings render through the existing surface.
    """

    check_id: str  # which check produced it (e.g. "duplicate_automations")
    severity: str  # critical | warning | info
    category: str  # issue | fix | improvement
    title: str
    detail: str
    entities: list[str]  # clickable entity_ids, exact
    action: str | None  # short imperative, or None
    device_id: str | None  # device this concerns (enables per-device Ignore)
    link: str  # optional deep-link URL (e.g. an integration's Settings page)
    link_label: str  # label for ``link``
    ask_ai: bool  # False: nothing for an AI to look into (no Ask buttons); default True
    update_entity: str  # update findings whose entity can install: the card's Update button
    restarts_home_assistant: bool  # installing it (Core, OS) restarts Home Assistant
    offline_seconds: int  # offline findings: how long the device has been down
    removable: bool  # offline long enough AND its integration can delete it
    device_name: str  # bare device name, for the delete confirmation (removable only)
    score_points: float  # points this finding took off the health score (set by scoring)
    repair: RepairRef  # repairs findings: the HA issue Ignore ignores (not an exclude)
    repairs: list[RepairRef]  # integration_errors: the repairs about it, told on this card
    technical: list[TechnicalDetail]  # for a developer: shown collapsed, sent with Ask


class TechnicalDetail(TypedDict, total=False):
    """One line of a finding's collapsed technical details."""

    label: str
    value: str
    code: bool  # a file, function or id: shown monospace
    time: bool  # an ISO timestamp: shown in the viewer's locale and time zone


class RepairRef(TypedDict):
    """Which Home Assistant repair a finding is: the issue registry's key."""

    domain: str  # the integration that raised it
    issue_id: str


class CheckResult(TypedDict):
    """One check's outcome, so the panel can show the full assessment — every
    check that ran, whether it's clear, and what it found."""

    check_id: str
    title: str  # what the check assesses, user-facing
    kind: str  # "deterministic" | "model"
    status: str  # "clear" | "issues"
    findings: list[Finding]


class ScoreContribution(TypedDict):
    """One finding's contribution to the health score — how many points it
    subtracted, so the panel can explain "why this score"."""

    check_id: str
    title: str  # user-facing label (the finding's title)
    target: str  # device_id or entity_id the points are attributed to
    severity: str  # critical | warning | info
    points: float  # points subtracted (rounded to 1 dp)
    family: str  # "fleet" (per-device outage share) | "other" (fixed-severity)


class ScoreFleetShare(TypedDict):
    """The fleet-fraction inputs behind the device-outage penalty."""

    affected: int  # affected devices counted (deduped)
    size: int  # active-fleet denominator
    fraction: float  # affected weight / fleet size, clamped to 1.0


class ScoreSection(TypedDict):
    """Per-check roll-up of the score impact — one row per section (mirrors the
    checklist cards) so the panel reports "Devices offline: -30.3 (14)" instead
    of 14 identical per-device rows."""

    check_id: str
    title: str  # the check's section title (e.g. "Devices offline")
    points: float  # total points this section subtracted
    count: int  # findings folded into it
    family: str  # "fleet" (per-device outage share) | "other" (fixed-severity)


class ScoreBreakdown(TypedDict):
    """Transparent decomposition of the deterministic health score: the number
    plus per-section roll-ups, per-finding rows, and per-family totals."""

    score: int  # 0-100 (100 = nothing flagged)
    device_penalty: float  # total fleet-outage penalty
    other_penalty: float  # total fixed-severity penalty (integrations/hygiene)
    fleet: ScoreFleetShare
    sections: list[ScoreSection]  # per-check roll-up, biggest impact first
    contributions: list[ScoreContribution]  # per-finding, biggest impact first


# ── Insights: export handoff to the Selora OS host ────────────────────


class InsightsHealth(TypedDict):
    """The deterministic health score as exported alongside the roster.

    A roll-up of :class:`ScoreBreakdown` minus its ``contributions`` (the
    per-finding rows stay local — see ``_health_block``). ``score`` is ``None``
    when no audit has run yet, which a consumer must read as *unknown* rather
    than as a healthy 100.
    """

    score: int | None  # 0-100 (100 = nothing flagged), None = not computed yet
    band: str  # A-F letter band for the score, "" when there is no score
    computed_at: str | None  # ISO-8601 of the audit behind the score (VM clock)
    device_penalty: float  # total fleet-outage penalty
    other_penalty: float  # total fixed-severity penalty (integrations/hygiene)
    fleet: ScoreFleetShare
    sections: list[ScoreSection]  # per-check roll-up, biggest impact first


class SystemLogMessage(TypedDict):
    """One redacted message of a system_log entry (see system_log_export)."""

    fingerprint: str  # sha256(logger + "\n" + template)[:16]
    template: str  # the message with addresses, names and numbers replaced


class SystemLogEntry(TypedDict):
    """One deduplicated system_log entry, as exported."""

    domain: str | None  # attributed integration, None when nothing claims the logger
    logger: str
    level: str  # WARNING | ERROR | CRITICAL
    count: int  # repetitions since Core started
    first_occurred: str | None  # ISO-8601 UTC
    last_occurred: str | None  # ISO-8601 UTC
    exception: str | None  # exception class only, never its message
    messages: list[SystemLogMessage]


class SystemLogBlock(TypedDict):
    """The envelope's ``system_log``; absent when it could not be read."""

    collected_at: str
    truncated: bool
    entries: list[SystemLogEntry]


class InsightsArtifactRef(TypedDict):
    """Pointer + integrity metadata for the immutable export artifact."""

    path: str  # relative to the manifest directory
    sha256: str
    size_bytes: int
    encoding: str  # "gzip" | "none"


class InsightsExportManifest(TypedDict):
    """The atomic pointer the host reads first. Written last (commit point).

    Answers, for the host: *which file, is it OK, what schema, is it fresh.*
    """

    schema_version: int
    sequence: int
    status: str  # "complete" | "partial"
    generated_at: str  # ISO-8601 (VM clock)
    cadence_seconds: int
    next_expected_at: str  # ISO-8601 (VM clock)
    artifact: InsightsArtifactRef
    summary: dict[str, int]
    producer: dict[str, str]  # integration_version, ha_version, installation_id?
    collection: dict[str, Any]  # status, partial_reason


class CameraDetect(TypedDict):
    """The size and rate Frigate analyses a camera at."""

    width: int | None
    height: int | None
    fps: int | float | None


class CameraStream(TypedDict):
    """One of a camera's Frigate inputs, as Frigate's ffprobe measured it."""

    roles: list[str]  # record | detect | audio
    width: int | None  # None when it was not measured or did not answer
    height: int | None
    codec: str | None  # "h264" | "h265" | ... ; None when unknown
    readable: bool | None  # False: Frigate's ffprobe got no answer; None: not probed yet


class CameraStats(TypedDict, total=False):
    """A camera's live rates and CPU, from Frigate's statistics."""

    camera_fps: float
    process_fps: float
    skipped_fps: float
    detection_fps: float
    detect_cpu: float  # % of one core: the camera's detection process
    decode_cpu: float  # % of one core: its FFmpeg
    # The whole hub, the same on every camera: what says whether it has room.
    system_cpu: float  # % of the whole system
    detector_load: float  # share of the frames a second the detectors can analyse


class CameraReport(TypedDict):
    """How Frigate analyses one camera, and what is wrong with it.

    ``issues`` is the alertable part: stable codes, each also a Health finding.
    Reported whether or not the owner ignored the finding on the Health page.
    """

    frigate_name: str
    name: str
    device_id: str | None  # roster.devices[].id of the Frigate camera, when HA has it
    entity_id: str | None  # its camera.* entity
    enabled: bool
    detect: CameraDetect
    streams: list[CameraStream]
    streams_measured_at: str | None  # ISO-8601 of the last ffprobe, None before one
    stats: CameraStats
    issues: list[str]


class InsightsEnvelope(TypedDict):
    """The full payload inside the gzipped artifact — both layers + context."""

    schema_version: int
    sequence: int
    generated_at: str
    signals: list[HealthSignal]
    insights: list[Insight]
    health: InsightsHealth
    inventory: dict[str, int]
    roster: HomeRoster
    collection: dict[str, Any]
    battery_forecast: NotRequired[BatteryForecast]
    cameras: NotRequired[list[CameraReport]]


class BatteryDepletionRange(TypedDict):
    """The window the battery is expected to reach 0% in."""

    earliest: str  # UTC ISO-8601, from the steepest plausible drain
    latest: str  # UTC ISO-8601, from the shallowest; capped at the forecast horizon


class BatteryForecastItem(TypedDict):
    """When one replaceable battery is expected to run out."""

    entity_id: str
    device_id: str  # matches RosterDevice.id
    level: int  # current %
    drain_per_day: float  # % per day, always positive
    depleted_at: str  # UTC ISO-8601 estimate of reaching 0%
    depleted_range: BatteryDepletionRange
    confidence: str  # low | medium | high
    since: str  # UTC ISO-8601 start of the fitted series (last replacement)
    points: int  # distinct readings fitted


class BatteryForecast(TypedDict):
    """Battery depletion forecasts, soonest first. Only forecastable batteries
    appear; an empty ``items`` means none could be forecast."""

    generated_at: str  # UTC ISO-8601 of the computation (cached up to 6h)
    items: list[BatteryForecastItem]


# ── Insights: the full home roster (schema v2) ────────────────────────
# A complete "what's running, what's not" inventory for the Selora OS host /
# Connect. Unlike the anonymous PostHog telemetry (counts only), this is the
# user's own home going to their own account, keyed by installation_id — so it
# carries identities + state. SAFE_ATTRIBUTES filtering still applies.


class RosterIntegration(TypedDict):
    """One configured integration and whether it loaded."""

    domain: str
    name: str  # human manifest name (e.g. "National Weather Service (NWS)")
    title: str
    state: str  # loaded | setup_error | setup_retry | not_loaded | migration_error
    devices: int
    entities: int
    has_issue: bool  # an active HA repair issue targets this domain
    custom: bool  # custom component (not built into Home Assistant)
    url: str  # manifest documentation URL (e.g. integration docs page), "" if unknown
    version: str  # manifest version (custom components); "" for core/unversioned
    reason: str  # redacted reason a failed entry gave; "" when loaded or none given


class RosterDevice(TypedDict):
    """One device and its availability rollup."""

    id: str
    name: str
    manufacturer: str
    model: str
    area: str
    integration: str
    disabled: bool
    entities: int
    unavailable_entities: int  # ENABLED, visible entities with no usable state
    disabled_entities: int  # intentionally-off entities (neutral, not broken)
    url: str  # device configuration_url (e.g. add-on homepage), "" if none
    transient: bool  # BLE beacon / presence advert (out-of-range != broken)
    # Hardware identity, so Connect can match a saved pairing code to the device.
    serial_number: str | None
    created_at: str | None  # ISO 8601 registry creation; None if never recorded
    matter: RosterMatterIds | None  # only for a directly commissioned Matter node
    connections: list[list[str]]  # [[type, value]], e.g. [["mac", "aa:bb:…"]]


class RosterMatterIds(TypedDict):
    """Vendor and product ID from a Matter node's Basic Information cluster."""

    vendor_id: int
    product_id: int


class RosterApp(TypedDict):
    """One installed Supervisor app (formerly "add-on") and its version state.

    Present only on supervised installs; the list is empty otherwise.
    """

    slug: str
    name: str
    version: str  # installed version; "" if the Supervisor didn't report one
    version_latest: str  # latest available version; "" if unknown
    update_available: bool
    state: str  # started | stopped | startup | error | unknown
    url: str  # app homepage / management URL, credential-stripped; "" if none
    # The store the app was installed from. The Supervisor keys an app to its
    # store by an opaque slug ("core", "local", or a hash), so the slug itself
    # is resolved against the store list here and never exported -- a consumer
    # gets the store as it is displayed, not a key it cannot interpret.
    repository_name: str  # e.g. "Home Assistant Community Store"; "" if unknown
    repository_url: str  # store homepage, credential-stripped; "" for core/local
    repository_maintainer: str  # store author; "" if unknown


class RosterEntity(TypedDict):
    """One entity with its current state and availability."""

    entity_id: str
    name: str
    domain: str
    device_class: str
    area: str
    state: str
    available: bool  # False when unavailable/unknown/disabled/no-state
    last_changed: str | None
    disabled: bool
    hidden: bool
    device_id: str | None  # device this entity belongs to, or None
    # ``update`` entities only: HA's installed_version / latest_version.
    installed_version: NotRequired[str | None]
    latest_version: NotRequired[str | None]


class RosterAutomation(TypedDict):
    """One automation and whether it's running."""

    entity_id: str
    name: str
    enabled: bool
    selora: bool  # Selora-generated (by id prefix / alias)
    last_triggered: str | None


class RosterScript(TypedDict):
    """One script entity."""

    entity_id: str
    name: str
    state: str
    last_triggered: str | None


class RosterScene(TypedDict):
    """One scene entity."""

    entity_id: str
    name: str


class RosterRepair(TypedDict):
    """One open (not ignored) Home Assistant repair, its text in English."""

    domain: str  # the integration that raised it
    issue_domain: str  # the integration it is about (often the same)
    # issue_domain is failing: Health tells this repair on that integration's
    # card (integration_errors), never as a Repairs finding of its own
    integration_failing: bool
    issue_id: str
    severity: str  # critical | error | warning
    title: str
    description: str  # "" when the issue has none
    fixable: bool  # HA offers a fix flow for it
    learn_more_url: str  # "" when none
    breaks_in_ha_version: str  # "" when none
    created: str | None  # ISO-8601, when HA first raised it
    entities: list[str]  # existing entities its text names


class HomeRoster(TypedDict):
    """The complete device-plane inventory shipped in the export envelope."""

    integrations: list[RosterIntegration]
    repairs: NotRequired[list[RosterRepair]]  # most severe first; absent when unreadable
    apps: list[RosterApp]  # Supervisor apps (add-ons); empty on unsupervised installs
    devices: list[RosterDevice]
    entities: list[RosterEntity]
    automations: list[RosterAutomation]
    scripts: list[RosterScript]
    scenes: list[RosterScene]
    truncated: bool  # True when entity rows hit INSIGHTS_ROSTER_MAX_ENTITIES
    unavailable_total: int  # enabled, visible entities with no usable state
    disabled_total: int  # intentionally-off entities across the home


class MatterNode(TypedDict, total=False):
    """A device's place on the Matter fabric, read from its registry identifier."""

    node_id: int  # what the Matter server and its dashboard call "Node 31"
    node_hex: str  # the same id in hex ("0x1F"), as Thread and fabric views print it
    fabric: str  # compressed fabric id, 16 hex digits
    bridged_endpoint: int  # set when the device sits behind a bridge node


class ThreadLink(TypedDict, total=False):
    """One entry of a Thread node's neighbour table."""

    ext_address: str  # 16 hex digits
    rloc16: int
    lqi: int
    avg_rssi: int  # dBm
    last_rssi: int  # dBm
    rx_on_when_idle: bool  # False: a sleepy device
    is_child: bool  # the neighbour is this node's child


class ThreadNode(TypedDict, total=False):
    """A Matter node's own view of the Thread mesh."""

    role: str
    ext_address: str
    channel: int
    network_name: str
    links: list[ThreadLink]
