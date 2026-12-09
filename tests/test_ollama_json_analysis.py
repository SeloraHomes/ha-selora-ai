"""The suggestions analysis on Ollama is decoded against a JSON schema.

A small model asked for a JSON array of automations sometimes closed an array
before the object inside it (``...}}`` then ``],``): the reply failed to parse
and the analysis came back empty. Ollama decodes against a schema when asked,
so the reply always parses. Providers that cannot enforce one are not sent it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from custom_components.selora_ai.llm_client import LLMClient
from custom_components.selora_ai.providers import create_provider
from custom_components.selora_ai.providers.ollama import OllamaProvider

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

HOST = "http://ollama.test:11434"
_SUGGESTION = {
    "alias": "Sunset Alert",
    "description": "Notify at sunset",
    "triggers": [{"trigger": "sun", "event": "sunset"}],
    "actions": [{"action": "notify.persistent_notification", "data": {"message": "Sunset"}}],
}
_SNAPSHOT: Any = {
    "devices": [],
    "entity_states": [{"entity_id": "sun.sun", "state": "above_horizon"}],
    "automations": [],
    "recorder_history": [],
}


def _sse(text: str) -> str:
    chunk = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"


async def test_the_ollama_analysis_asks_for_a_json_array(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion"]})
    aioclient_mock.post(f"{HOST}/v1/chat/completions", text=_sse(json.dumps([_SUGGESTION])))
    client = LLMClient(hass, OllamaProvider(hass, host=HOST, model="qwen3:1.7b"))

    suggestions = await client.analyze_home_data(_SNAPSHOT)

    assert [s["alias"] for s in suggestions] == ["Sunset Alert"]
    body = next(
        json.loads(call[2]) for call in aioclient_mock.mock_calls if "completions" in str(call[1])
    )
    schema = body["response_format"]["json_schema"]["schema"]
    assert body["response_format"]["type"] == "json_schema"
    assert schema["type"] == "array"


async def test_a_chat_request_is_not_constrained(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Only the analysis expects JSON; chat replies are prose."""
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion"]})
    aioclient_mock.post(f"{HOST}/v1/chat/completions", text=_sse("hello"))
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    chunks = [c async for c in provider.send_request_stream("system", [])]

    assert "".join(chunks) == "hello"
    body = next(
        json.loads(call[2]) for call in aioclient_mock.mock_calls if "completions" in str(call[1])
    )
    assert "response_format" not in body


async def test_a_provider_that_cannot_enforce_it_is_not_sent_it(hass: HomeAssistant) -> None:
    client = LLMClient(hass, create_provider("anthropic", hass, api_key="test-key"))
    seen: dict[str, Any] = {}

    async def _stream(system: str, messages: list[dict[str, str]], **kw: Any) -> AsyncIterator[str]:
        seen.update(kw)
        yield json.dumps([_SUGGESTION])

    client._provider.send_request_stream = _stream  # type: ignore[method-assign]

    await client.analyze_home_data(_SNAPSHOT)

    assert "json_schema" not in seen


async def test_an_ollama_that_refuses_the_schema_still_answers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """An older Ollama may reject the schema: the analysis goes on without it,
    and later requests no longer send it."""
    from pytest_homeassistant_custom_component.test_util.aiohttp import (  # noqa: PLC0415
        AiohttpClientMockResponse,
    )

    url = f"{HOST}/v1/chat/completions"

    async def _answer(method: str, request_url: Any, data: Any) -> AiohttpClientMockResponse:
        body = json.loads(data)
        if "response_format" in body:
            return AiohttpClientMockResponse(
                method, request_url, status=400, json={"error": {"message": "invalid format"}}
            )
        return AiohttpClientMockResponse(method, request_url, text=_sse(json.dumps([_SUGGESTION])))

    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion"]})
    aioclient_mock.post(url, side_effect=_answer)
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")
    client = LLMClient(hass, provider)

    first = await client.analyze_home_data(_SNAPSHOT)
    second = await client.analyze_home_data(_SNAPSHOT)

    assert [s["alias"] for s in first] == [s["alias"] for s in second] == ["Sunset Alert"]
    sent = [
        "response_format" in json.loads(call[2])
        for call in aioclient_mock.mock_calls
        if "completions" in str(call[1])
    ]
    assert sent == [True, False, False]
    assert provider.supports_json_schema is False
    # The schema is the instance's to drop; a fresh provider asks again.
    assert OllamaProvider(hass, host=HOST, model="qwen3:1.7b").supports_json_schema is True


async def test_another_refusal_is_not_retried_without_the_schema(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Only a request that carried the schema is retried without it."""
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion"]})
    aioclient_mock.post(
        f"{HOST}/v1/chat/completions", status=400, json={"error": {"message": "bad request"}}
    )
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    with pytest.raises(ConnectionError):
        _ = [c async for c in provider.send_request_stream("system", [])]

    calls = [c for c in aioclient_mock.mock_calls if "completions" in str(c[1])]
    assert len(calls) == 1
    assert provider.supports_json_schema is True


async def test_a_refusal_that_is_not_the_schema_keeps_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A prompt over the window is refused whatever the schema: it is not
    dropped for good over it, nor retried without it."""
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion"]})
    aioclient_mock.post(
        f"{HOST}/v1/chat/completions",
        status=400,
        json={"error": {"message": "the input length exceeds the context length"}},
    )
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    with pytest.raises(ConnectionError):
        _ = [
            c
            async for c in provider.send_request_stream(
                "system", [], json_schema={"type": "object"}
            )
        ]

    calls = [c for c in aioclient_mock.mock_calls if "completions" in str(c[1])]
    assert len(calls) == 1
    assert provider.supports_json_schema is True
