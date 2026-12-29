"""Tests for the subject a chat turn refines: an automation or a scene.

One scan, one prompt block and one tool rule for every kind of subject, so a
rule added for one (no live device actions while editing) holds for all.
"""

from __future__ import annotations

import pathlib
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.selora_ai.llm_client.client import LLMClient
from custom_components.selora_ai.llm_client.prompts import refinement_section
from custom_components.selora_ai.refinement import (
    AUTOMATION,
    SCENE,
    Refinement,
    find_active_refinement,
    scene_refine_target,
)

AUTO_YAML = "alias: Heat Pump by Outside Temp\n"
SCENE_YAML = "name: Living room ON\nentities: {}\n"


def _opened_automation(automation_id: str = "selora_ai_heat") -> dict[str, Any]:
    return {
        "automation_status": "refining",
        "automation_id": automation_id,
        "automation": {"alias": "Heat Pump by Outside Temp"},
        "automation_yaml": AUTO_YAML,
    }


def _opened_scene(scene_id: str = "1798485535000") -> dict[str, Any]:
    return {
        "scene_status": "refining",
        "refine_scene_id": scene_id,
        "scene": {"name": "Living room ON"},
        "scene_yaml": SCENE_YAML,
    }


# ── Finding the subject ────────────────────────────────────────────────


def test_an_opened_automation_is_the_subject() -> None:
    refinement = find_active_refinement([_opened_automation()])

    assert refinement is not None
    assert refinement.is_of(AUTOMATION)
    assert refinement.target_id == "selora_ai_heat"
    assert refinement.label == "Heat Pump by Outside Temp"
    assert refinement.yaml == AUTO_YAML


def test_an_opened_scene_is_the_subject_with_its_refine_target() -> None:
    refinement = find_active_refinement([_opened_scene()])

    assert refinement is not None
    assert refinement.is_of(SCENE)
    assert refinement.target_id == "1798485535000"


@pytest.mark.parametrize("terminator", ["pending", "saved", "declined"])
def test_an_automation_refinement_ends_with_any_card(terminator: str) -> None:
    messages = [_opened_automation(), {"automation_status": terminator}]
    assert find_active_refinement(messages) is None


def test_a_pending_scene_proposal_keeps_the_scene_refinement_going() -> None:
    """ "Also turn on the TV" under a scene card edits that card."""
    pending = {"scene_status": "pending", "scene": {"name": "Movie"}, "scene_yaml": SCENE_YAML}
    refinement = find_active_refinement([pending])
    assert refinement is not None and refinement.is_of(SCENE)

    assert find_active_refinement([pending, {"scene_status": "saved"}]) is None


def test_the_most_recent_subject_wins() -> None:
    """The user moved on to the second one."""
    first_auto = find_active_refinement([_opened_automation(), _opened_scene()])
    assert first_auto is not None and first_auto.is_of(SCENE)

    first_scene = find_active_refinement([_opened_scene(), _opened_automation()])
    assert first_scene is not None and first_scene.is_of(AUTOMATION)


# ── The scene a proposal replaces ──────────────────────────────────────


def test_a_proposal_naming_the_refined_scene_replaces_it() -> None:
    """The model hands back the name of a scene whose id it never saw."""
    refinement = find_active_refinement([_opened_scene()])
    known = {"selora_ai_scene_abcd1234"}

    assert scene_refine_target("living room on", refinement, known) == "1798485535000"
    # An id of this session's scenes is the model's to choose.
    assert scene_refine_target("selora_ai_scene_abcd1234", refinement, known) == (
        "selora_ai_scene_abcd1234"
    )
    # Another scene stays that scene: the accept resolves it, never this one.
    assert scene_refine_target("Kitchen dim", refinement, known) == "Kitchen dim"
    # No refine id: a new scene, even while another is being refined.
    assert scene_refine_target(None, refinement, known) is None
    # An automation's name is not a scene's.
    automation = find_active_refinement([_opened_automation()])
    assert scene_refine_target("Heat Pump by Outside Temp", automation, known) == (
        "Heat Pump by Outside Temp"
    )


# ── What the model is told ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("refinement", "own_rule"),
    [
        (Refinement(AUTOMATION, "a", "Heat Pump", AUTO_YAML), "rename_automation"),
        (Refinement(SCENE, "s", "Living room ON", SCENE_YAML), "SCALE RULES"),
    ],
)
def test_every_subject_is_told_nothing_runs_while_editing(
    refinement: Refinement, own_rule: str
) -> None:
    section = refinement_section(refinement)
    noun = refinement.kind.name

    assert f'you are editing the {noun} "{refinement.label}"' in section
    assert "nothing runs until" in section
    assert "NEVER emit a command intent or run a live device action" in section
    assert own_rule in section
    assert section.endswith(refinement.yaml)


def test_no_subject_no_section() -> None:
    assert refinement_section(None) == ""


# ── What the model can do ──────────────────────────────────────────────


def _tool_names(**kwargs: Any) -> set[str]:
    client = MagicMock(spec=LLMClient)
    client._provider = MagicMock(is_low_context=False)
    client._provider.format_tool = lambda t: {"name": t.name}
    client._hass = MagicMock()
    return {t["name"] for t in LLMClient._get_tools_for_provider(client, **kwargs)}


def test_editing_withholds_execute_command_and_nothing_else() -> None:
    """ "Turn off the heat pump" while editing ran the heat pump: the prompt's
    rule did not hold, and the post-reply safety net comes after a tool runs.
    The proposal is then the only way to act on the request."""
    usual = _tool_names(panel_available=True)
    editing = _tool_names(panel_available=True, editing=True)

    assert "execute_command" in usual
    assert usual - editing == {"execute_command"}
    # Reads stay: the model still looks the subject and its devices up.
    assert {"get_scene", "get_automation", "search_entities"} <= editing


def test_both_chat_paths_say_when_a_subject_is_being_refined() -> None:
    """Miss one call site and that path runs devices during refinement again."""
    source = pathlib.Path("custom_components/selora_ai/llm_client/client.py").read_text()

    assert source.count("editing=refinement is not None") == 2


def test_a_long_scene_name_is_matched_as_stored_not_as_shown() -> None:
    """The prompt label is truncated; the model may hand back the full name."""
    long_name = "Living room " + "very " * 25 + "cosy"
    message = _opened_scene() | {"scene": {"name": long_name}}
    refinement = find_active_refinement([message])

    assert refinement is not None and refinement.label != long_name
    assert scene_refine_target(long_name, refinement, set()) == "1798485535000"
