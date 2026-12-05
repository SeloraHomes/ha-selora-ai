"""A tile marker that lists no entity, and status questions nothing matches.

Asked "Which lights are on?" in a home with none on, a small model wrote
``[[entities:]]`` and nothing else: the panel showed the raw marker. An empty
marker is dropped, and when that leaves the reply empty the known answer is
given instead of "no response".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from custom_components.selora_ai import (
    _EMPTY_RESPONSE_BY_LANG,
    _NONE_MATCH_BY_LANG,
    _drop_empty_tile_markers,
)
from custom_components.selora_ai.const import STREAM_EMPTY_RESPONSE_MESSAGE

from .chat_harness import ChatHarness

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[[entities:]]", ""),
        ("  [[entities: ]]\n", ""),
        ("[[entity:]]", ""),
        ("None are on.\n[[entities:]]", "None are on."),
        ("Two are on.\n[[entities:light.a,light.b]]", "Two are on.\n[[entities:light.a,light.b]]"),
        ("Nothing to drop.\n", "Nothing to drop.\n"),
    ],
)
def test_empty_markers_are_dropped(text: str, expected: str) -> None:
    assert _drop_empty_tile_markers(text) == expected


async def test_a_status_question_nothing_matches_gets_the_answer(hass: HomeAssistant) -> None:
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Kitchen"})
    harness = await ChatHarness.create(hass)

    turn = await harness.stream("Which lights are on?", chunks="[[entities:]]")

    assert turn.done["response"] == _NONE_MATCH_BY_LANG["en"]
    persisted = await harness.messages()
    assert persisted[-1]["content"] == _NONE_MATCH_BY_LANG["en"]


async def test_the_answer_follows_the_language(hass: HomeAssistant) -> None:
    harness = await ChatHarness.create(hass)

    turn = await harness.stream("Which lights are on?", chunks="[[entities:]]", language="fr")

    assert turn.done["response"] == _NONE_MATCH_BY_LANG["fr"]


async def test_the_non_streamed_chat_answers_too(hass: HomeAssistant) -> None:
    harness = await ChatHarness.create(hass)

    turn = await harness.chat(
        "Which lights are on?", reply={"intent": "answer", "response": "[[entities:]]"}
    )

    assert turn.done["response"] == _NONE_MATCH_BY_LANG["en"]


async def test_an_empty_marker_beside_prose_leaves_the_prose(hass: HomeAssistant) -> None:
    harness = await ChatHarness.create(hass)

    turn = await harness.stream(
        "Which lights are on?", chunks="No lights are on right now.\n[[entities:]]"
    )

    assert turn.done["response"] == "No lights are on right now."


async def test_a_match_is_not_answered_for_the_model(hass: HomeAssistant) -> None:
    """With a light on, "none" would be wrong: the usual fallback stays."""
    hass.states.async_set("light.kitchen", "on", {"friendly_name": "Kitchen"})
    harness = await ChatHarness.create(hass)

    turn = await harness.stream("Which lights are on?", chunks="[[entities:]]")

    assert turn.done["response"] == STREAM_EMPTY_RESPONSE_MESSAGE


async def test_any_other_question_keeps_the_usual_fallback(hass: HomeAssistant) -> None:
    harness = await ChatHarness.create(hass)

    turn = await harness.stream("Tell me a joke", chunks="[[entities:]]")

    assert turn.done["response"] == STREAM_EMPTY_RESPONSE_MESSAGE


def test_every_language_has_the_answer() -> None:
    assert set(_NONE_MATCH_BY_LANG) == set(_EMPTY_RESPONSE_BY_LANG)
