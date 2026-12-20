"""Asking the person, not the model, before a risky MCP tool call runs.

Every risky tool first answers ``requires_confirmation`` and changes nothing;
called again with ``confirmed=true`` it runs. That flag is only the model's
word that it asked. An app on MCP 2026-07-28 that declares form elicitation
can show the person a form instead, so for those apps the model's
``confirmed`` is dropped and only the person's answer runs the call:

1. the call runs without ``confirmed``; a ``requires_confirmation`` answer
   becomes an ``input_required`` result carrying a form and a signed
   ``requestState``;
2. the app retries the same call with the person's answer. A ticked accept
   runs it with ``confirmed=true`` and the token the preview gave (a
   fingerprint, confirm token, registry id or content hash), so what runs is
   what the person was shown; anything else runs nothing.

The state is HMAC-signed with a key that lives only in memory, bound to the
credential, the tool and its exact arguments, short-lived, and spent on first
use, so an app cannot forge, move or replay an approval. Apps without forms
keep the two-call ``confirmed=true`` contract unchanged.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import TYPE_CHECKING, Any

from ..helpers import canonical_json
from .modern import INVALID_PARAMS, ProtocolError

if TYPE_CHECKING:
    import asyncio

    from homeassistant.core import HomeAssistant

    from ..selora_auth import SeloraAuthContext

INPUT_KEY = "selora_confirm"
CONFIRM_FIELD = "confirm"
# Claude accepts an answer for up to about four minutes; leave room past it.
STATE_TTL_SECONDS = 10 * 60
# What a preview hands back for the confirmed call to prove it is the same one.
# Tool parameter -> where the preview gives it.
CARRIED: dict[str, tuple[str, ...]] = {
    "fingerprint": ("fingerprint",),
    "confirm_token": ("confirm_token",),
    "registry_id": ("registry_id",),
    "content_hash": ("content_hash",),
    "replaces_hash": ("replaces", "file_hash"),
}
CARRIED_TOKENS = frozenset(path[0] for path in CARRIED.values() if len(path) == 1)
# Preview fields that are flags or repeat another field for the model.
_NOT_SHOWN = frozenset(
    {
        "requires_confirmation",
        "errors",
        "valid",
        "changed",
        "preview",
        "written",
        "confirm_token_mismatch",
        "diff_truncated",
    }
)
# A preview's field shown whole, line by line, after the others: a file edit's
# diff is what the person agrees to. The arguments it was made from are not
# repeated beside it.
_BLOCK = "diff"
_SHOWN_BY_BLOCK = frozenset({"content"})
_TOO_LONG = (
    "This change is too long to show the person whole, and they would be agreeing "
    "to what they cannot see, so it was not offered. Nothing was changed. Make it in "
    "smaller edits: one key, or part of a long list, at a time."
)
# Prose a preview writes for the model: what the action does, then how to
# confirm it. The person reads the first part.
_PROSE = ("hint", "reason", "note")
_FOR_THE_MODEL = re.compile(
    r"confirmed=true|confirm_token|call again|\b(?:ask|tell) the user\b", re.IGNORECASE
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_ITEMS_SHOWN = 40
_VALUE_LIMIT = 600
# Claude shows messages up to 4,000 characters.
_MESSAGE_LIMIT = 3800
_DATA_KEY = "selora_ai_mcp_confirmations"


class StateError(ProtocolError):
    """A ``requestState`` that is not one this server issued for this call."""

    def __init__(self, message: str) -> None:
        super().__init__(INVALID_PARAMS, message)


def declares_forms(capabilities: Mapping[str, Any]) -> bool:
    """Whether the request's client can show a form (a bare ``{}`` means forms)."""
    elicitation = capabilities.get("elicitation")
    if not isinstance(elicitation, Mapping):
        return False
    return not elicitation or "form" in elicitation


class _Keyring:
    """The signing key and the spent states, for this run of Home Assistant."""

    def __init__(self) -> None:
        self.key = secrets.token_bytes(32)
        self.spent: dict[str, float] = {}

    def spend(self, nonce: str, expires: float) -> bool:
        now = time.time()
        for old in [n for n, exp in self.spent.items() if exp < now]:
            del self.spent[old]
        if nonce in self.spent:
            return False
        self.spent[nonce] = expires
        return True


def _keyring(hass: HomeAssistant) -> _Keyring:
    keyring = hass.data.get(_DATA_KEY)
    if not isinstance(keyring, _Keyring):
        keyring = hass.data[_DATA_KEY] = _Keyring()
    return keyring


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _digest(arguments: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(dict(arguments)).encode()).hexdigest()


def _shown(preview: Mapping[str, Any]) -> str:
    """Digest of what the person is shown; tokens a preview mints afresh each
    time (a Frigate plan id) are left out, and the confirmed call carries the
    one from the preview that was shown."""
    return _digest({k: v for k, v in preview.items() if k not in CARRIED_TOKENS})


def _seal(hass: HomeAssistant, payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    mac = hmac.new(_keyring(hass).key, body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def _open(
    hass: HomeAssistant, state: object, credential: str, tool: str, args: Mapping[str, Any]
) -> tuple[dict[str, Any], str, bool] | None:
    """A valid state's carried tokens and the digest of the preview it showed.

    None when the state merely expired or was spent.

    A state that fails its signature or names another call raises: that is a
    client sending something this server never issued for this call.
    """
    if not isinstance(state, str) or "." not in state:
        raise StateError("requestState is not one this server issued")
    body, mac = state.rsplit(".", 1)
    expected = hmac.new(_keyring(hass).key, body.encode(), hashlib.sha256).digest()
    try:
        valid = hmac.compare_digest(expected, _unb64(mac))
        payload = json.loads(_unb64(body)) if valid else None
    except (binascii.Error, ValueError) as err:
        raise StateError("requestState is not one this server issued") from err
    if not isinstance(payload, dict):
        # Also what a restart does to an outstanding state: the key is new.
        raise StateError("requestState failed verification")
    if (payload.get("k"), payload.get("t"), payload.get("a")) != (credential, tool, _digest(args)):
        raise StateError("requestState belongs to a different call")
    expires = float(payload.get("e", 0))
    if expires < time.time() or not _keyring(hass).spend(str(payload.get("n")), expires):
        return None
    carried = payload.get("c")
    return (
        (carried if isinstance(carried, dict) else {}),
        str(payload.get("p")),
        payload.get("m") == "phone",
    )


def _for_the_person(text: str) -> str:
    """A preview's prose without the sentences telling the model how to confirm."""
    kept = [s for s in _SENTENCE_END.split(text.strip()) if not _FOR_THE_MODEL.search(s)]
    return " ".join(kept)


def _value(value: Any) -> str:
    """A field for the form; a long list says how many it leaves out."""
    if isinstance(value, list):
        items: list[str] = []
        for item in value[:_ITEMS_SHOWN]:
            shown = _value(item)
            if sum(len(i) + 2 for i in items) + len(shown) > _VALUE_LIMIT - 40:
                break
            items.append(shown)
        more = len(value) - len(items)
        # Said after any cut, so the count of what is left out always shows.
        return ", ".join(items) + (f", and {more} more ({len(value)} in all)" if more else "")
    if isinstance(value, Mapping):
        text = ", ".join(f"{k}: {_value(v)}" for k, v in value.items() if v not in (None, ""))
    else:
        text = str(value)
    if len(text) > _VALUE_LIMIT:
        text = text[: _VALUE_LIMIT - 1] + "…"
    return text


def _message(
    title: str, arguments: Mapping[str, Any], preview: Mapping[str, Any], *, phone: bool = False
) -> str:
    """What the person reads: the action, what it does, what was asked and found.

    Nothing is dropped unsaid: a list too long to show says how many it leaves
    out, and a message over Claude's limit says how many details it cut.
    """
    return _render(title, arguments, preview, phone=phone)[0]


def _too_long_to_agree(
    title: str, arguments: Mapping[str, Any], preview: Mapping[str, Any]
) -> bool:
    """True when the preview's diff can't be shown whole, by the tool or the form.

    A cut list of details still says what the action is; a cut diff leaves out
    part of the very change the person would be agreeing to.
    """
    if not isinstance(preview.get(_BLOCK), str):
        return False
    return (
        preview.get("diff_truncated") is True or _render(title, arguments, preview, phone=True)[1]
    )


def _render(
    title: str, arguments: Mapping[str, Any], preview: Mapping[str, Any], *, phone: bool
) -> tuple[str, bool]:
    """The form's text, and whether the diff had to be cut to fit it."""
    lines = (
        [
            f"{title} — approve it on your phone first.",
            "",
            "A notification went to the Home Assistant app. Allow it there (or in the "
            "Selora AI panel), then continue here.",
            "",
        ]
        if phone
        else [f"{title} — allow this?", ""]
    )
    for key in _PROSE:
        if isinstance(text := preview.get(key), str) and (said := _for_the_person(text)):
            lines.append(said)
    lines.append("")
    block = preview.get(_BLOCK)
    block = block if isinstance(block, str) and block.strip() else None
    shown: set[str] = {_BLOCK, *(_SHOWN_BY_BLOCK if block else ())}
    for source in (arguments, preview):
        for key, value in source.items():
            if (
                key in shown
                or key in _NOT_SHOWN
                or key in _PROSE
                or key in CARRIED_TOKENS
                or key == "confirmed"
                or value in (None, "", [], {})
            ):
                continue
            shown.add(key)
            lines.append(f"- {key.replace('_', ' ')}: {_value(value)}")
    block_start = len(lines) + 1
    if block:
        lines.extend(["", *block.rstrip("\n").split("\n")])
    kept: list[str] = []
    cut_block = False
    for index, line in enumerate(lines):
        if sum(len(k) + 1 for k in kept) + len(line) > _MESSAGE_LIMIT - 60:
            left = len(lines) - index
            cut_block = bool(block)
            kept.append(
                f"({left} more lines of the change not shown here.)"
                if block and index >= block_start
                else f"({left} more details not shown here.)"
            )
            break
        kept.append(line)
    return "\n".join(kept).strip(), cut_block


def _preview(result: Mapping[str, Any]) -> dict[str, Any] | None:
    """The tool's ``requires_confirmation`` answer, if that is what it gave."""
    payload = _payload(result)
    return payload if payload is not None and payload.get("requires_confirmation") is True else None


def _payload(result: Mapping[str, Any]) -> dict[str, Any] | None:
    """A tool result's single JSON text block, parsed."""
    content = result.get("content")
    if not isinstance(content, list) or len(content) != 1:
        return None
    block = content[0]
    if not isinstance(block, Mapping) or block.get("type") != "text":
        return None
    try:
        payload = json.loads(str(block.get("text", "")))
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _text_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload)}]}


def _answer(input_responses: object) -> tuple[str, bool] | None:
    """The person's action and whether they ticked the box; None if absent."""
    if not isinstance(input_responses, Mapping):
        return None
    response = input_responses.get(INPUT_KEY)
    if not isinstance(response, Mapping):
        return None
    action = response.get("action")
    if action not in ("accept", "decline", "cancel"):
        return None
    content = response.get("content")
    ticked = isinstance(content, Mapping) and content.get(CONFIRM_FIELD) is True
    return str(action), ticked


async def call_tool(
    hass: HomeAssistant,
    params: Mapping[str, Any],
    auth_ctx: SeloraAuthContext,
    *,
    user_agent: str,
    deadline: asyncio.Timeout | None,
) -> dict[str, Any]:
    """Run a ``tools/call`` from an app that shows forms; may ask the person first."""
    from . import dispatch  # noqa: PLC0415

    name = str(params.get("name", ""))
    raw = params.get("arguments")
    arguments = (
        {k: v for k, v in (raw or {}).items() if k != "confirmed"}
        if isinstance(raw, Mapping)
        else {}
    )
    credential = dispatch._credential_key(auth_ctx)  # noqa: SLF001

    async def run(args: dict[str, Any]) -> dict[str, Any]:
        return await dispatch._jsonrpc_dispatch(  # noqa: SLF001
            hass,
            "tools/call",
            {"name": name, "arguments": args},
            auth_ctx,
            user_agent=user_agent,
            deadline=deadline,
        )

    async def ask(preview: dict[str, Any]) -> dict[str, Any]:
        """A form about *preview*: tick to allow, or approve on the phone first."""
        from .annotations import tool_annotations  # noqa: PLC0415

        title = str(tool_annotations(name).get("title") or name)
        if _too_long_to_agree(title, arguments, preview):
            return _text_result({"error": _TOO_LONG})
        held = await _phone_gate(hass, dispatch, auth_ctx, user_agent, name, arguments)
        if held is None:
            return _ask(hass, dispatch, credential, name, arguments, preview)
        if held.get("requires_phone_approval") is True:
            return _ask(hass, dispatch, credential, name, arguments, preview, phone=True)
        return _text_result(held)  # refused on the phone, or asked too often

    answer = _answer(params.get("inputResponses"))
    if answer is not None and "requestState" in params:
        opened = _open(hass, params.get("requestState"), credential, name, arguments)
        if opened is not None:
            carried, shown, phone = opened
            action, ticked = answer
            # A phone approval is the approval; the form only says to go on.
            if action == "accept" and (ticked or phone):
                # Previewed again: the person allowed what they were shown, and
                # a tool without a token of its own would otherwise act on what
                # is there now (a device that gained entities meanwhile).
                current = await run(arguments)
                if (preview := _preview(current)) is None:
                    # It no longer needs confirming (the owner turned approvals
                    # off): this call from this app would have run it anyway.
                    return current
                if _shown(preview) != shown:
                    return await ask(preview)
                result = await run({**arguments, **carried, "confirmed": True})
                payload = _payload(result) or {}
                if payload.get("requires_phone_approval") is True:
                    # Not approved on the phone yet: keep waiting for it.
                    return _ask(hass, dispatch, credential, name, arguments, preview, phone=True)
                if (changed := _preview(result)) is None:
                    return result
                return await ask(changed)
            return _text_result(
                {
                    "declined": action != "cancel",
                    "cancelled": action == "cancel",
                    "message": (
                        "The person did not allow this, so nothing was changed. Don't try "
                        "again unless they ask."
                        if action != "cancel"
                        else "The person closed the question without answering, so nothing "
                        "was changed."
                    ),
                }
            )
        # Expired or already used: ask afresh rather than act on a stale answer.

    result = await run(arguments)
    if (preview := _preview(result)) is None:
        return result
    return await ask(preview)


async def _phone_gate(
    hass: HomeAssistant,
    dispatch: Any,
    auth_ctx: SeloraAuthContext,
    user_agent: str,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any] | None:
    """The owner's phone approval this call waits on, asked now; None if not gated."""
    from ..mcp_approvals import describe, manager  # noqa: PLC0415
    from .annotations import tool_annotations  # noqa: PLC0415

    approvals = manager(hass)
    if approvals is None or not approvals.enabled:
        return None
    credential = await dispatch._caller_credential(hass, auth_ctx, user_agent)  # noqa: SLF001
    if (category := approvals.needs_approval(credential, name, arguments)) is None:
        return None
    title = str(tool_annotations(name).get("title") or name)
    return await approvals.async_ask(credential, category, describe(title, arguments))


def _ask(
    hass: HomeAssistant,
    dispatch: Any,
    credential: str,
    name: str,
    arguments: dict[str, Any],
    preview: dict[str, Any],
    *,
    phone: bool = False,
) -> dict[str, Any]:
    """An ``input_required`` result asking the person about *preview*.

    With *phone*, the owner approves on their phone and the form only lets the
    person go on once they have, or cancel; it approves nothing itself.
    """
    from .annotations import tool_annotations  # noqa: PLC0415

    tool_props = _input_properties(dispatch, name)
    carried: dict[str, Any] = {}
    for param, path in CARRIED.items():
        value: Any = preview
        for step in path:
            value = value.get(step) if isinstance(value, Mapping) else None
        if param in tool_props and isinstance(value, str | int):
            carried[param] = value
    state = _seal(
        hass,
        {
            "k": credential,
            "t": name,
            "a": _digest(arguments),
            "c": carried,
            "p": _shown(preview),
            "e": time.time() + STATE_TTL_SECONDS,
            "n": secrets.token_urlsafe(12),
            **({"m": "phone"} if phone else {}),
        },
    )
    title = str(tool_annotations(name).get("title") or name)
    return {
        "resultType": "input_required",
        "inputRequests": {
            INPUT_KEY: {
                "method": "elicitation/create",
                "params": {
                    "mode": "form",
                    "message": _message(title, arguments, preview, phone=phone),
                    "requestedSchema": {"type": "object", "properties": {}}
                    if phone
                    else {
                        "type": "object",
                        "properties": {
                            CONFIRM_FIELD: {
                                "type": "boolean",
                                "title": "Yes, allow this",
                                "description": "Tick to let the assistant do this.",
                                "default": False,
                            }
                        },
                    },
                },
            }
        },
        "requestState": state,
    }


def _input_properties(dispatch: Any, name: str) -> Mapping[str, Any]:
    for tool in dispatch._TOOL_DEFINITIONS:  # noqa: SLF001
        if tool.name == name:
            props = tool.inputSchema.get("properties")
            return props if isinstance(props, Mapping) else {}
    return {}
