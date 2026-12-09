"""Ollama LLM provider — local, OpenAI-compatible, no API key needed."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from typing import TYPE_CHECKING, Any, Final

import aiohttp
from homeassistant.core import HomeAssistant

from ..const import (
    CONTEXT_WINDOW_PROBE_TTL_S,
    DEFAULT_OLLAMA_HOST,
    DEFAULT_OLLAMA_MODEL,
    HEALTH_CHECK_TIMEOUT,
)
from .base import _positive_int
from .openai_compat import OpenAICompatibleProvider

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from ..types import OpenAIChatPayload

_LOGGER = logging.getLogger(__name__)

# What an Ollama refusing the JSON schema says: "invalid format", an unknown
# "response_format", a "json_schema" it cannot read.
_SCHEMA_REFUSAL: Final = re.compile(r"format|schema", re.IGNORECASE)

# Substrings identifying multimodal model families in Ollama's catalog.
# Vision is per-model there — a text-only model silently ignores (or
# errors on) image_url blocks, so the capability flag has to look at the
# configured model name rather than the provider.
_VISION_MODEL_HINTS = (
    "llava",
    "llama4",
    "llama3.2-vision",
    "qwen2.5vl",
    "qwen3-vl",
    "qwen-vl",
    "gemma3",
    "minicpm-v",
    "moondream",
    "granite3.2-vision",
    "mistral-small3",
    "pixtral",
    "vision",
)

# Tool calling is per-model on Ollama and lives in the model's chat
# template, not in the server: a template without a tool block makes
# Ollama reject the whole request with HTTP 400 "<model> does not support
# tools" rather than ignoring the schema. ``POST /api/show`` reports the
# model's capabilities, and lists this string for templates that accept a
# tool schema — authoritative, so a hand-maintained model list can't rot.
_SHOW_PATH = "/api/show"
_TOOLS_CAPABILITY = "tools"

# A model that reasons before answering (qwen3, deepseek-r1, ...) lists this.
# On local hardware its reasoning runs hundreds of tokens a round before the
# first word of the answer, and none of it reaches the user, so chat turns
# switch it off: ``reasoning_effort: "none"`` on /v1/chat/completions (the
# native ``think`` flag is ignored there).
_THINKING_CAPABILITY = "thinking"
# How often the request path may ask /api/show (see _ensure_capabilities).
_REQUEST_PROBE_INTERVAL_S = 60.0

# How long a settled answer is trusted. Shorter than the cloud providers'
# 900s because an Ollama model is mutable under a fixed name — `ollama pull
# llama4` or recreating a custom model swaps the chat template without
# touching entry.data, so nothing reloads the entry — and because a stale
# True here is fatal rather than merely degraded: every turn dies on HTTP
# 400 until the cache expires. The probe is a local request, so paying it
# a few times an hour costs nothing.
_CAPABILITIES_TTL_S = 300.0

# Non-5xx statuses that still mean "ask again later". Reverse proxies in
# front of Ollama emit these under load or during a model swap, and a
# recovered tool-capable server must not stay pinned tool-less.
_RETRYABLE_STATUSES = frozenset({408, 425, 429})

# GGUF header key holding the model's trained context length. It is
# architecture-prefixed — "llama.context_length", "qwen3.context_length",
# "gemma3.context_length" — and Ollama's catalog grows new architectures
# constantly, so match on the suffix instead of maintaining a list that
# would silently go stale. The suffix has to be exact: the same map
# carries "<arch>.embedding_length", "<arch>.attention.key_length" and
# friends.
_CONTEXT_LENGTH_SUFFIX = ".context_length"

# Modelfile PARAMETER name that sets the served window.
_NUM_CTX_PARAMETER = "num_ctx"

# The running models, each with the window it was loaded with
# (``context_length``) — the only report of a window set by
# OLLAMA_CONTEXT_LENGTH or the Ollama app. ``POST /api/generate`` with no
# prompt loads a model without generating, with the options the chat request
# will carry, so the window can be read before the first request rather than
# after it.
_PS_PATH = "/api/ps"
_GENERATE_PATH = "/api/generate"
# Loading a model from disk takes seconds, a large one on a slow disk far
# longer. The chat request that follows would wait for the same load.
_LOAD_TIMEOUT_S = 120.0


def modelfile_num_ctx(parameters: str) -> int | None:
    """Parse ``num_ctx`` out of a Modelfile PARAMETER block.

    ``parameters`` is the raw text ``POST /api/show`` echoes back — one
    ``<name><whitespace><value>`` per line, e.g. ``num_ctx  32768`` — and is
    absent entirely for a model that sets no parameters.

    Free function rather than a method: the Selora AI Local provider makes the
    same read against the same daemon when it is pointed at the Ollama runtime,
    and this is the whole of what it needs.
    """
    for line in parameters.splitlines():
        # split(maxsplit=1) collapses the run of padding spaces Ollama
        # uses to align values, and tolerates a tab.
        parts = line.split(maxsplit=1)
        if len(parts) == 2 and parts[0] == _NUM_CTX_PARAMETER:
            return _positive_int(parts[1])
    return None


class OllamaProvider(OpenAICompatibleProvider):
    """Ollama local LLM provider."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        model: str = "",
        host: str = "",
        **_kwargs: Any,
    ) -> None:
        super().__init__(
            hass,
            model=model or DEFAULT_OLLAMA_MODEL,
            host=host or DEFAULT_OLLAMA_HOST,
            api_key="",
        )
        # Discovered from /api/show by async_refresh_capabilities; None =
        # never answered (treated as no-tools). A model swap under the same
        # name changes the answer without changing entry.data, so the value
        # is TTL-cached rather than held for the life of the instance.
        # The fetch timestamp uses None as its never-fetched sentinel:
        # time.monotonic() counts from boot, so on a freshly started host a
        # 0.0 sentinel would read as "fetched recently" and suppress the
        # first probe.
        self._tools_capable: bool | None = None
        # Read from the same /api/show answer; see _THINKING_CAPABILITY.
        self._thinking_capable: bool = False
        # When a request last asked for the capabilities (_ensure_capabilities).
        self._request_probe_at: float | None = None
        self._request_probe_lock = asyncio.Lock()
        self._capabilities_fetched_at: float | None = None
        # Served context window, discovered from POST /api/show by
        # async_refresh_capabilities. None = never asked or the probe
        # failed; it does NOT mean "unlimited" (see
        # LLMProvider.context_window). The fetch timestamp uses None as
        # its never-fetched sentinel because time.monotonic() counts from
        # boot: a 0.0 sentinel reads as "just fetched" on a host with less
        # uptime than the TTL and would suppress the first probe.
        self._context_window: int | None = None
        self._context_probe_at: float | None = None
        # The window the server stated in a context-overflow refusal. The only
        # source for a window set in the Ollama app or OLLAMA_CONTEXT_LENGTH,
        # which /api/show never reports — so nothing reports a change to it
        # either, and it is held for CONTEXT_WINDOW_PROBE_TTL_S only. Once
        # it lapses the window is unknown again, and a server still that
        # small says so in its next refusal.
        self._stated_context_window: int | None = None
        self._stated_context_at: float = 0.0
        # The window the running model was loaded with (``/api/ps``), read
        # before every tool-bearing turn. Ollama does not always refuse an
        # oversized prompt: some releases cut it to half the window from the
        # FRONT, losing the system prompt without a word, so the window has
        # to be known before the request rather than learned from it.
        self._loaded_context_window: int | None = None

    @property
    def provider_type(self) -> str:
        return "ollama"

    @property
    def provider_name(self) -> str:
        return f"Ollama ({self._model})"

    @property
    def requires_api_key(self) -> bool:
        return False

    @property
    def is_local(self) -> bool:
        return True

    @property
    def supports_vision(self) -> bool:
        model = self._model.lower()
        return any(hint in model for hint in _VISION_MODEL_HINTS)

    def build_payload(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        stream: bool = False,
        max_tokens: int = 1024,
    ) -> OpenAIChatPayload:
        payload = super().build_payload(
            system, messages, tools=tools, stream=stream, max_tokens=max_tokens
        )
        if self._thinking_capable:
            # Asked only of a model that says it thinks: the answer is the
            # same, without a pause the stream guard reads as a stall.
            payload["reasoning_effort"] = "none"
        return payload

    async def _ensure_capabilities(self) -> None:
        """Make sure ``/api/show`` has been asked, within its TTL, before a request.

        The per-turn probe runs only on tool-bearing chat turns; a request
        without tools (an automation edit, a title, an analysis) would
        otherwise go out before anything learned whether the model thinks,
        or long after a model swapped under the same name. The probe is
        TTL-cached, so this costs a request only when the answer is due; an
        inconclusive one is not stamped, so the request path asks at most
        once per ``_REQUEST_PROBE_INTERVAL_S`` and a metadata endpoint that
        times out cannot delay every completion.
        """
        # Held across the probe: a request arriving while another's probe is
        # in flight waits for its answer instead of going out without it.
        async with self._request_probe_lock:
            now = time.monotonic()
            if (
                self._request_probe_at is not None
                and now - self._request_probe_at < _REQUEST_PROBE_INTERVAL_S
            ):
                return
            self._request_probe_at = now
            await self.async_refresh_tool_capability()

    # Until the server refuses it: see ``repair_payload``.
    supports_json_schema = True

    def json_schema_fields(self, schema: dict[str, Any]) -> dict[str, Any]:
        """Ollama decodes against the schema, so the reply always parses."""
        return {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": schema},
            }
        }

    def repair_payload(
        self,
        payload: dict[str, Any],
        status: int,
        body: str,
    ) -> dict[str, Any] | None:
        """Retry without the JSON schema an older Ollama refuses.

        The schema only makes a small model's reply easier to read; refusing
        the request over it would cost the reply itself. Once refused, it is
        no longer sent, so later requests do not pay the retry. Only a refusal
        that names it: any other 400 (a prompt over the context window) would
        drop the schema for good and fail the same way without it.
        """
        repaired = super().repair_payload(payload, status, body)
        if (
            repaired is not None
            or status != 400
            or "response_format" not in payload
            or not _SCHEMA_REFUSAL.search(body)
        ):
            return repaired
        self.supports_json_schema = False
        _LOGGER.info(
            "%s refused a JSON schema (%s); sending requests without one",
            self.provider_name,
            body[:120],
        )
        return {key: value for key, value in payload.items() if key != "response_format"}

    async def send_request(
        self, system: str, messages: list[dict[str, Any]], **kwargs: Any
    ) -> tuple[str | None, str | None]:
        await self._ensure_capabilities()
        return await super().send_request(system, messages, **kwargs)

    async def raw_request(
        self, system: str, messages: list[dict[str, Any]], **kwargs: Any
    ) -> dict[str, Any]:
        await self._ensure_capabilities()
        return await super().raw_request(system, messages, **kwargs)

    async def raw_request_stream(
        self, system: str, messages: list[dict[str, Any]], **kwargs: Any
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        await self._ensure_capabilities()
        async with contextlib.aclosing(
            super().raw_request_stream(system, messages, **kwargs)
        ) as responses:
            async for resp in responses:
                yield resp

    async def send_request_stream(
        self, system: str, messages: list[dict[str, Any]], **kwargs: Any
    ) -> AsyncIterator[str]:
        await self._ensure_capabilities()
        async with contextlib.aclosing(
            super().send_request_stream(system, messages, **kwargs)
        ) as chunks:
            async for chunk in chunks:
                yield chunk

    @property
    def supports_tools(self) -> bool:
        # Per-model on Ollama — asked via async_refresh_capabilities,
        # never assumed. Unknown means False: sending a tool schema to a
        # model whose template can't take one loses the entire turn to an
        # HTTP 400, while withholding it only loses tool calling.
        return self._tools_capable is True

    @property
    def context_window(self) -> int | None:
        # The Modelfile's num_ctx from POST /api/show and the window the
        # server stated when it refused a request; the smaller when both are
        # known, since a window over-reported is a refused turn. None until
        # either is known — see LLMProvider.context_window: None is
        # "unknown", not "unlimited".
        stated = self._stated_context_window
        if stated is not None and (
            time.monotonic() - self._stated_context_at >= CONTEXT_WINDOW_PROBE_TTL_S
        ):
            stated = None
        known = [
            w for w in (self._context_window, stated, self._loaded_context_window) if w is not None
        ]
        return min(known) if known else None

    def note_served_context_window(self, tokens: int) -> bool:
        if tokens <= 0:
            return False
        if tokens != self._stated_context_window:
            _LOGGER.info(
                "Ollama refused a request for model '%s' and stated a %d-token context "
                "window; sizing requests to it",
                self._model,
                tokens,
            )
        self._stated_context_window = tokens
        self._stated_context_at = time.monotonic()
        return True

    async def async_refresh_capabilities(self) -> None:
        """Ask Ollama about the configured model's tools and context window.

        Vision is inferred from the model name (``_VISION_MODEL_HINTS``),
        so what is left to discover is tool support and the served context
        window — and ``POST /api/show`` reports both in one body, so the
        broad hook makes a single request and reads both out of it (see
        ``_async_probe_show``).

        On the context window, that body answers with two relevant pieces:

        * ``parameters`` — the model's Modelfile ``PARAMETER`` lines. A
          ``num_ctx`` there is what the server will actually allocate,
          because Ollama resolves the window as
          default < Modelfile < per-request options, and this provider
          sends no per-request options (see the note below). This is the
          reported value.
        * ``model_info`` — the GGUF header, carrying the model's
          **trained** context length under an architecture-prefixed key
          (see ``_CONTEXT_LENGTH_SUFFIX``). Advisory only: it neither
          raises nor caps the reported window, because llama.cpp serves
          whatever window it was asked for. It is used to tell the user
          when their model is being served in less room than it was
          trained for — a 40K-trained model routinely runs in 4K.

        So the window is known only when the Modelfile sets ``num_ctx``.
        Without it the daemon's own default applies, which ``/api/show``
        does not report and no constant can stand in for — the value is
        unknown rather than guessed (see ``_apply_context_window``).

        Note on the missing per-request field: Ollama's *native*
        ``/api/chat`` accepts ``options.num_ctx``, but this provider
        speaks the OpenAI-compatible ``/v1/chat/completions`` endpoint,
        whose request schema has no context field at any level — upstream
        maps only stop / num_predict / temperature / seed / penalties /
        top_p onto Ollama options, and the PR proposing ``num_ctx`` there
        was closed unmerged. Sending one would be silently dropped, so we
        read the window and report it rather than pretend to set it. If a
        model is running smaller than it was trained for, the log line in
        ``_apply_context_window`` tells the user the two knobs that do work.
        """
        await self._async_probe_show(want_context=True)

    async def async_refresh_tool_capability(self) -> None:
        """Ask Ollama whether the configured model's template accepts tools.

        ``POST /api/show`` returns a ``capabilities`` array that lists
        ``"tools"`` for models whose template has a tool block. Only a
        conclusive answer is cached, and only for ``_CAPABILITIES_TTL_S``
        — a model can be re-pulled under the same name, which swaps its
        template without touching entry.data, so nothing else would ever
        invalidate the value. An inconclusive probe (transport failure,
        5xx, or a retryable 408/425/429) neither caches nor stamps, so the
        next call retries immediately and keeps whatever was last known
        rather than flapping to False on a blip. Never raises — this runs
        from the ``get_config`` websocket handler and, more importantly, on
        every tool-bearing chat turn.

        The context window lives in the same response but is deliberately
        left to the broad hook: this one runs per turn and must stay on the
        tool TTL, which is the shorter and more urgent of the two.
        """
        await self._async_probe_show(want_context=False)

    async def async_refresh_served_window(self) -> None:
        """Read the window the model is loaded with for this integration's requests.

        The model is loaded first, with the same (default) options the chat
        request carries: if another client loaded it with its own
        ``num_ctx``, Ollama reloads it for ours, exactly as the chat request
        would, so ``/api/ps`` then reports the window that request gets.
        Already loaded that way, the load returns at once.

        Never raises, and a failed read keeps the last value: a window that
        was right a turn ago beats none.
        """
        session = self._get_session()
        # Best effort: a proxy that blocks /api/generate may still pass
        # /api/ps, and a runner already loaded beats an unknown window.
        try:
            async with session.post(
                f"{self._host}{_GENERATE_PATH}",
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=_LOAD_TIMEOUT_S),
                data=self._encode_body({"model": self._model}),
            ) as resp:
                if resp.status != 200:
                    _LOGGER.debug("Ollama model load returned HTTP %s", resp.status)
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.debug("Ollama model load failed (%s)", exc)
        try:
            window = await self._read_loaded_window(session)
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            _LOGGER.debug("Ollama loaded-window probe failed (%s)", exc)
            return
        if window is None:
            return
        if window != self._loaded_context_window:
            _LOGGER.debug("Ollama loaded model '%s' with a %d-token window", self._model, window)
        self._loaded_context_window = window

    async def _read_loaded_window(self, session: aiohttp.ClientSession) -> int | None:
        """The ``context_length`` ``/api/ps`` reports for this model, if it is running."""
        async with session.get(
            f"{self._host}{_PS_PATH}",
            headers=self._get_headers(),
            timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            return None
        # Ollama lists a model pulled without a tag under ``:latest``.
        names = {self._model}
        if ":" not in self._model.rpartition("/")[2]:
            names.add(f"{self._model}:latest")
        for entry in models:
            if not isinstance(entry, dict):
                continue
            if not names & {entry.get("name"), entry.get("model")}:
                continue
            length = entry.get("context_length")
            if isinstance(length, int) and not isinstance(length, bool) and length > 0:
                return length
        return None

    async def _async_probe_show(self, *, want_context: bool) -> None:
        """Run ``POST /api/show`` once and update whichever answer is due.

        Both discovered capabilities come out of this one body, so the
        request is shared — but each keeps its own TTL and its own
        failure semantics, because they fail differently:

        * Tools stamp only on a *conclusive* answer, so a blip re-probes
          on the next turn instead of pinning a capable model tool-less.
        * The context window stamps before the request, so a stopped
          Ollama isn't re-probed on every panel load.

        Never raises: a failure leaves both cached values untouched.
        """
        now = time.monotonic()
        tools_due = (
            self._capabilities_fetched_at is None
            or now - self._capabilities_fetched_at >= _CAPABILITIES_TTL_S
        )
        context_due = want_context and (
            self._context_probe_at is None
            or now - self._context_probe_at >= CONTEXT_WINDOW_PROBE_TTL_S
        )
        if not tools_due and not context_due:
            return
        if context_due:
            self._context_probe_at = now
        try:
            session = self._get_session()
            async with session.post(
                f"{self._host}{_SHOW_PATH}",
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
                data=self._encode_body({"model": self._model}),
            ) as resp:
                if resp.status != 200:
                    if not tools_due or resp.status >= 500 or resp.status in _RETRYABLE_STATUSES:
                        # The server is reachable but not answering for a
                        # reason that says nothing about the model: still
                        # loading, rate-limited, or a proxy timeout. Leave
                        # the cache untouched so the next refresh retries
                        # instead of pinning a capable model tool-less.
                        _LOGGER.debug(
                            "Ollama /api/show returned HTTP %s; retrying capability probe later",
                            resp.status,
                        )
                        return
                    # The remaining 4xx are definitive: an Ollama predating
                    # /api/show 404s, a model that isn't pulled 404s too,
                    # and a server too old for the `model` field 400s.
                    self._tools_capable = False
                    self._capabilities_fetched_at = now
                    return
                data = await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            _LOGGER.debug("Ollama /api/show probe failed (%s); keeping cached values", exc)
            return
        # Shape-check the body rather than trusting it: this runs on the
        # per-turn chat gate, so a TypeError/AttributeError here would take
        # down a chat turn, not just a capability read.
        if not isinstance(data, dict):
            return
        if tools_due:
            self._apply_tool_capability(data, now)
        if context_due:
            self._apply_context_window(data)

    def _apply_tool_capability(self, data: dict[str, Any], now: float) -> None:
        """Record whether the model's template accepts a tool schema."""
        # The list check is not only about raising — ``in`` against a bare
        # string is a substring test, so a scalar
        # ``"capabilities": "tools_only"`` would otherwise report tool
        # support that isn't there.
        raw = data.get("capabilities")
        capabilities = raw if isinstance(raw, list) else []
        self._tools_capable = _TOOLS_CAPABILITY in capabilities
        self._thinking_capable = _THINKING_CAPABILITY in capabilities
        self._capabilities_fetched_at = now

    def _apply_context_window(self, data: dict[str, Any]) -> None:
        """Record the served window from a body the probe managed to read.

        Only reached for a 200 whose body parsed as an object, so the
        absence of a ``num_ctx`` here is the server's answer, not a
        failure — which is why this may write ``None`` where the
        transport- and status-failure paths must not. A model recreated
        under the same name without ``PARAMETER num_ctx`` swaps a known
        window for the daemon default, and entry.data doesn't change, so
        nothing else would ever invalidate the old number; keeping it would
        report 32768 for a 4096-token window on every refresh from then on.
        Unknown is the safe state for this property, so a read that finds
        no window resets to it.
        """
        model_info = data.get("model_info")
        trained = self._trained_context_length(model_info) if isinstance(model_info, dict) else None
        parameters = data.get("parameters")
        configured = modelfile_num_ctx(parameters) if isinstance(parameters, str) else None

        if configured is None:
            # Without a Modelfile ``num_ctx`` the daemon's own default
            # applies, and ``/api/show`` never reports it. It is not a
            # constant either: the operator sets it with
            # ``OLLAMA_CONTEXT_LENGTH``, and it has changed between Ollama
            # releases. Substituting a compiled-in guess could report a
            # window *larger* than a server configured smaller — callers
            # would size prompts to room that isn't there, which is the one
            # direction this property must never be wrong in. The trained
            # length is no substitute: it is what the model was trained
            # for, not what the runtime allocates.
            if self._context_window is not None:
                _LOGGER.debug(
                    "Ollama model '%s' no longer sets `PARAMETER num_ctx`; "
                    "served context window is unknown again",
                    self._model,
                )
                # The model changed, so a window stated for the old one is stale.
                self._stated_context_window = None
            self._context_window = None
            return
        # Reported as configured, deliberately not clamped to ``trained``:
        # llama.cpp allocates the window it is asked for and extrapolates
        # past the trained length (with a warning), so the larger number is
        # the one really being served. Clamping would under-report it and
        # make prompt sizing truncate room that exists.
        window = configured

        previous = self._context_window
        self._context_window = window
        if previous != window:
            # A changed num_ctx is a changed server; a window it stated in an
            # earlier refusal no longer describes it, and keeping it would hold
            # every request to the old size (context_window takes the smaller).
            self._stated_context_window = None
        if previous != window and trained is not None and window < trained:
            _LOGGER.info(
                "Ollama model '%s' is being served with a %d-token context window although it "
                "was trained for %d. The OpenAI-compatible API has no per-request context "
                "setting, so raise it with `PARAMETER num_ctx` in the model's Modelfile or the "
                "OLLAMA_CONTEXT_LENGTH environment variable on the Ollama server.",
                self._model,
                window,
                trained,
            )

    @staticmethod
    def _trained_context_length(model_info: dict[str, Any]) -> int | None:
        """Pull the trained context length out of a GGUF header map."""
        for key, value in model_info.items():
            if key.endswith(_CONTEXT_LENGTH_SUFFIX) and (parsed := _positive_int(value)):
                return parsed
        return None

    async def health_check(self) -> bool:
        """Check Ollama is reachable and the model is pulled."""
        self.missing_model = None
        try:
            session = self._get_session()
            async with session.get(
                f"{self._host}/api/tags",
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
            ) as resp:
                if resp.status != 200:
                    return False
                data = await resp.json()
                models = [m.get("name", "") for m in data.get("models", [])]
                if not any(self._model in m for m in models):
                    _LOGGER.warning(
                        "Model '%s' not found in Ollama. Available: %s",
                        self._model,
                        models,
                    )
                    self.missing_model = self._model
                    return False
                return True
        except Exception:
            _LOGGER.exception("Ollama health check failed")
            return False
