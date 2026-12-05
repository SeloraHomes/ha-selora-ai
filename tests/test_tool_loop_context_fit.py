"""Every round of the tool loop fits the backend's context window.

A large home on a 32K Ollama window: each inventory read returns a result
near ``MAX_TOOL_RESULT_CHARS``, every round appends one, and nothing counted
them, so the turn grew until Ollama refused it with
``request (40140 tokens) exceeds the available context size (32768 tokens)``.
A window set in the Ollama app is not visible to ``/api/show``, so the
refusal is also where the window gets learned.
"""

from __future__ import annotations

# ruff: noqa: ANN001, ANN202
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from custom_components.selora_ai.const import MAX_TOOL_RESULT_CHARS
from custom_components.selora_ai.llm_client import LLMClient
from custom_components.selora_ai.llm_client.context_budget import (
    IMAGE_TOKENS_PER_ATTACHMENT,
    TOOL_RESPONSE_HEADROOM_TOKENS,
)
from custom_components.selora_ai.llm_client.request_fit import (
    REMOVED_TOOL_RESULT,
    context_size_from_error,
    estimate_message_tokens,
    estimate_request_tokens,
    fit_request,
)
from custom_components.selora_ai.providers import create_provider

OVERFLOW = (
    'LLM stream: HTTP 400: {"error":{"message":"request (40140 tokens) exceeds the '
    'available context size (32768 tokens), try increasing it","type":'
    '"invalid_request_error","param":null,"code":null}}'
)


def _inventory(count: int = 400) -> dict[str, Any]:
    """An inventory read on a large home, as big as a tool result may get."""
    entities = [
        {
            "entity_id": f"light.room_{i}_ceiling",
            "name": f"Room {i} ceiling",
            "state": "off",
            "area": f"Room {i}",
        }
        for i in range(count)
    ]
    result: dict[str, Any] = {"entities": entities}
    while len(json.dumps(result)) > MAX_TOOL_RESULT_CHARS:
        entities.pop()
    return result


def _tool_pair(call_id: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "search_entities", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)},
    ]


def _history(turns: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(turns):
        out.append({"role": "user", "content": f"question {i} " + "x" * 2000})
        out.append({"role": "assistant", "content": f"answer {i} " + "y" * 2000})
    return out


# ── request_fit ─────────────────────────────────────────────────────


def test_reads_the_window_out_of_the_refusal() -> None:
    assert context_size_from_error(OVERFLOW) == 32768
    assert context_size_from_error("HTTP 400: model not found") is None
    assert context_size_from_error("HTTP 429: rate limited") is None


def test_a_request_that_fits_is_left_alone() -> None:
    messages = [{"role": "user", "content": "turn on the kitchen light"}]
    before = json.dumps(messages)
    fit = fit_request(messages, system="s", tools=None, budget=10_000, history_end=0, latest_from=1)
    assert fit.fits
    assert json.dumps(messages) == before


def test_earlier_conversation_goes_first() -> None:
    history = _history(6)
    current = {"role": "user", "content": "which lights are on?"}
    messages = [*history, current, *_tool_pair("c1", _inventory())]
    budget = estimate_request_tokens("s", messages, None) - 2_000

    fit = fit_request(
        messages,
        system="s",
        tools=None,
        budget=budget,
        history_end=len(history),
        latest_from=len(history) + 1,
    )

    assert fit.fits
    assert fit.dropped_messages > 0
    # The tool result the model asked for this round is untouched...
    assert json.loads(messages[-1]["content"]) == _inventory()
    # ...the current turn survives, and what is left of history opens on a user turn.
    assert current in messages
    assert messages[0]["role"] == "user"


def test_results_already_read_go_before_the_newest_ones() -> None:
    current = {"role": "user", "content": "which lights are on?"}
    messages = [
        current,
        *_tool_pair("c1", _inventory()),
        *_tool_pair("c2", _inventory()),
        *_tool_pair("c3", _inventory()),
    ]
    budget = estimate_request_tokens("s", messages, None) - 6_000

    fit = fit_request(messages, system="s", tools=None, budget=budget, history_end=0, latest_from=5)

    assert fit.fits
    results = [m["content"] for m in messages if m["role"] == "tool"]
    # Every call is still paired with a result: backends refuse an unpaired call.
    assert len(results) == 3
    assert results[0] == REMOVED_TOOL_RESULT
    assert results[1] == REMOVED_TOOL_RESULT
    assert json.loads(results[2]) == _inventory()


def test_the_newest_result_is_shortened_and_says_so() -> None:
    current = {"role": "user", "content": "which lights are on?"}
    messages = [current, *_tool_pair("c1", _inventory())]
    budget = estimate_request_tokens("s", messages, None) - 1_500

    fit = fit_request(messages, system="s", tools=None, budget=budget, history_end=0, latest_from=1)

    assert fit.fits
    shortened = json.loads(messages[-1]["content"])
    assert 0 < len(shortened["entities"]) < len(_inventory()["entities"])
    # Told it is incomplete, never handed a partial list as the whole.
    assert "INCOMPLETE" in shortened["truncated"]


def test_says_when_the_current_turn_alone_overflows() -> None:
    messages = [{"role": "user", "content": "z" * 40_000}]
    fit = fit_request(messages, system="s", tools=None, budget=1_000, history_end=0, latest_from=1)
    assert not fit.fits


def test_an_image_costs_an_image_not_its_base64() -> None:
    message = {
        "role": "user",
        "content": [
            {"type": "image", "media_type": "image/jpeg", "data": "A" * 400_000},
            {"type": "text", "text": "what is this?"},
        ],
    }
    assert estimate_message_tokens(message) < IMAGE_TOKENS_PER_ATTACHMENT + 100


# ── The tool loops ──────────────────────────────────────────────────

WINDOW = 32768


def _ollama_client(hass, *, window: int | None) -> LLMClient:
    provider = create_provider("ollama", hass)
    provider._context_window = window
    return LLMClient(hass, provider)


def _executor() -> MagicMock:
    executor = MagicMock()
    executor.execute = AsyncMock(side_effect=lambda *_a, **_k: _inventory())
    executor.call_log = []
    return executor


def _opening_messages() -> list[dict[str, Any]]:
    """History and a current turn the opening request was sized to."""
    return [*_history(4), {"role": "user", "content": "which lights are on? " + "e" * 20_000}]


TOOLS = [{"type": "function", "function": {"name": "search_entities", "parameters": {}}}]


def _stub_stream(provider, *, reads: int, sent: list[int], refuse_first: bool = False) -> None:
    """Ask for ``reads`` inventory reads, one a round, then answer.

    Each request's estimated size goes into ``sent``; with ``refuse_first``
    the first request is refused the way Ollama refuses an overflow.
    """
    state = {"calls": 0, "refused": not refuse_first}

    async def _raw_stream(system, messages, tools=None, **_kw):
        if not state["refused"]:
            state["refused"] = True
            raise ConnectionError(OVERFLOW)
        sent.append(estimate_request_tokens(system, messages, tools))
        yield MagicMock()

    async def _stream_with_tools(_resp, tool_calls, _content_blocks):
        if state["calls"] < reads:
            state["calls"] += 1
            tool_calls.append(
                {"id": f"call_{state['calls']}", "name": "search_entities", "arguments": {}}
            )
            return
        yield "Twelve lights are on."

    provider.raw_request_stream = _raw_stream
    provider.stream_with_tools = _stream_with_tools


async def _run_stream(client: LLMClient, messages: list[dict[str, Any]]) -> str:
    out = [
        chunk
        async for chunk in client._stream_request_with_tools(
            system="system prompt", messages=messages, tool_executor=_executor(), tools=TOOLS
        )
    ]
    return "".join(c for c in out if isinstance(c, str) and "lights" in c)


async def test_every_streamed_round_fits_a_known_window(hass) -> None:
    client = _ollama_client(hass, window=WINDOW)
    sent: list[int] = []
    _stub_stream(client._provider, reads=5, sent=sent)

    answer = await _run_stream(client, _opening_messages())

    assert answer == "Twelve lights are on."
    assert len(sent) == 6
    assert max(sent) <= WINDOW - TOOL_RESPONSE_HEADROOM_TOKENS


async def test_the_refusal_teaches_the_window_and_the_round_is_retried(hass) -> None:
    client = _ollama_client(hass, window=None)
    sent: list[int] = []
    messages = _opening_messages()
    # As big as the request Ollama refused.
    for i in range(4):
        messages.extend(_tool_pair(f"old_{i}", _inventory()))
    _stub_stream(client._provider, reads=2, sent=sent, refuse_first=True)

    answer = await _run_stream(client, messages)

    assert client._provider.context_window == WINDOW
    assert answer == "Twelve lights are on."
    assert max(sent) <= WINDOW - TOOL_RESPONSE_HEADROOM_TOKENS


async def test_a_second_refusal_is_not_retried(hass) -> None:
    client = _ollama_client(hass, window=None)

    async def _raw_stream(*_a, **_kw):
        raise ConnectionError(OVERFLOW)
        yield  # pragma: no cover

    client._provider.raw_request_stream = _raw_stream
    try:
        await _run_stream(client, _opening_messages())
    except ConnectionError as exc:
        # Told what to change, in place of the raw refusal; the setting lives
        # in Ollama, so the model name stays out of it.
        message = str(exc)
        assert "32768-token context window" in message
        assert "in Ollama above 32768 tokens" in message
        assert "llama4" not in message
        assert "exceeds the available context size" in str(exc.__cause__)
    else:  # pragma: no cover
        raise AssertionError("the second refusal must surface")


async def test_the_non_streaming_loop_says_what_to_change_too(hass) -> None:
    client = _ollama_client(hass, window=None)
    client._provider.raw_request = AsyncMock(side_effect=ConnectionError(OVERFLOW))

    text, error, _log = await client._send_request_with_tools(
        system="system prompt",
        messages=_opening_messages(),
        tool_executor=_executor(),
        tools=TOOLS,
        language="fr",
    )

    assert text is None
    assert error is not None
    assert "32768 jetons" in error


async def test_another_error_is_passed_through(hass) -> None:
    client = _ollama_client(hass, window=None)
    client._provider.raw_request = AsyncMock(side_effect=ConnectionError("HTTP 404: no model"))

    _text, error, _log = await client._send_request_with_tools(
        system="system prompt", messages=_opening_messages(), tool_executor=_executor(), tools=TOOLS
    )

    assert error == "HTTP 404: no model"


async def test_an_unfitted_provider_keeps_the_raw_refusal(hass) -> None:
    """A cloud gateway passing a llama.cpp refusal through was never fitted."""
    client = LLMClient(hass, create_provider("openrouter", hass, api_key="k", model="m"))
    client._provider.raw_request = AsyncMock(side_effect=ConnectionError(OVERFLOW))

    _text, error, _log = await client._send_request_with_tools(
        system="system prompt", messages=_opening_messages(), tool_executor=_executor(), tools=TOOLS
    )

    assert error == OVERFLOW


def test_the_message_reads_in_every_language() -> None:
    from custom_components.selora_ai.llm_client.client import (  # noqa: PLC0415
        _CANNED_CONTEXT_TOO_SMALL,
        _CANNED_NOT_CONFIGURED,
    )

    assert set(_CANNED_CONTEXT_TOO_SMALL) == set(_CANNED_NOT_CONFIGURED)
    for language, text in _CANNED_CONTEXT_TOO_SMALL.items():
        assert text.count("{window}") == 2, language
        assert "{provider}" in text, language
        text.format(provider="Ollama", window=8192)


# ── A smaller tool set before none ──────────────────────────────────


def _chat_tools(client: LLMClient) -> list[dict[str, Any]]:
    return client._get_tools_for_provider(panel_available=True)


def _names(tools: list[dict[str, Any]] | None) -> set[str]:
    return {t["function"]["name"] for t in tools or []}


async def test_a_round_too_big_for_its_tools_gets_the_compact_set(hass) -> None:
    """A 32K window cannot carry the full schema beside the prompt; dropping
    every tool would leave a model that cannot turn on a light."""
    client = _ollama_client(hass, window=WINDOW)
    tools = _chat_tools(client)
    system = "s" * 40_000  # the size of the real chat system prompt
    messages = [{"role": "user", "content": "turn on the kitchen light"}]
    assert estimate_request_tokens(system, messages, tools) > WINDOW

    fitted = client._fit_tool_round(
        system, messages, tools, final=False, history_end=0, latest_from=1
    )

    assert not fitted.final
    assert fitted.tools
    assert len(fitted.tools) < len(tools)
    assert {"execute_command", "get_entity_state"} <= _names(fitted.tools)
    assert estimate_request_tokens(fitted.system, messages, fitted.tools) <= (
        WINDOW - TOOL_RESPONSE_HEADROOM_TOKENS
    )


async def test_a_round_that_fits_keeps_every_tool(hass) -> None:
    client = _ollama_client(hass, window=131072)
    tools = _chat_tools(client)
    messages = [{"role": "user", "content": "turn on the kitchen light"}]

    fitted = client._fit_tool_round(
        "s" * 40_000, messages, tools, final=False, history_end=0, latest_from=1
    )

    assert fitted.tools == tools


async def test_the_conversation_is_sized_for_the_set_that_will_be_sent(hass) -> None:
    """Reserving the full schema on a window that will get the compact set
    would leave no room for history."""
    system = "s" * 40_000
    small = _ollama_client(hass, window=WINDOW)
    large = _ollama_client(hass, window=131072)

    compact = small._estimate_tool_tokens(system_prompt=system)
    full = large._estimate_tool_tokens(system_prompt=system)

    assert compact < full
    assert full == small._estimate_tool_tokens()
    assert small._history_token_budget(tool_tokens=compact) > 1


async def test_a_cloud_turn_is_not_fitted(hass) -> None:
    """Cloud providers keep their own budgets; nothing here may shrink them."""
    client = LLMClient(hass, create_provider("anthropic", hass, api_key="test-key"))
    assert client._tool_loop_budget() is None


async def test_the_non_streaming_loop_learns_the_window_too(hass) -> None:
    client = _ollama_client(hass, window=None)
    provider = client._provider
    sent: list[int] = []
    calls = {"n": 0}

    async def _raw_request(system, messages, tools=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError(OVERFLOW.removeprefix("LLM stream: "))
        sent.append(estimate_request_tokens(system, messages, tools))
        return {"stub": True}

    provider.raw_request = _raw_request
    provider.extract_tool_calls = MagicMock(return_value=[])
    provider.extract_text_response = MagicMock(return_value="Twelve lights are on.")

    text, error, _log = await client._send_request_with_tools(
        system="system prompt", messages=_opening_messages(), tool_executor=_executor(), tools=TOOLS
    )

    assert error is None
    assert text == "Twelve lights are on."
    assert provider.context_window == WINDOW
    assert max(sent) <= WINDOW - TOOL_RESPONSE_HEADROOM_TOKENS


async def test_a_refusal_after_a_tool_round_keeps_the_new_result(hass) -> None:
    """The result the model has not read yet is shortened on the retry, not removed."""
    client = _ollama_client(hass, window=None)
    provider = client._provider
    refusal = OVERFLOW.replace("32768", "8192")
    sent: list[list[dict[str, Any]]] = []
    state = {"requests": 0, "reads": 0}

    async def _raw_stream(system, messages, tools=None, **_kw):
        state["requests"] += 1
        if state["requests"] == 2:
            raise ConnectionError(refusal)
        sent.append(json.loads(json.dumps(messages)))
        yield MagicMock()

    async def _stream_with_tools(_resp, tool_calls, _content_blocks):
        if state["reads"] < 1:
            state["reads"] += 1
            tool_calls.append({"id": "call_1", "name": "search_entities", "arguments": {}})
            return
        yield "Twelve lights are on."

    provider.raw_request_stream = _raw_stream
    provider.stream_with_tools = _stream_with_tools

    answer = await _run_stream(client, [{"role": "user", "content": "which lights are on?"}])

    assert answer == "Twelve lights are on."
    results = [m["content"] for m in sent[-1] if m["role"] == "tool"]
    assert results != [REMOVED_TOOL_RESULT]
    assert "INCOMPLETE" in json.loads(results[0])["truncated"]


def test_a_changed_num_ctx_replaces_the_stated_window(hass) -> None:
    provider = create_provider("ollama", hass)
    assert provider.note_served_context_window(32768)
    assert provider.context_window == 32768

    provider._apply_context_window({"parameters": "num_ctx 65536"})

    assert provider.context_window == 65536


def test_a_stated_window_lapses(hass, monkeypatch) -> None:
    """Nothing reports a change to OLLAMA_CONTEXT_LENGTH, so the stated window
    is held for the probe TTL and then learned again."""
    from custom_components.selora_ai.const import CONTEXT_WINDOW_PROBE_TTL_S
    from custom_components.selora_ai.providers import ollama

    now = [1_000.0]
    monkeypatch.setattr(ollama.time, "monotonic", lambda: now[0])
    provider = create_provider("ollama", hass)
    provider.note_served_context_window(32768)
    assert provider.context_window == 32768

    now[0] += CONTEXT_WINDOW_PROBE_TTL_S
    assert provider.context_window is None


def test_results_survive_when_dropping_the_schemas_is_enough(hass) -> None:
    """A round that only fits without its tools keeps the results it just got."""
    client = _ollama_client(hass, window=WINDOW)
    huge_tools = [
        {"type": "function", "function": {"name": f"t{i}", "description": "d" * 3000}}
        for i in range(34)  # ~29K tokens: over the budget on their own
    ]
    messages = [
        {"role": "user", "content": "which lights are on?"},
        *_tool_pair("c1", _inventory()),
    ]

    fitted = client._fit_tool_round(
        "system prompt", messages, huge_tools, final=False, history_end=0, latest_from=1
    )

    assert fitted.final
    assert fitted.tools is None
    assert json.loads(messages[-1]["content"]) == _inventory()


async def test_the_tools_a_message_names_survive_the_compact_set(hass) -> None:
    """ "Create an area" on a small window must keep the area tools: the
    compact set alone has none, and the model then has no way to do it."""
    client = _ollama_client(hass, window=WINDOW)
    tools = _chat_tools(client)
    system = "s" * 70_000  # too large for the full schema beside it
    messages = [{"role": "user", "content": "Create an area called Office"}]

    fitted = client._fit_tool_round(
        system,
        messages,
        tools,
        final=False,
        history_end=0,
        latest_from=1,
        user_message="Create an area called Office",
    )

    names = _names(fitted.tools)
    assert {"create_area", "list_areas", "execute_command"} <= names
    assert len(fitted.tools) < len(tools)


async def test_a_command_gets_no_registry_tools(hass) -> None:
    client = _ollama_client(hass, window=WINDOW)
    tools = _chat_tools(client)
    messages = [{"role": "user", "content": "turn on the kitchen light"}]

    fitted = client._fit_tool_round(
        "s" * 70_000,
        messages,
        tools,
        final=False,
        history_end=0,
        latest_from=1,
        user_message="turn on the kitchen light",
    )

    assert "create_area" not in _names(fitted.tools)
    assert "execute_command" in _names(fitted.tools)


async def test_the_named_tools_alone_come_before_the_compact_set(hass) -> None:
    """When the compact set plus the named tools is still too big, the
    request is about the named ones: they go, not the device tools."""
    client = _ollama_client(hass, window=WINDOW)
    tools = _chat_tools(client)
    messages = [{"role": "user", "content": "Create an area called Office"}]
    system = "s" * 85_000  # leaves room for ~1-2K tokens of tools

    fitted = client._fit_tool_round(
        system,
        messages,
        tools,
        final=False,
        history_end=0,
        latest_from=1,
        user_message="Create an area called Office",
    )

    assert fitted.tools
    assert "create_area" in _names(fitted.tools)
    # Device control stays: the message may also give a command.
    assert "execute_command" in _names(fitted.tools)
    assert "list_groups" not in _names(fitted.tools)


def test_every_distinct_set_is_tried_in_order_of_need() -> None:
    """A large named set does not hide the smaller compact set behind it."""
    from custom_components.selora_ai.llm_client.client import (  # noqa: PLC0415
        _tool_set_ladder,
    )

    def tool(name: str, size: int) -> dict[str, Any]:
        return {"type": "function", "function": {"name": name, "description": "d" * size}}

    tools = [
        tool("create_dashboard", 5000),
        tool("update_dashboard", 5000),
        tool("execute_command", 100),
        tool("list_groups", 100),
    ]
    ladder = _tool_set_ladder(tools, "change my dashboard")
    names = [{t["function"]["name"] for t in c or []} for c in ladder]

    assert names[0] == {t["function"]["name"] for t in tools}
    # Named with the everyday tools, before the compact set, which is still last.
    assert names[-2] == {"create_dashboard", "update_dashboard", "execute_command"}
    assert names[-1] == {"execute_command", "list_groups"}


def test_people_call_an_area_a_room() -> None:
    from custom_components.selora_ai.llm_client.client import _tools_named_in  # noqa: PLC0415

    tools = [{"type": "function", "function": {"name": "create_area"}}]
    assert _tools_named_in(tools, "Create a room called Office")
    entity = [{"type": "function", "function": {"name": "update_entity"}}]
    assert _tools_named_in(entity, "rename these entities")


async def test_the_home_context_does_not_pick_tools(hass) -> None:
    """The current turn's message carries the home context (areas, devices,
    automations); only what the user typed may name tools."""
    client = _ollama_client(hass, window=WINDOW)
    tools = _chat_tools(client)
    context = "Areas: Kitchen, Office. Devices and automations follow. " * 50
    messages = [{"role": "user", "content": context + "turn on the kitchen light"}]

    fitted = client._fit_tool_round(
        "s" * 70_000,
        messages,
        tools,
        final=False,
        history_end=0,
        latest_from=1,
        user_message="turn on the kitchen light",
    )

    assert "create_area" not in _names(fitted.tools)
    assert "execute_command" in _names(fitted.tools)
