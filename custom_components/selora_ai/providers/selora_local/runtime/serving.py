"""Selora AI Local — serving + LoRA-routing concern (HTTP request path)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import re
import time
from typing import Any

import aiohttp

from ....const import (
    CONTEXT_WINDOW_PROBE_TTL_S,
    HEALTH_CHECK_TIMEOUT,
    SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED,
    SELORA_LOCAL_LORA_FILENAME_KEYWORDS,
    SELORA_LOCAL_OLLAMA_UNIFIED_MODEL_FAMILY,
    SELORA_LOCAL_UNIFIED_MODEL_ALIAS,
)
from ....entity_wording import state_word
from ...base import _positive_int
from ...ollama import modelfile_num_ctx
from ...ollama_unified import resolve_unified_model

_LOGGER = logging.getLogger(__name__)

# Selora AI Local — specialist intents we pre-warm at startup.
_SELORA_LOCAL_PREWARM_KINDS: tuple[str, ...] = (
    "chat_command",
    "chat_automation",
    "chat_answer",
    "chat_clarification",
    "chat_utilities",
)
# On llama-server each specialist's warm-up evicts the previous one, so warm one.
_SELORA_LOCAL_LLAMA_PREWARM_KINDS: tuple[str, ...] = ("chat_command",)

# Selora AI Local — retry schedule for GET /lora-adapters when the hub
# is not serving yet (still booting, transient network blip). Without a
# retry at all the prewarm task's first call would lock in "no LoRA
# routing" for the whole HA session because the hub wasn't ready.
#
# The schedule escalates rather than using one flat delay, because one
# number was doing two incompatible jobs: about right for a hub that is
# genuinely down, and far too long for the ordinary case, which is Home
# Assistant finishing its restart a few seconds before the hub finishes
# loading its model. There, a flat 30s turns a few seconds of
# unreadiness into half a minute in which every user request fails
# outright. Starting short and escalating to the same ceiling costs the
# common case one slightly slow request and still settles the down-hub
# case at one probe every 30s.
_SELORA_LOCAL_DISCOVERY_BACKOFF_MIN_S = 0.5
_SELORA_LOCAL_DISCOVERY_BACKOFF_MAX_S = 30.0
# How long a user's request may wait for a retry instead of failing.
# Past this the hub is not "seconds from ready" and failing fast is the
# honest answer.
_SELORA_LOCAL_DISCOVERY_WAIT_S = 2.0
# Slept on top of the remaining window before re-probing, so the probe
# is never refused for waking a hair early: asyncio may fire a timer
# within one clock resolution of its deadline, and the re-probe is
# gated on that same deadline having passed.
_SELORA_LOCAL_DISCOVERY_WAKE_MARGIN_S = 0.01
# Per-probe HTTP timeout for the two discovery GETs. Deliberately far
# below HEALTH_CHECK_TIMEOUT: they read metadata the hub already holds
# in memory, so a healthy hub answers in milliseconds and a hub that is
# not listening yet refuses the connection outright. The only case the
# timeout covers is a socket that accepts and then goes quiet, and a
# request waiting out the boot race must not be stuck behind that for a
# quarter of a minute.
_SELORA_LOCAL_DISCOVERY_PROBE_TIMEOUT_S = 5.0
# How often a settled routing asks GET /v1/models whether the hub still serves
# the model it settled on. Selora OS moves a hub between the adapter bundle and
# the fused build while Home Assistant keeps running, and either direction sends
# the wrong request shape until something looks again: adapter ids the server no
# longer has, or the router prompt to a base model whose adapters are all at 0.
_SELORA_LOCAL_MODEL_RECHECK_S = 60.0
# How soon a re-check whose probe failed asks again. Short, because a hub back
# from a restart may serve the other model and accept the old request shape
# without an error; not zero, because each request would otherwise wait out a
# hung probe twice (before and under the request lock), and queue behind it.
_SELORA_LOCAL_MODEL_RECHECK_RETRY_S = 5.0


def _served_model_id(data: object) -> str | None:
    """The first model id in a ``GET /v1/models`` body, or None for any other shape."""
    if not isinstance(data, dict):
        return None
    entries = data.get("data")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, dict) and (model_id := entry.get("id")):
            return str(model_id)
    return None


def _log_at(delay: float, escalated: Callable[..., None]) -> Callable[..., None]:
    """Pick a log level for a discovery retry from how long it armed for.

    A short step is the restart race and settles by itself; a long one means
    the hub is actually unwell and the line is worth someone's attention.
    """
    return _LOGGER.debug if delay < _SELORA_LOCAL_DISCOVERY_WAIT_S else escalated


class _SeloraLocalDiscoveryError(ConnectionError):
    """Raised when the hub's adapter ids are not known yet, so no request can route."""


# Trailing UNCLOSED ``{domain.partial_slug`` placeholder — the answer specialist's reply was clipped by max_tokens mid-placeholder ("The kitchen plug is {switch.kitchen_appliance_pl").
_SELORA_LOCAL_TRUNC_PLACEHOLDER_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\.([a-z0-9_]*)$")


class _ServingMixin:
    """Serving + LoRA-routing concern for SeloraLocalProvider."""

    # LoRA-slot discovery + routing

    def _schedule_discovery_retry(self) -> float:
        """Arm the next discovery attempt, escalate the delay, return it."""
        delay = self._discovery_backoff_s
        self._discovery_retry_after = time.monotonic() + delay
        self._discovery_armed_delay = delay
        self._discovery_backoff_s = min(delay * 2, _SELORA_LOCAL_DISCOVERY_BACKOFF_MAX_S)
        return delay

    async def _settle_discovery(self) -> None:
        """Give a hub that is seconds from ready one bounded chance.

        Startup race: Home Assistant came back before the hub did. While
        the schedule is still on one of its short steps the hub is
        plausibly seconds from ready, so wait that window out once and
        re-probe rather than failing the user's first request — a
        slightly slow answer beats an error they have to retry by hand.

        The test is the armed STEP, not the time left in the window.
        Those differ: a request landing in the last second of a
        fully-escalated 30s window has a short time remaining, but the
        hub has by then failed every probe for half a minute. Waiting
        there buys nothing and only delays the error. Past the cap we
        fail fast at any point in the window.

        Callers must run this BEFORE taking ``_request_lock``. The wait
        settles discovery and sends no completion, so it does not need
        that lock — and holding it across the sleep would make
        concurrent requests queue up and pay the window one after
        another instead of all sharing the one window they are actually
        waiting on. ``_slot_lock`` inside ``_ensure_lora_discovery``
        still collapses the wake-up into a single probe.
        """
        await self._ensure_lora_discovery()
        if self._lora_slots is not None:
            return
        if self._prewarming.get():
            # Pre-warm is fire-and-forget at setup: nobody is waiting on
            # its answer, so there is nothing for a wait to rescue. What
            # it would do is spend the schedule's short steps — the ones
            # a user's first request needs — before anyone has typed.
            return
        remaining = self._discovery_retry_after - time.monotonic()
        if (
            self._discovery_armed_delay <= _SELORA_LOCAL_DISCOVERY_WAIT_S
            and 0.0 < remaining <= _SELORA_LOCAL_DISCOVERY_WAIT_S
        ):
            # Sleeping past the deadline is what lets the re-probe go
            # through: _ensure_lora_discovery gates on that same
            # deadline, so nothing has to reach in and clear it.
            await asyncio.sleep(remaining + _SELORA_LOCAL_DISCOVERY_WAKE_MARGIN_S)
            await self._ensure_lora_discovery()

    async def _ensure_unified_model(self) -> None:
        """Settle which model the Ollama backend asks for.

        Priority: the config entry's explicit override, else the newest
        unified tag the host is serving (GET /api/tags), else the bare
        family name, which Ollama resolves to :latest. No version is
        written down on this path — ``providers/ollama_unified.py`` holds
        the ordering rules and this holds the caching.

        An unresolved answer is retried on the same backoff schedule as
        LoRA discovery, and for the same reason: without one, a host that
        is down leaves the tag unsettled and every single request pays a
        fresh /api/tags probe that has to time out before the chat call
        can even start.
        """
        if self._unified_model_settled:
            return
        if self._ollama_model_override:
            self._unified_model = self._ollama_model_override
            self._unified_model_settled = True
            _LOGGER.info("Selora Local Ollama model set from config: %s", self._unified_model)
            return
        if time.monotonic() < self._discovery_retry_after:
            return
        # Same one-time-discovery role as LoRA slot discovery, and the
        # two are mutually exclusive by backend, so they share the lock
        # and the retry window.
        async with self._slot_lock:
            if self._unified_model_settled:
                return
            if time.monotonic() < self._discovery_retry_after:
                return
            model = await resolve_unified_model(
                self._get_session(),
                self._host,
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
            )
            self._unified_model = model
            # The bare family is what the resolver returns when it could
            # not reach the host — a fallback, not an answer. Leaving it
            # unsettled means a host that finishes booting later still
            # gets its real tag instead of :latest for good.
            self._unified_model_settled = model != SELORA_LOCAL_OLLAMA_UNIFIED_MODEL_FAMILY
            if self._unified_model_settled:
                _LOGGER.info("Selora Local Ollama model resolved to %s", model)
            else:
                # Same escalating schedule the LoRA path uses: the two are mutually
                # exclusive by backend and share the window, so they must also share
                # how it grows.
                delay = self._schedule_discovery_retry()
                _log_at(delay, _LOGGER.info)(
                    "Selora Local Ollama model not resolved; using %s and retrying in %.1fs",
                    model,
                    delay,
                )

    async def _refresh_unified_context_window(self) -> None:
        """Read the served context window from the Ollama daemon.

        ``POST /api/show`` reports the model's Modelfile ``PARAMETER``
        lines, and a ``num_ctx`` there is what the daemon allocates: it
        resolves the window as default < Modelfile < per-request options,
        and this provider speaks the OpenAI-compatible route, which has
        no per-request context field. Same read ``providers/ollama.py``
        makes, sharing its parser rather than growing a second one.

        Without a ``num_ctx`` the daemon's own default applies and
        ``/api/show`` never reports it, so the window stays unknown
        rather than guessed — a guess could name more room than exists,
        which is the one direction this must never be wrong in.

        Only a real reading is written. That follows
        ``_apply_models_payload`` on the llama path, and is safe here
        because ``_entity_line_cap`` takes the MINIMUM of the derived
        budget and the trained constant: a stale window can tighten the
        entity block but can never widen it past what the model saw.

        Never raises.
        """
        # /api/show is per-model, so the tag has to be settled first —
        # and on this runtime that is the same call the chat path makes.
        await self._ensure_unified_model()
        model = self._unified_model or SELORA_LOCAL_OLLAMA_UNIFIED_MODEL_FAMILY
        try:
            session = self._get_session()
            async with session.post(
                f"{self._host}/api/show",
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
                data=self._encode_body({"model": model}),
            ) as resp:
                if resp.status != 200:
                    _LOGGER.debug("Selora Local /api/show probe returned HTTP %s", resp.status)
                    return
                data = await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            _LOGGER.debug("Selora Local /api/show probe failed: %s", exc)
            return
        if not isinstance(data, dict):
            return
        parameters = data.get("parameters")
        window = modelfile_num_ctx(parameters) if isinstance(parameters, str) else None
        if window is None:
            return
        if window != self._context_window:
            _LOGGER.info("Selora Local Ollama context window is %d tokens", window)
        self._context_window = window

    @property
    def _serves_unified_model(self) -> bool:
        """Whether the model answering is the fused self-routing build.

        Always on the Ollama backend. On llama-server, when the hub reported
        ``SELORA_LOCAL_UNIFIED_MODEL_ALIAS`` and no adapters: that build was
        trained on the router prompt for every intent, so it gets that prompt,
        its token budget and no ``lora`` field, exactly as on Ollama.
        """
        if self._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED:
            return True
        return self._routed_model_id == SELORA_LOCAL_UNIFIED_MODEL_ALIAS and not self._lora_ids

    def _routed_model_recheck_due(self) -> bool:
        checked = self._routed_model_checked_at
        return checked is None or time.monotonic() - checked >= _SELORA_LOCAL_MODEL_RECHECK_S

    def _completion_failed(self) -> None:
        """Make the next request re-read the hub's model instead of waiting out the interval.

        Swapping between the adapter bundle and the fused build restarts
        llama-server, and a check made just before that restart vouches for the
        old model for up to a minute. The first request after it fails: an
        adapter id the new server rejects, or the server refusing connections
        while it loads. That failure is the earliest sign the model may have
        changed, and each one re-arms it, so the routing follows the hub as
        soon as it answers the probe.
        """
        if self._backend != SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED:
            self._completion_failures += 1
            self._routed_model_checked_at = None

    def _stamp_routed_model_check(self, failures: int, *, answered: bool) -> None:
        """Record a re-check, unless a completion failed since it started."""
        if self._completion_failures != failures:
            self._routed_model_checked_at = None
            return
        now = time.monotonic()
        if not answered:
            now -= _SELORA_LOCAL_MODEL_RECHECK_S - _SELORA_LOCAL_MODEL_RECHECK_RETRY_S
        self._routed_model_checked_at = now

    async def _recheck_routed_model(self) -> None:
        """Drop a settled routing whose model the hub no longer serves.

        Only a definite different id counts. A failed probe or an unreadable
        body keeps the routing: the hub restarting is not evidence it changed
        model, and dropping a good routing over it would fail requests that
        would otherwise have worked once the hub was back.

        The check is stamped when the probe ends: until then it stays due, so
        a concurrent request queues on ``_slot_lock`` and routes on the answer
        instead of on the routing being checked. A failed probe stamps it to
        fall due again after ``_SELORA_LOCAL_MODEL_RECHECK_RETRY_S`` rather
        than the full interval. A completion that fails while the probe runs
        leaves it due: the probe may have read the old model just before the
        hub restarted.
        """
        async with self._slot_lock:
            if self._lora_slots is None or not self._routed_model_recheck_due():
                return
            failures = self._completion_failures
            answered = False
            try:
                try:
                    async with self._get_session().get(
                        f"{self._host}/v1/models",
                        headers=self._get_headers(),
                        timeout=aiohttp.ClientTimeout(
                            total=_SELORA_LOCAL_DISCOVERY_PROBE_TIMEOUT_S
                        ),
                    ) as resp:
                        if resp.status != 200:
                            return
                        payload = await resp.json()
                except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                    _LOGGER.debug("Selora Local model re-check failed: %s", exc)
                    return
                served_id = _served_model_id(payload)
                if served_id is None:
                    return
                answered = True
                if served_id == self._routed_model_id:
                    return
                _LOGGER.info(
                    "Selora Local hub now serves %s (was %s) — rediscovering its routing",
                    served_id,
                    self._routed_model_id or "?",
                )
                self._apply_models_payload(payload)
                self._lora_slots = None
                self._lora_ids = []
                self._routed_model_id = None
            finally:
                self._stamp_routed_model_check(failures, answered=answered)

    async def _ensure_lora_discovery(self) -> None:
        """GET /v1/models + GET /lora-adapters discovery, cached after success.

        Populates ``self._base_model_id``, ``self._lora_ids``, and
        ``self._lora_slots`` (intent → slot id). Successful discovery is
        cached for the lifetime of the provider. A transient failure
        (hub still booting, network blip) leaves ``_lora_slots`` unset
        and arms a short backoff so the next request retries — without
        this, a single startup-race failure would disable LoRA routing
        until HA restarts. Inside the backoff window the call is a
        no-op so the hub isn't hammered while it's down.

        A hub with no adapters settles only once its model id is known: that
        id is what says whether it serves the fused build, and guessing
        "base model" there would send specialist prompts to a model trained
        on the router prompt, which degrades every answer without an error.
        """
        if self._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED:
            # Ollama bakes the adapter into the model and selects by model name, so
            # there is no slot endpoint to discover. Probing it anyway 404s and arms
            # the retry schedule, which then fails the user's real requests.
            return
        if self._lora_slots is not None:
            if not self._routed_model_recheck_due():
                return
            await self._recheck_routed_model()
            if self._lora_slots is not None:
                return
        if time.monotonic() < self._discovery_retry_after:
            return
        async with self._slot_lock:
            if self._lora_slots is not None:
                return
            if time.monotonic() < self._discovery_retry_after:
                return
            session = self._get_session()
            timeout = aiohttp.ClientTimeout(total=_SELORA_LOCAL_DISCOVERY_PROBE_TIMEOUT_S)
            # Discover the loaded base model id. Used as the OpenAI
            # ``model`` field for inspectability and as a telemetry tag.
            # The same body carries ``meta.n_ctx``, so _apply_models_payload
            # records the served context window here too — free, and it
            # means the window is known from first use rather than only
            # after the panel triggers a capability refresh.
            served_id: str | None = None
            slots: Any = None
            try:
                async with session.get(
                    f"{self._host}/v1/models",
                    headers=self._get_headers(),
                    timeout=timeout,
                ) as resp:
                    if resp.status == 200:
                        payload = await resp.json()
                        self._apply_models_payload(payload)
                        served_id = _served_model_id(payload)
            except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                _LOGGER.debug("Selora Local /v1/models probe failed: %s", exc)
            # Discover loaded LoRAs. Treat any non-200 status or
            # transport error as transient — arm the backoff and leave
            # ``_lora_slots`` unset so the next call retries.
            try:
                async with session.get(
                    f"{self._host}/lora-adapters",
                    headers=self._get_headers(),
                    timeout=timeout,
                ) as resp:
                    if resp.status == 404:
                        # No such endpoint: this build serves a single
                        # model and has no adapters to route between.
                        # That is an answer, not a hub that is still
                        # coming up — escalating against it would leave
                        # ``_lora_slots`` unset and every request
                        # raising for the life of the process. Settle on
                        # "no LoRAs" below, like an empty adapter list.
                        slots = []
                    elif resp.status != 200:
                        delay = self._schedule_discovery_retry()
                        # The short steps are the ordinary restart race,
                        # which settles on its own within a second or
                        # two. Logging each of them puts seven lines in
                        # everyone's log for a non-event; only once the
                        # schedule has escalated is something actually
                        # wrong with the hub.
                        _log_at(delay, _LOGGER.info)(
                            "Selora Local /lora-adapters returned %s — will retry in %.1fs",
                            resp.status,
                            delay,
                        )
                        return
                    else:
                        slots = await resp.json()
            except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                delay = self._schedule_discovery_retry()
                _log_at(delay, _LOGGER.warning)(
                    "Selora Local LoRA discovery failed: %s — will retry in %.1fs",
                    exc,
                    delay,
                )
                return
            # A 200 is not a promise about the body. ``ValueError`` above
            # covers a truncated or non-JSON payload; a well-formed body of the
            # wrong SHAPE (a list of strings, a scalar, an object) reaches here
            # and would raise ``AttributeError`` on ``slot.get`` — outside the
            # ``_SeloraLocalDiscoveryError`` handling the callers wrap
            # ``_settle_discovery`` in, so the user's turn dies unclassified
            # instead of arming the retry. Treat it as the transient failure it
            # is, exactly as the /v1/models probe above already does.
            if not isinstance(slots, list):
                delay = self._schedule_discovery_retry()
                _log_at(delay, _LOGGER.warning)(
                    "Selora Local /lora-adapters returned %s, not a list — will retry in %.1fs",
                    type(slots).__name__,
                    delay,
                )
                return
            mapping: dict[str, int] = {}
            # The ids the hub answers to, which every request's ``lora`` vector names.
            ids: list[int] = []
            for slot in slots:
                if not isinstance(slot, dict):
                    continue
                # A record's FIELDS are no more trustworthy than its shape:
                # ``{"path": 17}`` raises AttributeError on rsplit and
                # ``{"id": "bad"}`` raises ValueError on int, both outside the
                # routing handling the callers wrap this in. Skip the record
                # rather than lose the turn -- the other slots are still usable.
                path = slot.get("path") or ""
                if not isinstance(path, str):
                    continue
                name = path.rsplit("/", 1)[-1].lower()
                slot_id = slot.get("id")
                # A slot id indexes the hub's adapter list, so a negative one
                # names no adapter.
                if not isinstance(slot_id, int) or isinstance(slot_id, bool):
                    continue
                if slot_id < 0 or slot_id in ids:
                    continue
                ids.append(slot_id)
                for keyword in SELORA_LOCAL_LORA_FILENAME_KEYWORDS:
                    if keyword in name and keyword not in mapping:
                        mapping[keyword] = slot_id
                        break
            if not ids and served_id is None:
                delay = self._schedule_discovery_retry()
                _log_at(delay, _LOGGER.info)(
                    "Selora Local hub has no adapters and its model is not known yet — "
                    "will retry in %.1fs",
                    delay,
                )
                return
            self._lora_slots = mapping
            self._lora_ids = ids
            self._routed_model_id = served_id
            self._routed_model_checked_at = time.monotonic()
            self._discovery_backoff_s = _SELORA_LOCAL_DISCOVERY_BACKOFF_MIN_S
            if self._serves_unified_model:
                _LOGGER.info(
                    "Selora Local hub serves the fused model %s — routing by its router prompt",
                    served_id,
                )
            elif ids:
                _LOGGER.info(
                    "Selora Local discovered base=%s, %d LoRA slots: %s",
                    self._base_model_id or "?",
                    len(ids),
                    mapping or "(no recognized intents)",
                )
            else:
                _LOGGER.info(
                    "Selora Local hub serves %s with no adapters — "
                    "serving the base model without specialist routing",
                    served_id,
                )

    async def _ensure_routing(self) -> None:
        """Settle what the upcoming request needs to name its specialist."""
        if self._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED:
            # The specialist is baked into the model; what must be settled is WHICH
            # model to address.
            await self._ensure_unified_model()
            return
        await self._ensure_lora_discovery()
        if self._lora_slots is None:
            # Discovery failed (transient hub unavailability, in backoff).
            raise _SeloraLocalDiscoveryError(
                "LoRA discovery has not completed — the hub may still be booting"
            )

    def _lora_vector(self, intent: str) -> list[dict[str, Any]] | None:
        """The per-request ``lora`` field: the intent's adapter at 1.0, every other at 0.0.

        Per request, not a global POST /lora-adapters: llama-server drops a slot's
        cached prompt on an adapter change only when the adapters come in the request.
        Every id is named, since one left out keeps its server default scale.
        An intent with no adapter gets them all at 0.0, so the base model answers.
        """
        if self._serves_unified_model or not self._lora_ids:
            return None
        target = (self._lora_slots or {}).get(intent)
        return [{"id": i, "scale": 1.0 if i == target else 0.0} for i in self._lora_ids]

    # Override the request methods to settle routing first.

    async def send_request(  # type: ignore[override]
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1024,
        log_errors: bool = True,
        timeout: float | None = None,
    ) -> tuple[str | None, str | None]:
        await self._ensure_specialist_prompts_loaded()
        # Outside the request lock deliberately — see _settle_discovery.
        await self._settle_discovery()
        # Single-flight: the hub serves one request at a time, and build_payload sets the instance-wide ``_model`` the usage callback reads.
        async with self._request_lock:
            try:
                await self._ensure_routing()
            except _SeloraLocalDiscoveryError as exc:
                # Without the adapter ids the request can't name its specialist.
                return None, str(exc)
            result, error = await super().send_request(
                system,
                messages,
                max_tokens=max_tokens,
                log_errors=log_errors,
                timeout=timeout,
            )
            if error is not None:
                self._completion_failed()
            return result, error

    async def raw_request(  # type: ignore[override]
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        await self._ensure_specialist_prompts_loaded()
        # Outside the request lock deliberately — see _settle_discovery.
        await self._settle_discovery()
        async with self._request_lock:
            # _SeloraLocalDiscoveryError is a ConnectionError, which the tool-calling loop in LLMClient already handles — so we let it propagate rather than fabricating a dict result.
            await self._ensure_routing()
            try:
                return await super().raw_request(system, messages, tools=tools)
            except (ConnectionError, aiohttp.ClientError, TimeoutError):
                self._completion_failed()
                raise

    # Pre-warm

    def _prewarm_kinds(self, entities: list[Any]) -> tuple[str, ...]:
        """Which call kinds still need a warm-up request of their own.

        With adapters, only ``chat_command``. Each kind's adapter clears
        the slot's cached prompt, so with one slot only the last warm-up
        survives, and each costs a full prefill (~35-75 s on a hub) under
        the request lock, ahead of the user's first request. One warms the
        GPU and page cache and keeps the likeliest first request's system
        prompt.

        The fused build, on either runtime, is ONE self-routing model behind
        ONE trained prompt, so most of that collapses. What is still allowed
        to differ is the entity block, whose line cap is tighter for
        automation than for the rest — so this keeps one kind per
        distinct rendered request and drops the repeats, which would
        otherwise re-send a byte-identical body whose prefix the previous
        one just cached.

        Compares the rendered request rather than the kinds it knows
        differ, so a future divergence adds itself back automatically.
        """
        if not self._serves_unified_model:
            return _SELORA_LOCAL_LLAMA_PREWARM_KINDS
        distinct: dict[str, str] = {}
        try:
            for kind in _SELORA_LOCAL_PREWARM_KINDS:
                # set_chat_context snapshots the live call kind, so the
                # kind has to be in place before the context is built.
                self.set_call_kind(kind)
                self.set_chat_context(
                    user_message="warmup",
                    entities=entities,
                    existing_automations=[],
                    history=[],
                )
                distinct.setdefault(self._build_training_user_content(), kind)
        finally:
            self.set_call_kind(None)
        return tuple(distinct.values())

    async def prewarm(self, entities: list[Any] | None = None) -> None:
        """Send a tiny request in the shape a real one has, per kind from
        ``_prewarm_kinds``, so the hub's GPU and page cache are warm before
        the first user request.

        It does not prime a reusable prompt. The trained layout puts USER
        REQUEST before the entity block, and llama.cpp cannot reuse text
        after a replaced span, so a different sentence reuses only the
        system prompt (measured: 274 of 3,430 tokens).

        Safe to call multiple times — discovery is cached. Failures are
        swallowed (logged) so a hub hiccup at HA startup never blocks
        async_setup_entry.

        Pre-warm deliberately spends nothing from the discovery retry
        schedule beyond its own first probe: its requests don't wait out
        a window, and it stops at the first specialist that can't be
        reached. A hub that hasn't answered discovery will answer none of
        the remaining specialists either, and every extra attempt would
        escalate the backoff that the user's first real request is about
        to depend on.
        """
        token = self._prewarming.set(True)
        try:
            await self._run_prewarm(entities)
        finally:
            self._prewarming.reset(token)

    async def _run_prewarm(self, entities: list[Any] | None) -> None:
        """The pre-warm loop itself. See prewarm() for what it is for."""
        # Before _prewarm_kinds: it renders the request synchronously, and the
        # render retrieves docs, which would open the corpus on the loop.
        await self._ensure_specialist_prompts_loaded()
        await self._ensure_lora_discovery()
        ok = 0
        kinds = self._prewarm_kinds(entities or [])
        for kind in kinds:
            self.set_call_kind(kind)
            # The real entity list, so the warm-up costs what a real request does.
            self.set_chat_context(
                user_message="warmup",
                entities=entities or [],
                existing_automations=[],
                history=[],
            )
            try:
                _, err = await self.send_request(
                    "",
                    [{"role": "user", "content": "warmup"}],
                    max_tokens=1,
                    log_errors=False,
                    timeout=120.0,
                )
                if err is None:
                    ok += 1
                else:
                    _LOGGER.debug("Selora Local pre-warm for %s: %s", kind, err)
            except (aiohttp.ClientError, TimeoutError, ConnectionError) as exc:
                _LOGGER.debug("Selora Local pre-warm for %s failed: %s", kind, exc)
            finally:
                self.set_call_kind(None)
            # "The host has not answered" is the reason to stop re-probing. On the
            # Ollama runtime ``_lora_slots`` stays None BY DESIGN -- there is no slot
            # endpoint -- so reading it there would break after the first prefix and
            # leave every other one cold, the opposite of what this guard is for.
            if self._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED:
                host_unanswered = (
                    not self._unified_model_settled and self._ollama_model_override is None
                )
            else:
                host_unanswered = self._lora_slots is None
            if host_unanswered:
                # The host hasn't answered discovery. The remaining prefixes would
                # each re-probe a host we already know isn't serving and escalate
                # the backoff for it. Stop — the user's first request retries from
                # a short step.
                _LOGGER.debug(
                    "Selora Local pre-warm stopped at %s: the hub is not serving yet",
                    kind,
                )
                break
        _LOGGER.info(
            "Selora Local pre-warm complete: %d/%d requests answered (%d entities)",
            ok,
            len(kinds),
            len(entities or []),
        )

    def _resolve_state_placeholder(self, entity_id: str) -> str:
        """The live state of ``entity_id``, for the answer specialist's ``{entity_id}`` template substitution.

        The placeholder stands for the state alone: the models repo trains
        "The {alias} is {entity_id}." (``gen_answer.py``), so the sentence
        already names the device, and filling in "Back Door: on" made it say
        the name twice. A binary sensor's state is worded through its device
        class for the person reading it ("open"); the entity lines the model
        reads keep ``on``/``off``.
        """
        # Calendar entities never expose their event list as live state (synthetic_home / stock HA only serve events via calendar.get_events), so ``states.get("calendar.personal").state`` is just "on"/"off".
        if entity_id.startswith("calendar."):
            resolved = self._resolve_calendar_placeholder(entity_id)
            if resolved is not None:
                return resolved
        state = self._hass.states.get(entity_id)
        if state is None:
            return entity_id
        return state_word(entity_id, state.state, (state.attributes or {}).get("device_class"))

    def _resolve_truncated_placeholder(self, text: str) -> str | None:
        """Salvage an answer reply clipped mid-placeholder."""
        if not text or self._hass is None:
            return None
        m = _SELORA_LOCAL_TRUNC_PLACEHOLDER_RE.search(text)
        if m is None:
            return None
        domain = m.group(1)
        partial_slug = m.group(2)
        partial_id = f"{domain}.{partial_slug}"
        # Resolve the partial entity ref.
        resolved_state: Any = None
        exact = self._hass.states.get(partial_id) if partial_slug else None
        if exact is not None:
            resolved_state = exact
        else:
            matches = [
                s for s in self._hass.states.async_all() if s.entity_id.startswith(partial_id)
            ]
            if len(matches) == 1:
                resolved_state = matches[0]
        if resolved_state is None:
            return None
        live = (resolved_state.state or "").lower()
        if not live or live in ("unknown", "unavailable"):
            return None
        prefix = text[: m.start()].rstrip()
        if not prefix:
            return None
        marker = f"\n[[entities:{resolved_state.entity_id}]]"
        return f"{prefix} {live}.{marker}"

    # Health check

    async def health_check(self) -> bool:
        """Check the host is reachable."""
        endpoint = (
            "/api/tags" if self._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED else "/health"
        )
        try:
            session = self._get_session()
            async with session.get(
                f"{self._host}{endpoint}",
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
            ) as resp:
                return resp.status == 200
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.debug("Selora Local health check failed: %s", exc)
            return False

    def _apply_models_payload(self, data: object) -> None:
        """Read the base model id and served context window out of a
        ``GET /v1/models`` body.

        Shared by ``async_refresh_capabilities`` and the LoRA discovery
        pass so both fill the same cache from one response shape — LoRA
        discovery already fetches this endpoint, so it costs it nothing
        to record the window while the body is in hand. Missing or
        malformed fields are skipped, never written as None: the hub is
        the only source for these and a partial body must not clobber an
        earlier good reading.

        The envelope is shape-checked before anything is read out of it,
        not just the fields inside. ``host`` is user-configured, so a
        proxy or an unrelated server on that port can answer 200 with a
        JSON array or scalar, and ``.get`` on one of those raises
        ``AttributeError`` — which neither caller catches. That would
        break the non-raising contract of ``async_refresh_capabilities``
        (reached from the ``get_config`` websocket handler) and would
        surface on the completion path through the LoRA discovery pass.
        """
        if not isinstance(data, dict):
            _LOGGER.debug(
                "Selora Local /v1/models answered with a %s, not an object — ignoring",
                type(data).__name__,
            )
            return
        raw_entries = data.get("data")
        entries = (
            [entry for entry in raw_entries if isinstance(entry, dict)]
            if isinstance(raw_entries, list)
            else []
        )
        if model_id := _served_model_id(data):
            self._base_model_id = model_id
        for entry in entries:
            meta = entry.get("meta")
            if not isinstance(meta, dict):
                continue
            if n_ctx := _positive_int(meta.get("n_ctx")):
                self._context_window = n_ctx
                break

    async def async_refresh_capabilities(self) -> None:
        """Ask the hub what context window llama-server is serving.

        ``GET /v1/models`` reports the live server config in
        ``data[0].meta.n_ctx`` — authoritative, because the operator
        fixes it with ``-c`` at launch and it cannot be changed
        per-request. ``meta.n_ctx_train`` sits next to it and is the
        model's trained maximum; we deliberately read the served one.

        TTL-cached, and the timestamp is stamped before the request so a
        hub that is down doesn't get re-probed on every panel load. Any
        failure (hub off, older build with no ``meta`` block, malformed
        body) leaves the cached value untouched rather than erasing a
        good reading. Never raises.
        """
        now = time.monotonic()
        if (
            self._context_probe_at is not None
            and now - self._context_probe_at < CONTEXT_WINDOW_PROBE_TTL_S
        ):
            return
        self._context_probe_at = now
        if self._backend == SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED:
            # An Ollama daemon serves /v1/models with no ``meta`` block at all, so
            # ask the question it does answer. Without this the window stayed
            # unknown forever there and the entity cap fell back to its constants.
            await self._refresh_unified_context_window()
            return
        try:
            session = self._get_session()
            async with session.get(
                f"{self._host}/v1/models",
                headers=self._get_headers(),
                timeout=aiohttp.ClientTimeout(total=HEALTH_CHECK_TIMEOUT),
            ) as resp:
                if resp.status != 200:
                    _LOGGER.debug("Selora Local context-window probe returned HTTP %s", resp.status)
                    return
                data = await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            _LOGGER.debug("Selora Local context-window probe failed: %s", exc)
            return
        self._apply_models_payload(data)
