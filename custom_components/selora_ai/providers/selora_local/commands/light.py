"""Selora AI Local — deterministic light command handlers."""

from __future__ import annotations

import json
import re
from typing import Any

# A plural light command and nothing else: a verb, "all"/"the"/"my", the
# lights, "please". Anything more (a place, a negation, a name) is not a
# request the speaker's room settles.
_BARE_PLURAL_LIGHTS_RE = re.compile(
    r"^(?:please\s+)?(?:(?:turn|switch|shut|power)\s+(?:on|off)\s+)?"
    r"(?:all\s+(?:of\s+)?)?(?:the\s+|my\s+)?(?:lights|lamps)"
    r"(?:\s+(?:on|off))?(?:,?\s+please)?\s*[.!]?\s*$"
)

_WORD_RE = re.compile(r"[^\W_]+")
_LIGHT_NOUNS = frozenset({"light", "lights", "lamp", "lamps"})
# A device of another domain, which a light-only envelope would drop.
_OTHER_DEVICE_RE = re.compile(
    r"\b(curtain|curtains|cover|covers|blind|blinds|shade|shades|"
    r"drape|drapes|garage|door|fan|fans|speed|volume|media|music|"
    r"song|track|playlist|thermostat|temperature|temp|heat|cool|"
    r"climate|valve|valves|sprinkler|sprinklers|vacuum|lock|locks)\b"
)
_JOINING_WORDS = frozenset({"and", "plus", "also", "well"})
# Words that may come just before the end of a light's name the sentence
# says: an article, a verb, a filler. Any other word qualifies the name
# ("the porch ceiling light" is not "Kitchen Ceiling Light"), so the ending
# names nothing unless that word is the light's own or a place said.
_ENDING_LEAD_WORDS = frozenset(
    {
        "the", "my", "our", "a", "an", "this", "that", "your",
        "turn", "switch", "shut", "power", "toggle", "activate", "deactivate",
        "set", "dim", "brighten", "make", "change", "put", "light", "up",
        "on", "off", "to", "of", "for", "in", "at",
        "please", "and", "also", "then", "plus", "all", "both", "just", "only",
    }
)  # fmt: skip
_EXCLUSION_RE = re.compile(
    r"\b(?:except|excluding|but\s+not|other\s+than|apart\s+from|besides|"
    r"don'?t|do\s+not|never)\b"
)


class _CommandsLightMixin:
    """Selora AI Local — deterministic light command handlers (mixed into ``SeloraLocalProvider``)."""

    def _light_scope_targets(self, msg: str, lights: list[Any]) -> list[str]:
        """Return the light entity_ids whose area/floor is named in ``msg``."""
        area_ids = self._area_ids_for_named_scope(msg)
        if not area_ids or not self._hass:
            return []
        try:
            from homeassistant.helpers import device_registry as dr
            from homeassistant.helpers import entity_registry as er
        except Exception:  # noqa: BLE001 — registries are best-effort here
            return []
        ent_reg = er.async_get(self._hass)
        dev_reg = dr.async_get(self._hass)
        result: list[str] = []
        for state in lights:
            entry = ent_reg.async_get(state.entity_id)
            area_id = entry.area_id if entry else None
            if not area_id and entry and entry.device_id:
                dev = dev_reg.async_get(entry.device_id)
                area_id = dev.area_id if dev else None
            if area_id and area_id in area_ids:
                result.append(state.entity_id)
        return sorted(result)

    def _speaker_area_lights(self, lights: list[Any]) -> list[str]:
        """The light entity_ids in the area of the Assist device this turn was spoken to."""
        area_name = self._current_speaker_area()
        if not area_name or not self._hass:
            return []
        from homeassistant.helpers import area_registry as ar

        area = ar.async_get(self._hass).async_get_area_by_name(area_name)
        if area is None:
            return []
        return sorted(s.entity_id for s in lights if self._entity_area_id(s.entity_id) == area.id)

    @staticmethod
    def _resolve_named_light(
        msg: str,
        lights: list[Any],
        *,
        home: list[Any] | None = None,
        place_words: frozenset[str] = frozenset(),
    ) -> tuple[str | None, bool]:
        """The one light of ``lights`` named in ``msg`` by friendly_name / slug,
        and whether ``msg`` names lights it cannot settle on one.

        A whole name wins; failing that, the light named by its last words
        (``_said_endings``). Unsettled when several share the ending said, or
        the sentence names another light of ``home`` (default ``lights``) too,
        which one target would drop. ``place_words`` are the words of the
        areas and floors ``msg`` names, which may qualify an ending.
        """
        target_eid: str | None = None
        mention = ""
        for state in lights:
            fname = str((state.attributes or {}).get("friendly_name") or "").strip()
            fl = fname.lower()
            slug_words = state.entity_id.split(".", 1)[-1].replace("_", " ")
            candidates: list[str] = []
            if len(fl) >= 5 and " " in fl and fl in msg:
                candidates.append(fl)
            if len(slug_words) >= 5 and " " in slug_words and slug_words in msg:
                candidates.append(slug_words)
            for hit in candidates:
                if len(hit) > len(mention):
                    mention = hit
                    target_eid = state.entity_id
        endings = _CommandsLightMixin._said_endings(msg, lights, place_words)
        if target_eid is None:
            longest = max((len(e) for e in endings.values()), default=0)
            best = [eid for eid, e in endings.items() if len(e) == longest]
            if not best:
                # "the blue desk lamp" names a light, just not one settled: it
                # must not read as no light named, or "in the kitchen" would
                # turn every kitchen light off.
                return None, bool(
                    _CommandsLightMixin._said_endings(msg, lights, place_words, qualified=True)
                )
            if len(best) != 1:
                return None, True
            target_eid = best[0]
            mention = " ".join(endings[target_eid])
        mentioned = f" {' '.join(_WORD_RE.findall(mention))} "
        if home is not None:
            endings = _CommandsLightMixin._said_endings(msg, home, place_words)
        for eid, ending in endings.items():
            if eid != target_eid and f" {' '.join(ending)} " not in mentioned:
                return None, True
        return target_eid, False

    @staticmethod
    def _names_more_than(msg: str, entity_id: str, lights: list[Any]) -> bool:
        """Whether ``msg`` names something besides the light ``entity_id``,
        which a command for that light alone would drop: "the desk lamp and
        the plug", "the desk lamp and the chandelier", "the desk lamp and the
        fan". Words of the light's own name do not count ("Garage Light")."""
        state = next((s for s in lights if s.entity_id == entity_id), None)
        name = str(((state.attributes or {}) if state else {}).get("friendly_name") or "")
        own = set(_WORD_RE.findall(name.lower())) | set(entity_id.split(".", 1)[-1].split("_"))
        if any(_WORD_RE.findall(part) not in ([], ["please"]) for part in msg.split(",")[1:]):
            # A list: "the desk lamp, the plug". Only "please" may follow a comma.
            return True
        rest = [w for w in _WORD_RE.findall(msg) if w not in own]
        return bool(_JOINING_WORDS.intersection(rest)) or bool(
            _OTHER_DEVICE_RE.search(" ".join(rest))
        )

    @staticmethod
    def _said_endings(
        msg: str,
        lights: list[Any],
        place_words: frozenset[str] = frozenset(),
        *,
        qualified: bool = False,
    ) -> dict[str, list[str]]:
        """Each light whose name ends in words ``msg`` says, with the longest
        such ending: "the desk lamp" is "Office Desk Lamp".

        People drop the room from a device's name. An ending is at least two
        words, not all of them "light"/"lamp", so "the light" names nothing.
        The longest names the light ("bedroom ceiling light" over "ceiling
        light"); a tie names none: "the ceiling light" with several is a
        question.

        The word said just before an ending must not qualify it with
        something else: "the porch ceiling light" does not name "Kitchen
        Ceiling Light" (``_ENDING_LEAD_WORDS``); a word of the light's own
        name or of a place said (``place_words``) may. ``qualified`` drops
        that rule, to tell a light named but qualified from none named.
        """
        said = _WORD_RE.findall(msg)
        out: dict[str, list[str]] = {}
        for state in lights:
            name = str((state.attributes or {}).get("friendly_name") or "").lower()
            words = _WORD_RE.findall(name) or state.entity_id.split(".", 1)[-1].split("_")
            allowed = _ENDING_LEAD_WORDS | place_words | set(words)
            for start in range(len(words) - 1):
                ending = words[start:]
                if set(ending) <= _LIGHT_NOUNS:
                    continue
                size = len(ending)
                if any(
                    said[i : i + size] == ending and (qualified or i == 0 or said[i - 1] in allowed)
                    for i in range(len(said) - size + 1)
                ):
                    out[state.entity_id] = ending
                    break
        return out

    @staticmethod
    def _light_brightness_pct(msg: str) -> int | None:
        """Recover a 0-100 brightness target from a light command turn."""
        if re.search(r"\b(max|maximum|maximal|highest|brightest|full|fully)\b", msg):
            return 100
        if re.search(r"\b(min|minimum|minimal|lowest|dimmest)\b", msg):
            return 1
        m = re.search(r"(\d{1,3})\s*(?:percent|pct|%)", msg)
        if m is not None:
            val = int(m.group(1))
            if 0 <= val <= 100:
                return val
        return None

    @staticmethod
    def _detect_light_rgb(msg: str) -> list[int] | None:
        """Map a colour word in ``msg`` to its RGB triple via HA's colour util."""
        color_words = (
            "red",
            "green",
            "blue",
            "white",
            "yellow",
            "orange",
            "purple",
            "pink",
            "magenta",
            "cyan",
            "lime",
            "teal",
            "indigo",
            "violet",
            "brown",
            "gold",
            "turquoise",
            "maroon",
            "navy",
            "olive",
        )
        for word in color_words:
            if re.search(rf"\b{word}\b", msg):
                try:
                    from homeassistant.util import color as color_util

                    rgb = color_util.color_name_to_rgb(word)
                    return [int(rgb[0]), int(rgb[1]), int(rgb[2])]
                except Exception:  # noqa: BLE001 — colour util is best-effort
                    return None
        return None

    def _colocated_light_for_entity(self, entity_id: str, lights: list[Any]) -> str | None:
        """Resolve the single light co-located with a mis-targeted entity."""
        area_id = self._entity_area_id(entity_id)
        if area_id:
            same_area = [
                s.entity_id for s in lights if self._entity_area_id(s.entity_id) == area_id
            ]
            if len(same_area) == 1:
                return same_area[0]
            if len(same_area) > 1:
                return None
        base = entity_id.split(".", 1)[-1]
        tokens = [t for t in base.split("_") if len(t) >= 4]
        if not tokens:
            return None
        matched: list[str] = []
        for s in lights:
            slug_tokens = set(s.entity_id.split(".", 1)[-1].split("_"))
            if any(t in slug_tokens for t in tokens):
                matched.append(s.entity_id)
        if len(matched) == 1:
            return matched[0]
        return None

    def _repoint_colocated_light_brightness(self, slim_calls: list[Any], msg: str) -> str | None:
        """Re-point a mis-targeted brightness/colour command onto a light."""
        pct = self._light_brightness_pct(msg)
        rgb = self._detect_light_rgb(msg)
        if pct is None and rgb is None:
            return None
        # Bail when the user explicitly named a non-light controllable domain so a genuine cover-position / fan-speed / volume percentage request is never hijacked onto a co-located light.
        if _OTHER_DEVICE_RE.search(msg):
            return None
        lights = self._command_domain_states("light")
        if not lights:
            return None
        for c in slim_calls:
            if not isinstance(c, dict):
                continue
            eid = c.get("e")
            if not isinstance(eid, str) or "." not in eid:
                continue
            if eid.split(".", 1)[0] == "light":
                # The LoRA already targeted a light — defer to the normal path.
                return None
            target = self._colocated_light_for_entity(eid, lights)
            if target is None:
                continue
            if rgb is not None:
                data: dict[str, Any] = {"rgb_color": rgb}
                if pct is not None:
                    data["brightness_pct"] = pct
                resp = "Set the light colour."
            else:
                data = {"brightness_pct": pct}
                resp = f"Set brightness to {pct}%."
            return json.dumps(
                {
                    "intent": "command",
                    "response": resp,
                    "calls": [
                        {
                            "service": "light.turn_on",
                            "target": {"entity_id": target},
                            "data": data,
                        }
                    ],
                }
            )
        return None

    def _maybe_light_envelope(self) -> str | None:
        """Deterministically build a ``light`` command envelope when the current turn is a ``chat_command`` carrying a light signal."""
        # Use the race-robust ``_current_chat_kind`` / ``_current_user_message`` accessors (ContextVar with an instance-attribute fallback) rather than the bare ContextVars: the post-stream conversion pass frequently runs in a context that never saw ``set_chat_context`` (the documented propagation race), so reading ``self._chat_kind.get()`` / ``self._user_message_raw.get()`` directly returns ``None`` / "" and silently skips this override — exactly the failure that let the LoRA's mis-targeted bedroom brightness (``cover.bedroom``) and its single-light scoping of "activate all first floor lights" sail through.
        if self._current_chat_kind() != "chat_command":
            return None
        raw = self._current_user_message() or ""
        msg = raw.lower().strip()
        return self._resolve_light_command(msg, require_light_word=True)

    def _resolve_light_command(self, msg: str, *, require_light_word: bool) -> str | None:
        """Resolve a light command turn to a corrected command envelope, or ``None`` when the turn names no resolvable light scope / verb."""
        if not msg:
            return None
        # Light signal gate: a light/lamp noun or a brightness/dim verb.
        has_light_word = bool(
            re.search(
                r"\b(lights?|lamps?|lighting|brightness|dim|brighten|brighter|dimmer)\b",
                msg,
            )
        )
        if not has_light_word:
            if require_light_word:
                return None
            # No explicit light noun: only treat as a light command when a brightness / colour signal is present AND no other controllable domain is named, so a cover/fan/media/climate percentage request is never re-pointed at a co-located light.
            if self._light_brightness_pct(msg) is None and self._detect_light_rgb(msg) is None:
                return None
            if re.search(
                r"\b(curtain|curtains|cover|blind|blinds|shade|shades|drape|drapes|"
                r"garage|door|fan|speed|volume|media|music|song|track|playlist|"
                r"thermostat|temperature|temp|heat|cool|climate|valve|vacuum|lock)\b",
                msg,
            ):
                return None
        lights = self._command_domain_states("light")
        if not lights:
            return None
        # Resolve the target set: a named area/floor scope vs a single named light.
        parts = [p.strip() for p in re.split(r"\bthen\b", msg) if p.strip()]
        if len(parts) > 1:
            merged: list[dict[str, Any]] = []
            responses: list[str] = []
            for part in parts:
                clause = self._light_clause_calls(part, lights)
                if clause is None:
                    # Running the other clauses would drop this one unsaid.
                    return None
                clause_calls, clause_resp = clause
                merged.extend(clause_calls)
                responses.append(clause_resp)
            if len(merged) >= 2 and len(responses) >= 2:
                return json.dumps(
                    {
                        "intent": "command",
                        "response": " ".join(responses),
                        "calls": merged,
                    }
                )
        # Single (non-compound) clause — the common case.
        clause = self._light_clause_calls(msg, lights)
        if clause is None:
            return None
        calls, resp = clause
        return json.dumps({"intent": "command", "response": resp, "calls": calls})

    def _light_clause_calls(
        self, msg: str, lights: list[Any]
    ) -> tuple[list[dict[str, Any]], str] | None:
        """Resolve one light clause (scope + verb + parametric data) to a ``(calls, response)`` pair, or ``None`` when the clause names no resolvable light scope or carries no recognisable verb."""
        if _EXCLUSION_RE.search(msg):
            # "all the lights except the desk lamp", "don't turn on the lamp":
            # the light named is the one NOT to change.
            return None
        scope_targets = self._light_scope_targets(msg, lights)
        collective_or_plural = bool(re.search(r"\b(all|every|each|both)\b", msg)) or bool(
            re.search(r"\b(lights|lamps)\b", msg)
        )
        place_words = self._named_place_words(msg)
        specific, unsettled = self._resolve_named_light(msg, lights, place_words=place_words)
        # A place named may hold no light at all ("the desk lamp in the
        # kitchen"), so it is the place, not its lights, that is checked.
        if not collective_or_plural and (scope_targets or self._area_ids_for_named_scope(msg)):
            # The place narrows the name: "the ceiling light in the office".
            local, local_unsettled = self._resolve_named_light(
                msg,
                [s for s in lights if s.entity_id in scope_targets],
                home=lights,
                place_words=place_words,
            )
            if local is not None and not local_unsettled:
                specific, unsettled = local, False
            elif specific is not None or unsettled:
                # A light the place does not hold: "the desk lamp in the kitchen".
                return None
        if unsettled and not (scope_targets and collective_or_plural):
            return None
        if scope_targets and collective_or_plural:
            targets = scope_targets
        elif specific is not None:
            if self._names_more_than(msg, specific, lights):
                return None
            targets = [specific]
        elif scope_targets:
            targets = scope_targets
        elif _BARE_PLURAL_LIGHTS_RE.match(msg) and (
            speaker_targets := self._speaker_area_lights(lights)
        ):
            # "Turn off the lights" said to the office speaker is every light
            # in the office. Only a sentence that says nothing else: "turn
            # off the light" with three there is a question for the model,
            # and so is a place the registry does not know ("the lights
            # outside") or a negation ("don't turn off the lights").
            targets = speaker_targets
        else:
            return None
        # Determine the action.
        rgb = self._detect_light_rgb(msg)
        pct = self._light_brightness_pct(msg)
        # On/off detection avoids the "on"/"off" prepositions inside phrases like "the lights on the first floor": a bare directional word only counts at the END of the message ("first floor lights on", "lights off please"); the mid-sentence forms must be an explicit verb ("turn on", "activate").
        off = bool(
            re.search(r"\b(turn\s+off|switch\s+off|shut\s+off|power\s+off|deactivate)\b", msg)
        ) or bool(re.search(r"\boff\b(?:,?\s+please)?\s*[.!]?\s*$", msg))
        on = bool(re.search(r"\b(turn\s+on|switch\s+on|power\s+on|activate)\b", msg)) or bool(
            re.search(r"\bon\b(?:,?\s+please)?\s*[.!]?\s*$", msg)
        )
        data: dict[str, Any] | None
        if rgb is not None:
            service = "light.turn_on"
            data = {"rgb_color": rgb}
            if pct is not None:
                data["brightness_pct"] = pct
            resp = "Set the light colour."
        elif pct is not None:
            service = "light.turn_on"
            data = {"brightness_pct": pct}
            resp = f"Set brightness to {pct}%."
        elif off and not on:
            service = "light.turn_off"
            data = None
            resp = "Turned off the lights." if len(targets) > 1 else "Turned off the light."
        elif on:
            service = "light.turn_on"
            data = None
            resp = "Turned on the lights." if len(targets) > 1 else "Turned on the light."
        else:
            return None
        # The policy's per-call cap, so each fanned-out call passes it. Read
        # here rather than at import: the policy module imports the providers.
        from ....llm_client.command_policy import _MAX_TARGET_ENTITIES  # noqa: PLC0415

        chunk_size = _MAX_TARGET_ENTITIES
        calls: list[dict[str, Any]] = []
        for i in range(0, len(targets), chunk_size):
            chunk = targets[i : i + chunk_size]
            entity_ref: str | list[str] = chunk[0] if len(chunk) == 1 else list(chunk)
            call: dict[str, Any] = {
                "service": service,
                "target": {"entity_id": entity_ref},
            }
            if data:
                call["data"] = dict(data)
            calls.append(call)
        return calls, resp
