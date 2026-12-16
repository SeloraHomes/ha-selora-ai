"""The models repo's ``selora`` benchmark, failures that were the integration's.

Each case is a sentence from ``eval/datasets/selora/large-home`` in
selora-ai/models that failed on both the 1.7B and the 14B at e0204d43, run
through a real ``LLMClient`` and ``SeloraLocalProvider`` against the
benchmark's home (``selora_local_large_home``). With the command overrides on,
the answer is the integration's own; with them off, what matters is what the
model was shown.
"""

from __future__ import annotations

import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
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


async def test_blinds_a_sibling_clause_placed_are_not_guessed(hass: HomeAssistant) -> None:
    """Split off "office lights", "close the blinds" names the office and the
    living room blinds alike: neither is closed on a guess."""
    build_large_home(hass, {"cover.office_blinds": "open", "cover.living_room_blinds": "open"})
    turn = await run_turn(hass, "Turn off the office lights and close the blinds")
    assert ("cover.close_cover", "cover.living_room_blinds") not in [
        (c["service"], c["target"]["entity_id"]) for c in turn.calls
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
    build_large_home(hass, {"binary_sensor.back_door": "on"}, joined_names=True)
    turn = await run_turn(hass, "Is the back door open?")
    response = turn.result["response"]
    assert response.startswith("Yes, Back Door Sensor is open.")
    assert " on." not in response


async def test_the_model_reads_the_name_once_and_the_state_as_trained(
    hass: HomeAssistant,
) -> None:
    """The line keeps ``state=on`` with its device class: the format the model reads."""
    build_large_home(hass, {"binary_sensor.back_door": "on"}, joined_names=True)
    turn = await run_turn(hass, "Is the back door open?", handlers=False)
    line = _line(turn.user_turn, "binary_sensor.back_door")
    assert line == (
        "  - entity_id=binary_sensor.back_door; state=on; friendly_name=Back Door Sensor; "
        "area=Kitchen; floor=Ground; device_class=door"
    )


async def test_the_benchmark_home_shows_the_sensor_by_its_own_name(
    hass: HomeAssistant,
) -> None:
    """The synthetic home names the entity alone: nothing joined, nothing repeated."""
    build_large_home(hass, {"binary_sensor.back_door": "on"})
    turn = await run_turn(hass, "Is the back door open?", handlers=False)
    assert _line(turn.user_turn, "binary_sensor.back_door") == (
        "  - entity_id=binary_sensor.back_door; state=on; friendly_name=Back Door; "
        "area=Kitchen; floor=Ground; device_class=door"
    )


@pytest.mark.parametrize("handlers", [True, False])
async def test_a_placeholder_is_the_state_alone(hass: HomeAssistant, handlers: bool) -> None:
    """The model writes "The <name> is {entity_id}."; the name is not filled in a second time."""
    build_large_home(hass, {"binary_sensor.back_door": "on"})
    reply = {
        "r": "The Back Door Sensor is {binary_sensor.back_door}.",
        "q": ["binary_sensor.back_door"],
    }
    turn = await run_turn(hass, "Is the back door open?", reply=reply, handlers=handlers)
    response = turn.result["response"]
    assert "Back Door Sensor Back Door" not in response
    assert "Back Door: on" not in response
    if not handlers:
        assert response.startswith("The Back Door Sensor is open.")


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


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        (
            "How many lights are on in the kids room?",
            "1 light is on in the kids room: Kids Room Light.",
        ),
        (
            "How many lights are on on the ground floor?",
            "1 light is on on the ground floor: Kitchen Ceiling Light.",
        ),
        (
            "How many lights are on in the kitchen?",
            "1 light is on in the kitchen: Kitchen Ceiling Light.",
        ),
        (
            "How many lights are on?",
            "4 lights are on: Guest Room Light, Kids Room Light, Kitchen Ceiling Light, "
            "and Upstairs Hallway Light.",
        ),
    ],
)
async def test_an_area_or_floor_of_several_words_is_counted(
    hass: HomeAssistant, question: str, answer: str
) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    turn = await run_turn(hass, question)
    assert turn.result["response"].startswith(answer)


def _add_light(
    hass: HomeAssistant,
    object_id: str,
    name: str,
    area: str,
    floor: str | None,
    aliases: set[str] | None = None,
) -> None:
    """One more lit light, in an area (and floor) the large home does not have."""
    floor_id = None
    if floor is not None:
        floors = fr.async_get(hass)
        found = floors.async_get_floor_by_name(floor)
        floor_id = (found or floors.async_create(floor)).floor_id
    area_id = ar.async_get(hass).async_create(area, floor_id=floor_id, aliases=aliases).id
    entry = er.async_get(hass).async_get_or_create(
        "light", "synthetic_home", object_id, suggested_object_id=object_id, original_name=name
    )
    er.async_get(hass).async_update_entity(entry.entity_id, area_id=area_id)
    hass.states.async_set(entry.entity_id, "on", {"friendly_name": name})


async def test_a_floor_of_several_words_is_read_whole(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    _add_light(hass, "media_room_light", "Media Room Light", "Media Room", "Lower Ground")
    turn = await run_turn(hass, "How many lights are on on the lower ground floor?")
    assert turn.result["response"].startswith(
        "1 light is on on the lower ground floor: Media Room Light."
    )


async def test_a_floor_said_as_a_floor_is_not_an_area_of_its_name(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    _add_light(hass, "ground_light", "Ground Light", "Ground", "Basement")
    turn = await run_turn(hass, "How many lights are on on the ground floor?")
    assert turn.result["response"].startswith(
        "1 light is on on the ground floor: Kitchen Ceiling Light."
    )


async def test_a_floor_the_home_lacks_is_not_an_area_of_its_name(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    _add_light(hass, "lower_light", "Lower Light", "Lower", None)
    turn = await run_turn(hass, "How many lights are on on the lower floor?")
    assert turn.result["response"] == "The model's own answer."


async def test_an_area_and_a_floor_of_one_name_are_not_guessed(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    _add_light(hass, "loft_light", "Loft Light", "Upstairs", "Basement")
    turn = await run_turn(hass, "How many lights are on upstairs?")
    assert turn.result["response"] == "The model's own answer."


async def test_a_time_after_the_place_is_still_one_place(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    turn = await run_turn(hass, "How many lights are on in the kids room right now?")
    assert turn.result["response"].startswith("1 light is on in the kids room: Kids Room Light.")


async def test_areas_sharing_an_alias_are_counted_together(hass: HomeAssistant) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    _add_light(hass, "den_light", "Den Light", "Den", "Ground", {"lounge"})
    _add_light(hass, "snug_light", "Snug Light", "Snug", "Ground", {"lounge"})
    turn = await run_turn(hass, "How many lights are on in the lounge?")
    assert turn.result["response"].startswith(
        "2 lights are on in the lounge: Den Light and Snug Light."
    )


async def test_two_lights_are_joined_without_a_comma(hass: HomeAssistant) -> None:
    build_large_home(hass, {"light.kids_room_light": "on", "light.guest_room_light": "on"})
    turn = await run_turn(hass, "How many lights are on upstairs?")
    assert turn.result["response"].startswith(
        "2 lights are on upstairs: Guest Room Light and Kids Room Light."
    )


@pytest.mark.parametrize(
    "question",
    [
        "How many lights are on in the den?",
        # The den does not resolve; "upstairs" after it must not stand in.
        "How many lights are on in the den upstairs?",
        "How many lights are on downstairs?",
        # A known name followed by more of a place the home lacks.
        "How many lights are on in the kids room annex?",
        # Two places: nested or listed, one count over either would be wrong.
        "How many lights are on in the kitchen on the ground floor?",
        "How many lights are on in the kids room and guest room?",
        "How many lights are on in the kitchen right now and the guest room?",
    ],
)
async def test_a_scope_that_does_not_resolve_is_not_counted(
    hass: HomeAssistant, question: str
) -> None:
    build_large_home(hass, _UPSTAIRS_ON)
    turn = await run_turn(hass, question)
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


# ── 8. The room the sentence is said in ─────────────────────────────────────

_OFFICE_ON = {
    "light.office_lamp": "on",
    "light.office_desk_lamp": "on",
    "light.office_ceiling_light": "on",
    "light.living_room_ceiling_light": "on",
}
_OFFICE_LIGHTS = {"light.office_lamp", "light.office_desk_lamp", "light.office_ceiling_light"}


@pytest.mark.parametrize("sentence", ["Turn off the lights", "Lights off please"])
async def test_the_lights_are_every_light_of_the_speakers_room(
    hass: HomeAssistant, sentence: str
) -> None:
    devices = build_large_home(hass, _OFFICE_ON)
    turn = await run_turn(hass, sentence, speaker_device_id=devices["Office Speaker"])
    assert turn.result.get("intent") != "clarification"
    assert [c["service"] for c in turn.calls] == ["light.turn_off"]
    assert set(turn.calls[0]["target"]["entity_id"]) == _OFFICE_LIGHTS


async def test_one_light_of_three_in_the_speakers_room_is_not_guessed(
    hass: HomeAssistant,
) -> None:
    """A singular with several matches is the model's question to ask."""
    devices = build_large_home(hass, _OFFICE_ON)
    turn = await run_turn(hass, "Turn off the light", speaker_device_id=devices["Office Speaker"])
    assert turn.calls == []
    assert turn.result["response"] == "The model's own answer."


@pytest.mark.parametrize(
    "sentence",
    [
        "Don't turn off the lights",
        "Turn off the lights outside",
        "Turn off all lights in the whole house",
    ],
)
async def test_only_a_bare_plural_takes_the_speakers_room(
    hass: HomeAssistant, sentence: str
) -> None:
    """A negation or a place the registry does not know is not the speaker's room."""
    devices = build_large_home(hass, _OFFICE_ON)
    turn = await run_turn(hass, sentence, speaker_device_id=devices["Office Speaker"])
    office_targets = {
        eid
        for c in turn.calls
        for eid in (
            c["target"]["entity_id"]
            if isinstance(c["target"]["entity_id"], list)
            else [c["target"]["entity_id"]]
        )
    }
    assert office_targets != _OFFICE_LIGHTS


async def test_the_lights_without_a_speaker_room_are_not_guessed(hass: HomeAssistant) -> None:
    build_large_home(hass, _OFFICE_ON)
    turn = await run_turn(hass, "Turn off the lights")
    assert not any(c["service"] == "light.turn_off" for c in turn.calls)


@pytest.mark.parametrize("sentence", ["Turn off the lights", "Lights off please"])
async def test_the_models_plural_command_is_kept(hass: HomeAssistant, sentence: str) -> None:
    """With the overrides off the model sees the room and its three lights, and its calls run as sent."""
    devices = build_large_home(hass, _OFFICE_ON)
    reply = {"c": [{"s": "light.turn_off", "e": sorted(_OFFICE_LIGHTS)}], "r": "Done."}
    turn = await run_turn(
        hass,
        sentence,
        reply=reply,
        handlers=False,
        speaker_device_id=devices["Office Speaker"],
    )
    assert turn.user_turn is not None
    assert "SPEAKER LOCATION:\n  area=Office; floor=Ground" in turn.user_turn
    for eid in _OFFICE_LIGHTS:
        assert "state=on;" in _line(turn.user_turn, eid)
    assert turn.result.get("intent") != "clarification"
    assert set(turn.calls[0]["target"]["entity_id"]) == _OFFICE_LIGHTS


# What the benchmark's 14B was sent at e0204d43, where it turned the office
# lights off, plus the stair light the IR exclude pattern hid then (section 3).
# Its answer to this turn flips on changes this small, so the block is pinned.
_PLURAL_FROM_THE_OFFICE = [
    "light.kitchen_under_cabinet_lights",
    "light.patio_lights",
    "light.basement_lights",
    "switch.christmas_lights",
    "light.office_lamp",
    "light.office_desk_lamp",
    "light.office_ceiling_light",
    "light.kitchen_ceiling_light",
    "light.kitchen_island_pendants",
    "light.living_room_ceiling_light",
    "light.living_room_floor_lamp",
    "light.dining_room_chandelier",
    "light.hallway_light",
    "light.entry_light",
    "light.garage_light",
    "light.front_porch_light",
    "light.basement_stair_light",
    "light.laundry_light",
    "light.upstairs_hallway_light",
    "light.primary_bedroom_ceiling_light",
    "light.primary_bedroom_nightstand_lamp",
    "light.primary_bathroom_vanity_light",
    "light.kids_room_light",
    "light.kids_room_nightlight",
    "light.kids_bathroom_light",
    "light.guest_room_light",
]


@pytest.mark.parametrize("sentence", ["Turn off the lights", "Lights off please"])
async def test_the_plural_reaches_the_model_as_it_did(hass: HomeAssistant, sentence: str) -> None:
    devices = build_large_home(hass, {**_OFFICE_ON, "light.living_room_floor_lamp": "on"})
    turn = await run_turn(
        hass, sentence, handlers=False, speaker_device_id=devices["Office Speaker"]
    )
    assert turn.user_turn is not None
    head, block = turn.user_turn.split("AVAILABLE ENTITIES:\n", 1)
    assert head.endswith("SPEAKER LOCATION:\n  area=Office; floor=Ground\n\n")
    assert re.findall(r"entity_id=([^;]+);", block) == _PLURAL_FROM_THE_OFFICE


# ── 9. A light named by the end of its name ─────────────────────────────────


@pytest.mark.parametrize(
    "sentence",
    ["Turn on the desk lamp", "Switch on the office desk lamp", "Turn on the desk lamp, please"],
)
async def test_the_desk_lamp_is_the_office_desk_lamp(hass: HomeAssistant, sentence: str) -> None:
    """ "desk lamp" ends one light's name, next to "Office Lamp" and the bedroom lamps."""
    build_large_home(hass)
    turn = await run_turn(hass, sentence)
    assert [(c["service"], c["target"]["entity_id"]) for c in turn.calls] == [
        ("light.turn_on", "light.office_desk_lamp")
    ]


async def test_the_desk_lamp_reaches_the_model_first(hass: HomeAssistant) -> None:
    build_large_home(hass)
    turn = await run_turn(hass, "Turn on the desk lamp", handlers=False)
    assert turn.user_turn is not None
    entities = turn.user_turn.split("AVAILABLE ENTITIES:\n", 1)[1].splitlines()
    assert "entity_id=light.office_desk_lamp;" in entities[0]


@pytest.mark.parametrize(
    "sentence",
    [
        # Four lights end in "ceiling light": a question for the model.
        "Turn on the ceiling light",
        # "light"/"lamp" alone names no light.
        "Turn on the lamp",
        # The light named is the one to leave alone.
        "Turn off all lights except the desk lamp",
        "Turn off all the lights except the office desk lamp",
        "Don't turn on the desk lamp",
        # The kitchen holds no desk lamp.
        "Turn on the desk lamp in the kitchen",
        # Two lights named: one target would drop the other.
        "Turn on the office lamp and the desk lamp",
        "Turn on the desk lamp and the vanity light",
        "Turn on the desk lamp and the vanity light in the office",
        # A fan too: a light-only command would drop it.
        "Turn on the desk lamp and the fan",
        "Turn on the desk lamp and the plug",
        "Turn on the desk lamp and the chandelier",
        "Turn on the desk lamp, plug",
        # A clause left to the model takes the sentence with it.
        "Turn on the desk lamp, then turn off the kitchen lights except the island pendants,"
        " then turn off the office lamp",
    ],
)
async def test_a_light_named_but_not_meant_is_left_to_the_model(
    hass: HomeAssistant, sentence: str
) -> None:
    build_large_home(hass, {"light.office_desk_lamp": "on"})
    turn = await run_turn(hass, sentence)
    assert turn.calls == []


@pytest.mark.parametrize(
    "sentence",
    [
        # A word no place or light holds qualifies the ending: no bedroom
        # desk lamp is the office's, no attic floor lamp the living room's.
        "Turn on the bedroom desk lamp",
        "Turn off the attic floor lamp",
        # A place named does not turn a qualified light into all of its lights.
        "Turn off the blue desk lamp in the kitchen",
    ],
)
async def test_an_ending_qualified_by_another_word_names_nothing(
    hass: HomeAssistant, sentence: str
) -> None:
    build_large_home(hass, {"light.living_room_floor_lamp": "on"})
    turn = await run_turn(hass, sentence)
    assert turn.calls == []


async def test_the_longest_ending_wins(hass: HomeAssistant) -> None:
    build_large_home(hass)
    turn = await run_turn(hass, "Turn on the bedroom ceiling light")
    assert [c["target"]["entity_id"] for c in turn.calls] == ["light.primary_bedroom_ceiling_light"]


async def test_the_place_named_narrows_the_ending(hass: HomeAssistant) -> None:
    """Four lights end in "ceiling light"; the office holds one."""
    build_large_home(hass)
    turn = await run_turn(hass, "Turn on the ceiling light in the office")
    assert [c["target"]["entity_id"] for c in turn.calls] == ["light.office_ceiling_light"]


async def test_a_place_without_lights_is_still_the_place_named(hass: HomeAssistant) -> None:
    build_large_home(hass)
    ar.async_get(hass).async_create("Workshop")
    turn = await run_turn(hass, "Turn on the desk lamp in the workshop")
    assert turn.calls == []
