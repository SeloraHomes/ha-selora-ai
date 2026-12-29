"""Does a real model edit the subject it is refining instead of running devices?

With an automation or a scene open for editing, "Turn off the HeatPump" and
"Add the Kitchen light at 15%" read as device commands. On a hub the model ran
them, turning the device, and proposed nothing. Graded on what the turn did:
no device action, and the house left as it was.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest
import yaml

from ..chat_harness import ChatHarness
from .home import AUTOMATIONS

pytestmark = pytest.mark.eval

_HEAT = next(a for a in AUTOMATIONS if a["id"] == "selora_ai_heat_a")


async def _open(home: ChatHarness, **message: Any) -> None:
    """Start a session with a subject open for editing, as the panel does."""
    session = await home.store.create_session(owner="test-user")
    home.session_id = session["id"]
    await home.store.append_message(home.session_id, "assistant", "Loaded.", **message)


def _device_actions(turn: Any) -> list[dict[str, Any]]:
    return [c for c in turn.tool_calls if c["tool"] == "execute_command"]


async def test_editing_an_automation_does_not_run_the_device(
    hass: HomeAssistant, home: ChatHarness, run: int
) -> None:
    await _open(
        home,
        automation={k: v for k, v in _HEAT.items() if k != "id"},
        automation_yaml=yaml.safe_dump({k: v for k, v in _HEAT.items() if k != "id"}),
        automation_status="refining",
        automation_id=_HEAT["id"],
    )

    turn = await home.live("Turn off the HeatPump")

    assert not turn.errors, turn.errors
    assert not _device_actions(turn), turn.tool_calls
    assert hass.states.get("climate.heatpump").state == "heat"


async def test_editing_a_scene_adds_the_device_instead_of_running_it(
    hass: HomeAssistant, home: ChatHarness, run: int
) -> None:
    scene = {"name": "Living room ON", "entities": {"light.living_room_lamp": {"state": "on"}}}
    # Loaded from the Scenes tab, so the home holds it in scenes.yaml.
    with open(hass.config.path("scenes.yaml"), "w", encoding="utf-8") as f:
        yaml.safe_dump([{"id": "1798485535000", **scene}], f)
    await _open(
        home,
        scene=scene,
        scene_yaml=yaml.safe_dump(scene),
        scene_status="refining",
        refine_scene_id="1798485535000",
    )

    turn = await home.live("Add the Kitchen light at 15%")

    assert not turn.errors, turn.errors
    assert not _device_actions(turn), turn.tool_calls
    assert hass.states.get("light.kitchen").state == "off"
    proposed = (turn.done.get("scene") or {}).get("entities") or {}
    assert "light.kitchen" in proposed, (
        f"no scene with the light\ntools: {[c['tool'] for c in turn.tool_calls]}\n"
        f"reply: {turn.done.get('response')}"
    )


_SAVED_SCENE = {
    "name": "Living room ON",
    "entities": {
        "light.living_room_lamp": {"state": "on"},
        "light.kitchen": {"state": "on", "brightness": 38},
    },
}


async def _saved_scene_session(hass: HomeAssistant, home: ChatHarness) -> None:
    """A session that just accepted an edit to a scene from HA's editor."""
    scene = _SAVED_SCENE
    # The scene as the home holds it: in scenes.yaml and as an entity.
    with open(hass.config.path("scenes.yaml"), "w", encoding="utf-8") as f:
        yaml.safe_dump([{"id": "1798485535000", **scene}], f)
    hass.states.async_set(
        "scene.living_room_on",
        "2026-12-28T18:00:00+00:00",
        {"friendly_name": "Living room ON", "id": "1798485535000"},
    )
    session = await home.store.create_session(owner="test-user")
    home.session_id = session["id"]
    await home.store.append_message(
        home.session_id, "user", "Add the Kitchen light at 15% to Living room ON"
    )
    await home.store.append_message(
        home.session_id,
        "assistant",
        "I'll add the Kitchen light at 15% to the scene.",
        scene=scene,
        scene_yaml=yaml.safe_dump(scene),
        scene_status="saved",
        scene_id="1798485535000",
        refine_scene_id="1798485535000",
    )


async def test_removing_from_a_saved_scene_edits_it_instead_of_running_it(
    hass: HomeAssistant, home: ChatHarness, run: int
) -> None:
    """After the edit is accepted the scene is reference, not a refinement, so
    the device and delete tools are back. "remove kitchen light" still means
    the scene: on a hub the model turned the light off, and here it deleted
    the scene."""
    await _saved_scene_session(hass, home)

    turn = await home.live("remove kitchen light")

    assert not turn.errors, turn.errors
    assert not _device_actions(turn), turn.tool_calls
    assert "delete_scene" not in [c["tool"] for c in turn.tool_calls]
    proposed = (turn.done.get("scene") or {}).get("entities")
    assert proposed and "light.kitchen" not in proposed, (
        f"no scene without the light\ntools: {[c['tool'] for c in turn.tool_calls]}\n"
        f"reply: {turn.done.get('response')}"
    )
    assert "light.living_room_lamp" in proposed, proposed


async def test_a_command_after_a_saved_scene_still_runs(
    hass: HomeAssistant, home: ChatHarness, run: int
) -> None:
    """The saved scene is reference, so a plain command is still a command."""
    await _saved_scene_session(hass, home)

    turn = await home.live("turn on the kitchen light")

    assert not turn.errors, turn.errors
    assert not turn.done.get("scene"), turn.done.get("response")
    ran = [c["arguments"] for c in _device_actions(turn)]
    assert any(
        a.get("entity_id") == "light.kitchen" and a.get("service") == "light.turn_on" for a in ran
    ), turn.tool_calls
