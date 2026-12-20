"""MCP 2026-07-28: requests that carry their own version, with no handshake.

A modern request names its protocol version and the client's capabilities in
``params._meta`` on every call, and repeats the method (and a tool's name) in
headers so a proxy can route without reading the body. The same endpoint keeps
serving the ``initialize`` era: a request is modern exactly when its
``_meta`` names a version, and nothing else about the connection decides.

Claude asks ``server/discover`` first and falls back to ``initialize`` unless
the answer lists 2026-07-28, so discovery must stay cheap and never wait on a
tool lane.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Mapping
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..selora_auth import SeloraAuthContext

MODERN_VERSIONS: tuple[str, ...] = ("2026-07-28",)
# What ``initialize`` answers; listed so a client sees every era it may use.
LEGACY_VERSION = "2025-03-26"

META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

HEADER_MISMATCH = -32020
UNSUPPORTED_PROTOCOL_VERSION = -32022
INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601

# Tool access depends on the credential and Frigate comes and goes, so a
# client may reuse a listing only briefly and only for itself.
_LIST_TTL_MS = 5 * 60 * 1000
_CACHE_SCOPE = "private"

# Methods whose ``Mcp-Name`` header mirrors ``params.name`` (or ``uri``).
_NAMED_METHODS = {"tools/call": "name", "resources/read": "uri", "prompts/get": "name"}


class ProtocolError(Exception):
    """A request the modern era refuses before any method runs."""

    def __init__(
        self,
        code: int,
        message: str,
        *,
        status: HTTPStatus = HTTPStatus.BAD_REQUEST,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.data = data

    def error(self) -> dict[str, Any]:
        """The JSON-RPC ``error`` member."""
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


def request_meta(params: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """``params._meta`` when the request is modern, else None."""
    meta = (params or {}).get("_meta")
    if isinstance(meta, Mapping) and META_PROTOCOL_VERSION in meta:
        return meta
    return None


def client_capabilities(params: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """The capabilities this request declares; empty for a legacy request."""
    meta = request_meta(params)
    caps = meta.get(META_CLIENT_CAPABILITIES) if meta is not None else None
    return caps if isinstance(caps, Mapping) else {}


def _header_value(raw: str) -> str:
    """A header value, decoding the spec's ``=?base64?…?=`` form for non-ASCII."""
    if raw.startswith("=?base64?") and raw.endswith("?="):
        try:
            return base64.b64decode(raw[9:-2], validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as err:
            raise ProtocolError(HEADER_MISMATCH, "Header mismatch: invalid base64 value") from err
    return raw


def _require_header(headers: Mapping[str, str], name: str, expected: str) -> None:
    raw = headers.get(name)
    if raw is None:
        raise ProtocolError(HEADER_MISMATCH, f"Header mismatch: {name} header is required")
    value = _header_value(raw)
    if value != expected:
        raise ProtocolError(
            HEADER_MISMATCH,
            f"Header mismatch: {name} header value {value!r} does not match body value "
            f"{expected!r}",
        )


def check_request(
    meta: Mapping[str, Any],
    method: str,
    params: Mapping[str, Any],
    headers: Mapping[str, str],
) -> str:
    """Refuse a modern request the spec says to reject; return its version."""
    version = meta.get(META_PROTOCOL_VERSION)
    if not isinstance(version, str) or version not in MODERN_VERSIONS:
        raise ProtocolError(
            UNSUPPORTED_PROTOCOL_VERSION,
            f"Unsupported protocol version: {version!r}",
            data={"supported": supported_versions(), "requested": str(version)},
        )
    if not isinstance(meta.get(META_CLIENT_CAPABILITIES), Mapping):
        raise ProtocolError(
            INVALID_PARAMS, f"params._meta must carry {META_CLIENT_CAPABILITIES} as an object"
        )
    _require_header(headers, "MCP-Protocol-Version", version)
    _require_header(headers, "Mcp-Method", method)
    if (field := _NAMED_METHODS.get(method)) is not None:
        name = params.get(field)
        if not isinstance(name, str):
            raise ProtocolError(INVALID_PARAMS, f"params.{field} must be a string")
        _require_header(headers, "Mcp-Name", name)
    return version


def supported_versions() -> list[str]:
    """Every version this endpoint speaks, newest first."""
    return [*MODERN_VERSIONS, LEGACY_VERSION]


async def dispatch(
    hass: HomeAssistant,
    method: str,
    params: dict[str, Any],
    auth_ctx: SeloraAuthContext,
    *,
    user_agent: str,
    deadline: asyncio.Timeout | None,
    compact: bool = False,
) -> dict[str, Any]:
    """Answer one modern request; every result says it is complete."""
    from . import dispatch as legacy  # noqa: PLC0415
    from .confirmations import call_tool, declares_forms  # noqa: PLC0415

    meta = request_meta(params) or {}
    client_info = meta.get(META_CLIENT_INFO)
    if isinstance(client_info, Mapping):
        legacy.note_client(hass, auth_ctx, user_agent, client_info.get("name"))

    if method == "server/discover":
        result: dict[str, Any] = {
            "supportedVersions": supported_versions(),
            "capabilities": {"tools": {}},
            "ttlMs": _LIST_TTL_MS,
            "cacheScope": _CACHE_SCOPE,
        }
    elif method == "tools/call" and declares_forms(client_capabilities(params)):
        result = await call_tool(hass, params, auth_ctx, user_agent=user_agent, deadline=deadline)
    elif method in ("tools/list", "tools/call"):
        result = await legacy._jsonrpc_dispatch(  # noqa: SLF001
            hass,
            method,
            params,
            auth_ctx,
            user_agent=user_agent,
            deadline=deadline,
            compact=compact,
        )
        if method == "tools/list":
            result = {**result, "ttlMs": _LIST_TTL_MS, "cacheScope": _CACHE_SCOPE}
    else:
        raise ProtocolError(
            METHOD_NOT_FOUND, f"Method not found: {method}", status=HTTPStatus.NOT_FOUND
        )
    return {
        "resultType": "complete",
        **result,
        "_meta": {META_SERVER_INFO: await legacy.server_info(hass)},
    }
