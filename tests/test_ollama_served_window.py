"""The window an Ollama model is loaded with, read before each tool turn.

``/api/show`` reports a Modelfile ``num_ctx`` only; a window set by
``OLLAMA_CONTEXT_LENGTH`` or the Ollama app shows up in ``/api/ps`` once the
model is running. Some Ollama releases do not refuse an oversized prompt:
they cut it to half the window from the front, so the system prompt is lost
without a word and the window can never be learned from a refusal.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from custom_components.selora_ai.providers.ollama import OllamaProvider

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

HOST = "http://ollama.test:11434"


def _ps(*models: tuple[str, int]) -> dict:
    return {
        "models": [
            {"name": name, "model": name, "context_length": length} for name, length in models
        ]
    }


def _provider(hass: HomeAssistant, model: str = "qwen3:8b") -> OllamaProvider:
    return OllamaProvider(hass, host=HOST, model=model)


async def test_reads_the_window_of_the_running_model(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{HOST}/api/generate", json={"done": True})
    aioclient_mock.get(f"{HOST}/api/ps", json=_ps(("other:1b", 131072), ("qwen3:8b", 32768)))
    provider = _provider(hass)

    await provider.async_refresh_served_window()

    assert provider.context_window == 32768


async def test_loads_the_model_with_the_chat_options_before_reading(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Loaded first, every time: the first turn after the model unloaded must
    not go out blind, and a runner another client loaded with its own
    ``num_ctx`` is reloaded the way the chat request would reload it."""
    aioclient_mock.post(f"{HOST}/api/generate", json={"done": True})
    aioclient_mock.get(f"{HOST}/api/ps", json=_ps(("qwen3:8b", 8192)))
    provider = _provider(hass)

    await provider.async_refresh_served_window()

    assert provider.context_window == 8192
    urls = [str(call[1]) for call in aioclient_mock.mock_calls]
    assert urls == [f"{HOST}/api/generate", f"{HOST}/api/ps"]
    load = json.loads(aioclient_mock.mock_calls[0][2])
    # No prompt (load only) and no options (the chat request sends none).
    assert load == {"model": "qwen3:8b"}


async def test_an_untagged_model_matches_its_latest_tag(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{HOST}/api/generate", json={"done": True})
    aioclient_mock.get(f"{HOST}/api/ps", json=_ps(("llama4:latest", 16384)))
    provider = _provider(hass, model="llama4")

    await provider.async_refresh_served_window()

    assert provider.context_window == 16384


async def test_the_smallest_known_window_wins(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{HOST}/api/generate", json={"done": True})
    aioclient_mock.get(f"{HOST}/api/ps", json=_ps(("qwen3:8b", 8192)))
    provider = _provider(hass)
    provider._context_window = 32768  # a Modelfile num_ctx the server overrides

    await provider.async_refresh_served_window()

    assert provider.context_window == 8192


async def test_a_failed_read_keeps_the_last_window(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    provider = _provider(hass)
    provider._loaded_context_window = 32768
    aioclient_mock.post(f"{HOST}/api/generate", json={"done": True})
    aioclient_mock.get(f"{HOST}/api/ps", exc=TimeoutError())

    await provider.async_refresh_served_window()

    assert provider.context_window == 32768


async def test_a_model_that_will_not_load_leaves_the_window_unknown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{HOST}/api/ps", json=_ps())
    aioclient_mock.post(f"{HOST}/api/generate", status=404, json={"error": "not found"})
    provider = _provider(hass)

    await provider.async_refresh_served_window()

    assert provider.context_window is None


async def test_a_malformed_reply_is_ignored(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{HOST}/api/ps",
        json={"models": [{"name": "qwen3:8b", "context_length": "32768"}, "junk", None]},
    )
    aioclient_mock.post(f"{HOST}/api/generate", json={"done": True})
    provider = _provider(hass)

    await provider.async_refresh_served_window()

    assert provider.context_window is None


async def test_a_blocked_load_still_reads_a_running_model(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A proxy that refuses /api/generate may still pass /api/ps."""
    aioclient_mock.post(f"{HOST}/api/generate", status=403)
    aioclient_mock.get(f"{HOST}/api/ps", json=_ps(("qwen3:8b", 16384)))
    provider = _provider(hass)

    await provider.async_refresh_served_window()

    assert provider.context_window == 16384
