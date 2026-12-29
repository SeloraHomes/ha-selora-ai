"""The thing a chat turn is refining: an automation or a scene.

A refinement starts when the user opens a saved automation or scene in chat
(or a proposal is on screen awaiting accept) and ends when they accept or
decline a version. While it lasts, every turn is an edit of that subject:
nothing runs on the house until the new version is accepted.

Each subject kind records its state on the chat messages under its own keys;
``KINDS`` describes them, so the session is scanned once, the same way, for
every kind. A new kind of subject is a new ``RefinementKind`` here, not a new
scan, parameter or prompt section.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@dataclass(frozen=True)
class RefinementKind:
    """How one kind of subject records a refinement on chat messages."""

    name: str
    status_key: str
    payload_key: str
    label_field: str
    yaml_key: str
    # Where the id of the subject being refined is kept, first match wins.
    id_keys: tuple[str, ...]
    # Statuses that mean the subject is being refined.
    active: frozenset[str]
    # Statuses that mean the refinement was resolved.
    ending: frozenset[str]


# An automation is refined only once opened from the Automations tab: a chat
# proposal ends that refinement, and follow-up edits are carried by the
# session's saved automations instead.
AUTOMATION = RefinementKind(
    name="automation",
    status_key="automation_status",
    payload_key="automation",
    label_field="alias",
    yaml_key="automation_yaml",
    id_keys=("automation_id",),
    active=frozenset({"refining"}),
    ending=frozenset({"pending", "saved", "declined"}),
)

# A scene is refined while opened from the Scenes tab and while a proposal is
# on screen: "also turn on the TV" then adds the TV to the proposal.
SCENE = RefinementKind(
    name="scene",
    status_key="scene_status",
    payload_key="scene",
    label_field="name",
    yaml_key="scene_yaml",
    id_keys=("refine_scene_id", "scene_id"),
    active=frozenset({"pending", "refining"}),
    ending=frozenset({"saved", "declined"}),
)

KINDS: tuple[RefinementKind, ...] = (AUTOMATION, SCENE)


@dataclass(frozen=True)
class Refinement:
    """The subject under refinement: its kind, id, label and current YAML.

    ``label`` is sanitized for the prompt; ``name`` is the subject's name as
    stored, which the model may hand back; ``yaml`` is untrusted reference
    data, shown to the model as such.
    """

    kind: RefinementKind
    target_id: str | None
    label: str
    yaml: str
    name: str = ""

    def is_of(self, kind: RefinementKind) -> bool:
        """Whether this refines a subject of *kind*."""
        return self.kind is kind


def _latest(
    kind: RefinementKind, stored_messages: list[dict[str, Any]]
) -> tuple[int, dict[str, Any]] | None:
    """Return (index, message) of *kind*'s active refinement, or None."""
    for index in range(len(stored_messages) - 1, -1, -1):
        m = stored_messages[index]
        status = m.get(kind.status_key)
        if status in kind.ending:
            return None
        if status in kind.active and m.get(kind.yaml_key):
            return index, m
    return None


def find_active_refinement(stored_messages: list[dict[str, Any]]) -> Refinement | None:
    """Return the subject this session is refining, or None.

    Each kind is resolved by its own statuses; when more than one is active,
    the most recent wins: the user moved on to it.
    """
    from . import _sanitize_history_text  # noqa: PLC0415

    found = [(hit[0], kind, hit[1]) for kind in KINDS if (hit := _latest(kind, stored_messages))]
    if not found:
        return None
    _, kind, m = max(found, key=lambda f: f[0])
    target_id = next((str(m[k]) for k in kind.id_keys if m.get(k)), None)
    label = str((m.get(kind.payload_key) or {}).get(kind.label_field) or "")
    return Refinement(
        kind=kind,
        target_id=target_id,
        label=_sanitize_history_text(label, max_length=100),
        yaml=str(m[kind.yaml_key]),
        name=label,
    )


async def async_current_refinement(
    hass: HomeAssistant, refinement: Refinement | None
) -> Refinement | None:
    """Return *refinement* with the subject as the home holds it now.

    The message records the YAML the subject had when the user opened it, and
    a refinement can change it without ending: ``rename_automation`` writes in
    place and leaves no card. Shown the message's copy, the next proposal
    would carry the old name and put it back on accept. Falls back to the
    message's copy when the subject is no longer there. Only automations are
    re-read: a scene's refinement ends with any write.
    """
    if refinement is None or not refinement.is_of(AUTOMATION) or not refinement.target_id:
        return refinement
    from . import _sanitize_history_text  # noqa: PLC0415
    from .automation_utils import async_yaml_automation_snapshots  # noqa: PLC0415

    snapshots = await async_yaml_automation_snapshots(hass, [refinement.target_id])
    if not snapshots:
        return refinement
    _, alias, yaml_text = snapshots[0]
    return replace(refinement, label=_sanitize_history_text(alias, max_length=100), yaml=yaml_text)


def scene_refine_target(
    model_id: Any,
    refinement: Refinement | None,
    known_scene_ids: set[str],
) -> str | None:
    """Return the scene a scene proposal replaces on accept.

    The model's ``refine_scene_id`` is kept as given, except when it is the
    NAME of the scene under refinement: the refining card of a Home Assistant
    scene shows its name and states, not its id, and the model hands the name
    back. Any other value is left for the accept to resolve, so a proposal for
    another scene is never turned into an edit of this one. A proposal with no
    ``refine_scene_id`` stays a new scene.
    """
    if not isinstance(model_id, str) or not model_id:
        return None
    if model_id in known_scene_ids:
        return model_id
    if (
        refinement is not None
        and refinement.is_of(SCENE)
        and refinement.target_id
        and model_id.strip().casefold() == (refinement.name or refinement.label).strip().casefold()
    ):
        return refinement.target_id
    return model_id
