"""Selora AI websocket handlers: linking.

Extracted from __init__.py. Handlers reach shared integration
helpers via ``from .. import`` (safe: this module is imported
lazily at registration time, after the package has loaded).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import decorators
from homeassistant.core import HomeAssistant
import voluptuous as vol

from .. import (
    _aigateway_view,
    _ensure_exclude_label,
    _find_llm,
    _mask_api_key,
    _require_admin,
    _resolve_chat_pipeline,
    _resolve_llm_entry,
    _resolve_llm_provider,
)
from ..const import (
    AUTOMATION_STALE_DAYS,
    CONF_AIGATEWAY_ACCESS_TOKEN,
    CONF_AIGATEWAY_CLIENT_ID,
    CONF_AIGATEWAY_EXPIRES_AT,
    CONF_AIGATEWAY_REFRESH_TOKEN,
    CONF_AIGATEWAY_USER_EMAIL,
    CONF_AIGATEWAY_USER_ID,
    CONF_ANTHROPIC_API_KEY,
    CONF_ANTHROPIC_MODEL,
    CONF_AUTO_PURGE_STALE,
    CONF_COLLECTOR_ENABLED,
    CONF_COLLECTOR_END_TIME,
    CONF_COLLECTOR_INTERVAL,
    CONF_COLLECTOR_MODE,
    CONF_COLLECTOR_START_TIME,
    CONF_DISCOVERY_ENABLED,
    CONF_DISCOVERY_END_TIME,
    CONF_DISCOVERY_INTERVAL,
    CONF_DISCOVERY_MODE,
    CONF_DISCOVERY_START_TIME,
    CONF_ENTRY_TYPE,
    CONF_FRIGATE_PASSWORD,
    CONF_FRIGATE_URL,
    CONF_FRIGATE_USERNAME,
    CONF_GEMINI_API_KEY,
    CONF_GEMINI_MODEL,
    CONF_HOUSEHOLD_PROFILE,
    CONF_INSIGHTS_ENABLED,
    CONF_INSIGHTS_INTERVAL,
    CONF_LLM_PRICING_OVERRIDES,
    CONF_LLM_PROVIDER,
    CONF_NEXT_PROMPT_ENABLED,
    CONF_OLLAMA_HOST,
    CONF_OLLAMA_MODEL,
    CONF_OPENAI_API_KEY,
    CONF_OPENAI_MODEL,
    CONF_OPENROUTER_API_KEY,
    CONF_OPENROUTER_MODEL,
    CONF_PATTERN_ENABLED,
    CONF_SELORA_ALEXA_AUDIENCE,
    CONF_SELORA_ALEXA_ISSUER,
    CONF_SELORA_ALEXA_JWT_KEY,
    CONF_SELORA_ALEXA_SCOPE,
    CONF_SELORA_CONNECT_ENABLED,
    CONF_SELORA_CONNECT_URL,
    CONF_SELORA_INSTALLATION_ID,
    CONF_SELORA_JWT_KEY,
    CONF_SELORA_LOCAL_BACKEND,
    CONF_SELORA_LOCAL_HOST,
    CONF_SELORA_LOCAL_OLLAMA_MODEL,
    CONF_SELORA_MCP_URL,
    CONF_TELEMETRY_ENABLED,
    CONF_TELEMETRY_PROMPT_SEEN,
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_AUTO_PURGE_STALE,
    DEFAULT_COLLECTOR_ENABLED,
    DEFAULT_COLLECTOR_END_TIME,
    DEFAULT_COLLECTOR_INTERVAL,
    DEFAULT_COLLECTOR_MODE,
    DEFAULT_COLLECTOR_START_TIME,
    DEFAULT_DISCOVERY_ENABLED,
    DEFAULT_DISCOVERY_END_TIME,
    DEFAULT_DISCOVERY_INTERVAL,
    DEFAULT_DISCOVERY_MODE,
    DEFAULT_DISCOVERY_START_TIME,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_HOUSEHOLD_PROFILE,
    DEFAULT_INSIGHTS_INTERVAL,
    DEFAULT_LLM_PROVIDER,
    DEFAULT_OLLAMA_HOST,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_OPENAI_MODEL,
    DEFAULT_OPENROUTER_HOST,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_SELORA_CONNECT_URL,
    DEFAULT_SELORA_LOCAL_HOST,
    DEFAULT_TELEMETRY_ENABLED,
    DEFAULT_TELEMETRY_PROMPT_SEEN,
    DOMAIN,
    HOUSEHOLD_PROFILE_LOCAL_MAX_CHARS,
    HOUSEHOLD_PROFILE_MAX_CHARS,
    LLM_PROVIDER_ANTHROPIC,
    LLM_PROVIDER_GEMINI,
    LLM_PROVIDER_OLLAMA,
    LLM_PROVIDER_OPENAI,
    LLM_PROVIDER_OPENROUTER,
    LLM_PROVIDER_SELORA_LOCAL,
    SELORA_EXCLUDE_LABEL_ID,
    SELORA_EXCLUDE_LABEL_NAME,
)
from ..frigate.client import normalize_frigate_url
from ..helpers import sanitize_household_profile
from ..next_prompt import next_prompt_available, next_prompt_enabled

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ..providers.base import LLMProvider

_LOGGER = logging.getLogger(__name__)


def _frigate_view(hass: HomeAssistant, config_data: dict[str, Any]) -> dict[str, Any]:
    """Frigate's connection for the settings page; never its password.

    ``frigate_source`` is who connects Frigate: ``hub`` (Selora OS set up the
    Frigate integration), ``integration`` (the user did), or empty, when the
    page's own fields do. Its address is not shown: the user cannot change it
    here.
    """
    from ..frigate.client import frigate_entry, managed_by_hub  # noqa: PLC0415

    entry = frigate_entry(hass)
    source = "" if entry is None else "hub" if managed_by_hub(entry) else "integration"
    return {
        "frigate_source": source,
        "frigate_url": config_data.get(CONF_FRIGATE_URL, ""),
        "frigate_username": config_data.get(CONF_FRIGATE_USERNAME, ""),
        "frigate_password_set": bool(config_data.get(CONF_FRIGATE_PASSWORD)),
    }


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/get_config",
    }
)
async def _handle_websocket_get_config(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the current integration config."""
    if not _require_admin(connection, msg):
        return

    entry = _resolve_llm_entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_configured", "Selora AI not configured")
        return

    from ..entity_filter import resolve_label_tagged_items

    # Merge entry data with options for a complete view
    config_data = {**entry.data, **entry.options}
    aigw = _aigateway_view(config_data)

    from ..providers import discover_selora_local_host

    _selora_local_discovered_host = await discover_selora_local_host(
        hass, config_data.get(CONF_SELORA_LOCAL_HOST)
    )
    _selora_local_available = _selora_local_discovered_host is not None

    # Installed integration version — the frontend keys its recipe-catalog
    # cache on this so an upgrade never reuses a catalog filtered by the
    # old version's min-version gate. Blocking read, cached after first.
    from ..recipes.version_gate import integration_version

    _integration_version = await hass.async_add_executor_job(integration_version)

    # Whether the ACTIVE provider/model can analyze images — gates the
    # panel's drop/paste-a-screenshot affordance in the composer. Gateway
    # providers discover this from their backend (TTL-cached, never raises).
    _llm = _find_llm(hass)
    _provider = getattr(_llm, "provider", None)
    if _provider is not None:
        await _provider.async_refresh_capabilities()
    _supports_vision = bool(getattr(_provider, "supports_vision", False))

    connection.send_result(
        msg["id"],
        {
            "llm_provider": _resolve_llm_provider(config_data),
            "supports_vision": _supports_vision,
            "integration_version": _integration_version,
            # Never send the raw key to the frontend — only a safe display hint.
            "anthropic_api_key_hint": _mask_api_key(config_data.get(CONF_ANTHROPIC_API_KEY, "")),
            "anthropic_api_key_set": bool(config_data.get(CONF_ANTHROPIC_API_KEY)),
            "anthropic_model": config_data.get(CONF_ANTHROPIC_MODEL, DEFAULT_ANTHROPIC_MODEL),
            "gemini_api_key_hint": _mask_api_key(config_data.get(CONF_GEMINI_API_KEY, "")),
            "gemini_api_key_set": bool(config_data.get(CONF_GEMINI_API_KEY)),
            "gemini_model": config_data.get(CONF_GEMINI_MODEL, DEFAULT_GEMINI_MODEL),
            "openai_api_key_hint": _mask_api_key(config_data.get(CONF_OPENAI_API_KEY, "")),
            "openai_api_key_set": bool(config_data.get(CONF_OPENAI_API_KEY)),
            "openai_model": config_data.get(CONF_OPENAI_MODEL, DEFAULT_OPENAI_MODEL),
            "openrouter_api_key_hint": _mask_api_key(config_data.get(CONF_OPENROUTER_API_KEY, "")),
            "openrouter_api_key_set": bool(config_data.get(CONF_OPENROUTER_API_KEY)),
            "openrouter_model": config_data.get(CONF_OPENROUTER_MODEL, DEFAULT_OPENROUTER_MODEL),
            "ollama_host": config_data.get(CONF_OLLAMA_HOST, DEFAULT_OLLAMA_HOST),
            "ollama_model": config_data.get(CONF_OLLAMA_MODEL, DEFAULT_OLLAMA_MODEL),
            "selora_local_host": config_data.get(CONF_SELORA_LOCAL_HOST, DEFAULT_SELORA_LOCAL_HOST),
            "selora_local_available": _selora_local_available,
            "selora_local_discovered_host": _selora_local_discovered_host,
            # Background Services
            "collector_enabled": config_data.get(CONF_COLLECTOR_ENABLED, DEFAULT_COLLECTOR_ENABLED),
            "collector_mode": config_data.get(CONF_COLLECTOR_MODE, DEFAULT_COLLECTOR_MODE),
            "collector_interval": config_data.get(
                CONF_COLLECTOR_INTERVAL, DEFAULT_COLLECTOR_INTERVAL
            ),
            "collector_start_time": config_data.get(
                CONF_COLLECTOR_START_TIME, DEFAULT_COLLECTOR_START_TIME
            ),
            "collector_end_time": config_data.get(
                CONF_COLLECTOR_END_TIME, DEFAULT_COLLECTOR_END_TIME
            ),
            "auto_purge_stale": config_data.get(CONF_AUTO_PURGE_STALE, DEFAULT_AUTO_PURGE_STALE),
            "stale_days": AUTOMATION_STALE_DAYS,
            "discovery_enabled": config_data.get(CONF_DISCOVERY_ENABLED, DEFAULT_DISCOVERY_ENABLED),
            "discovery_mode": config_data.get(CONF_DISCOVERY_MODE, DEFAULT_DISCOVERY_MODE),
            "discovery_interval": config_data.get(
                CONF_DISCOVERY_INTERVAL, DEFAULT_DISCOVERY_INTERVAL
            ),
            "discovery_start_time": config_data.get(
                CONF_DISCOVERY_START_TIME, DEFAULT_DISCOVERY_START_TIME
            ),
            "discovery_end_time": config_data.get(
                CONF_DISCOVERY_END_TIME, DEFAULT_DISCOVERY_END_TIME
            ),
            "pattern_detection_enabled": config_data.get(CONF_PATTERN_ENABLED, True),
            "insights_enabled": config_data.get(CONF_INSIGHTS_ENABLED, True),
            "insights_interval": config_data.get(CONF_INSIGHTS_INTERVAL, DEFAULT_INSIGHTS_INTERVAL),
            "exclude_label_id": SELORA_EXCLUDE_LABEL_ID,
            "exclude_label_name": SELORA_EXCLUDE_LABEL_NAME,
            "label_tagged": resolve_label_tagged_items(hass),
            # Anonymous telemetry (opt-in, off by default)
            "telemetry_enabled": config_data.get(CONF_TELEMETRY_ENABLED, DEFAULT_TELEMETRY_ENABLED),
            "telemetry_prompt_seen": config_data.get(
                CONF_TELEMETRY_PROMPT_SEEN, DEFAULT_TELEMETRY_PROMPT_SEEN
            ),
            # Predicted next message in the composer (see next_prompt.py)
            "next_prompt_available": next_prompt_available(_resolve_chat_pipeline(config_data)),
            "next_prompt_enabled": next_prompt_enabled(
                config_data, _resolve_chat_pipeline(config_data)
            ),
            # Frigate: the integration's connection when it has one, else ours
            **_frigate_view(hass, config_data),
            # Selora Connect
            "selora_connect_enabled": config_data.get(CONF_SELORA_CONNECT_ENABLED, False),
            "selora_connect_url": config_data.get(
                CONF_SELORA_CONNECT_URL, DEFAULT_SELORA_CONNECT_URL
            ),
            "selora_installation_id": config_data.get(CONF_SELORA_INSTALLATION_ID, ""),
            "selora_mcp_url": config_data.get(CONF_SELORA_MCP_URL, ""),
            # Selora Cloud (AI Gateway OAuth)
            "aigateway_linked": bool(aigw["refresh_token"]),
            "aigateway_user_email": aigw["user_email"],
            # LLM pricing overrides — shape: {provider: {model: [in_per_mtok, out_per_mtok]}}
            "llm_pricing_overrides": config_data.get(CONF_LLM_PRICING_OVERRIDES, {}),
            # Household profile — free-form "soul/memory" injected into prompts
            "household_profile": config_data.get(CONF_HOUSEHOLD_PROFILE, DEFAULT_HOUSEHOLD_PROFILE),
            # Provider-aware: the low-context local model truncates the profile far
            # earlier in the prompt (see _household_profile_block(local=True)), so
            # the editor must advertise that smaller budget rather than promise
            # 2000 chars and silently drop most of them at request time.
            "household_profile_max_chars": (
                HOUSEHOLD_PROFILE_LOCAL_MAX_CHARS
                if _resolve_chat_pipeline(config_data) == LLM_PROVIDER_SELORA_LOCAL
                else HOUSEHOLD_PROFILE_MAX_CHARS
            ),
        },
    )


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/update_config",
        vol.Required("config"): dict,
    }
)
async def _handle_websocket_update_config(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Update the integration config and re-initialize."""
    if not _require_admin(connection, msg):
        return

    entry = _resolve_llm_entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_configured", "Selora AI not configured")
        return

    new_config = msg["config"]

    # Split into data and options
    data_keys = {
        CONF_LLM_PROVIDER,
        CONF_ANTHROPIC_API_KEY,
        CONF_ANTHROPIC_MODEL,
        CONF_GEMINI_API_KEY,
        CONF_GEMINI_MODEL,
        CONF_OPENAI_API_KEY,
        CONF_OPENAI_MODEL,
        CONF_OPENROUTER_API_KEY,
        CONF_OPENROUTER_MODEL,
        CONF_OLLAMA_HOST,
        CONF_OLLAMA_MODEL,
        CONF_SELORA_LOCAL_HOST,
        # Which runtime is serving the local model, and (for the Ollama
        # runtime) an explicit model tag. Both change how requests are
        # addressed, so they belong in data alongside the host rather
        # than in options — and without them here the allowlist below
        # would drop every attempt to save one.
        CONF_SELORA_LOCAL_BACKEND,
        CONF_SELORA_LOCAL_OLLAMA_MODEL,
        CONF_ENTRY_TYPE,
        CONF_SELORA_CONNECT_ENABLED,
        CONF_SELORA_CONNECT_URL,
        CONF_SELORA_INSTALLATION_ID,
        CONF_SELORA_JWT_KEY,
        CONF_FRIGATE_URL,
        CONF_FRIGATE_USERNAME,
        CONF_FRIGATE_PASSWORD,
    }

    new_data = {k: v for k, v in new_config.items() if k in data_keys}
    if CONF_FRIGATE_URL in new_data:
        if not str(new_data[CONF_FRIGATE_URL] or "").strip():
            # No Frigate: its login goes with it.
            new_data.update(
                {CONF_FRIGATE_URL: "", CONF_FRIGATE_USERNAME: "", CONF_FRIGATE_PASSWORD: ""}
            )
        elif (url := normalize_frigate_url(str(new_data[CONF_FRIGATE_URL]))) is None:
            connection.send_error(
                msg["id"],
                "invalid_frigate_url",
                "Selora Vision's address must be http(s)://host:port",
            )
            return
        else:
            new_data[CONF_FRIGATE_URL] = url
    new_options = {k: v for k, v in new_config.items() if k not in data_keys}

    # Only persist KNOWN settable options. Without this any key a client sends
    # lands in entry.options verbatim — a crafted (admin) payload could bloat
    # the entry with junk keys or flip a future safety-gating option that isn't
    # meant to be user-settable. Data-keys (credentials/JWT) are already handled
    # above; this allowlist mirrors the option surface get_config exposes.
    allowed_option_keys = {
        CONF_COLLECTOR_ENABLED,
        CONF_COLLECTOR_MODE,
        CONF_COLLECTOR_INTERVAL,
        CONF_COLLECTOR_START_TIME,
        CONF_COLLECTOR_END_TIME,
        CONF_DISCOVERY_ENABLED,
        CONF_DISCOVERY_MODE,
        CONF_DISCOVERY_INTERVAL,
        CONF_DISCOVERY_START_TIME,
        CONF_DISCOVERY_END_TIME,
        CONF_AUTO_PURGE_STALE,
        CONF_INSIGHTS_ENABLED,
        CONF_INSIGHTS_INTERVAL,
        CONF_TELEMETRY_ENABLED,
        CONF_TELEMETRY_PROMPT_SEEN,
        CONF_LLM_PRICING_OVERRIDES,
        CONF_HOUSEHOLD_PROFILE,
        "pattern_detection_enabled",  # frontend key (see get_config)
        CONF_NEXT_PROMPT_ENABLED,
    }
    unknown_keys = [k for k in new_options if k not in allowed_option_keys]
    if unknown_keys:
        _LOGGER.warning(
            "Ignoring unrecognized config option key(s): %s", ", ".join(sorted(unknown_keys))
        )
        for k in unknown_keys:
            new_options.pop(k, None)

    # A bool or nothing: an absent key is what lets the provider decide.
    if not isinstance(new_options.get(CONF_NEXT_PROMPT_ENABLED, False), bool):
        new_options.pop(CONF_NEXT_PROMPT_ENABLED)

    # Sanitize + hard-cap the household profile before it is stored. It is
    # user-authored free text that flows into the LLM system prompt, so we
    # strip control chars and truncate here (defense in depth — the prompt
    # builder re-truncates at injection time too).
    if CONF_HOUSEHOLD_PROFILE in new_options:
        new_options[CONF_HOUSEHOLD_PROFILE] = sanitize_household_profile(
            new_options[CONF_HOUSEHOLD_PROFILE], HOUSEHOLD_PROFILE_MAX_CHARS
        )

    # Never store a null/empty provider — fall back to the existing value.
    if CONF_LLM_PROVIDER in new_data and not new_data[CONF_LLM_PROVIDER]:
        new_data[CONF_LLM_PROVIDER] = entry.data.get(CONF_LLM_PROVIDER) or DEFAULT_LLM_PROVIDER

    await _detect_selora_local_runtime(hass, entry.data, new_data)

    # Only overwrite the stored API keys if the frontend sent a new non-empty value.
    # The frontend sends an empty string when the user hasn't touched the key field,
    # so we must not clobber the existing key in that case.
    for key in (
        CONF_ANTHROPIC_API_KEY,
        CONF_GEMINI_API_KEY,
        CONF_OPENAI_API_KEY,
        CONF_OPENROUTER_API_KEY,
    ):
        if key in new_data and not new_data[key]:
            new_data.pop(key, None)
    # Frigate's password likewise, unless Frigate itself was cleared above —
    # and only for the address and login it was given for: kept for another
    # host, it would be sent there.
    if new_data.get(CONF_FRIGATE_URL) and not new_data.get(CONF_FRIGATE_PASSWORD):
        same_login = new_data[CONF_FRIGATE_URL] == entry.data.get(
            CONF_FRIGATE_URL
        ) and new_data.get(
            CONF_FRIGATE_USERNAME, entry.data.get(CONF_FRIGATE_USERNAME)
        ) == entry.data.get(CONF_FRIGATE_USERNAME)
        if same_login:
            new_data.pop(CONF_FRIGATE_PASSWORD, None)
        else:
            new_data[CONF_FRIGATE_PASSWORD] = ""

    # Keys that only affect the frontend — no reload needed. The telemetry
    # consent flag only gates the one-time banner; it changes no backend
    # behaviour, so persisting it must never trigger a reload.
    # Frigate's connection is read on every use (frigate/client.py), and
    # which tools are offered with it, so it needs no reload either.
    frontend_only_keys = {
        CONF_TELEMETRY_PROMPT_SEEN,
        CONF_FRIGATE_URL,
        CONF_FRIGATE_USERNAME,
        CONF_FRIGATE_PASSWORD,
    }
    # Keys whose change can be applied live to the running LLMClient
    # without rebuilding it. Pricing overrides only impact cost reporting
    # for subsequent calls, so a hot update is enough. The telemetry
    # toggle is read live by ``TelemetryClient`` on every emit, so flipping
    # it needs no reload either.
    # The household profile is pushed to the running client below, so editing
    # it applies live without an integration reload.
    # The next-prompt toggle is read from the entry on every prediction.
    hot_option_keys = {
        CONF_LLM_PRICING_OVERRIDES,
        CONF_TELEMETRY_ENABLED,
        CONF_HOUSEHOLD_PROFILE,
        CONF_NEXT_PROMPT_ENABLED,
    }

    # Check if any backend-relevant keys actually changed
    old_data = {**entry.data}
    old_options = {**entry.options}
    needs_reload = False
    for k, v in new_data.items():
        if k not in frontend_only_keys and old_data.get(k) != v:
            needs_reload = True
            break
    if not needs_reload:
        for k, v in new_options.items():
            if k not in frontend_only_keys and k not in hot_option_keys and old_options.get(k) != v:
                needs_reload = True
                break

    # Update the entry
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, **new_data}, options={**entry.options, **new_options}
    )

    # Apply hot-reloadable option changes directly to the running client.
    if CONF_LLM_PRICING_OVERRIDES in new_options or CONF_HOUSEHOLD_PROFILE in new_options:
        llm = _find_llm(hass)
        if llm is not None:
            if CONF_LLM_PRICING_OVERRIDES in new_options and hasattr(llm, "set_pricing_overrides"):
                llm.set_pricing_overrides(new_options[CONF_LLM_PRICING_OVERRIDES] or {})
            if CONF_HOUSEHOLD_PROFILE in new_options and hasattr(llm, "set_household_profile"):
                llm.set_household_profile(new_options[CONF_HOUSEHOLD_PROFILE])

    # Send result BEFORE reload so the frontend gets a response
    connection.send_result(msg["id"], {"status": "success"})

    if needs_reload:
        # Schedule the reload as a background task so the WS response arrives first
        async def _reload() -> None:
            try:
                await hass.config_entries.async_reload(entry.entry_id)
            except Exception:
                _LOGGER.exception("Failed to reload entry after config update")

        hass.async_create_task(_reload())


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/apply_exclude_label",
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
        vol.Optional("area_id"): str,
    }
)
async def _handle_websocket_apply_exclude_label(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Tag an entity / device / area with the Selora exclude label."""
    if not _require_admin(connection, msg):
        return

    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from ..entity_filter import resolve_label_tagged_items

    label_id = _ensure_exclude_label(hass)
    if label_id is None:
        connection.send_error(msg["id"], "label_unavailable", "Could not access label registry")
        return

    entity_id = msg.get("entity_id")
    device_id = msg.get("device_id")
    area_id = msg.get("area_id")
    if not (entity_id or device_id or area_id):
        connection.send_error(
            msg["id"], "missing_target", "entity_id, device_id, or area_id required"
        )
        return

    try:
        if entity_id:
            ent_reg = er.async_get(hass)
            ent = ent_reg.async_get(entity_id)
            if ent is None:
                connection.send_error(msg["id"], "not_found", f"Unknown entity {entity_id}")
                return
            ent_reg.async_update_entity(entity_id, labels=set(ent.labels or ()) | {label_id})
        if device_id:
            dev_reg = dr.async_get(hass)
            dev = dev_reg.async_get(device_id)
            if dev is None:
                connection.send_error(msg["id"], "not_found", f"Unknown device {device_id}")
                return
            dev_reg.async_update_device(device_id, labels=set(dev.labels or ()) | {label_id})
        if area_id:
            area_reg = ar.async_get(hass)
            area = area_reg.async_get_area(area_id)
            if area is None:
                connection.send_error(msg["id"], "not_found", f"Unknown area {area_id}")
                return
            area_reg.async_update(area_id, labels=set(area.labels or ()) | {label_id})
    except Exception as exc:  # noqa: BLE001
        _LOGGER.exception("Failed to apply exclude label")
        connection.send_error(msg["id"], "apply_failed", str(exc))
        return

    connection.send_result(msg["id"], {"label_tagged": resolve_label_tagged_items(hass)})


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/remove_exclude_label",
        vol.Optional("entity_id"): str,
        vol.Optional("device_id"): str,
        vol.Optional("area_id"): str,
    }
)
async def _handle_websocket_remove_exclude_label(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Remove the Selora exclude label from an entity / device / area."""
    if not _require_admin(connection, msg):
        return

    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from ..entity_filter import resolve_exclude_label_id, resolve_label_tagged_items

    label_id = resolve_exclude_label_id(hass)
    if label_id is None:
        # No label means nothing to untag — return current (empty) state.
        connection.send_result(msg["id"], {"label_tagged": resolve_label_tagged_items(hass)})
        return

    entity_id = msg.get("entity_id")
    device_id = msg.get("device_id")
    area_id = msg.get("area_id")

    try:
        if entity_id:
            ent_reg = er.async_get(hass)
            ent = ent_reg.async_get(entity_id)
            if ent is not None and label_id in (ent.labels or ()):
                ent_reg.async_update_entity(entity_id, labels=set(ent.labels) - {label_id})
        if device_id:
            dev_reg = dr.async_get(hass)
            dev = dev_reg.async_get(device_id)
            if dev is not None and label_id in (dev.labels or ()):
                dev_reg.async_update_device(device_id, labels=set(dev.labels) - {label_id})
        if area_id:
            area_reg = ar.async_get(hass)
            area = area_reg.async_get_area(area_id)
            if area is not None and label_id in (area.labels or ()):
                area_reg.async_update(area_id, labels=set(area.labels) - {label_id})
    except Exception as exc:  # noqa: BLE001
        _LOGGER.exception("Failed to remove exclude label")
        connection.send_error(msg["id"], "remove_failed", str(exc))
        return

    connection.send_result(msg["id"], {"label_tagged": resolve_label_tagged_items(hass)})


async def _detect_selora_local_runtime(
    hass: HomeAssistant, old_data: Mapping[str, Any], new_data: dict[str, Any]
) -> None:
    """Save the runtime the Selora AI Local host is serving, when it may have changed.

    The panel has no runtime field, so a save that moves to Selora AI Local
    or changes its host would otherwise keep the old runtime (llama-server by
    default) and address an Ollama daemon as if it were one. The panel sends
    the runtime its connection check found; this covers a client that does
    not. A runtime the client did send is kept.
    """
    from ..providers import detect_selora_local_backend

    provider = new_data.get(CONF_LLM_PROVIDER, old_data.get(CONF_LLM_PROVIDER))
    if provider != LLM_PROVIDER_SELORA_LOCAL or CONF_SELORA_LOCAL_BACKEND in new_data:
        return
    # A host sent empty is cleared, and the provider then uses the default.
    host = (
        new_data[CONF_SELORA_LOCAL_HOST]
        if CONF_SELORA_LOCAL_HOST in new_data
        else old_data.get(CONF_SELORA_LOCAL_HOST)
    ) or DEFAULT_SELORA_LOCAL_HOST
    # Only a save of the LLM settings themselves. Installs from before the
    # runtime setting have none saved, and asking on every save would hold an
    # unrelated one (a telemetry toggle) for the probe timeout while the host
    # is down.
    llm_settings_save = (
        old_data.get(CONF_LLM_PROVIDER) != LLM_PROVIDER_SELORA_LOCAL
        or CONF_SELORA_LOCAL_HOST in new_data
    )
    if llm_settings_save and (backend := await detect_selora_local_backend(hass, host)):
        new_data[CONF_SELORA_LOCAL_BACKEND] = backend


def _saved_selora_local_backend(hass: HomeAssistant) -> str | None:
    """The runtime saved on an entry that is itself on Selora AI Local.

    Only from such an entry: the domain holds device-onboarding entries and,
    on a multi-entry install, entries for other providers, where the setting
    is meaningless and would name the wrong runtime for the host at hand.
    """
    return next(
        (
            saved
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.data.get(CONF_LLM_PROVIDER) == LLM_PROVIDER_SELORA_LOCAL
            and (saved := e.data.get(CONF_SELORA_LOCAL_BACKEND))
        ),
        None,
    )


# Providers reached at an address the user typed: a failed check there is
# almost always the address or the server, not a key.
_LOCAL_PROVIDERS = frozenset({LLM_PROVIDER_OLLAMA, LLM_PROVIDER_SELORA_LOCAL})


def _failed_check(provider: str, llm_provider: LLMProvider, host: str) -> dict[str, Any]:
    """Why a provider check failed, as a code the panel words in the user's
    language (``error`` stays the English text for other callers)."""
    if model := llm_provider.missing_model:
        return {
            "valid": False,
            "error_code": "model_missing",
            "model": model,
            "host": host,
            "error": f"{host} does not have the model {model}.",
        }
    if provider in _LOCAL_PROVIDERS:
        return {
            "valid": False,
            "error_code": "unreachable",
            "host": host,
            "error": f"Could not reach {host}.",
        }
    return {
        "valid": False,
        "error_code": "invalid_key",
        "error": "API key invalid or provider unreachable.",
    }


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/validate_llm_key",
        vol.Required("provider"): str,
        vol.Optional("api_key"): str,
        vol.Optional("model"): str,
        vol.Optional("host"): str,
    }
)
async def _handle_websocket_validate_llm_key(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Validate an LLM provider key/connection without saving."""
    if not _require_admin(connection, msg):
        return

    from ..providers import create_provider, detect_selora_local_backend

    provider = msg["provider"]
    api_key = msg.get("api_key", "")
    model = msg.get("model", "")
    host = msg.get("host", "")

    # Apply defaults for missing model/host
    if provider == LLM_PROVIDER_ANTHROPIC:
        model = model or DEFAULT_ANTHROPIC_MODEL
    elif provider == LLM_PROVIDER_GEMINI:
        model = model or DEFAULT_GEMINI_MODEL
    elif provider == LLM_PROVIDER_OPENAI:
        model = model or DEFAULT_OPENAI_MODEL
    elif provider == LLM_PROVIDER_OPENROUTER:
        model = model or DEFAULT_OPENROUTER_MODEL
        host = host or DEFAULT_OPENROUTER_HOST
    elif provider == LLM_PROVIDER_OLLAMA:
        model = model or DEFAULT_OLLAMA_MODEL
        host = host or DEFAULT_OLLAMA_HOST
    extra: dict[str, Any] = {}
    backend: str | None = None
    if provider == LLM_PROVIDER_SELORA_LOCAL:
        host = host or DEFAULT_SELORA_LOCAL_HOST
        # The backend decides which route health_check probes:
        # llama-server answers /health, an Ollama daemon only /api/tags.
        # This form has no backend field, so the host is asked which one it
        # is; without that, a user moving to Selora AI Local from another
        # provider has no runtime saved, the llama default probes /health,
        # and a correct Ollama address always reports "provider unreachable".
        # A host that cannot say keeps the runtime already saved.
        backend = await detect_selora_local_backend(hass, host) or _saved_selora_local_backend(hass)
        if backend:
            extra["selora_local_backend"] = backend

    try:
        llm_provider = create_provider(
            provider,
            hass,
            api_key=api_key,
            model=model,
            host=host,
            **extra,
        )
        valid = await llm_provider.health_check()
        if valid:
            result: dict[str, Any] = {"valid": True}
            if backend:
                result["selora_local_backend"] = backend
            connection.send_result(msg["id"], result)
        else:
            connection.send_result(msg["id"], _failed_check(provider, llm_provider, host))
    except Exception as exc:
        connection.send_result(
            msg["id"],
            {"valid": False, "error": str(exc) or "Validation failed."},
        )


@websocket_api.async_response
@decorators.websocket_command({vol.Required("type"): "selora_ai/unlink_connect"})
async def _handle_websocket_unlink_connect(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Remove Connect credentials from the config entry."""
    if not _require_admin(connection, msg):
        return

    entry = _resolve_llm_entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_configured", "Selora AI not configured")
        return

    new_data = {**entry.data}
    new_data.pop(CONF_SELORA_CONNECT_ENABLED, None)
    new_data.pop(CONF_SELORA_INSTALLATION_ID, None)
    new_data.pop(CONF_SELORA_JWT_KEY, None)
    # Alexa's credential goes with it, whole. It is derived from its own
    # resource and its own key_epoch, which is what makes it independently
    # revocable — but independent of the OTHER features, not of Connect itself.
    # A key left behind is a live voice credential on a hub the user has just
    # unlinked, and it would be picked back up by the next relink; a stray
    # audience or issuer left beside a cleared key is what a later partial
    # relink would build a mismatched validator from.
    for _alexa_key in (
        CONF_SELORA_ALEXA_JWT_KEY,
        CONF_SELORA_ALEXA_AUDIENCE,
        CONF_SELORA_ALEXA_SCOPE,
        CONF_SELORA_ALEXA_ISSUER,
    ):
        new_data.pop(_alexa_key, None)
    # Keep CONF_SELORA_CONNECT_URL so the user doesn't have to re-enter it

    hass.config_entries.async_update_entry(entry, data=new_data)

    # Immediately clear the in-memory state so Selora JWTs are rejected right
    # away, even if the scheduled reload below fails — and it can fail, in
    # which case these are the only teardown that happens at all.
    domain_data = hass.data.get(DOMAIN, {})
    domain_data.pop("selora_jwt_validator", None)
    # Re-resolved from what the entry now holds rather than cleared by hand, so
    # there is one implementation of "what should voice be doing". Not just the
    # references either: once proactive mode is on the config owns an event-bus
    # listener, and an unlinked hub would otherwise keep reporting state to
    # Amazon through a Connect client built from credentials it no longer has.
    from .. import _async_sync_alexa_runtime

    await _async_sync_alexa_runtime(hass)

    connection.send_result(msg["id"], {"status": "unlinked"})

    async def _reload() -> None:
        try:
            await hass.config_entries.async_reload(entry.entry_id)
        except Exception:
            _LOGGER.exception("Failed to reload entry after Connect unlinking")

    hass.async_create_task(_reload())


@websocket_api.async_response
@decorators.websocket_command({vol.Required("type"): "selora_ai/unlink_aigateway"})
async def _handle_websocket_unlink_aigateway(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Remove AI Gateway OAuth credentials from the config entry.

    Falls back to the default LLM provider so the integration keeps
    working after an unlink.
    """
    if not _require_admin(connection, msg):
        return

    entry = _resolve_llm_entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_configured", "Selora AI not configured")
        return

    new_data = {**entry.data}
    for key in (
        CONF_AIGATEWAY_ACCESS_TOKEN,
        CONF_AIGATEWAY_REFRESH_TOKEN,
        CONF_AIGATEWAY_EXPIRES_AT,
        CONF_AIGATEWAY_USER_EMAIL,
        CONF_AIGATEWAY_USER_ID,
        CONF_AIGATEWAY_CLIENT_ID,
    ):
        new_data.pop(key, None)
    # The hub auto-provisioner stores the same credentials under a nested
    # "selora_ai_gateway" object; drop it (and its legacy alias) too so
    # the user really is unlinked rather than silently re-linking on
    # next reload.
    new_data.pop("selora_ai_gateway", None)
    new_data.pop("ai_gateway", None)
    # Keep llm_provider on selora_cloud so the user stays in the same UI
    # state (set URL override, re-link). The provider will fail health
    # checks until re-linking, which is the expected mid-flow behaviour.

    hass.config_entries.async_update_entry(entry, data=new_data)
    connection.send_result(msg["id"], {"status": "unlinked"})

    async def _reload() -> None:
        try:
            await hass.config_entries.async_reload(entry.entry_id)
        except Exception:
            _LOGGER.exception("Failed to reload entry after AI Gateway unlinking")

    hass.async_create_task(_reload())


def async_register(hass: HomeAssistant) -> None:
    """Register the linking websocket commands."""
    from homeassistant.components import websocket_api

    websocket_api.async_register_command(hass, _handle_websocket_get_config)
    websocket_api.async_register_command(hass, _handle_websocket_update_config)
    websocket_api.async_register_command(hass, _handle_websocket_apply_exclude_label)
    websocket_api.async_register_command(hass, _handle_websocket_remove_exclude_label)
    websocket_api.async_register_command(hass, _handle_websocket_validate_llm_key)
    websocket_api.async_register_command(hass, _handle_websocket_unlink_connect)
    websocket_api.async_register_command(hass, _handle_websocket_unlink_aigateway)
