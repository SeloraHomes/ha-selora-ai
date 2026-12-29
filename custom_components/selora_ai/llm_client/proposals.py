"""The reply a ``propose_scene`` / ``propose_automation`` call makes.

The tool checked the proposal and ended the turn at the card; this builds the
same reply a scene or automation block would, so the card, Accept and
resumption see no difference. Providers without tools (Selora AI Local, an
Ollama model whose template takes none) still write the block, which the
parsers read as before.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
import yaml

from ..automation_utils import assess_automation_risk
from ..tool_executor import execute_command_arguments
from ..tool_registry import PROPOSAL_TOOL_NAMES
from ..types import ArchitectResponse
from .parsers import _humanize_description_entity_ids

if TYPE_CHECKING:
    from ..types import ChatProposal

PROPOSAL_TOOLS = PROPOSAL_TOOL_NAMES

# A model that called the tool and ALSO wrote the block: the tool's checked
# version is the proposal, and the block would leak into the bubble as JSON.
_PROPOSAL_BLOCK = re.compile(r"```\s*(?:scene|automation)\b[\s\S]*?(?:```|\Z)")


def _proposal_result(tool_log: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The newest proposal the tools accepted this turn, or None."""
    for entry in reversed(tool_log or []):
        if entry.get("tool") not in PROPOSAL_TOOLS:
            continue
        result = entry.get("result")
        if (
            isinstance(result, dict)
            and result.get("requires_approval")
            and isinstance(result.get("proposal"), dict)
        ):
            return result
    return None


def proposal_reply(
    tool_log: list[dict[str, Any]] | None,
    prose: str,
    hass: HomeAssistant,
) -> ArchitectResponse | None:
    """The scene or automation reply for this turn's proposal, or None.

    *prose* is what the model wrote before the call: on the streaming path it
    is already on screen, so it is kept over the tool's ``message``.
    """
    result = _proposal_result(tool_log)
    if result is None:
        return None
    proposal: ChatProposal = result["proposal"]
    text = _PROPOSAL_BLOCK.sub("", prose or "").strip() or str(result.get("message") or "")
    reply: ArchitectResponse
    if proposal["kind"] == "scene":
        scene = proposal["scene"]
        refine_scene_id = proposal.get("refine_scene_id")
        reply = {
            "intent": "scene",
            "response": text
            or ("Here's the updated scene." if refine_scene_id else "Scene created."),
            "scene": scene,
            "scene_yaml": yaml.dump(scene, default_flow_style=False, allow_unicode=True),
        }
        if refine_scene_id:
            reply["refine_scene_id"] = refine_scene_id
    else:
        automation = dict(proposal["automation"])
        _humanize_description_entity_ids(automation, hass)
        reply = {
            "intent": "automation",
            "response": text or "Here's the automation I've created.",
            "automation": automation,
            "automation_yaml": yaml.dump(automation, default_flow_style=False, allow_unicode=True),
            "description": automation.get("description", ""),
            "risk_assessment": assess_automation_risk(automation),
        }
        if refine_automation_id := proposal.get("refine_automation_id"):
            reply["refine_automation_id"] = refine_automation_id
    if remaining := result.get("remaining_intent") or _held_beside(tool_log):
        reply["remaining_intent"] = remaining
    return reply


def _held_beside(tool_log: list[dict[str, Any]] | None) -> str:
    """What the model asked to run beside its proposal, held until the accept.

    A user who asks for a scene and to turn a light on gets the light after
    accepting, as if the model had declared it in ``remaining_intent``: the
    turn ended at the card before the model could hear it was not run.
    """
    parts: list[str] = []
    for entry in tool_log or []:
        result = entry.get("result")
        if not (isinstance(result, dict) and result.get("held_for_proposal")):
            continue
        arguments = entry.get("arguments") or {}
        if entry.get("tool") == "execute_command":
            command = execute_command_arguments(arguments)
            ids = command.get("entity_id") or []
            targets = ", ".join([ids] if isinstance(ids, str) else ids)
            parts.append(f"run {command.get('service', '')} on {targets}")
        else:
            parts.append(f"{entry.get('tool')} {json.dumps(arguments, sort_keys=True)[:300]}")
    return "; ".join(parts)
