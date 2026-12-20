"""The compact tool catalog: a few tools listed, the rest found by search.

Every tool's schema in ``tools/list`` costs a client about 44k tokens before
the first message. Claude defers tools it isn't using, so that costs it
nothing, but a small model, an app that caps its tool count or one that
inlines every schema pays it each turn and picks worse from so many. A client
that connects with ``?tools=compact`` gets :data:`PINNED` plus a search tool
and three call proxies, one per kind of change, so its permission policy can
still tell a read from a removal. Every tool stays callable by name either way.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import json
import math
import re
from typing import TYPE_CHECKING, Any, Final

from .access import _can_access_tool, is_read_tool
from .names import (
    TOOL_CREATE_AUTOMATION,
    TOOL_EXECUTE_COMMAND,
    TOOL_GET_AUTOMATION,
    TOOL_GET_ENTITY_STATE,
    TOOL_GET_HOME_SNAPSHOT,
    TOOL_HACS_REMOVE,
    TOOL_LIST_AUTOMATIONS,
    TOOL_SEARCH_ENTITIES,
)
from .protocol import MCPTool

if TYPE_CHECKING:
    from ..selora_auth import SeloraAuthContext

QUERY_PARAM: Final = "tools"
COMPACT: Final = "compact"

TOOL_SEARCH_TOOLS: Final = "selora_search_tools"
TOOL_CALL_READ: Final = "selora_call_read_tool"
TOOL_CALL_WRITE: Final = "selora_call_write_tool"
TOOL_CALL_DELETE: Final = "selora_call_delete_tool"

# What most turns need, listed in full so the common path takes no search.
PINNED: Final = (
    TOOL_SEARCH_ENTITIES,
    TOOL_GET_ENTITY_STATE,
    TOOL_EXECUTE_COMMAND,
    TOOL_GET_HOME_SNAPSHOT,
    TOOL_LIST_AUTOMATIONS,
    TOOL_GET_AUTOMATION,
    TOOL_CREATE_AUTOMATION,
)

SEARCH_LIMIT: Final = 5
SEARCH_MAX: Final = 10
_SUMMARY_LIMIT: Final = 300
_ENUM_SHOWN: Final = 6

INSTRUCTIONS: Final = (
    "Only a few of Selora's tools are listed. For anything else, call "
    f"{TOOL_SEARCH_TOOLS} with what you want to do, then run the tool it finds "
    "through the proxy it names."
)


class ProxyError(ValueError):
    """A call proxy's envelope can't be run; the message is for the model."""


def lane(name: str) -> str:
    """Which proxy runs *name*: ``read``, ``delete`` (removes something) or ``write``."""
    if is_read_tool(name):
        return "read"
    if name.startswith(("selora_delete_", "selora_remove_")) or name == TOOL_HACS_REMOVE:
        return "delete"
    return "write"


_PROXY_LANE: Final = {TOOL_CALL_READ: "read", TOOL_CALL_WRITE: "write", TOOL_CALL_DELETE: "delete"}
_LANE_PROXY: Final = {v: k for k, v in _PROXY_LANE.items()}
_CATALOG_TOOLS: Final = frozenset({TOOL_SEARCH_TOOLS, *_PROXY_LANE})


def is_catalog_tool(name: Any) -> bool:
    """True for the search tool and the proxies, which are not home tools."""
    return isinstance(name, str) and name in _CATALOG_TOOLS


_READ_HINTS: Final = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}
_CHANGE_HINTS: Final = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "idempotentHint": False,
    "openWorldHint": True,
}


def _proxy(name: str, what: str, hints: dict[str, bool]) -> tuple[MCPTool, dict[str, bool]]:
    tool = MCPTool(
        name=name,
        description=(
            f"Run a tool that {what}, found with {TOOL_SEARCH_TOOLS} (its `call_with` "
            "names this proxy). `name` is the tool; `arguments` are its own arguments, "
            "as its input schema gives them."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The tool to run."},
                "arguments": {"type": "object", "description": "The tool's own arguments."},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    )
    return tool, hints


SEARCH_TOOL: Final = MCPTool(
    name=TOOL_SEARCH_TOOLS,
    description=(
        "Find the tool for a task. Most of Selora's tools are not listed, to keep "
        'this list short: search them by what you want to do ("create a scene", '
        '"move a dashboard card", "battery levels"). Each match gives a summary, its '
        "parameters and `call_with`, the tool that runs it. Before calling one, pass "
        "its name in `tools` to get its full description and input schema. A tool "
        "whose `call_with` is its own name is listed and is called directly."
    ),
    inputSchema={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What you want to do, in a few words (English).",
            },
            "tools": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": SEARCH_MAX,
                "description": "Tool names to describe in full instead of searching.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": SEARCH_MAX,
                "default": SEARCH_LIMIT,
                "description": "How many matches to return.",
            },
        },
        "additionalProperties": False,
    },
)

_PROXIES: Final = {
    TOOL_CALL_READ: _proxy(TOOL_CALL_READ, "only reads and changes nothing", _READ_HINTS),
    TOOL_CALL_WRITE: _proxy(
        TOOL_CALL_WRITE, "creates, changes or runs something in the home", _CHANGE_HINTS
    ),
    TOOL_CALL_DELETE: _proxy(TOOL_CALL_DELETE, "removes something from the home", _CHANGE_HINTS),
}

_TITLES: Final = {
    TOOL_SEARCH_TOOLS: "Search tools",
    TOOL_CALL_READ: "Run a read tool",
    TOOL_CALL_WRITE: "Run a change tool",
    TOOL_CALL_DELETE: "Run a removal tool",
}


def _catalog_listing(tool: MCPTool, hints: dict[str, bool]) -> dict[str, Any]:
    title = _TITLES[tool.name]
    return {
        "name": tool.name,
        "title": title,
        "description": tool.description,
        "inputSchema": tool.inputSchema,
        "annotations": {"title": title, **hints},
    }


def compact_listing(tools: Iterable[MCPTool], listed: Any) -> list[dict[str, Any]]:
    """``tools/list`` for a compact client: the pinned tools, search and the proxies.

    *tools* are the ones this credential may see; a proxy is listed only when
    one of them is in its lane, so a read-only token gets no change proxies.
    """
    visible = list(tools)
    lanes = {lane(t.name) for t in visible}
    out = [listed(t) for t in visible if t.name in PINNED]
    out.append(_catalog_listing(SEARCH_TOOL, _READ_HINTS))
    for name, (tool, hints) in _PROXIES.items():
        if _PROXY_LANE[name] in lanes:
            out.append(_catalog_listing(tool, hints))
    return out


def unwrap_call(params: dict[str, Any], auth_ctx: SeloraAuthContext) -> dict[str, Any]:
    """The ``tools/call`` params with a proxy's envelope replaced by the tool it names.

    Done once, where the request comes in, so the timeout, admission, phone
    approval and the form all see the real tool and its arguments.
    """
    proxy = params.get("name")
    if not isinstance(proxy, str) or proxy not in _PROXY_LANE:
        return params
    envelope = params.get("arguments")
    if envelope is None:
        envelope = {}
    if not isinstance(envelope, dict):
        raise ProxyError(f"{proxy} takes an object with `name` and `arguments`.")
    name = envelope.get("name")
    if not isinstance(name, str) or not name:
        raise ProxyError(f"{proxy} needs `name`, the tool to run.")
    if is_catalog_tool(name):
        raise ProxyError(f"{name} is called directly, not through {proxy}.")
    arguments = envelope.get("arguments")
    if arguments is None:
        arguments = {}
    elif isinstance(arguments, str):
        # Small models sometimes send the arguments as a JSON string.
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = None
    if not isinstance(arguments, dict):
        raise ProxyError(f"`arguments` for {name} must be an object.")
    wanted = lane(name)
    if wanted != _PROXY_LANE[proxy]:
        raise ProxyError(f"Run {name} with {_LANE_PROXY[wanted]}, not {proxy}.")
    if not _can_access_tool(auth_ctx, name):
        raise ProxyError(f"This connection may not use {name}.")
    return {**params, "name": name, "arguments": arguments}


# ── Search ──────────────────────────────────────────────────────────────────

_WORD = re.compile(r"[a-z0-9]+")
_STOP: Final = frozenset(
    (
        "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "by",
        "from", "at", "is", "are", "be", "it", "its", "this", "that", "as", "do",
        "does", "can", "how", "what", "which", "my", "i", "me", "you", "your", "all",
        "any",
    )
)  # fmt: skip
# A person's word for what a tool name says another way.
_SYNONYMS: Final = {
    "remove": ("delete",),
    "delete": ("remove",),
    "add": ("create", "insert"),
    "create": ("add",),
    "make": ("create", "add"),
    "new": ("create", "add"),
    "edit": ("update", "set"),
    "change": ("update", "set"),
    "modify": ("update", "set"),
    "rename": ("update", "rename"),
    "show": ("get", "list"),
    "read": ("get", "list"),
    "see": ("get", "list"),
    "find": ("search", "find"),
    "turn": ("execute", "command"),
    "switch": ("execute", "command"),
    "run": ("trigger", "execute"),
    "install": ("install", "hacs"),
    "card": ("dashboard",),
    "camera": ("frigate", "camera"),
    "addon": ("app",),
}
_K1: Final = 1.2
_B: Final = 0.75
_NAME_BOOST: Final = 3.0


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP]


def _name_words(tool: MCPTool) -> set[str]:
    return set(_words(tool.name.removeprefix("selora_").replace("_", " ")))


def _document(tool: MCPTool) -> list[str]:
    """What a tool's description and parameters say, searched alongside its name."""
    params = " ".join(p.replace("_", " ") for p in (tool.inputSchema.get("properties") or {}))
    return _words(tool.description) + _words(params)


def _query(text: str) -> list[str]:
    words = _words(text)
    expanded = list(words)
    for word in words:
        expanded.extend(_stem(s) for s in _SYNONYMS.get(word, ()))
    return expanded


def search(query: str, tools: list[MCPTool], limit: int) -> list[MCPTool]:
    """The *limit* tools that best match *query*.

    BM25 over the description and parameters, plus a word of the tool's name
    counting :data:`_NAME_BOOST` times its rarity: a long description would
    otherwise bury the one tool whose name says exactly what was asked.
    """
    terms = set(_query(query))
    if not terms or not tools:
        return []
    docs = [Counter(_document(t)) for t in tools]
    names = [_name_words(t) for t in tools]
    lengths = [sum(d.values()) or 1 for d in docs]
    average = sum(lengths) / len(lengths)
    count = len(docs)
    idf = {
        term: math.log(
            1
            + (
                count
                - (
                    having := sum(
                        1 for d, n in zip(docs, names, strict=True) if term in d or term in n
                    )
                )
                + 0.5
            )
            / (having + 0.5)
        )
        for term in terms
    }
    scored: list[tuple[float, int]] = []
    for index, doc in enumerate(docs):
        score = 0.0
        for term in terms:
            if term in names[index]:
                score += _NAME_BOOST * idf[term]
            if freq := doc.get(term):
                norm = freq + _K1 * (1 - _B + _B * lengths[index] / average)
                score += idf[term] * freq * (_K1 + 1) / norm
        if score > 0:
            scored.append((score, index))
    scored.sort(key=lambda item: (-item[0], tools[item[1]].name))
    return [tools[index] for _, index in scored[:limit]]


def call_with(name: str) -> str:
    """The tool that runs *name* from a compact client."""
    return name if name in PINNED else _LANE_PROXY[lane(name)]


def _summary(description: str) -> str:
    first = description.strip().split("\n\n", 1)[0].replace("\n", " ")
    if len(first) <= _SUMMARY_LIMIT:
        return first
    return first[: _SUMMARY_LIMIT - 1].rsplit(" ", 1)[0] + "…"


def _param(name: str, spec: Any, required: bool) -> str:
    spec = spec if isinstance(spec, dict) else {}
    kind = spec.get("type")
    if isinstance(kind, list):
        kind = "|".join(str(k) for k in kind)
    if kind == "array" and isinstance(spec.get("items"), dict) and spec["items"].get("type"):
        kind = f"{spec['items']['type']}[]"
    text = f"{name}: {kind or 'any'}"
    enum = spec.get("enum")
    if isinstance(enum, list) and enum:
        shown = "|".join(str(v) for v in enum[:_ENUM_SHOWN])
        text += f" ({shown}{'|…' if len(enum) > _ENUM_SHOWN else ''})"
    return text + (", required" if required else "")


def params_line(tool: MCPTool) -> str:
    """The tool's parameters on one line: name, type, enum values, required."""
    schema = tool.inputSchema
    required = set(schema.get("required") or ())
    props = schema.get("properties") or {}
    return "; ".join(_param(n, s, n in required) for n, s in props.items()) or "none"


def match(tool: MCPTool) -> dict[str, Any]:
    """A search hit: enough to choose it, not yet to call it."""
    return {
        "name": tool.name,
        "summary": _summary(tool.description),
        "params": params_line(tool),
        "call_with": call_with(tool.name),
    }


def run_search(
    arguments: Any,
    tools: list[MCPTool],
    listed: Any,
) -> dict[str, Any]:
    """Answer a :data:`TOOL_SEARCH_TOOLS` call over the *tools* this credential sees."""
    arguments = arguments if isinstance(arguments, dict) else {}
    names = arguments.get("tools")
    if isinstance(names, list) and names:
        by_name = {t.name: t for t in tools}
        wanted = [n for n in names if isinstance(n, str)][:SEARCH_MAX]
        found = [{**listed(by_name[n]), "call_with": call_with(n)} for n in wanted if n in by_name]
        missing = [n for n in wanted if n not in by_name]
        result: dict[str, Any] = {"tools": found}
        if missing:
            result["unknown"] = missing
            result["hint"] = "Not tools this connection has; search for them by what they do."
        return result
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        return {"error": "Give `query` (what you want to do) or `tools` (names to describe)."}
    limit = arguments.get("limit", SEARCH_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool):
        limit = SEARCH_LIMIT
    limit = max(1, min(SEARCH_MAX, limit))
    hits = search(query, tools, limit)
    if not hits:
        return {
            "matches": [],
            "hint": "Nothing matched; try other words for what you want to do.",
        }
    return {"matches": [match(t) for t in hits]}
