"""The models repo's ``selora`` benchmark, failures that were the integration's.

Each case is a sentence from ``eval/datasets/selora/large-home`` in
selora-ai/models that failed on both the 1.7B and the 14B at e0204d43, run
through a real ``LLMClient`` and ``SeloraLocalProvider`` against the
benchmark's home (``selora_local_large_home``). With the command overrides on,
the answer is the integration's own; with them off, what matters is what the
model was shown.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai import _collect_entity_states
from custom_components.selora_ai.entity_capabilities import is_actionable_entity
from custom_components.selora_ai.entity_wording import state_word
from custom_components.selora_ai.llm_client.intent import (
    _build_unspecified_target_clarification,
)
from custom_components.selora_ai.llm_client.schedule_context import is_schedule_question
from custom_components.selora_ai.providers.selora_local.commands.compound import (
    split_command_clauses,
)
from custom_components.selora_ai.providers.selora_local.commands.cover_climate import (
    _CommandsCoverClimateMixin,
)

from .selora_local_large_home import add_todo_lists, build_large_home, run_turn


def _line(turn: str | None, entity_id: str) -> str:
    """The AVAILABLE ENTITIES line of ``entity_id`` in ``turn``."""
    assert turn is not None
    return next(ln for ln in turn.splitlines() if f"entity_id={entity_id};" in ln)


# ── 1. Cover position ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sentence", ["Open the office blinds halfway", "Set the office blinds to 50 percent"]
)
async def test_a_cover_position_is_carried(hass: HomeAssistant, sentence: str) -> None:
    build_large_home(hass)
    turn = await run_turn(hass, sentence)
    assert turn.calls == [
        {
            "service": "cover.set_cover_position",
            "target": {"entity_id": "cover.office_blinds"},
            "data": {"position": 50},
        }
    ]


@pytest.mark.parametrize(
    ("message", "position"),
    [
        ("open the blinds halfway", 50),
        ("open the blinds half way", 50),
        ("close the shades half closed", 50),
        ("set the blinds to half", 50),
        ("open the blinds to 30 percent", 30),
        ("open the blinds", None),
        ("open half of the blinds", None),
    ],
)
def test_cover_position_words(message: str, position: int | None) -> None:
    assert _CommandsCoverClimateMixin._cover_position_pct(message) == position


# ── 2. Two commands in one sentence ─────────────────────────────────────────


async def test_both_commands_of_a_sentence_run(hass: HomeAssistant) -> None:
    build_large_home(hass, {"cover.office_blinds": "open"})
    turn = await run_turn(hass, "Close the office blinds and turn on the office fan")
    assert [(c["service"], c["target"]["entity_id"]) for c in turn.calls] == [
        ("cover.close_cover", "cover.office_blinds"),
        ("fan.turn_on", "fan.office_fan"),
    ]


async def test_a_clause_no_override_answers_leaves_the_sentence_to_the_model(
    hass: HomeAssistant,
) -> None:
    """No lock override exists: the cover override must not answer for half the sentence."""
    build_large_home(hass, {"cover.office_blinds": "open", "lock.back_door_lock": "unlocked"})
    reply = {
        "c": [
            {"s": "cover.close_cover", "e": "cover.office_blinds"},
            {"s": "lock.lock", "e": "lock.back_door_lock"},
        ],
        "r": "Closing the blinds and locking the back door.",
    }
    turn = await run_turn(hass, "Close the office blinds and lock the back door lock", reply=reply)
    # A lock waits for approval, and the card holds both of the model's calls.
    calls = turn.result["command_approval"]["calls"]
    assert [c["service"] for c in calls] == ["cover.close_cover", "lock.lock"]


@pytest.mark.parametrize(
    ("message", "clauses"),
    [
        (
            "Close the office blinds and turn on the office fan",
            ["Close the office blinds", "turn on the office fan"],
        ),
        (
            "turn off the lights, then lock the door.",
            ["turn off the lights", "lock the door"],
        ),
        ("turn on the kitchen and living room lights", []),
        ("turn on the kitchen light then dim it to 50%", []),
        ("turn on the office fan", []),
    ],
)
def test_command_clauses(message: str, clauses: list[str]) -> None:
    assert split_command_clauses(message) == clauses


# ── 3. A floor's lights ─────────────────────────────────────────────────────

_BASEMENT_ON = {
    "light.basement_lights": "on",
    "light.basement_stair_light": "on",
    "light.laundry_light": "on",
    "light.kitchen_ceiling_light": "on",
}


async def test_every_light_on_the_floor_is_turned_off(hass: HomeAssistant) -> None:
    build_large_home(hass, _BASEMENT_ON)
    turn = await run_turn(hass, "Turn off all the lights in the basement")
    assert "validation_error" not in turn.result
    targets = {eid for c in turn.calls for eid in c["target"]["entity_id"]}
    assert targets == {"light.basement_lights", "light.basement_stair_light", "light.laundry_light"}


async def test_the_stair_light_reaches_the_model_with_its_floor(hass: HomeAssistant) -> None:
    """Its id holds ``ir_light`` (st-air_light), an IR-emitter exclude pattern."""
    build_large_home(hass, _BASEMENT_ON)
    assert "light.basement_stair_light" in {e["entity_id"] for e in _collect_entity_states(hass)}
    turn = await run_turn(hass, "Turn off all the lights in the basement", handlers=False)
    assert "area=Basement Stairs; floor=Basement" in _line(
        turn.user_turn, "light.basement_stair_light"
    )


@pytest.mark.parametrize(
    ("entity_id", "actionable"),
    [
        ("light.basement_stair_light", True),
        ("light.office_chair_led", True),
        ("light.front_ir_light", False),
        ("light.ir_light", False),
        ("light.porch_camera_floodlight", False),
        ("switch.camera_ftp_upload", False),
    ],
)
def test_exclude_patterns_match_where_a_word_starts(entity_id: str, actionable: bool) -> None:
    assert is_actionable_entity(entity_id) is actionable


# ── 4. A relative change, the place named ───────────────────────────────────


async def test_the_floor_named_picks_the_thermostat(hass: HomeAssistant) -> None:
    build_large_home(hass)
    turn = await run_turn(hass, "Make it two degrees warmer upstairs")
    assert turn.calls == [
        {
            "service": "climate.set_temperature",
            "target": {"entity_id": "climate.upstairs_thermostat"},
            "data": {"temperature": 24},
        }
    ]


async def test_an_area_named_picks_the_thermostat(hass: HomeAssistant) -> None:
    build_large_home(hass)
    turn = await run_turn(hass, "Make it two degrees warmer in the basement")
    assert [(c["target"]["entity_id"], c["data"]) for c in turn.calls] == [
        ("climate.basement_mini_split", {"temperature": 21})
    ]


async def test_no_place_named_still_asks(hass: HomeAssistant) -> None:
    build_large_home(hass)
    out = _build_unspecified_target_clarification(
        "Make it two degrees warmer", _collect_entity_states(hass)
    )
    assert out is not None
    assert out["o"] == ["Main Floor Thermostat", "Upstairs Thermostat", "Basement Mini Split"]


# ── 5. Binary sensors ───────────────────────────────────────────────────────


async def test_a_door_sensor_answers_open(hass: HomeAssistant) -> None:
    build_large_home(hass, {"binary_sensor.back_door": "on"})
    turn = await run_turn(hass, "Is the back door open?")
    response = turn.result["response"]
    assert response.startswith("Yes, Back Door Sensor is open.")
    assert " on." not in response


async def test_the_model_reads_the_name_once_and_the_state_as_trained(
    hass: HomeAssistant,
) -> None:
    """The line keeps ``state=on`` with its device class: the format the model reads."""
    build_large_home(hass, {"binary_sensor.back_door": "on"})
    turn = await run_turn(hass, "Is the back door open?", handlers=False)
    line = _line(turn.user_turn, "binary_sensor.back_door")
    assert line == (
        "  - entity_id=binary_sensor.back_door; state=on; friendly_name=Back Door Sensor; "
        "area=Kitchen; floor=Ground; device_class=door"
    )


@pytest.mark.parametrize(
    ("entity_id", "state", "device_class", "word"),
    [
        ("binary_sensor.d", "on", "door", "open"),
        ("binary_sensor.d", "off", "garage_door", "closed"),
        ("binary_sensor.w", "off", "window", "closed"),
        ("binary_sensor.m", "on", "moisture", "wet"),
        ("binary_sensor.m", "off", "motion", "clear"),
        ("binary_sensor.x", "on", None, "on"),
        ("binary_sensor.x", "unavailable", "door", "unavailable"),
        ("light.x", "on", "door", "on"),
    ],
)
def test_state_words(entity_id: str, state: str, device_class: str | None, word: str) -> None:
    assert state_word(entity_id, state, device_class) == word


# ── 6. A to-do list named by its name ───────────────────────────────────────


async def test_the_named_list_shows_its_open_items(hass: HomeAssistant) -> None:
    build_large_home(hass)
    await add_todo_lists(hass)
    turn = await run_turn(hass, "What's on the Costco list?", handlers=False)
    assert turn.kind == "chat_answer"
    assert turn.user_turn is not None
    assert "entity_id=todo.costco; state=2; friendly_name=Costco; open_items (2):" in (
        turn.user_turn
    )
    assert "      - Olive oil\n      - Dog food" in turn.user_turn


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("What's on the Costco list?", True),
        ("What's on my costco list?", True),
        ("What is Costco?", False),
        ("What's on the Target list?", False),
    ],
)
def test_a_list_named_by_its_name(message: str, expected: bool) -> None:
    assert is_schedule_question(message, ["Shopping List", "Costco", "Chores"]) is expected


# ── 7. Counting on a floor ──────────────────────────────────────────────────

_UPSTAIRS_ON = {
    "light.kids_room_light": "on",
    "light.guest_room_light": "on",
    "light.upstairs_hallway_light": "on",
    "light.kitchen_ceiling_light": "on",
}


async def test_a_floor_count_is_answered(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    turn = await run_turn(hass, "How many lights are on upstairs?")
    assert turn.result["response"].startswith(
        "3 lights are on upstairs: Guest Room Light, Kids Room Light, and Upstairs Hallway Light."
    )


async def test_a_scope_that_does_not_resolve_is_not_counted(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    turn = await run_turn(hass, "How many lights are on in the den?")
    assert turn.result["response"] == "The model's own answer."


async def test_each_light_line_carries_its_state_and_floor(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    turn = await run_turn(hass, "How many lights are on upstairs?", handlers=False)
    upstairs = [
        ln
        for ln in (turn.user_turn or "").splitlines()
        if "entity_id=light." in ln and "floor=Upstairs" in ln
    ]
    assert len(upstairs) == 8
    assert sum("state=on;" in ln for ln in upstairs) == 3
