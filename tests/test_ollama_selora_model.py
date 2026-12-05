"""A Selora AI Local model chosen under the Ollama provider.

That model is trained on the Selora AI Local prompt. Sent the cloud prompt and
the full tool schema it overflows a 32k Ollama window, so an Ollama entry
naming it is driven by the Selora AI Local pipeline on the Ollama runtime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai import (
    _create_ollama_provider,
    _resolve_chat_pipeline,
)
from custom_components.selora_ai.const import (
    CONF_HOUSEHOLD_PROFILE,
    CONF_LLM_PROVIDER,
    CONF_OLLAMA_HOST,
    CONF_OLLAMA_MODEL,
    DOMAIN,
    HOUSEHOLD_PROFILE_LOCAL_MAX_CHARS,
    HOUSEHOLD_PROFILE_MAX_CHARS,
    LLM_PROVIDER_OLLAMA,
    LLM_PROVIDER_SELORA_LOCAL,
    SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED,
)
from custom_components.selora_ai.const import (
    SELORA_LOCAL_OLLAMA_UNIFIED_MODEL_FAMILY as FAM,
)
from custom_components.selora_ai.providers.ollama import OllamaProvider
from custom_components.selora_ai.providers.ollama_unified import is_unified_model_name
from custom_components.selora_ai.providers.selora_local import SeloraLocalProvider

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.typing import WebSocketGenerator

HF_MODEL = "hf.co/selorahomes/Selora-AI-LLM-1.7B-ollama:selora-ollama.Q6_K.gguf"
HOST = "http://192.0.2.10:11434"


@pytest.mark.parametrize(
    "name",
    [
        HF_MODEL,
        "hf.co/SeloraHomes/selora-ai-llm-4b-ollama:Q4_K_M",
        "hf.co/selorahomes/Selora-AI-LLM-1.7B-ollama",
        f"{FAM}:9.9.9",
        f"{FAM}:latest",
        FAM,
        f"  {FAM}:9.9.9  ",
    ],
)
def test_selora_releases_are_recognised(name: str) -> None:
    assert is_unified_model_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "llama4",
        "qwen3:1.7b",
        # A per-specialist model answers one intent only.
        f"{FAM}-command:9.9.9",
        # The llama-server repos hold a base model and adapters, not one model.
        "hf.co/selorahomes/Selora-AI-LLM-1.7B:Q6_K",
        "hf.co/someone/selora-ai-llm-1.7b-ollama:Q6_K",
        "",
        None,
    ],
)
def test_other_models_are_not(name: str | None) -> None:
    assert not is_unified_model_name(name)


def test_the_pipeline_follows_the_model() -> None:
    ollama = {CONF_LLM_PROVIDER: LLM_PROVIDER_OLLAMA}
    assert _resolve_chat_pipeline({**ollama, CONF_OLLAMA_MODEL: HF_MODEL}) == (
        LLM_PROVIDER_SELORA_LOCAL
    )
    assert _resolve_chat_pipeline({**ollama, CONF_OLLAMA_MODEL: "qwen3:8b"}) == (
        LLM_PROVIDER_OLLAMA
    )
    # Only the Ollama provider is rerouted: the model field is its own.
    assert _resolve_chat_pipeline({CONF_LLM_PROVIDER: "openai", CONF_OLLAMA_MODEL: HF_MODEL}) == (
        "openai"
    )


@pytest.mark.asyncio
async def test_a_selora_model_gets_the_local_pipeline_on_ollama(hass: HomeAssistant) -> None:
    provider = _create_ollama_provider(
        hass,
        {
            CONF_LLM_PROVIDER: LLM_PROVIDER_OLLAMA,
            CONF_OLLAMA_HOST: HOST,
            CONF_OLLAMA_MODEL: HF_MODEL,
        },
    )

    assert isinstance(provider, SeloraLocalProvider)
    assert provider._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED
    assert provider._ollama_model_override == HF_MODEL
    assert provider._host == HOST
    assert provider.is_low_context


@pytest.mark.asyncio
async def test_any_other_model_keeps_the_ollama_provider(hass: HomeAssistant) -> None:
    provider = _create_ollama_provider(
        hass,
        {
            CONF_LLM_PROVIDER: LLM_PROVIDER_OLLAMA,
            CONF_OLLAMA_HOST: HOST,
            CONF_OLLAMA_MODEL: "qwen3:8b",
        },
    )

    assert isinstance(provider, OllamaProvider)
    assert provider.model == "qwen3:8b"


@pytest.mark.asyncio
async def test_settings_treat_a_selora_model_as_selora_ai_local(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    """The settings page advertises what the model can do: no next-message
    guess (it writes no free prose) and the local profile budget."""
    MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_LLM_PROVIDER: LLM_PROVIDER_OLLAMA,
            CONF_OLLAMA_HOST: HOST,
            CONF_OLLAMA_MODEL: HF_MODEL,
            CONF_HOUSEHOLD_PROFILE: "",
        },
    ).add_to_hass(hass)
    from homeassistant.components import websocket_api  # noqa: PLC0415

    from custom_components.selora_ai.websocket.linking import (  # noqa: PLC0415
        _handle_websocket_get_config,
    )

    websocket_api.async_register_command(hass, _handle_websocket_get_config)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "selora_ai/get_config"})
    config = (await client.receive_json())["result"]

    assert config["llm_provider"] == LLM_PROVIDER_OLLAMA
    assert config["next_prompt_available"] is False
    assert config["next_prompt_enabled"] is False
    assert config["household_profile_max_chars"] == HOUSEHOLD_PROFILE_LOCAL_MAX_CHARS
    assert HOUSEHOLD_PROFILE_LOCAL_MAX_CHARS != HOUSEHOLD_PROFILE_MAX_CHARS
