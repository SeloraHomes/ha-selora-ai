"""A turn whose dashboard writes keep landing is not cut off at the round cap.

"Rename the sensor labels and remove the broken camera card" on a three-stack
dashboard was seven calls, one a round; the forced-final round withheld the
tools before the last write, and the reply said it could not finish. A round
whose dashboard writes all landed now grants one more, up to
``_MAX_PROGRESS_ROUNDS``; a refused write grants nothing.
"""

from __future__ import annotations

# ruff: noqa: ANN001, ANN202
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from custom_components.selora_ai.const import MAX_TOOL_CALL_ROUNDS
from custom_components.selora_ai.llm_client import LLMClient
from custom_components.selora_ai.llm_client.client import _MAX_PROGRESS_ROUNDS
from custom_components.selora_ai.providers import create_provider

_WRITE = {"id": "c", "name": "update_dashboard_card", "arguments": {"card_index": 0}}
_READ = {"id": "c", "name": "get_dashboard", "arguments": {}}


async def _rounds(hass, call: dict[str, Any], result: dict[str, Any]) -> list[bool]:
    """Drive a model that makes ``call`` in every round it has tools for;
    return, per round, whether it was sent with tools."""
    provider = create_provider("anthropic", hass, api_key="test-key")
    client = LLMClient(hass, provider)
    with_tools: list[bool] = []

    async def _request(_system, _messages, tools=None, **_kw) -> dict[str, Any]:
        with_tools.append(tools is not None)
        return {"stub": True}

    provider.raw_request = AsyncMock(side_effect=_request)
    provider.extract_tool_calls = MagicMock(
        side_effect=lambda _r: [dict(call)] if with_tools[-1] else []
    )
    provider.extract_text_response = MagicMock(return_value="Done.")
    provider.append_tool_result = MagicMock()
    executor = MagicMock()
    executor.execute = AsyncMock(return_value=result)
    executor.logged_arguments = MagicMock(side_effect=lambda _n, a: a)
    executor.call_log = []

    await client._send_request_with_tools(
        system="s", messages=[], tool_executor=executor, tools=[{"name": "t"}]
    )
    return with_tools


async def _stream_rounds(hass, call: dict[str, Any], result: dict[str, Any]) -> list[bool]:
    """The streaming loop (the panel's) driven like :func:`_rounds`."""
    provider = create_provider("anthropic", hass, api_key="test-key")
    client = LLMClient(hass, provider)
    with_tools: list[bool] = []

    async def _raw_stream(_system, _messages, tools=None, **_kw):
        with_tools.append(tools is not None)
        yield MagicMock()

    async def _stream_with_tools(_resp, tool_calls, _content_blocks):
        if with_tools[-1]:
            tool_calls.append(dict(call))
        else:
            yield "Done."

    provider.raw_request_stream = _raw_stream
    provider.stream_with_tools = _stream_with_tools
    provider.append_streaming_tool_results = MagicMock()
    executor = MagicMock()
    executor.execute = AsyncMock(return_value=result)
    executor.call_log = []

    async for _chunk in client._stream_request_with_tools(
        system="s", messages=[], tool_executor=executor, tools=[{"name": "t"}]
    ):
        pass
    return with_tools


async def test_landed_writes_buy_more_rounds_when_streaming(hass) -> None:
    rounds = await _stream_rounds(hass, _WRITE, {"status": "updated", "fingerprint": "f"})

    assert rounds.count(True) == MAX_TOOL_CALL_ROUNDS - 1 + _MAX_PROGRESS_ROUNDS
    assert rounds[-1] is False


async def test_a_refused_write_buys_nothing_when_streaming(hass) -> None:
    rounds = await _stream_rounds(hass, _WRITE, {"ok": False, "message": "Not found."})

    assert rounds.count(True) == MAX_TOOL_CALL_ROUNDS - 1


async def test_landed_dashboard_writes_buy_more_rounds(hass) -> None:
    rounds = await _rounds(hass, _WRITE, {"status": "updated", "fingerprint": "f"})

    assert rounds.count(True) == MAX_TOOL_CALL_ROUNDS - 1 + _MAX_PROGRESS_ROUNDS
    # The turn still ends on a tool-less round that answers.
    assert rounds[-1] is False


async def test_a_refused_write_buys_nothing(hass) -> None:
    rounds = await _rounds(hass, _WRITE, {"error": "The card changed since you read it."})

    assert rounds.count(True) == MAX_TOOL_CALL_ROUNDS - 1


async def test_reads_buy_nothing(hass) -> None:
    rounds = await _rounds(hass, _READ, {"view": {"cards": []}})

    assert rounds.count(True) == MAX_TOOL_CALL_ROUNDS - 1
