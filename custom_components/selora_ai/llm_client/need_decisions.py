"""Which kinds of device a chat request needs, asked of the gateway's decisions.

On a home past the cloud entity cap, ``intent._pinned_needs`` keeps the
devices a request needs but does not name — the motion sensor an automation
fires on, the outdoor thermometer behind "when it's hot outside" — by reading
the request against word tables. Those tables are English, with watering
words in four more languages, so "quand la porte s'ouvre" pins no door
sensor and on a big home it sorts past the cap.

This asks the same question in any language: one yes/no question per need
the pinning knows, about the user's last message read in the turns before it,
answered as a probability. Every need maps to the
``(device_classes, domains)`` the pinning already takes, and the result is
added to what the tables found, never in place of it.

Only Selora Cloud answers (``provider.supports_decisions``), and only a home
the cap can cut is asked: below it every entity is in the prompt anyway, and
the call would add latency for nothing.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from ..providers.base import LLMProvider

_LOGGER = logging.getLogger(__name__)

# A need is pinned at or above this probability. Pinning a need the request
# did not have costs a few slots in a cap of hundreds; missing one leaves the
# model writing a trigger against an entity it never saw.
NEED_THRESHOLD = 0.5


class _Need(NamedTuple):
    name: str
    question: str
    device_classes: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()


# The vocabulary of intent._DEVICE_CLASS_NEED_TOKENS / _DOMAIN_NEED_TOKENS,
# grouped the way those tables group it (one presence cluster, one opening
# cluster), so a decision pins exactly what the matching word would.
_NEEDS: tuple[_Need, ...] = (
    _Need(
        "temperature",
        "a temperature reading (indoor or outdoor), or being warmer or colder",
        device_classes=("temperature",),
        domains=("climate",),
    ),
    _Need("humidity", "a humidity reading", device_classes=("humidity",)),
    _Need(
        "pressure",
        "an air pressure reading",
        device_classes=("pressure", "atmospheric_pressure"),
    ),
    _Need(
        "opening",
        "whether a door, window or gate is open or closed (a contact sensor)",
        device_classes=("door", "window", "opening"),
    ),
    _Need(
        "presence",
        "motion, occupancy or someone being present in a room",
        device_classes=("motion", "occupancy", "presence"),
    ),
    _Need("co2", "a CO2 or air quality reading", device_classes=("carbon_dioxide",)),
    _Need(
        "illuminance",
        "how bright or dark it is (a light level sensor)",
        device_classes=("illuminance",),
    ),
    _Need(
        "power",
        "a reading of how much electricity something consumes (watts or kWh)",
        device_classes=("power", "energy"),
    ),
    _Need(
        "weather",
        "the weather, the forecast, rain, wind or outdoor conditions",
        domains=("weather",),
    ),
    _Need("climate", "a thermostat, heating, cooling or air conditioning", domains=("climate",)),
    _Need("water_heater", "a water heater or boiler", domains=("water_heater",)),
    _Need("fan", "a fan", domains=("fan",)),
    _Need("cover", "blinds, shutters, curtains, shades or a garage door", domains=("cover",)),
    _Need("lock", "a door lock", domains=("lock",)),
    _Need("vacuum", "a robot vacuum", domains=("vacuum",)),
    _Need("valve", "watering, irrigation, sprinklers or a water valve", domains=("valve",)),
)


# How much of the conversation a decision reads: the message and the two
# exchanges before it. "And the shutters too" needs a device only through the
# automation the turn before described, and "yes, when it opens" a door sensor
# only through the question it answers.
CONTEXT_MESSAGES = 5

# Each EARLIER message is cut to its last this-many characters: an answer's
# end is where the offer the next message replies to sits. The message asked
# about is read whole, since a long request cut to its tail loses the request.
CONTEXT_MESSAGE_CHARS = 1500


def _input(message: str, history: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """The tail of the conversation, ending on *message*, as plain text."""
    turns = [
        {"role": m["role"], "content": m["content"]}
        for m in history or ()
        if m.get("role") in ("user", "assistant")
        and isinstance(m.get("content"), str)
        and m["content"].strip()
    ]
    if not turns or turns[-1] != {"role": "user", "content": message}:
        turns.append({"role": "user", "content": message})
    turns = turns[-CONTEXT_MESSAGES:]
    for turn in turns[:-1]:
        turn["content"] = turn["content"][-CONTEXT_MESSAGE_CHARS:]
    return turns


def build_payload(message: str, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The decisions request for *message*: one predicate per need, about the
    user's last message read in the turns before it.

    The questions are worded the same on every call, so only the conversation
    varies and a provider cache can hold the rest.
    """
    return {
        "input": _input(message, history),
        "questions": [
            {
                "type": "predicate",
                "name": need.name,
                "instructions": (
                    "This is a conversation with a smart home assistant. Carrying out "
                    f"the user's last message needs {need.question}: as a device to "
                    "control, a reading to report, or a trigger or condition of an "
                    "automation."
                ),
            }
            for need in _NEEDS
        ],
    }


def needs_from_answers(
    answers: list[dict[str, Any]],
) -> tuple[frozenset[str], frozenset[str]]:
    """``(device_classes, domains)`` for every need answered at or above
    :data:`NEED_THRESHOLD`. Answers are matched by name, so a refusal or a
    missing answer drops that need alone."""
    by_name = {need.name: need for need in _NEEDS}
    device_classes: set[str] = set()
    domains: set[str] = set()
    for answer in answers:
        need = by_name.get(str(answer.get("name", "")))
        if need is None or answer.get("type") != "predicate":
            continue
        probability = answer.get("probability")
        if not isinstance(probability, int | float) or probability < NEED_THRESHOLD:
            continue
        device_classes.update(need.device_classes)
        domains.update(need.domains)
    return frozenset(device_classes), frozenset(domains)


async def decide_needs(
    provider: LLMProvider, message: str, history: list[dict[str, Any]] | None = None
) -> tuple[frozenset[str], frozenset[str]] | None:
    """The needs of *message* in its conversation, or ``None`` when the
    provider cannot say."""
    if not message.strip():
        return None
    answers = await provider.async_decide(build_payload(message, history))
    if answers is None:
        return None
    needs = needs_from_answers(answers)
    _LOGGER.debug("Decided needs: classes=%s domains=%s", sorted(needs[0]), sorted(needs[1]))
    return needs
