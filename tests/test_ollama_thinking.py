"""A model that thinks before answering answers without thinking in chat.

On local hardware a reasoning model (qwen3, deepseek-r1, ...) spends hundreds
of tokens a round before the first word of its answer. None of it reaches the
user, a tool turn pays it every round, and a long enough pause trips the
stream's inactivity guard. Ollama's /v1 endpoint switches it off with
``reasoning_effort: "none"``.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

from custom_components.selora_ai.providers.ollama import OllamaProvider

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

HOST = "http://ollama.test:11434"


async def _probed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, capabilities: list[str]
) -> OllamaProvider:
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": capabilities})
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")
    await provider.async_refresh_tool_capability()
    return provider


async def test_a_thinking_model_is_asked_not_to(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    provider = await _probed(hass, aioclient_mock, ["completion", "tools", "thinking"])

    payload = provider.build_payload("system", [{"role": "user", "content": "hi"}], stream=True)

    assert payload["reasoning_effort"] == "none"


async def test_any_other_model_gets_no_reasoning_field(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Only a model that says it thinks: other servers and templates may not
    know the field."""
    provider = await _probed(hass, aioclient_mock, ["completion", "tools"])

    payload = provider.build_payload("system", [{"role": "user", "content": "hi"}])

    assert "reasoning_effort" not in payload


def test_an_unprobed_model_gets_no_reasoning_field(hass: HomeAssistant) -> None:
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    assert "reasoning_effort" not in provider.build_payload("system", [])


async def test_a_request_without_tools_still_learns_the_model_thinks(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The per-turn probe runs only on tool turns; an automation edit or a
    title must not go out before anything asked."""
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion", "thinking"]})
    aioclient_mock.post(
        f"{HOST}/v1/chat/completions",
        json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
    )
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    await provider.send_request("system", [{"role": "user", "content": "hi"}])
    await provider.send_request("system", [{"role": "user", "content": "again"}])

    urls = [str(call[1]) for call in aioclient_mock.mock_calls]
    assert urls.count(f"{HOST}/api/show") == 1
    chat_bodies = [
        json.loads(call[2]) for call in aioclient_mock.mock_calls if "completions" in str(call[1])
    ]
    assert [body.get("reasoning_effort") for body in chat_bodies] == ["none", "none"]


async def test_a_metadata_timeout_does_not_delay_every_request(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{HOST}/api/show", exc=TimeoutError())
    aioclient_mock.post(
        f"{HOST}/v1/chat/completions",
        json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
    )
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    for _ in range(3):
        await provider.send_request("system", [{"role": "user", "content": "hi"}])

    urls = [str(call[1]) for call in aioclient_mock.mock_calls]
    assert urls.count(f"{HOST}/api/show") == 1


async def test_concurrent_first_requests_wait_for_the_probe(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{HOST}/api/show", json={"capabilities": ["completion", "thinking"]})
    aioclient_mock.post(
        f"{HOST}/v1/chat/completions",
        json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
    )
    provider = OllamaProvider(hass, host=HOST, model="qwen3:1.7b")

    await asyncio.gather(
        *(provider.send_request("system", [{"role": "user", "content": "hi"}]) for _ in range(3))
    )

    bodies = [
        json.loads(call[2]) for call in aioclient_mock.mock_calls if "completions" in str(call[1])
    ]
    assert [body.get("reasoning_effort") for body in bodies] == ["none"] * 3
