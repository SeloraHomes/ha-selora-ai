"""Keep each request of a tool loop inside the backend's context window.

The opening request of a chat turn is sized by ``context_budget``. Every
later round of the tool loop is not: each round appends the tool calls and
their results, a result can be ``MAX_TOOL_RESULT_CHARS`` (~4.5K tokens), and
a turn runs up to ``MAX_TOOL_CALL_ROUNDS``. On a large home a few inventory
reads take a 32K Ollama window past its end, and the backend refuses the
whole turn (``request (40140 tokens) exceeds the available context size``).

``fit_request`` gives the space back before a round is sent, cheapest loss
first: earlier conversation turns, then the results of earlier rounds (the
model has already read them), then the newest results, shortened the way
``tool_executor`` shortens an oversized result, so the model is told the
list is incomplete rather than handed a partial one as the whole.

Applies to the OpenAI-compatible message shape (``role: "tool"`` results),
which is what every provider with a known, bounded window speaks.

``context_size_from_error`` reads the window out of the refusal itself. A
window set in the Ollama app or with ``OLLAMA_CONTEXT_LENGTH`` is invisible
to ``/api/show``, so the refusal is the first place it can be learned.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import re
from typing import Any

from ..tool_executor import trim_result_to_chars
from .context_budget import IMAGE_TOKENS_PER_ATTACHMENT, chars_for_tokens, estimate_tokens

_LOGGER = logging.getLogger(__name__)

# What a removed result is replaced with. The call stays paired with a result
# (every backend requires that); the text says what to do instead of
# guessing at what the result held.
REMOVED_TOOL_RESULT = json.dumps(
    {
        "removed": (
            "This result was removed to fit the model's context window. Answer from "
            "the results you still have, or call the tool again with narrower filters."
        )
    }
)

# A shortened result smaller than this carries nothing useful; it is removed.
_MIN_TRIMMED_RESULT_CHARS = 400
_SHORTEN_PASSES = 5
_MIN_SHORTEN_STEP_CHARS = 100

# llama.cpp's refusal, which Ollama passes through:
#   request (40140 tokens) exceeds the available context size (32768 tokens)
_CONTEXT_OVERFLOW_RE = re.compile(r"exceeds the available context size \((\d+) tokens\)")


def context_size_from_error(message: str) -> int | None:
    """The served window a context-overflow refusal states, or ``None``."""
    match = _CONTEXT_OVERFLOW_RE.search(message)
    if match is None:
        return None
    size = int(match.group(1))
    return size if size > 0 else None


@dataclass(slots=True)
class FitResult:
    """What ``fit_request`` did to the messages."""

    fits: bool
    # Messages removed from the front of the list. Indices the caller holds
    # into ``messages`` move down by this much.
    dropped_messages: int = 0


def _content_tokens(content: Any) -> int:
    if isinstance(content, str):
        return estimate_tokens(content)
    if isinstance(content, list):
        total = 0
        for block in content:
            # Base64 image data is no measure of what an image costs.
            if isinstance(block, dict) and block.get("type") in ("image", "image_url"):
                total += IMAGE_TOKENS_PER_ATTACHMENT
            else:
                total += estimate_tokens(json.dumps(block, ensure_ascii=False, default=str))
        return total
    if content is None:
        return 0
    return estimate_tokens(json.dumps(content, ensure_ascii=False, default=str))


def estimate_message_tokens(message: dict[str, Any]) -> int:
    """Estimated tokens of one message: its content plus everything beside it."""
    rest = {key: value for key, value in message.items() if key != "content"}
    return _content_tokens(message.get("content")) + estimate_tokens(
        json.dumps(rest, ensure_ascii=False, default=str)
    )


def estimate_request_tokens(
    system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
) -> int:
    """Estimated prompt tokens of a whole request, tool schemas included."""
    return (
        estimate_tokens(system)
        + sum(estimate_message_tokens(message) for message in messages)
        + (estimate_tokens(json.dumps(tools)) if tools else 0)
    )


def _is_tool_result(message: dict[str, Any]) -> bool:
    return message.get("role") == "tool" and isinstance(message.get("content"), str)


def _shorten_result(content: str, limit: int) -> str:
    """``content`` cut to ``limit`` chars by dropping list items, or removed."""
    target = limit
    # The trim adds its "incomplete" note after cutting to the target, so a
    # pass can land over the limit; the next aims lower by the overshoot.
    # Items are dropped whole, so it can take more than one more pass.
    for _ in range(_SHORTEN_PASSES):
        if target < _MIN_TRIMMED_RESULT_CHARS:
            return REMOVED_TOOL_RESULT
        try:
            data = json.loads(content)
        except ValueError:
            return REMOVED_TOOL_RESULT
        if not isinstance(data, dict):
            return REMOVED_TOOL_RESULT
        shortened = json.dumps(trim_result_to_chars(data, target), ensure_ascii=False, default=str)
        if len(shortened) <= limit:
            return shortened
        target -= max(len(shortened) - limit, _MIN_SHORTEN_STEP_CHARS)
    return REMOVED_TOOL_RESULT


def fit_request(
    messages: list[dict[str, Any]],
    *,
    system: str,
    tools: list[dict[str, Any]] | None,
    budget: int,
    history_end: int,
    latest_from: int,
) -> FitResult:
    """Shrink ``messages`` in place until the request estimates within ``budget``.

    ``history_end`` is the index of the current turn's user message:
    everything before it is earlier conversation, which may be dropped.
    ``latest_from`` is where the newest round's tool calls begin; results
    before it are from rounds the model has already answered to.

    Returns whether the request now fits. It may not: nothing here touches
    the system prompt, the current turn's own message or the tool schemas,
    so a caller told no can still withhold the tools.
    """
    over = estimate_request_tokens(system, messages, tools) - budget
    if over <= 0:
        return FitResult(fits=True)

    dropped = 0
    # Earlier conversation, oldest first. The history must still open on a
    # user turn, so an assistant turn left at the front goes as well.
    while history_end > 0 and over > 0:
        over -= estimate_message_tokens(messages.pop(0))
        history_end -= 1
        latest_from -= 1
        dropped += 1
    while history_end > 0 and messages[0].get("role") != "user":
        over -= estimate_message_tokens(messages.pop(0))
        history_end -= 1
        latest_from -= 1
        dropped += 1

    removed = 0
    for index in range(history_end, max(history_end, latest_from)):
        if over <= 0:
            break
        message = messages[index]
        if not _is_tool_result(message) or message["content"] == REMOVED_TOOL_RESULT:
            continue
        before = estimate_message_tokens(message)
        message["content"] = REMOVED_TOOL_RESULT
        over -= before - estimate_message_tokens(message)
        removed += 1

    shortened = 0
    newest = sorted(
        (
            index
            for index in range(max(history_end, latest_from), len(messages))
            if _is_tool_result(messages[index])
            and messages[index]["content"] != REMOVED_TOOL_RESULT
        ),
        key=lambda index: len(messages[index]["content"]),
        reverse=True,
    )
    for index in newest:
        if over <= 0:
            break
        message = messages[index]
        before = estimate_message_tokens(message)
        content: str = message["content"]
        message["content"] = _shorten_result(content, len(content) - chars_for_tokens(over) - 1)
        over -= before - estimate_message_tokens(message)
        shortened += 1

    _LOGGER.info(
        "Fitted a tool-loop request to a %d-token budget: dropped %d earlier message(s), "
        "removed %d earlier tool result(s), shortened %d new one(s)%s",
        budget,
        dropped,
        removed,
        shortened,
        "" if over <= 0 else f"; still ~{over} tokens over",
    )
    return FitResult(fits=over <= 0, dropped_messages=dropped)
