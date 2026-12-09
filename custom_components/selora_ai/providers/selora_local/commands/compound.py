"""Selora AI Local — one sentence holding several commands.

Every command override reads the whole sentence and answers for the one
domain it knows, so "close the office blinds and turn on the office fan"
used to come back from the fan override alone: the fan turned on, the blinds
stayed open, and the reply said it was done. A sentence of several commands
is either answered clause by clause, every clause by an override, or handed
whole to the model. Never one clause of it.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import re
from typing import Any

# A clause opens with what it does. Anything else after "and" ("turn on the
# kitchen and living room lights") continues the clause before it.
_ACTION_VERB = (
    r"(?:turn|switch|open|close|shut|set|dim|brighten|lock|unlock|start|stop|"
    r"pause|play|resume|raise|lower|activate|deactivate|put|make|increase|"
    r"decrease|mute|unmute|run|arm|disarm|enable|disable|toggle|add)"
)
_CLAUSE_SPLIT_RE = re.compile(r"\s*,?\s*\b(?:and\s+then|and|then)\b\s*|\s*[;,]\s*", re.IGNORECASE)
_CLAUSE_START_RE = re.compile(rf"^(?:please\s+)?(?:also\s+)?{_ACTION_VERB}\b", re.IGNORECASE)
# "... then dim it to 50%": the later clause is about the earlier one's
# target, which only the whole sentence knows (the light resolver reads
# such sequences itself).
_PRONOUN_CLAUSE_RE = re.compile(
    r"^(?:please\s+)?(?:also\s+)?\w+(?:\s+(?:on|off|up|down))?\s+"
    r"(?:it|them|that|this|those|these)\b",
    re.IGNORECASE,
)


def split_command_clauses(message: str) -> list[str]:
    """The commands of a sentence holding two or more, else ``[]``."""
    parts = [p.strip(" .!?") for p in _CLAUSE_SPLIT_RE.split(message or "")]
    parts = [p for p in parts if p]
    if len(parts) < 2:
        return []
    if not all(_CLAUSE_START_RE.match(p) for p in parts):
        return []
    if any(_PRONOUN_CLAUSE_RE.match(p) for p in parts[1:]):
        return []
    return parts


class _CommandsCompoundMixin:
    """Selora AI Local — run a multi-command sentence clause by clause (mixed into ``SeloraLocalProvider``)."""

    def _command_overrides(self) -> tuple[Callable[[], str | None], ...]:
        """The overrides that turn a sentence into service calls, in dispatch order."""
        return (
            self._maybe_todo_command_envelope,
            self._maybe_light_envelope,
            self._maybe_command_envelope,
            self._maybe_fan_envelope,
            self._maybe_vacuum_envelope,
            self._maybe_scene_envelope,
            self._maybe_input_boolean_envelope,
            self._maybe_cover_envelope,
            self._maybe_conditional_climate_envelope,
            self._maybe_climate_envelope,
        )

    def _compound_command_clauses(self) -> list[str]:
        """This turn's commands when its sentence holds several, else ``[]``.

        Only for a command turn: an automation's sentence ("when I leave,
        lock the door and turn off the lights") is one request, read whole by
        the automation overrides and the model.
        """
        if self._current_chat_kind() in ("chat_automation", "chat_answer", "chat_utilities"):
            return []
        return split_command_clauses(self._current_user_message())

    def _compound_command_envelope(self, clauses: list[str]) -> str | None:
        """One command envelope with every clause's calls, or ``None`` when any clause has no override.

        Each clause goes through the command overrides as if it had been the
        whole sentence. A clause none of them answers with calls (a lock, a
        clarification, a pronoun) leaves the sentence to the model.
        """
        kind = self._current_chat_kind()
        calls: list[dict[str, Any]] = []
        replies: list[str] = []
        for clause in clauses:
            message_token = self._user_message_raw.set(clause)
            kind_token = self._chat_kind.set(kind)
            try:
                envelope = next(
                    (out for fn in self._command_overrides() if (out := fn()) is not None),
                    None,
                )
            finally:
                self._chat_kind.reset(kind_token)
                self._user_message_raw.reset(message_token)
            if envelope is None:
                return None
            try:
                data = json.loads(envelope)
            except json.JSONDecodeError:
                return None
            clause_calls = data.get("calls") if isinstance(data, dict) else None
            if data.get("intent") != "command" or not isinstance(clause_calls, list):
                return None
            if not clause_calls:
                return None
            calls.extend(clause_calls)
            reply = str(data.get("response") or "").strip()
            if reply:
                replies.append(reply)
        return json.dumps({"intent": "command", "response": " ".join(replies), "calls": calls})
