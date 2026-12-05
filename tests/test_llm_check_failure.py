"""Why the settings page's provider check failed.

A local Ollama that was down, or up without the chosen model, was reported as
"API key invalid or provider unreachable." — a key the user never typed. The
check now says which: the address could not be reached, or the server lacks
the model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.selora_ai.const import (
    LLM_PROVIDER_ANTHROPIC,
    LLM_PROVIDER_OLLAMA,
    LLM_PROVIDER_SELORA_LOCAL,
)

# Loaded here: the handler imports it lazily, and a first import on the loop
# trips the blocking-I/O guard.
from custom_components.selora_ai.providers import create_provider  # noqa: F401
from custom_components.selora_ai.websocket.linking import (
    _handle_websocket_validate_llm_key,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

_validate = _handle_websocket_validate_llm_key.__wrapped__
HOST = "http://192.0.2.10:11434"


async def _check(hass: HomeAssistant, **fields: Any) -> dict[str, Any]:
    conn = MagicMock()
    conn.user.is_admin = True
    await _validate(hass, conn, {"id": 1, "type": "selora_ai/validate_llm_key", **fields})
    return conn.send_result.call_args.args[1]


@pytest.mark.asyncio
async def test_ollama_without_the_model_names_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{HOST}/api/tags", json={"models": [{"name": "llama3:8b"}]})

    result = await _check(hass, provider=LLM_PROVIDER_OLLAMA, host=HOST, model="qwen3:1.7b")

    assert result["valid"] is False
    assert result["error_code"] == "model_missing"
    assert result["model"] == "qwen3:1.7b"
    assert result["host"] == HOST


@pytest.mark.asyncio
async def test_ollama_down_is_unreachable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{HOST}/api/tags", exc=aiohttp.ClientConnectionError())

    result = await _check(hass, provider=LLM_PROVIDER_OLLAMA, host=HOST, model="qwen3:1.7b")

    assert result["error_code"] == "unreachable"
    assert result["host"] == HOST
    assert "key" not in result["error"].lower()


@pytest.mark.asyncio
async def test_a_model_that_is_there_passes(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{HOST}/api/tags", json={"models": [{"name": "qwen3:1.7b"}]})

    result = await _check(hass, provider=LLM_PROVIDER_OLLAMA, host=HOST, model="qwen3:1.7b")

    assert result == {"valid": True}


@pytest.mark.asyncio
async def test_selora_ai_local_down_is_unreachable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{HOST}/health", exc=aiohttp.ClientConnectionError())

    with patch(
        "custom_components.selora_ai.providers.detect_selora_local_backend",
        AsyncMock(return_value=None),
    ):
        result = await _check(hass, provider=LLM_PROVIDER_SELORA_LOCAL, host=HOST)

    assert result["error_code"] == "unreachable"


@pytest.mark.asyncio
async def test_a_cloud_key_that_fails_keeps_the_key_message(hass: HomeAssistant) -> None:
    with patch(
        "custom_components.selora_ai.providers.anthropic.AnthropicProvider.health_check",
        AsyncMock(return_value=False),
    ):
        result = await _check(hass, provider=LLM_PROVIDER_ANTHROPIC, api_key="sk-test")

    assert result["error_code"] == "invalid_key"
