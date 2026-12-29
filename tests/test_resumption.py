"""Continuing the work a confirmed card left unfinished.

A turn that proposes a confirmation card ENDS there: the tool loop
short-circuits on `requires_approval`, and the handler that runs after the
button appends one line and stops. So "create a dashboard for the Office with
my Office devices" created an empty dashboard and dropped the rest, silently,
while the transcript read as complete.

Resumption is the general fix. The model declares what remains, the card shows
it, and confirming re-enters the streaming chat path to finish the job.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai import (
    _NOTHING_LEFT,
    _resume_request,
    scene_acceptance_resumes,
)
from custom_components.selora_ai.tool_executor import ToolExecutor


def _approved(**approval: Any) -> list[dict[str, Any]]:
    base: dict[str, Any] = {
        "proposal_id": "p1",
        "approval_kind": "client_action",
        "remaining_intent": "add the Office lights",
        "resume_depth": 0,
    }
    base.update(approval)
    return [
        {"role": "user", "content": "office dashboard with my devices"},
        {
            "role": "assistant",
            "content": "Nothing has been created yet.",
            "command_approval": base,
            "approval_status": approval.pop("_status", "approved"),
        },
    ]


def _messages(status: str = "approved", **approval: Any) -> list[dict[str, Any]]:
    out = _approved(**approval)
    out[1]["approval_status"] = status
    return out


# ── The trigger ─────────────────────────────────────────────────────────────


def test_an_approved_card_with_work_left_resumes() -> None:
    directive, error = _resume_request(_messages(), "p1")
    assert error is None
    assert directive is not None
    # It names what is left and forbids redoing what just happened.
    assert "add the Office lights" in directive
    assert "do not repeat the step that just completed" in directive


def test_a_denied_card_does_not_resume() -> None:
    """The user said no. Continuing anyway is the opposite of asking."""
    directive, error = _resume_request(_messages("denied"), "p1")
    assert directive is None
    assert "not approved" in error


def test_a_pending_card_does_not_resume() -> None:
    directive, error = _resume_request(_messages("pending"), "p1")
    assert directive is None
    assert "not approved" in error


def test_a_service_approval_with_nothing_left_does_not_resume() -> None:
    """ "Unlock the front door" IS the whole request — it is done when it runs.
    Replaying it would put a model round on the hottest path in the product for
    nothing, which is why the fallback is not applied here."""
    messages = _messages(remaining_intent=None)
    messages[1]["command_approval"]["approval_kind"] = "delete"
    directive, error = _resume_request(messages, "p1")
    assert directive is None
    assert "nothing left" in error


def test_a_client_action_with_nothing_declared_replays_the_request() -> None:
    """A client action exists BECAUSE the thing it makes does not exist yet, so
    it is a first step by construction — and this is the case the fallback was
    written for: "create a dashboard for the Office WITH my Office devices" is
    where all of this started."""
    messages = _messages(remaining_intent=None)
    assert messages[1]["command_approval"]["approval_kind"] == "client_action"

    directive, error = _resume_request(messages, "p1")

    assert error is None
    assert "office dashboard with my devices" in directive
    assert "If nothing is outstanding" in directive


def test_an_unknown_proposal_is_refused() -> None:
    directive, error = _resume_request(_messages(), "nope")
    assert directive is None
    assert "No such proposal" in error


# ── The cap ─────────────────────────────────────────────────────────────────


def test_a_resumed_card_cannot_resume_again() -> None:
    """Depth 1 is stamped on any card a resumed turn proposes. Without the cap
    a model that keeps proposing one more step runs unbounded on the user's
    account, each round costing them tokens."""
    directive, error = _resume_request(_messages(resume_depth=1), "p1")
    assert directive is None
    assert "already been continued" in error


@pytest.mark.parametrize("depth", [1, 2, 7])
def test_the_cap_holds_at_any_depth(depth: int) -> None:
    _, error = _resume_request(_messages(resume_depth=depth), "p1")
    assert "already been continued" in error


def test_a_missing_depth_reads_as_zero() -> None:
    """Proposals stored before this shipped have no `resume_depth`, and a
    KeyError or a refusal would both be wrong — they are first-generation."""
    messages = _messages()
    del messages[1]["command_approval"]["resume_depth"]
    directive, error = _resume_request(messages, "p1")
    assert error is None
    assert directive is not None


# ── Nothing is trusted from the client ──────────────────────────────────────


def test_the_directive_comes_from_the_store_not_the_caller() -> None:
    """The panel sends an id and nothing else. It could type any message it
    likes anyway, but it must not be able to bypass the approval or the cap."""
    import inspect

    source = inspect.getsource(_resume_request)
    # Reads the stored proposal only.
    assert "stored_messages" in source
    assert "msg[" not in source


# ── The model has to be able to declare it ──────────────────────────────────


async def test_create_dashboard_reports_the_remaining_work(hass: HomeAssistant) -> None:
    result = await ToolExecutor(hass, None, is_admin=True).execute(
        "create_dashboard",
        {"title": "Office", "remaining_intent": "add the Office lights and climate"},
    )
    assert result["remaining_intent"] == "add the Office lights and climate"
    # Turn metadata, not something the panel executes.
    assert "remaining_intent" not in result["client_action"]


async def test_no_declared_work_means_no_resumption(hass: HomeAssistant) -> None:
    result = await ToolExecutor(hass, None, is_admin=True).execute(
        "create_dashboard", {"title": "Office"}
    )
    # Absent, not null: the key exists only when there is something to say.
    assert "remaining_intent" not in result


async def test_the_declaration_is_sanitized(hass: HomeAssistant) -> None:
    """It is echoed onto the card and back into a later prompt."""
    result = await ToolExecutor(hass, None, is_admin=True).execute(
        "create_dashboard",
        {"title": "Office", "remaining_intent": "x" * 400},
    )
    assert len(result["remaining_intent"]) <= 200


def test_the_approval_carries_it_to_the_card() -> None:
    """The turn that declared it is over by the time the button is pressed, so
    it has to be on the persisted proposal — nothing else remembers."""
    from custom_components.selora_ai.llm_client.command_policy import (
        synthesize_approval_from_tool_log,
    )

    result = synthesize_approval_from_tool_log(
        {"intent": "answer", "response": "Right."},
        [
            {
                "tool": "create_dashboard",
                "arguments": {},
                "result": {
                    "requires_approval": True,
                    "remaining_intent": "add the Office lights",
                    "client_action": {
                        "kind": "create_dashboard",
                        "title": "Office",
                        "label": "Create the Office dashboard at /office",
                    },
                },
            }
        ],
        None,
    )

    approval = result["command_approval"]
    assert approval["remaining_intent"] == "add the Office lights"
    assert approval["resume_depth"] == 0


# ── The transcript stays the user's own ─────────────────────────────────────


async def test_a_resumption_persists_no_user_message(hass: HomeAssistant) -> None:
    """The directive is written by the SERVER. Storing it would put words in
    the user's mouth in their own transcript, and every later turn would read
    it back as something they said — which is also how a model ends up
    "remembering" instructions nobody gave it."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    # The harness only learns its session id from a turn, and this test seeds
    # the session BEFORE the turn — a resumption always follows one.
    harness.session_id = "sess-resume"
    await harness.store.append_message(harness.session_id, "user", "office dashboard")
    await harness.store.append_message(
        harness.session_id,
        "assistant",
        "Nothing has been created yet.",
        intent="command_approval",
        command_approval={
            "proposal_id": "p1",
            "approval_kind": "client_action",
            "remaining_intent": "add the Office lights",
            "resume_depth": 0,
            "calls": [],
        },
        approval_status="approved",
    )

    before = await harness.messages()
    turn = await harness.stream(
        "",
        chunks="Added the Office lights.",
        tool_calls=[{"tool": "insert_dashboard_card", "arguments": {}, "result": {}}],
        resume_proposal_id="p1",
    )
    after = await harness.messages()

    # The model was asked to continue, with the declared remainder.
    asked = turn.asked
    assert "add the Office lights" in str(asked.get("user_message") or asked)
    # One new message, and it is the assistant's.
    assert len(after) == len(before) + 1
    assert after[-1]["role"] == "assistant"
    # Nowhere in the transcript did the user "say" the directive.
    assert not any(
        m["role"] == "user" and "Continue with what was left" in (m.get("content") or "")
        for m in after
    )


async def test_a_card_proposed_by_a_resumption_is_capped(hass: HomeAssistant) -> None:
    """Depth 1, so it cannot be continued again. Stamped where the turn knows
    it is a resumption, onto the payload that gets PERSISTED — the resume check
    reads the stored proposal, not the in-flight one."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    # The harness only learns its session id from a turn, and this test seeds
    # the session BEFORE the turn — a resumption always follows one.
    harness.session_id = "sess-resume"
    await harness.store.append_message(harness.session_id, "user", "office dashboard")
    await harness.store.append_message(
        harness.session_id,
        "assistant",
        "Nothing has been created yet.",
        intent="command_approval",
        command_approval={
            "proposal_id": "p1",
            "approval_kind": "client_action",
            "remaining_intent": "add the Office lights",
            "resume_depth": 0,
            "calls": [],
        },
        approval_status="approved",
    )

    await harness.stream(
        "",
        chunks=(
            '```json\n{"intent": "command_approval", "response": "Confirm?", '
            '"command_approval": {"calls": [{"service": "lock.unlock", '
            '"entity_id": "lock.front"}]}}\n```'
        ),
        session_id=harness.session_id,
        resume_proposal_id="p1",
    )

    messages = await harness.messages()
    new_approval = messages[-1].get("command_approval")
    assert new_approval is not None, messages[-1]
    assert new_approval["resume_depth"] == 1
    # And the resolver refuses it even once approved — which is the cap. (An
    # unapproved card is refused for the other reason, so approve it first or
    # the assertion proves nothing.)
    await harness.store.set_approval_status(harness.session_id, len(messages) - 1, "approved")
    _, error = _resume_request(await harness.messages(), new_approval["proposal_id"])
    assert "already been continued" in error


# ── Deletions are steps too ─────────────────────────────────────────────────


DELETE_TOOLS = [
    "delete_automation",
    "delete_scene",
    "delete_group",
    "delete_area",
    "delete_floor",
    "delete_category",
    "delete_script",
    "delete_label",
]


@pytest.mark.parametrize("tool", DELETE_TOOLS)
def test_every_delete_tool_can_declare_remaining_work(tool: str) -> None:
    """ "Delete the old scene and rebuild it" is one request. Miss a tool here
    and its deletions silently become the whole turn."""
    from custom_components.selora_ai.tool_registry import TOOL_MAP

    assert "remaining_intent" in {p.name for p in TOOL_MAP[tool].params}


def test_the_delete_card_carries_the_declaration() -> None:
    from custom_components.selora_ai.llm_client.command_policy import (
        synthesize_approval_from_tool_log,
    )

    result = synthesize_approval_from_tool_log(
        {"intent": "answer", "response": "Right."},
        [
            {
                "tool": "delete_scene",
                "arguments": {},
                "result": {
                    "requires_approval": True,
                    "remaining_intent": "rebuild it with the new schedule",
                    "delete": {
                        "kind": "scene",
                        "target_id": "movie",
                        "entity_id": "scene.movie",
                        "label": "Movie Night",
                    },
                },
            }
        ],
        None,
    )

    approval = result["command_approval"]
    assert approval["approval_kind"] == "delete"
    assert approval["remaining_intent"] == "rebuild it with the new schedule"
    assert approval["resume_depth"] == 0


async def test_the_declaration_rides_on_any_carded_tool(hass: HomeAssistant) -> None:
    """Lifted once in the executor rather than in each handler. Those handlers
    are the `_preview_delete_*` functions, which MCP shares — and eight copies
    is eight chances for the next delete tool to be the one that forgets."""
    from homeassistant.helpers import area_registry as ar

    ar.async_get(hass).async_create("Study")

    result = await ToolExecutor(hass, None, is_admin=True).execute(
        "delete_area",
        {"area": "Study", "remaining_intent": "recreate it on the first floor"},
    )

    assert result.get("requires_approval") is True, result
    assert result["remaining_intent"] == "recreate it on the first floor"


async def test_a_tool_that_executes_now_declares_nothing(hass: HomeAssistant) -> None:
    """Only a result that is asking for approval can be resumed from. Anywhere
    else there is no card to come back from, and the field would advertise a
    continuation that never arrives."""
    hass.states.async_set("light.office", "off")

    result = await ToolExecutor(hass, None, is_admin=True).execute(
        "get_entity_state",
        {"entity_id": "light.office", "remaining_intent": "should be ignored"},
    )

    assert "remaining_intent" not in result


async def test_mcp_previews_are_untouched(hass: HomeAssistant) -> None:
    """The reason the lift is in the executor. MCP has no panel, so no card and
    nothing to resume — the shared preview must not grow a chat-only field."""
    from homeassistant.helpers import area_registry as ar

    from custom_components.selora_ai.mcp_server.registry import _preview_delete_area

    ar.async_get(hass).async_create("Study")
    result = await _preview_delete_area(hass, {"area": "Study", "remaining_intent": "recreate it"})
    assert result.get("requires_approval") is True, result
    assert "remaining_intent" not in result


# ── A scene is proposed, not carded — same question, different door ─────────


def _scene_messages(status: str = "saved", **extra: Any) -> list[dict[str, Any]]:
    message: dict[str, Any] = {
        "role": "assistant",
        "content": "I can create the scene.",
        "scene": {"name": "Office Fan And Lights"},
        "scene_status": status,
        "scene_id": "selora_scene_office",
        "remaining_intent": "add a tile for it to the Office dashboard",
    }
    message.update(extra)
    return [{"role": "user", "content": "make a scene and add it"}, message]


def test_an_accepted_scene_continues_the_request() -> None:
    """ "Create a scene AND add it to the dashboard" is one request. The turn
    ended at the card and the scene entity did not exist until the user
    accepted, so acceptance is the first moment the rest can be done — and
    before this the model said "once it's created, I'll add a dashboard tile"
    and then never did."""
    directive, error = _resume_request(_scene_messages(), "selora_scene_office")

    assert error is None
    assert "add a tile for it to the Office dashboard" in directive


def test_a_declined_scene_does_not_continue() -> None:
    directive, error = _resume_request(_scene_messages("declined"), "selora_scene_office")
    assert directive is None
    assert "not saved" in error


def test_an_undeclared_remainder_replays_the_request() -> None:
    """Three times running the model announced the follow-up in PROSE — "once
    you accept the scene below, I can add its dashboard tile" — and left
    `remaining_intent` unset, so the work it had just promised was dropped and
    the user retyped it by hand. Asking more firmly did not fix it, so the
    declaration is no longer required."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]

    directive, error = _resume_request(messages, "selora_scene_office")

    assert error is None
    # The user's own words go back, not a guess at what is left.
    assert "make a scene and add it" in directive
    # And the model is told what to do when nothing is left, or it will invent
    # work to justify the round.
    assert "If nothing is outstanding" in directive


def test_an_edited_scene_does_not_replay_the_edit() -> None:
    """An edit to a scene is the whole request. Replayed once the edit was
    saved, "add the bed light at 15%" read as a command and the light came on."""
    messages = _scene_messages(refine_scene_id="selora_scene_office")
    del messages[1]["remaining_intent"]

    directive, error = _resume_request(messages, "selora_scene_office")

    assert directive is None
    assert "nothing left" in error
    assert scene_acceptance_resumes(messages[1]) is False


def test_an_edited_scene_with_declared_work_continues() -> None:
    messages = _scene_messages(refine_scene_id="selora_scene_office")

    directive, error = _resume_request(messages, "selora_scene_office")

    assert error is None
    assert "add a tile for it to the Office dashboard" in directive
    assert scene_acceptance_resumes(messages[1]) is True


def test_the_replay_uses_the_users_last_words() -> None:
    """A session is a conversation: the request the proposal came from is the
    latest one, not whatever opened the session an hour earlier."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]
    messages.insert(0, {"role": "user", "content": "something from an hour ago"})

    directive, _ = _resume_request(messages, "selora_scene_office")

    assert "make a scene and add it" in directive
    assert "an hour ago" not in directive


def test_a_declared_remainder_still_wins() -> None:
    """It is precise, so the continuation knows exactly what to do and the
    no-op round is avoided."""
    directive, _ = _resume_request(_scene_messages(), "selora_scene_office")
    assert "add a tile for it to the Office dashboard" in directive
    assert "If nothing is outstanding" not in directive


def test_the_scene_handle_is_the_id_not_a_position() -> None:
    """Accepting returns the scene_id, and message indices shift as a session
    is pruned — so the id is the only stable handle."""
    _, error = _resume_request(_scene_messages(), "some_other_scene")
    assert "No such proposal" in error


# ── The replay must belong to the proposal, and the cap must be recorded ────


def test_the_replay_uses_the_request_behind_the_proposal() -> None:
    """A card can sit unaccepted while the conversation moves on: ask for a
    scene, leave it, ask three other things, then tap Accept. Scanning from the
    END of the session replays the newest message, resuming a request the user
    never connected to that card."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]
    messages += [
        {"role": "user", "content": "actually, what is the temperature upstairs?"},
        {"role": "assistant", "content": "21 degrees."},
        {"role": "user", "content": "turn the porch light off"},
        {"role": "assistant", "content": "Done."},
    ]

    directive, error = _resume_request(messages, "selora_scene_office")

    assert error is None
    assert "make a scene and add it" in directive
    assert "temperature upstairs" not in directive
    assert "porch light" not in directive


def test_a_scene_from_a_resumed_turn_cannot_be_resumed() -> None:
    """The cap used to rest on `remaining_intent` being absent. That stopped
    working the moment absence became the ordinary case that replays the
    request — an unstamped scene from a resumed turn would be resumable, and
    the chain would never end."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]
    messages[1]["resume_depth"] = 1

    directive, error = _resume_request(messages, "selora_scene_office")

    assert directive is None
    assert "already been continued once" in error


def test_the_replay_reads_the_request_off_the_proposal() -> None:
    """Pruning keeps the session's FIRST message pinned ahead of the latest 99,
    so a proposal that survives at the head of that tail has its own request
    gone. Scanning backwards then lands on the pinned message — an unrelated
    request from the start of the conversation, replayed as though the user had
    just made it. The proposal carries what it answered."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]
    messages[1]["origin_request"] = "make a scene and add it to the dashboard"
    # What pruning leaves behind: the pinned first message, then the tail.
    messages[0] = {"role": "user", "content": "what is the humidity in the loft?"}

    directive, error = _resume_request(messages, "selora_scene_office")

    assert error is None
    assert "make a scene and add it" in directive
    assert "humidity in the loft" not in directive


def test_a_proposal_written_before_the_field_still_replays() -> None:
    """A card can outlive a deploy. The scan is wrong only under pruning, and
    refusing every older proposal would be worse than the case it guards."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]
    assert "origin_request" not in messages[1]

    directive, error = _resume_request(messages, "selora_scene_office")

    assert error is None
    assert "make a scene and add it" in directive


def test_a_proposal_with_no_request_behind_it_does_not_resume() -> None:
    """Nothing to replay is not a licence to invent one."""
    messages = _scene_messages()
    del messages[1]["remaining_intent"]
    del messages[0]

    directive, error = _resume_request(messages, "selora_scene_office")

    assert directive is None
    assert "no request to continue" in error


def test_the_newest_proposal_with_a_reused_id_wins() -> None:
    """A scene id is a uuid, but a REFINEMENT reuses the id of the scene it
    revises — so a session can hold several saved messages carrying the same
    one. The oldest would answer with its own stale request, or refuse on a
    resume_depth belonging to a proposal the user is not looking at."""
    messages = [
        {"role": "user", "content": "make a movie scene"},
        {
            "role": "assistant",
            "content": "v1",
            "scene": {"name": "Movie"},
            "scene_status": "saved",
            "scene_id": "selora_scene_movie",
            "resume_depth": 1,
        },
        {"role": "user", "content": "brighter, and put it on the dashboard"},
        {
            "role": "assistant",
            "content": "v2",
            "scene": {"name": "Movie"},
            "scene_status": "saved",
            "scene_id": "selora_scene_movie",
        },
    ]

    directive, error = _resume_request(messages, "selora_scene_movie")

    assert error is None, error
    assert "brighter, and put it on the dashboard" in directive
    assert "make a movie scene" not in directive


def test_a_frigate_card_without_a_remainder_does_not_replay_the_request() -> None:
    """Replaying "add the E1 Zoom to Frigate" had the model add it again and
    report the camera it had just added as refused."""
    messages = _messages(
        remaining_intent="", client_actions=[{"kind": "add_frigate_cameras", "plan_id": "x"}]
    )

    directive, error = _resume_request(messages, "p1")

    assert directive is None and error == "That action had nothing left to do."


def test_a_frigate_card_never_resumes_whatever_it_declares() -> None:
    """The model declared the add itself as the remainder, and the resumed
    turn added the Wyze Cam again while Frigate was restarting."""
    messages = _messages(
        remaining_intent="add the Wyze Cam v3 stream to Frigate",
        client_actions=[{"kind": "add_frigate_cameras", "plan_id": "x"}],
    )

    directive, error = _resume_request(messages, "p1")

    assert directive is None and error == "That action had nothing left to do."


def test_the_frigate_tool_takes_no_remaining_intent() -> None:
    from custom_components.selora_ai.tool_registry import TOOL_MAP

    params = {p.name for p in TOOL_MAP["add_cameras_to_frigate"].params}

    assert "remaining_intent" not in params


async def _seed_approved(harness: Any, request: str) -> None:
    harness.session_id = "sess-resume"
    await harness.store.append_message(harness.session_id, "user", request)
    await harness.store.append_message(
        harness.session_id,
        "assistant",
        "Nothing has been done yet.",
        intent="command_approval",
        command_approval={
            "proposal_id": "p1",
            "approval_kind": "client_action",
            "client_actions": [{"kind": "delete_dashboard", "url_path": "cameras"}],
            "resume_depth": 0,
            "calls": [],
        },
        approval_status="approved",
    )


async def test_a_resumption_that_does_nothing_is_dropped(hass: HomeAssistant) -> None:
    """With nothing left to do, all a resumed turn can say is that the confirmed
    step happened — under the outcome line that already says so. "Deleted the
    Cameras dashboard." then "The Cameras dashboard has been removed." So the
    model is asked to answer with the marker then, and that turn is not shown,
    streamed or kept."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard")
    before = await harness.messages()

    turn = await harness.stream("", chunks=_NOTHING_LEFT, resume_proposal_id="p1")

    assert turn.done.get("discarded") is True
    assert turn.tokens() == ""
    assert await harness.messages() == before


async def test_a_resumption_that_runs_a_tool_is_kept(hass: HomeAssistant) -> None:
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard and add a camera card to Home")

    turn = await harness.stream(
        "",
        chunks="Added the camera card to Home.",
        tool_calls=[{"tool": "insert_dashboard_card", "arguments": {}, "result": {}}],
        resume_proposal_id="p1",
    )

    assert not turn.done.get("discarded")
    assert (await harness.messages())[-1]["content"] == "Added the camera card to Home."


async def test_a_resumption_raises_no_automation_spinner(hass: HomeAssistant) -> None:
    """The resumed turn's message is the server's directive, and its "If any
    part of it is still outstanding, do that part" matched the automation
    predicate — so confirming a dashboard delete showed "Building
    automation..." first."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard")

    turn = await harness.stream("", chunks=_NOTHING_LEFT, resume_proposal_id="p1")

    assert not any(e.get("synthetic") for e in turn.events if e.get("type") == "token")


async def test_a_reply_without_the_marker_is_kept(hass: HomeAssistant) -> None:
    """Prose that is not the marker is something the model chose to say — a
    question, a failure, a refusal. Guessing which of those is a "mere
    confirmation" dropped each of them in turn, so only the marker drops."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard and add the Office lights")

    turn = await harness.stream(
        "", chunks="Which Office lights did you mean?", resume_proposal_id="p1"
    )

    assert not turn.done.get("discarded")
    assert turn.done["response"] == "Which Office lights did you mean?"


async def test_tools_then_the_marker_keep_the_turn(hass: HomeAssistant) -> None:
    """Whatever ran stays on the record — a write must not vanish because the
    model then said nothing is left. Its steps are the bubble; the marker is
    not a provider failure, so no "no response" fallback either."""
    from custom_components.selora_ai.const import STREAM_EMPTY_RESPONSE_MESSAGE
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard and make the hall area")

    turn = await harness.stream(
        "",
        chunks=_NOTHING_LEFT,
        tool_calls=[{"tool": "create_area", "arguments": {"name": "Hall"}, "result": {}}],
        resume_proposal_id="p1",
    )

    assert not turn.done.get("discarded")
    assert turn.done["response"] == ""
    assert STREAM_EMPTY_RESPONSE_MESSAGE not in turn.done["response"]
    assert (await harness.messages())[-1]["tool_calls"]


async def test_the_marker_inside_a_json_envelope_is_found(hass: HomeAssistant) -> None:
    """JSON-enveloped providers wrap the reply; the marker is read after
    parsing, not off the raw stream."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard")

    turn = await harness.stream(
        "",
        chunks=f'{{"intent": "answer", "response": "{_NOTHING_LEFT}"}}',
        resume_proposal_id="p1",
    )

    assert turn.done.get("discarded") is True


@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_the_marker_beside_a_command_keeps_the_command(hass: HomeAssistant) -> None:
    """Contradictory, but calls are work: a command whose only words are the
    marker must still run, not be dropped before the executor sees it. (The
    lingering timer is the delayed command, scheduled.)"""
    from unittest.mock import patch

    from custom_components.selora_ai.llm_client import LLMClient
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard and turn on the office light")
    parsed = {
        "intent": "delayed_command",
        "response": _NOTHING_LEFT,
        "calls": [{"service": "light.turn_on", "target": {"entity_id": "light.office"}}],
        "delay_seconds": 60,
    }

    with patch.object(LLMClient, "parse_streamed_response", return_value=parsed):
        turn = await harness.stream("", chunks=_NOTHING_LEFT, resume_proposal_id="p1")

    assert not turn.done.get("discarded")


async def test_the_marker_is_only_a_last_word(hass: HomeAssistant) -> None:
    """The request may put the text itself somewhere; only a trailing,
    standalone marker is the protocol."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard")

    turn = await harness.stream(
        "", chunks=f"Named it {_NOTHING_LEFT}OVER as asked.", resume_proposal_id="p1"
    )

    assert f"{_NOTHING_LEFT}OVER" in turn.done["response"]


async def test_the_marker_after_words_is_stripped(hass: HomeAssistant) -> None:
    """Said beside other words, the words are kept and the marker is not one."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard")

    turn = await harness.stream(
        "",
        chunks=f"Checked, nothing else to do. {_NOTHING_LEFT}",
        tool_calls=[{"tool": "list_dashboards", "arguments": {}, "result": {}}],
        resume_proposal_id="p1",
    )

    assert not turn.done.get("discarded")
    assert _NOTHING_LEFT not in turn.done["response"]
    assert _NOTHING_LEFT not in turn.tokens()
    # Held text still tells the panel the turn is alive.
    assert any(e.get("type") == "heartbeat" for e in turn.events)


async def test_a_resumption_keeps_the_automation_idle_budget(hass: HomeAssistant) -> None:
    """What remains after a card is often an automation, and the directive says
    nothing the predicate can read. Without the spinner guess, the turn still
    needs the automation budget, or a slow cloud first token times it out."""
    from unittest.mock import patch

    import custom_components.selora_ai as integration
    from custom_components.selora_ai.const import STREAM_AUTOMATION_IDLE_TIMEOUT_S
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard")
    seen: list[float] = []
    real = integration._consume_stream_with_guards

    def _record(source: Any, *, idle_timeout: float, **kwargs: Any) -> Any:
        seen.append(idle_timeout)
        return real(source, idle_timeout=idle_timeout, **kwargs)

    with patch.object(integration, "_consume_stream_with_guards", _record):
        await harness.stream("", chunks="Done.", resume_proposal_id="p1")

    assert seen == [STREAM_AUTOMATION_IDLE_TIMEOUT_S]


async def test_an_empty_resumed_reply_is_not_dropped(hass: HomeAssistant) -> None:
    """An empty stream is the provider failing, not the model confirming. It
    keeps the no-response fallback, or outstanding work ends in silence."""
    from tests.chat_harness import ChatHarness

    harness = await ChatHarness.create(hass)
    await _seed_approved(harness, "Remove the Cameras dashboard and make a Security one")

    turn = await harness.stream("", chunks="", resume_proposal_id="p1")

    assert not turn.done.get("discarded")
    assert turn.done.get("response")
