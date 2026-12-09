"""Tests for need_decisions: the device kinds a request needs, from the
gateway's decisions, pinned past the cloud entity cap.

What a real model answers is judged in ``tests/evals/test_need_decisions.py``;
these prove the plumbing: the request, reading the answers, the gateway call
failing quietly, and the cap deciding whether to ask at all.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai.const import (
    AIGATEWAY_CAPABILITIES_RETRY_S,
    AIGATEWAY_CAPABILITIES_TTL_S,
)
from custom_components.selora_ai.llm_client import LLMClient
from custom_components.selora_ai.llm_client.intent import (
    _CLOUD_MAX_ENTITIES,
    _filter_cloud_entities,
    _low_context_keywords,
)
from custom_components.selora_ai.llm_client.need_decisions import (
    _NEEDS,
    CONTEXT_MESSAGE_CHARS,
    CONTEXT_MESSAGES,
    NEED_THRESHOLD,
    build_payload,
    decide_needs,
    needs_from_answers,
)
from custom_components.selora_ai.providers.anthropic import AnthropicProvider
from custom_components.selora_ai.providers.selora_cloud import SeloraCloudProvider
from custom_components.selora_ai.types import EntitySnapshot


def _answer(name: str, probability: float) -> dict[str, Any]:
    return {"type": "predicate", "name": name, "probability": probability}


class _Response:
    def __init__(self, status: int, data: Any = None) -> None:
        self.status = status
        self._data = data

    async def json(self) -> Any:
        if isinstance(self._data, Exception):
            raise self._data
        return self._data

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    def __init__(self, capabilities: _Response, decisions: _Response | Exception) -> None:
        self._capabilities = capabilities
        self._decisions = decisions
        self.posted: list[dict[str, Any]] = []

    def get(self, url: str, **_kwargs: object) -> _Response:
        return self._capabilities

    def post(self, url: str, *, json: dict[str, Any], **_kwargs: object) -> _Response:
        assert url.endswith("/api/v1/ai-gateway/v1/decisions")
        self.posted.append(json)
        if isinstance(self._decisions, Exception):
            raise self._decisions
        return self._decisions


def _cloud(
    hass: HomeAssistant,
    decisions: _Response | Exception,
    *,
    supports: bool = True,
) -> tuple[SeloraCloudProvider, _Session]:
    provider = SeloraCloudProvider(hass, access_token="t", refresh_token="r")
    session = _Session(_Response(200, {"supports_decisions": supports}), decisions)
    provider._get_session = lambda: session  # type: ignore[method-assign]

    async def _no_refresh() -> None:
        return None

    provider._ensure_token = _no_refresh  # type: ignore[method-assign]
    return provider, session


class TestPayload:
    def test_one_named_predicate_per_need(self) -> None:
        questions = build_payload("x")["questions"]
        assert [q["name"] for q in questions] == [n.name for n in _NEEDS]
        assert len({q["name"] for q in questions}) == len(_NEEDS)
        assert {q["type"] for q in questions} == {"predicate"}

    def test_only_the_request_varies(self) -> None:
        first, second = build_payload("ferme les volets"), build_payload("open the garage")
        assert first["questions"] == second["questions"]
        assert first["input"] == [{"role": "user", "content": "ferme les volets"}]


def _turn(role: str, content: Any) -> dict[str, Any]:
    return {"role": role, "content": content}


class TestConversation:
    def test_reads_the_turns_before_and_ends_on_the_message(self) -> None:
        history = [
            _turn("user", "allume le salon quand la porte s'ouvre"),
            _turn("assistant", "Voici l'automatisation."),
        ]
        assert build_payload("et les volets aussi", history)["input"] == [
            *history,
            _turn("user", "et les volets aussi"),
        ]

    def test_message_already_last_in_history_is_not_repeated(self) -> None:
        history = [_turn("assistant", "Lequel ?"), _turn("user", "la porte")]
        assert build_payload("la porte", history)["input"] == history

    def test_keeps_the_message_and_two_exchanges(self) -> None:
        history = [_turn("user" if i % 2 == 0 else "assistant", f"m{i}") for i in range(10)]
        turns = build_payload("now", history)["input"]
        assert len(turns) == CONTEXT_MESSAGES
        assert [t["content"] for t in turns] == ["m6", "m7", "m8", "m9", "now"]

    def test_earlier_turns_keep_their_end_the_message_is_whole(self) -> None:
        offer = "x" * CONTEXT_MESSAGE_CHARS + " Shall I add the door sensor?"
        message = "y" * (CONTEXT_MESSAGE_CHARS * 2)
        turns = build_payload(message, [_turn("assistant", offer)])["input"]
        assert turns[0]["content"] == offer[-CONTEXT_MESSAGE_CHARS:]
        assert turns[0]["content"].endswith("Shall I add the door sensor?")
        assert turns[1]["content"] == message

    def test_skips_other_roles_and_non_text(self) -> None:
        history = [
            _turn("system", "prompt"),
            _turn("tool", "{}"),
            _turn("assistant", [{"type": "text", "text": "blocks"}]),
            _turn("assistant", "  "),
            _turn("assistant", "Done."),
        ]
        assert build_payload("merci", history)["input"] == [
            _turn("assistant", "Done."),
            _turn("user", "merci"),
        ]

    def test_history_is_not_modified(self) -> None:
        offer = "z" * (CONTEXT_MESSAGE_CHARS + 10)
        history = [_turn("assistant", offer)]
        build_payload("ok", history)
        assert history == [_turn("assistant", offer)]


class TestAnswers:
    def test_need_at_threshold_pins_its_classes_and_domains(self) -> None:
        classes, domains = needs_from_answers(
            [_answer("temperature", NEED_THRESHOLD), _answer("cover", 0.9)]
        )
        assert classes == {"temperature"}
        assert domains == {"climate", "cover"}

    def test_below_threshold_pins_nothing(self) -> None:
        assert needs_from_answers([_answer("presence", NEED_THRESHOLD - 0.01)]) == (
            frozenset(),
            frozenset(),
        )

    def test_refusal_unknown_and_malformed_answers_drop_alone(self) -> None:
        classes, domains = needs_from_answers(
            [
                {"type": "refusal", "name": "lock"},
                _answer("not_a_need", 1.0),
                {"type": "predicate", "name": "fan", "probability": "high"},
                {"type": "choice", "name": "vacuum", "choice": True},
                _answer("opening", 0.97),
            ]
        )
        assert classes == {"door", "window", "opening"}
        assert domains == frozenset()


class TestGateway:
    async def test_answers_come_back_in_order(self, hass: HomeAssistant) -> None:
        answers = [_answer("opening", 0.98), _answer("cover", 0.02)]
        provider, session = _cloud(hass, _Response(200, {"answers": answers}))

        needs = await decide_needs(provider, "allume quand la porte s'ouvre")

        assert needs == (frozenset({"door", "window", "opening"}), frozenset())
        assert session.posted == [build_payload("allume quand la porte s'ouvre")]

    async def test_gateway_without_decisions_is_not_asked(self, hass: HomeAssistant) -> None:
        provider, session = _cloud(hass, _Response(200, {"answers": []}), supports=False)
        assert await decide_needs(provider, "ferme les volets") is None
        assert session.posted == []

    @pytest.mark.parametrize(
        "decisions",
        [
            _Response(503, {"error": {}}),
            _Response(200, {"no_answers": True}),
            _Response(200, ValueError("not json")),
            TimeoutError(),
        ],
        ids=["unavailable", "no-answers", "not-json", "timeout"],
    )
    async def test_failure_is_no_decision(
        self, hass: HomeAssistant, decisions: _Response | Exception
    ) -> None:
        provider, _ = _cloud(hass, decisions)
        assert await decide_needs(provider, "ferme les volets") is None

    async def test_blank_message_is_not_asked(self, hass: HomeAssistant) -> None:
        provider, session = _cloud(hass, _Response(200, {"answers": []}))
        assert await decide_needs(provider, "  ") is None
        assert session.posted == []

    async def test_other_providers_never_decide(self, hass: HomeAssistant) -> None:
        provider = AnthropicProvider(hass, api_key="k")
        assert provider.supports_decisions is False
        assert await decide_needs(provider, "ferme les volets") is None


def _switches(count: int) -> list[EntitySnapshot]:
    return [
        {"entity_id": f"switch.plug_{i}", "attributes": {"friendly_name": f"Plug {i}"}}
        for i in range(count)
    ]


_DOOR: EntitySnapshot = {
    "entity_id": "binary_sensor.front",
    "attributes": {"friendly_name": "Front Contact", "device_class": "door"},
}


class TestPinning:
    def test_decided_need_survives_the_cap(self) -> None:
        """A French request about a sensor named in English: no request word
        reaches it and the tables read no French, so only the decision keeps
        it inside the cap."""
        message = "allume le salon quand la porte d'entrée s'ouvre"
        entities = [*_switches(_CLOUD_MAX_ENTITIES), _DOOR]
        keywords = _low_context_keywords(message)

        without = _filter_cloud_entities(entities, keywords, message=message)
        with_decision = _filter_cloud_entities(
            entities,
            keywords,
            message=message,
            decided_needs=(frozenset({"door", "window", "opening"}), frozenset()),
        )

        assert _DOOR not in without
        assert _DOOR in with_decision
        assert len(with_decision) == _CLOUD_MAX_ENTITIES

    def test_decision_adds_to_the_tables_never_replaces(self) -> None:
        message = "turn on the hallway light when motion is detected"
        motion: EntitySnapshot = {
            "entity_id": "binary_sensor.hall",
            "attributes": {"friendly_name": "Hall", "device_class": "motion"},
        }
        entities = [*_switches(_CLOUD_MAX_ENTITIES), motion]

        selected = _filter_cloud_entities(
            entities,
            _low_context_keywords(message),
            message=message,
            decided_needs=(frozenset(), frozenset()),
        )

        assert motion in selected


class TestClient:
    async def test_small_home_is_not_asked(self, hass: HomeAssistant) -> None:
        provider, session = _cloud(hass, _Response(200, {"answers": []}))
        client = LLMClient(hass, provider)

        assert await client._decided_needs("ferme les volets", _switches(10)) is None
        assert session.posted == []

    async def test_home_past_the_cap_is_asked(self, hass: HomeAssistant) -> None:
        provider, session = _cloud(hass, _Response(200, {"answers": [_answer("cover", 0.99)]}))
        client = LLMClient(hass, provider)

        history = [_turn("user", "allume le salon à 19h"), _turn("assistant", "C'est fait.")]

        needs = await client._decided_needs(
            "et ferme les volets", _switches(_CLOUD_MAX_ENTITIES + 1), history
        )

        assert needs == (frozenset(), frozenset({"cover"}))
        assert [p["input"] for p in session.posted] == [
            [*history, _turn("user", "et ferme les volets")]
        ]


class _SlowResponse(_Response):
    async def __aenter__(self) -> _Response:
        await asyncio.sleep(5)
        return self


class TestTurnSafety:
    async def test_deadline_covers_the_capabilities_fetch(self, hass: HomeAssistant) -> None:
        """A gateway slow to say what it supports must not hold the turn past
        the decision's own timeout."""
        provider, session = _cloud(hass, _Response(200, {"answers": []}))
        session._capabilities = _SlowResponse(200, {"supports_decisions": True})

        started = time.monotonic()
        assert await provider.async_decide(build_payload("x"), timeout=0.05) is None
        assert time.monotonic() - started < 1
        assert session.posted == []

    async def test_cut_short_fetch_is_asked_again_soon(self, hass: HomeAssistant) -> None:
        """A capabilities fetch the deadline cancelled answered nothing, so it
        is retried like a failed one, not trusted for the whole TTL."""
        provider, session = _cloud(hass, _Response(200, {"answers": []}))
        session._capabilities = _SlowResponse(200, {"supports_decisions": True})

        assert await provider.async_decide(build_payload("x"), timeout=0.05) is None

        # Stamped as RETRY_S from expiry, as a failed fetch is.
        assert provider._capabilities_fetched_at is not None
        age = time.monotonic() - provider._capabilities_fetched_at
        assert age >= AIGATEWAY_CAPABILITIES_TTL_S - AIGATEWAY_CAPABILITIES_RETRY_S - 1

    @pytest.mark.parametrize("body", [[], "yes", None], ids=["list", "string", "null"])
    async def test_capabilities_that_are_not_an_object_mean_no_decision(
        self, hass: HomeAssistant, body: Any
    ) -> None:
        provider, session = _cloud(hass, _Response(200, {"answers": []}))
        session._capabilities = _Response(200, body)

        assert await provider.async_decide(build_payload("x")) is None
        assert provider.supports_decisions is False
        assert session.posted == []

    async def test_a_watering_request_shows_the_valve_to_a_cloud_model(
        self, hass: HomeAssistant
    ) -> None:
        """The chat builder's domain gate runs before pinning, so a valve it
        drops is one no need, decided or worded, can bring back."""
        valve: EntitySnapshot = {
            "entity_id": "valve.front_yard",
            "attributes": {"friendly_name": "Front Yard Zone"},
        }
        client = LLMClient(hass, AnthropicProvider(hass, api_key="k"))

        messages = client._build_chat_messages(
            "arrose le jardin",
            [*_switches(_CLOUD_MAX_ENTITIES), valve],
            None,
            None,
            system_prompt="s",
            decided_needs=(frozenset(), frozenset({"valve"})),
        )

        assert "valve.front_yard" in str(messages[-1]["content"])
