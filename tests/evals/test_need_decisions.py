"""Does a decision name the devices a request needs, in any language?

On a home past the entity cap, the devices an automation fires on are kept by
word tables (``intent._pinned_needs``) that read English. A decision adds to
them, so each case judges the two together — what the prompt would keep — and
prints each one's reading, to show what the decision adds and where it errs.

Selora Cloud only: no other provider answers decisions.
"""

from __future__ import annotations

import pytest

from custom_components.selora_ai.llm_client.intent import _low_context_keywords, _pinned_needs
from custom_components.selora_ai.llm_client.need_decisions import (
    _NEEDS,
    NEED_THRESHOLD,
    build_payload,
)
from custom_components.selora_ai.providers.selora_cloud import SeloraCloudProvider

pytestmark = pytest.mark.eval

# (request, needs it must pin, needs it must not pin). Nothing here is about
# electricity but the one case that says so: a power need that fires on every
# request is a question worded wrong.
_CASES: list[tuple[str, set[str], set[str]]] = [
    # The trigger is described, never named: the sensor carries no request word.
    (
        "allume les lumières du salon quand la porte d'entrée s'ouvre",
        {"opening"},
        {"cover", "lock", "power"},
    ),
    ("allume le couloir quand quelqu'un passe", {"presence"}, {"opening", "power"}),
    (
        "Mach die Rollläden zu, wenn es draußen über 28 Grad ist",
        {"cover", "temperature"},
        {"power"},
    ),
    (
        "Schalte den Ventilator ein, wenn die Luftfeuchtigkeit über 70 % steigt",
        {"fan", "humidity"},
        {"power"},
    ),
    (
        "enciende la calefacción si hace menos de 18 grados en el salón",
        {"climate", "temperature"},
        {"power"},
    ),
    ("chiudi le tapparelle se piove", {"cover", "weather"}, {"power"}),
    ("ferme les volets quand il fait nuit", {"cover"}, {"lock", "power"}),
    ("préviens-moi si la consommation dépasse 3 kW", {"power"}, set()),
    ("verrouille la porte d'entrée à 23h", {"lock"}, {"cover", "power"}),
    ("lance l'aspirateur quand on part", {"vacuum"}, {"power"}),
    # English the tables already read: the decision must not lose them.
    ("turn on the hallway lights when motion is detected", {"presence"}, {"opening", "power"}),
    ("close the blinds when it's sunny", {"cover", "weather"}, {"power"}),
    # No device need at all.
    ("merci, c'est parfait", set(), {"opening", "presence", "temperature", "cover", "power"}),
]


# (conversation before, request, must pin, must not pin): the request alone
# names no device; the turns before it do.
_FOLLOW_UPS: list[tuple[list[dict[str, str]], str, set[str], set[str]]] = [
    # A yes to an offer: everything it agrees to is in the question.
    (
        [
            {"role": "user", "content": "j'aimerais que le couloir s'éclaire tout seul"},
            {
                "role": "assistant",
                "content": "Je peux allumer le couloir quand quelqu'un y passe. "
                "Je crée l'automatisation ?",
            },
        ],
        "oui vas-y",
        {"presence"},
        {"power"},
    ),
    (
        [
            {"role": "user", "content": "Es ist morgens zu kalt im Bad"},
            {
                "role": "assistant",
                "content": "Soll ich die Heizung im Bad einschalten, wenn es dort "
                "unter 19 Grad ist?",
            },
        ],
        "ja, aber nur werktags",
        {"climate", "temperature"},
        {"power"},
    ),
    # A change to the automation just proposed keeps needing its trigger.
    (
        [
            {"role": "user", "content": "allume le salon quand la porte d'entrée s'ouvre"},
            {
                "role": "assistant",
                "content": "Voici l'automatisation : quand la porte d'entrée s'ouvre, "
                "j'allume le salon. Je l'enregistre ?",
            },
        ],
        "plutôt seulement après le coucher du soleil",
        {"opening"},
        {"power"},
    ),
    # Thanks after a door automation needs nothing, but the decision pins the
    # conversation's door sensor anyway: a few slots, and the wording that
    # stopped it lost the follow-ups above their needs. What it must not do
    # is reach past the conversation.
    (
        [
            {"role": "user", "content": "allume le salon quand la porte d'entrée s'ouvre"},
            {"role": "assistant", "content": "C'est enregistré."},
        ],
        "merci !",
        set(),
        {"presence", "cover", "lock", "temperature", "power"},
    ),
]


@pytest.fixture
async def cloud(provider: dict[str, str], network: object, hass: object) -> SeloraCloudProvider:
    if provider["provider"] != "selora_cloud":
        pytest.skip("decisions are a Selora Cloud gateway feature")
    cloud = SeloraCloudProvider(
        hass,
        access_token=provider["access_token"],
        refresh_token=provider["refresh_token"],
        connect_url=provider["connect_url"],
    )
    await cloud.async_refresh_capabilities()
    if not cloud.supports_decisions:
        pytest.skip("this gateway does not offer decisions")
    return cloud


@pytest.mark.parametrize(("message", "must", "must_not"), _CASES, ids=[c[0][:40] for c in _CASES])
async def test_needs(
    cloud: SeloraCloudProvider, message: str, must: set[str], must_not: set[str], run: int
) -> None:
    await _check(cloud, message, None, must, must_not)


@pytest.mark.parametrize(
    ("history", "message", "must", "must_not"),
    _FOLLOW_UPS,
    ids=[c[1][:40] for c in _FOLLOW_UPS],
)
async def test_needs_in_conversation(
    cloud: SeloraCloudProvider,
    history: list[dict[str, str]],
    message: str,
    must: set[str],
    must_not: set[str],
    run: int,
) -> None:
    await _check(cloud, message, history, must, must_not)


async def _check(
    cloud: SeloraCloudProvider,
    message: str,
    history: list[dict[str, str]] | None,
    must: set[str],
    must_not: set[str],
) -> None:
    answers = await cloud.async_decide(build_payload(message, history), timeout=15)
    assert answers is not None, "the gateway did not answer"

    probability = {a["name"]: a["probability"] for a in answers if a.get("type") == "predicate"}
    decided = {name for name, p in probability.items() if p >= NEED_THRESHOLD}
    classes, domains = _pinned_needs(_low_context_keywords(message), message)
    # A need the tables pin whole counts as kept: the decision is added to them.
    tables = {
        need.name
        for need in _NEEDS
        if set(need.device_classes) <= classes and set(need.domains) <= domains
    }
    print(  # noqa: T201 -- the eval's report
        f"\n{message!r}\n  decided: {sorted(decided)}\n  tables:  {sorted(tables)}"
    )

    kept = decided | tables
    shown = {n: round(probability.get(n, 0.0), 2) for n in sorted(must | must_not)}
    assert must <= kept, f"missed {sorted(must - kept)}: {shown}"
    assert not must_not & decided, f"decided {sorted(must_not & decided)}: {shown}"
