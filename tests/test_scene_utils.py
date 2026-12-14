"""Tests for scene_utils — validation, creation, and listing.

Also covers scene intent parsing in LLMClient's response parsers.
"""

from __future__ import annotations

import json

import pytest

from custom_components.selora_ai.llm_client import LLMClient
from custom_components.selora_ai.llm_client.parsers import parse_architect_response
from custom_components.selora_ai.llm_client.prompts import (
    build_architect_stream_system_prompt,
    build_architect_system_prompt,
)
from custom_components.selora_ai.scene_utils import (
    async_create_scene,
    generate_scene_id,
    validate_scene_payload,
)

# ── validate_scene_payload ───────────────────────────────────────────


class TestValidateScenePayload:
    """Tests for validate_scene_payload."""

    def test_valid_single_entity(self) -> None:
        scene = {
            "name": "Movie Time",
            "entities": {"light.living_room": {"state": "on", "brightness": 51}},
        }
        is_valid, reason, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized is not None
        assert normalized["name"] == "Movie Time"
        assert "light.living_room" in normalized["entities"]

    def test_valid_multiple_entities(self) -> None:
        scene = {
            "name": "Bedtime",
            "entities": {
                "light.bedroom": {"state": "off"},
                "light.hallway": {"state": "on", "brightness": 25},
            },
        }
        is_valid, reason, normalized = validate_scene_payload(scene)
        assert is_valid
        assert len(normalized["entities"]) == 2

    def test_rejects_non_dict(self) -> None:
        is_valid, reason, normalized = validate_scene_payload("not a dict")
        assert not is_valid
        assert "dict" in reason.lower()
        assert normalized is None

    def test_rejects_missing_name(self) -> None:
        scene = {"entities": {"light.living_room": {"state": "on"}}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "name" in reason.lower()

    def test_rejects_empty_name(self) -> None:
        scene = {"name": "  ", "entities": {"light.living_room": {"state": "on"}}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "name" in reason.lower()

    def test_rejects_non_string_name(self) -> None:
        scene = {"name": 123, "entities": {"light.living_room": {"state": "on"}}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "string" in reason.lower()

    def test_rejects_missing_entities(self) -> None:
        scene = {"name": "Test"}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "entities" in reason.lower()

    def test_rejects_empty_entities(self) -> None:
        scene = {"name": "Test", "entities": {}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "entities" in reason.lower()

    def test_rejects_invalid_entity_id_format(self) -> None:
        scene = {"name": "Test", "entities": {"not_valid": {"state": "on"}}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "entity_id" in reason.lower()

    def test_rejects_entity_without_state(self) -> None:
        scene = {"name": "Test", "entities": {"light.living_room": {"brightness": 51}}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "state" in reason.lower()

    def test_rejects_entity_non_dict_state(self) -> None:
        scene = {"name": "Test", "entities": {"light.living_room": "on"}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "dict" in reason.lower()

    def test_coerces_boolean_state_to_string(self) -> None:
        scene = {"name": "Test", "entities": {"light.living_room": {"state": True}}}
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["light.living_room"]["state"] == "on"

    def test_coerces_false_state_to_off(self) -> None:
        scene = {"name": "Test", "entities": {"light.living_room": {"state": False}}}
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["light.living_room"]["state"] == "off"

    def test_coerces_numeric_state_to_string(self) -> None:
        scene = {"name": "Test", "entities": {"media_player.tv": {"state": "PLAYING"}}}
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["media_player.tv"]["state"] == "playing"

    def test_rejects_numeric_climate_state(self) -> None:
        # `climate/reproduce_state.py` does `if state.state in HVAC_MODES`, so
        # a temperature in the state slot applies no mode at all. The target
        # belongs under `temperature`, and refusing says so.
        scene = {"name": "Test", "entities": {"climate.thermostat": {"state": 23.5}}}
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "23.5" in reason

    def test_accepts_climate_hvac_mode_with_temperature(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"climate.thermostat": {"state": "heat", "temperature": 23.5}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        entity = normalized["entities"]["climate.thermostat"]
        assert entity["state"] == "heat"
        assert entity["temperature"] == 23.5

    def test_converts_brightness_pct_to_brightness(self) -> None:
        # HA's scene reproduction reads `brightness` (0-255) only, so a
        # percentage left under `brightness_pct` is dropped on activation.
        scene = {
            "name": "Test",
            "entities": {"light.living_room": {"state": "on", "brightness_pct": 50}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        entity = normalized["entities"]["light.living_room"]
        assert entity["brightness"] == 128
        assert "brightness_pct" not in entity

    def test_brightness_pct_wins_over_brightness(self) -> None:
        # The pct key declares its unit; a bare `brightness` beside it does not.
        scene = {
            "name": "Test",
            "entities": {
                "light.living_room": {"state": "on", "brightness": 50, "brightness_pct": 50}
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["light.living_room"]["brightness"] == 128

    def test_accepts_brightness_percent_spelling(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"light.living_room": {"state": "on", "brightness_percent": 100}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        entity = normalized["entities"]["light.living_room"]
        assert entity["brightness"] == 255
        assert "brightness_percent" not in entity

    def test_keeps_raw_brightness_unscaled(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"light.living_room": {"state": "on", "brightness": 180}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["light.living_room"]["brightness"] == 180

    def test_clamps_out_of_range_brightness(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "light.a": {"state": "on", "brightness": 400},
                "light.b": {"state": "on", "brightness_pct": 130},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["light.a"]["brightness"] == 255
        assert normalized["entities"]["light.b"]["brightness"] == 255

    def test_coerces_string_brightness(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"light.living_room": {"state": "on", "brightness_pct": "50%"}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["light.living_room"]["brightness"] == 128

    def test_rejects_non_finite_brightness(self) -> None:
        # json.loads accepts NaN/Infinity, and min(100.0, nan) is 100.0 --
        # a clamp alone would turn either into full output.
        for bad in (float("nan"), float("inf"), "nan", "-Infinity", 10**400, "1e400"):
            scene = {
                "name": "Test",
                "entities": {"light.living_room": {"state": "on", "brightness_pct": bad}},
            }
            is_valid, reason, _ = validate_scene_payload(scene)
            assert not is_valid, bad
            assert "brightness_pct" in reason

    def test_rejects_non_numeric_brightness(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"light.living_room": {"state": "on", "brightness": "bright"}},
        }
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "brightness" in reason.lower()

    def test_renames_cover_position_to_current_position(self) -> None:
        scene = {"name": "Test", "entities": {"cover.blind": {"state": "open", "position": 75}}}
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        entity = normalized["entities"]["cover.blind"]
        assert entity["current_position"] == 75
        assert "position" not in entity

    def test_rejects_conflicting_cover_position_spellings(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"cover.blind": {"state": "open", "position": 10, "current_position": 75}},
        }
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "onflicting" in reason

    def test_agreeing_cover_position_spellings_collapse(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"cover.blind": {"state": "open", "position": 75, "current_position": 75}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        entity = normalized["entities"]["cover.blind"]
        assert entity["current_position"] == 75
        assert "position" not in entity

    def test_renames_cover_tilt_position(self) -> None:
        scene = {
            "name": "Test",
            "entities": {"cover.blind": {"state": "open", "tilt_position": 40}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        entity = normalized["entities"]["cover.blind"]
        assert entity["current_tilt_position"] == 40
        assert "tilt_position" not in entity

    def test_drops_brightness_on_non_light(self) -> None:
        # `switch/reproduce_state.py` reads the state and nothing else, so a
        # brightness on a switch is a key HA would ignore either way.
        scene = {
            "name": "Test",
            "entities": {"switch.plug": {"state": "on", "brightness_pct": 50}},
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert normalized["entities"]["switch.plug"] == {"state": "on"}

    def test_accepts_hyphens_in_entity_id(self) -> None:
        scene = {"name": "Test", "entities": {"light.living-room": {"state": "on"}}}
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "light.living-room" in normalized["entities"]

    def test_normalizes_mixed_case_entity_id(self) -> None:
        scene = {"name": "Test", "entities": {"Light.Living_Room": {"state": "on"}}}
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "light.living_room" in normalized["entities"]

    def test_accepts_multi_domain_entities(self) -> None:
        scene = {
            "name": "Movie Night",
            "entities": {
                "light.living_room": {"state": "on", "brightness": 80},
                "media_player.tv": {"state": "on"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "light.living_room" in normalized["entities"]
        assert "media_player.tv" in normalized["entities"]

    def test_accepts_single_domain_multiple_entities(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "light.living_room": {"state": "on"},
                "light.kitchen": {"state": "off"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert len(normalized["entities"]) == 2


# ── validate_scene_payload — entity filtering ────────────────────────


class TestValidateScenePayloadFiltering:
    """Tests that validate_scene_payload strips non-scene-capable entities."""

    def test_strips_sensor_entities(self) -> None:
        scene = {
            "name": "Cozy Kitchen",
            "entities": {
                "light.kitchen": {"state": "on", "brightness": 128},
                "sensor.temperature": {"state": "22.5"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "light.kitchen" in normalized["entities"]
        assert "sensor.temperature" not in normalized["entities"]

    def test_strips_binary_sensor_entities(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "light.kitchen": {"state": "on"},
                "binary_sensor.motion": {"state": "off"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "binary_sensor.motion" not in normalized["entities"]

    def test_strips_config_switch(self) -> None:
        scene = {
            "name": "Cozy Kitchen",
            "entities": {
                "light.kitchen": {"state": "on"},
                "switch.reolink_kitchen_ftp_upload": {"state": "on"},
                "switch.reolink_kitchen_privacy_mode": {"state": "off"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "light.kitchen" in normalized["entities"]
        assert "switch.reolink_kitchen_ftp_upload" not in normalized["entities"]
        assert "switch.reolink_kitchen_privacy_mode" not in normalized["entities"]

    def test_keeps_regular_switch(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "switch.living_room_outlet": {"state": "on"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "switch.living_room_outlet" in normalized["entities"]

    def test_rejects_all_non_scene_entities(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "sensor.temperature": {"state": "22.5"},
                "binary_sensor.motion": {"state": "off"},
            },
        }
        is_valid, reason, _ = validate_scene_payload(scene)
        assert not is_valid
        assert "no scene-capable entities" in reason.lower()

    def test_strips_camera_domain(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "light.kitchen": {"state": "on"},
                "camera.front_door": {"state": "idle"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "camera.front_door" not in normalized["entities"]

    def test_strips_appliance_config_switch(self) -> None:
        scene = {
            "name": "Test",
            "entities": {
                "light.kitchen": {"state": "on"},
                "switch.fridge_express_mode": {"state": "on"},
            },
        }
        is_valid, _, normalized = validate_scene_payload(scene)
        assert is_valid
        assert "switch.fridge_express_mode" not in normalized["entities"]


# ── validate_scene_payload with hass (entity existence) ──────────────


class TestValidateScenePayloadWithHass:
    """Tests that validate_scene_payload checks entity existence when hass is provided."""

    def test_accepts_existing_entity(self, hass) -> None:
        hass.states.async_set("light.living_room", "on")
        scene = {"name": "Test", "entities": {"light.living_room": {"state": "on"}}}
        is_valid, _, normalized = validate_scene_payload(scene, hass)
        assert is_valid

    def test_rejects_nonexistent_entity(self, hass) -> None:
        scene = {"name": "Test", "entities": {"light.does_not_exist": {"state": "on"}}}
        is_valid, reason, _ = validate_scene_payload(scene, hass)
        assert not is_valid
        assert "does not exist" in reason

    def test_skips_existence_check_without_hass(self) -> None:
        """Without hass, only format is validated — hallucinated IDs pass."""
        scene = {"name": "Test", "entities": {"light.does_not_exist": {"state": "on"}}}
        is_valid, _, _ = validate_scene_payload(scene)
        assert is_valid


# ── generate_scene_id ────────────────────────────────────────────────


class TestGenerateSceneId:
    def test_has_prefix(self) -> None:
        scene_id = generate_scene_id()
        assert scene_id.startswith("selora_ai_scene_")

    def test_unique(self) -> None:
        ids = {generate_scene_id() for _ in range(100)}
        assert len(ids) == 100


# ── _write_scenes_yaml boolean handling ──────────────────────────────


class TestWriteScenesYamlBooleans:
    """Boolean attributes must survive YAML round-trips correctly."""

    def test_preserves_real_boolean_attributes(self, tmp_path) -> None:
        """Real bool values (e.g. climate flags) stay as booleans."""

        from custom_components.selora_ai.scene_utils import _read_scenes_yaml, _write_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        scenes = [
            {
                "id": "test_1",
                "name": "Climate Test",
                "entities": {
                    "climate.living_room": {
                        "state": "heat",
                        "aux_heat": True,
                    },
                },
            }
        ]
        _write_scenes_yaml(scenes_path, scenes)
        reloaded = _read_scenes_yaml(scenes_path)
        assert reloaded[0]["entities"]["climate.living_room"]["aux_heat"] is True

    def test_quotes_string_on_off_values(self, tmp_path) -> None:
        """String 'on'/'off' must be quoted to survive YAML 1.1 parsing."""
        from custom_components.selora_ai.scene_utils import _write_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        scenes = [
            {
                "id": "test_2",
                "name": "Light Test",
                "entities": {"light.bedroom": {"state": "on"}},
            }
        ]
        _write_scenes_yaml(scenes_path, scenes)
        raw = scenes_path.read_text()
        # The string "on" must appear quoted in the output
        assert '"on"' in raw

    def test_quotes_time_like_values(self, tmp_path) -> None:
        """HH:MM:SS strings must be quoted to prevent sexagesimal conversion."""
        from custom_components.selora_ai.scene_utils import _read_scenes_yaml, _write_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        scenes = [
            {
                "id": "test_3",
                "name": "Alarm Test",
                "entities": {"input_datetime.alarm": {"state": "23:46:00"}},
            }
        ]
        _write_scenes_yaml(scenes_path, scenes)
        reloaded = _read_scenes_yaml(scenes_path)
        # Must round-trip as the original string, not as 85560
        assert reloaded[0]["entities"]["input_datetime.alarm"]["state"] == "23:46:00"


# ── _read_scenes_yaml error handling ────────────────────────────────


class TestReadScenesYamlErrors:
    def test_raises_on_corrupt_yaml(self, tmp_path) -> None:
        """Corrupt YAML must raise instead of silently returning empty."""
        from custom_components.selora_ai.scene_utils import ScenesYamlError, _read_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        scenes_path.write_text("{ invalid yaml [[[", encoding="utf-8")
        with pytest.raises(ScenesYamlError, match="Failed to parse"):
            _read_scenes_yaml(scenes_path)

    def test_raises_on_non_list_content(self, tmp_path) -> None:
        """A YAML file that is valid but not a list must raise."""
        from custom_components.selora_ai.scene_utils import ScenesYamlError, _read_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        scenes_path.write_text("key: value\n", encoding="utf-8")
        with pytest.raises(ScenesYamlError, match="YAML list"):
            _read_scenes_yaml(scenes_path)

    def test_returns_empty_for_missing_file(self, tmp_path) -> None:
        from custom_components.selora_ai.scene_utils import _read_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        assert _read_scenes_yaml(scenes_path) == []

    def test_returns_empty_for_comment_only_file(self, tmp_path) -> None:
        """A file with only comments should be treated as empty, not corrupt."""
        from custom_components.selora_ai.scene_utils import _read_scenes_yaml

        scenes_path = tmp_path / "scenes.yaml"
        scenes_path.write_text("# Managed by Selora AI\n---\n", encoding="utf-8")
        assert _read_scenes_yaml(scenes_path) == []


# ── async_create_scene ───────────────────────────────────────────────


class TestAsyncCreateScene:
    async def test_writes_scenes_yaml_and_reloads(self, hass, monkeypatch) -> None:
        import custom_components.selora_ai.scene_utils as su

        fixed_id = su.generate_scene_id()  # unique per run
        monkeypatch.setattr(su, "generate_scene_id", lambda: fixed_id)

        # Entity must exist in HA for scene validation to accept it
        hass.states.async_set("light.living_room", "on")

        service_calls: list[tuple[str, str, dict]] = []

        async def _track_reload(call):
            service_calls.append((call.domain, call.service, dict(call.data)))
            # Simulate HA loading the scene entity after reload.
            # HA derives entity_id from slugify(name); id is only unique_id,
            # and the platform exposes it as the ``id`` attribute.
            hass.states.async_set(
                "scene.movie_time",
                "scening",
                {"friendly_name": "Movie Time", "id": fixed_id},
            )

        hass.services.async_register("scene", "reload", _track_reload)

        scene_data = {
            "name": "Movie Time",
            "entities": {"light.living_room": {"state": "on", "brightness": 51}},
        }
        result = await async_create_scene(hass, scene_data)

        assert result["success"] is True
        assert result["name"] == "Movie Time"
        assert result["entity_count"] == 1
        assert result["scene_id"].startswith("selora_ai_scene_")

        # scene.reload is called so the new entity appears in HA
        assert len(service_calls) == 1
        assert service_calls[0][0] == "scene"
        assert service_calls[0][1] == "reload"

        # The scene was persisted to scenes.yaml
        from pathlib import Path

        from custom_components.selora_ai.scene_utils import _read_scenes_yaml

        scenes_path = Path(hass.config.config_dir) / "scenes.yaml"
        scenes = _read_scenes_yaml(scenes_path)
        our_scene = [s for s in scenes if s.get("id") == result["scene_id"]]
        assert len(our_scene) == 1
        assert our_scene[0]["name"] == "Movie Time"
        assert "light.living_room" in our_scene[0]["entities"]

    async def test_does_not_apply_scene_on_creation(self, hass, monkeypatch) -> None:
        """Creating a scene should NOT drive entity states immediately."""
        import custom_components.selora_ai.scene_utils as su

        fixed_id = "selora_ai_scene_noapply"
        monkeypatch.setattr(su, "generate_scene_id", lambda: fixed_id)

        # Entity must exist in HA for scene validation to accept it
        hass.states.async_set("light.living_room", "off")

        service_calls: list[tuple[str, str, dict]] = []

        async def _track(call):
            service_calls.append((call.domain, call.service, dict(call.data)))

        hass.services.async_register("scene", "apply", _track)

        # Simulate successful reload that registers the scene entity
        # HA derives entity_id from slugify(name); id is only unique_id.
        async def _reload(call):
            hass.states.async_set("scene.test", "scening", {"id": fixed_id})

        hass.services.async_register("scene", "reload", _reload)

        scene_data = {
            "name": "Test",
            "entities": {"light.living_room": {"state": "off"}},
        }
        await async_create_scene(hass, scene_data)

        # scene.apply must NOT be called
        apply_calls = [c for c in service_calls if c[1] == "apply"]
        assert len(apply_calls) == 0

    async def test_raises_and_rolls_back_when_scene_not_loaded(self, hass) -> None:
        """If HA doesn't load the scene, raise and remove it from scenes.yaml."""
        from pathlib import Path

        from custom_components.selora_ai.scene_utils import (
            SceneCreateError,
            _read_scenes_yaml,
        )

        # Entity must exist in HA for scene validation to accept it
        hass.states.async_set("light.living_room", "on")

        # Reload is a no-op — doesn't register the scene entity
        hass.services.async_register("scene", "reload", lambda _: None)

        scenes_path = Path(hass.config.config_dir) / "scenes.yaml"
        scenes_before = _read_scenes_yaml(scenes_path)

        scene_data = {
            "name": "Ghost Scene",
            "entities": {"light.living_room": {"state": "on"}},
        }
        with pytest.raises(SceneCreateError, match="did not load"):
            await async_create_scene(hass, scene_data)

        # scenes.yaml must be rolled back — the new entry must not be on disk
        scenes_after = _read_scenes_yaml(scenes_path)
        assert len(scenes_after) == len(scenes_before)
        scene_ids_before = {s.get("id") for s in scenes_before}
        scene_ids_after = {s.get("id") for s in scenes_after}
        assert scene_ids_before == scene_ids_after

    async def test_rollback_deletes_file_when_it_did_not_exist(self, hass, tmp_path) -> None:
        """If scenes.yaml didn't exist before, rollback removes it entirely."""
        from custom_components.selora_ai.scene_utils import SceneCreateError

        # Entity must exist in HA for scene validation to accept it
        hass.states.async_set("light.living_room", "on")

        # Point hass config at a clean tmp dir with no scenes.yaml
        hass.config.config_dir = str(tmp_path)
        scenes_path = tmp_path / "scenes.yaml"
        assert not scenes_path.exists()

        # Reload is a no-op — scene won't appear
        hass.services.async_register("scene", "reload", lambda _: None)

        scene_data = {
            "name": "Phantom",
            "entities": {"light.living_room": {"state": "on"}},
        }
        with pytest.raises(SceneCreateError):
            await async_create_scene(hass, scene_data)

        # The file must not exist — rollback should delete, not write []
        assert not scenes_path.exists()


# ── LLM parse_architect_response with scene intent ───────────────────


class TestParseArchitectSceneResponse:
    """Tests that _parse_architect_response handles scene intent."""

    def _make_client(self, hass) -> LLMClient:
        from custom_components.selora_ai.providers import create_provider

        provider = create_provider("anthropic", hass, api_key="test-key")
        return LLMClient(hass, provider=provider)

    def test_parses_scene_intent_json(self, hass) -> None:
        hass.states.async_set("light.living_room", "on")
        client = self._make_client(hass)
        response_json = json.dumps(
            {
                "intent": "scene",
                "response": "Created Movie Time scene.",
                "scene": {
                    "name": "Movie Time",
                    "entities": {"light.living_room": {"state": "on", "brightness": 51}},
                },
            }
        )
        result = parse_architect_response(response_json, hass)
        assert result["intent"] == "scene"
        assert result["scene"]["name"] == "Movie Time"
        assert "scene_yaml" in result

    def test_infers_scene_intent_from_content(self, hass) -> None:
        hass.states.async_set("light.bedroom", "off")
        client = self._make_client(hass)
        response_json = json.dumps(
            {
                "response": "Created it.",
                "scene": {
                    "name": "Bedtime",
                    "entities": {"light.bedroom": {"state": "off"}},
                },
            }
        )
        result = parse_architect_response(response_json, hass)
        assert result["intent"] == "scene"

    def test_invalid_scene_falls_back_to_answer(self, hass) -> None:
        client = self._make_client(hass)
        response_json = json.dumps(
            {
                "intent": "scene",
                "response": "Here it is.",
                "scene": {"name": "", "entities": {}},
            }
        )
        result = parse_architect_response(response_json, hass)
        assert result["intent"] == "answer"
        assert "validation_error" in result

    def test_empty_scene_object_triggers_validation_error(self, hass) -> None:
        """An empty scene dict {} must not silently pass as a valid scene."""
        client = self._make_client(hass)
        response_json = json.dumps(
            {
                "intent": "scene",
                "response": "Here's the scene.",
                "scene": {},
            }
        )
        result = parse_architect_response(response_json, hass)
        assert result["intent"] == "answer"
        assert "validation_error" in result


# ── LLM parse_streamed_response with scene fenced block ──────────────


class TestParseStreamedSceneResponse:
    """Tests that parse_streamed_response handles ```scene``` blocks."""

    def _make_client(self, hass) -> LLMClient:
        from custom_components.selora_ai.providers import create_provider

        provider = create_provider("anthropic", hass, api_key="test-key")
        return LLMClient(hass, provider=provider)

    def test_parses_scene_fenced_block(self, hass) -> None:
        hass.states.async_set("light.living_room", "on")
        client = self._make_client(hass)
        text = (
            "Here's your movie scene.\n\n"
            "```scene\n"
            '{"name": "Movie Time", "entities": {"light.living_room": {"state": "on", "brightness": 51}}}\n'
            "```"
        )
        result = client.parse_streamed_response(text)
        assert result["intent"] == "scene"
        assert result["scene"]["name"] == "Movie Time"
        assert "scene_yaml" in result
        assert "Movie Time" in result["scene_yaml"]

    def test_a_refinement_with_no_prose_does_not_claim_a_creation(self, hass) -> None:
        """The fallback stands in when the model writes nothing of its own.

        A refinement replaces the scene the session already saved — renaming
        one in chat is exactly that — so "Scene created." names the wrong act
        on the card the user is about to accept.
        """
        hass.states.async_set("light.living_room", "on")
        client = self._make_client(hass)
        text = (
            "```scene\n"
            '{"name": "Film Night", "refine_scene_id": "selora_ai_scene_abcd1234",'
            ' "entities": {"light.living_room": {"state": "on"}}}\n'
            "```"
        )
        result = client.parse_streamed_response(text)
        assert result["intent"] == "scene"
        assert result["refine_scene_id"] == "selora_ai_scene_abcd1234"
        assert "created" not in result["response"].lower()

    def test_invalid_scene_block_falls_back(self, hass) -> None:
        client = self._make_client(hass)
        text = 'Sure thing.\n\n```scene\n{"name": "", "entities": {}}\n```'
        result = client.parse_streamed_response(text)
        assert result["intent"] == "answer"
        assert "validation_error" in result

    def test_malformed_json_in_scene_block(self, hass) -> None:
        client = self._make_client(hass)
        text = "Here.\n\n```scene\n{not valid json}\n```"
        result = client.parse_streamed_response(text)
        # Falls back to JSON parser, which treats it as answer
        assert result["intent"] == "answer"

    def test_scene_block_with_trailing_prose_is_actionable(self, hass) -> None:
        """Scene block followed by a trailing summary still produces a proposal.

        Observed in production: cloud models routinely emit ``​​​scene`` then
        continue with a closing summary ("This scene will ensure …") instead
        of ending after the closing fence. Anchoring to end-of-text dropped
        the proposal silently, so the chat showed prose with no Accept card.
        Scene proposals are gated behind Accept, so the worst case for a
        stray informational block is a dismissible card.
        """
        hass.states.async_set("light.living_room", "on")
        client = self._make_client(hass)
        text = (
            "I will create a scene that turns off the light.\n\n"
            "```scene\n"
            '{"name": "Movie Time", "entities": {"light.living_room": {"state": "off"}}}\n'
            "```\n\n"
            "This scene will turn off the living room when activated."
        )
        result = client.parse_streamed_response(text)
        assert result["intent"] == "scene"
        assert result["scene"]["name"] == "Movie Time"
        assert "This scene will turn off" in result["response"]

    def test_terminal_scene_block_with_trailing_whitespace(self, hass) -> None:
        """A scene block at the end with trailing whitespace is still actionable."""
        hass.states.async_set("light.living_room", "on")
        client = self._make_client(hass)
        text = (
            "Here's your scene.\n\n"
            "```scene\n"
            '{"name": "Cozy", "entities": {"light.living_room": {"state": "on"}}}\n'
            "```\n\n"
        )
        result = client.parse_streamed_response(text)
        assert result["intent"] == "scene"


# ── System prompt includes scene instructions ────────────────────────


class TestScenePromptInstructions:
    def _make_client(self, hass) -> LLMClient:
        from custom_components.selora_ai.providers import create_provider

        provider = create_provider("anthropic", hass, api_key="test-key")
        return LLMClient(hass, provider=provider)

    def test_json_prompt_has_scene_intent(self, hass) -> None:
        prompt = build_architect_system_prompt()
        assert '"intent": "scene"' in prompt
        assert '"scene"' in prompt
        assert "SCENE RULES" in prompt
        assert "scene-capable domains" in prompt

    def test_stream_prompt_has_scene_block(self, hass) -> None:
        prompt = build_architect_stream_system_prompt()
        assert "```scene" in prompt
        assert "SCENE RULES" in prompt
        assert '"name"' in prompt
        assert "scene-capable domains" in prompt


class TestAsyncRemoveYamlSceneByEntity:
    """The shared entity/name-based deletion helper for non-Selora scenes."""

    @staticmethod
    def _scenes_path(hass):
        from pathlib import Path

        return Path(hass.config.config_dir) / "scenes.yaml"

    async def _write(self, hass, entries):
        from custom_components.selora_ai.scene_utils import _write_scenes_yaml

        await hass.async_add_executor_job(_write_scenes_yaml, self._scenes_path(hass), entries)

    async def _read(self, hass):
        from custom_components.selora_ai.scene_utils import _read_scenes_yaml

        return await hass.async_add_executor_job(_read_scenes_yaml, self._scenes_path(hass))

    def _register_reload(self, hass):
        calls: list[tuple[str, str]] = []

        async def _reload(call):
            calls.append((call.domain, call.service))

        hass.services.async_register("scene", "reload", _reload)
        return calls

    async def test_deletes_idless_scene_by_name(self, hass) -> None:
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        await self._write(
            hass,
            [{"name": "External Lights", "entities": {"light.x": {"state": "on"}}}],
        )
        hass.states.async_set("scene.external_lights", "scening")
        calls = self._register_reload(hass)

        removed, code, detail = await async_remove_yaml_scene_by_entity(
            hass, "scene.external_lights"
        )

        assert (removed, code, detail) == (True, None, None)
        assert calls == [("scene", "reload")]
        assert await self._read(hass) == []

    async def test_deletes_idbearing_scene(self, hass) -> None:
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        await self._write(hass, [{"id": "abc", "name": "Cozy", "entities": {}}])
        hass.states.async_set("scene.cozy", "scening")
        self._register_reload(hass)

        removed, code, _ = await async_remove_yaml_scene_by_entity(hass, "scene.cozy")

        assert removed is True and code is None
        assert await self._read(hass) == []

    async def test_ambiguous_idless_name_refused(self, hass) -> None:
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        await self._write(
            hass,
            [
                {"name": "Dup", "entities": {}},
                {"name": "Dup", "entities": {}},
            ],
        )
        hass.states.async_set("scene.dup", "scening")
        self._register_reload(hass)

        removed, code, _ = await async_remove_yaml_scene_by_entity(hass, "scene.dup")

        assert removed is False
        assert code == "ambiguous_name"
        # Nothing removed — both entries survive.
        assert len(await self._read(hass)) == 2

    async def test_idless_sharing_a_name_with_an_idbearing_entry_is_refused(self, hass) -> None:
        """Cross-ID name ambiguity must refuse rather than guess.

        HA derives a scene's entity slug from its name, so two same-named entries
        become `scene.<slug>` and `scene.<slug>_2` with nothing in the file saying
        which got which. `resolve_yaml_scene_entity_id`'s name-slug branch returns
        the slug whenever *a* state exists there, so the id-less entry (listed
        first) matches an entity the id-bearing entry actually owns — deleting on
        that basis removes the row the caller did not select.
        """
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        await self._write(
            hass,
            [
                # Id-less, FIRST in the file, so it wins the entity match.
                {"name": "Movie Night", "entities": {"light.a": {"state": "on"}}},
                # Same name, id-bearing — the entity the caller actually picked.
                {"id": "abc", "name": "Movie Night", "entities": {"light.b": {"state": "on"}}},
            ],
        )
        hass.states.async_set("scene.movie_night", "scening")
        self._register_reload(hass)

        removed, code, _ = await async_remove_yaml_scene_by_entity(hass, "scene.movie_night")

        assert removed is False
        assert code == "ambiguous_name"
        # Neither row deleted — the destructive guess is what we're preventing.
        assert len(await self._read(hass)) == 2

    async def test_confirmed_name_path_also_refuses_cross_id_ambiguity(self, hass) -> None:
        """The chat delete-confirmation path shares the same resolver, so a
        confirmed name fingerprint must not delete under the same ambiguity."""
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        await self._write(
            hass,
            [
                {"name": "Movie Night", "entities": {}},
                {"id": "abc", "name": "Movie Night", "entities": {}},
            ],
        )
        hass.states.async_set("scene.movie_night", "scening")
        self._register_reload(hass)

        removed, code, _ = await async_remove_yaml_scene_by_entity(
            hass, "scene.movie_night", expected_name="Movie Night"
        )

        assert removed is False
        assert code == "ambiguous_name"
        assert len(await self._read(hass)) == 2

    async def test_not_yaml_managed(self, hass) -> None:
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        await self._write(hass, [])
        hass.states.async_set("scene.from_integration", "scening")
        self._register_reload(hass)

        removed, code, _ = await async_remove_yaml_scene_by_entity(hass, "scene.from_integration")

        assert removed is False
        assert code == "not_yaml_managed"

    async def test_entity_not_found(self, hass) -> None:
        from custom_components.selora_ai.scene_utils import async_remove_yaml_scene_by_entity

        removed, code, _ = await async_remove_yaml_scene_by_entity(hass, "scene.ghost")

        assert removed is False
        assert code == "not_found"


# ── Where scene creation lives, and why it is not a chat tool ───────────────


def test_chat_has_no_create_scene_tool_on_purpose() -> None:
    """MCP has `selora_create_scene`, which writes to SceneStore and
    scenes.yaml on the spot. That is right there — MCP has no panel, so no card
    — and wrong in chat, where a scene is PROPOSED and the user accepts it from
    a card with the YAML in front of them, exactly as an automation is.

    Adding the MCP tool to the chat surface would give scene creation two paths
    that drift, and would write without the review the composer exists to
    provide. So the absence is deliberate, and this test says so.
    """
    from custom_components.selora_ai.mcp_server import definitions as mcp_definitions
    from custom_components.selora_ai.tool_registry import CHAT_TOOLS

    chat = {t.name for t in CHAT_TOOLS}
    assert "create_scene" not in chat
    assert "delete_scene" in chat
    assert "selora_create_scene" in {t.name for t in mcp_definitions._TOOL_DEFINITIONS}


def test_the_scene_tools_name_the_route_that_does_create_one() -> None:
    """Not finding a create-scene tool is what made the model answer "scene
    creation isn't available in the connected Home Assistant tools" — to a user
    who had already made scenes from the composer. A model searching the tool
    list for "scene" finds these two, so the answer belongs in them."""
    from custom_components.selora_ai.tool_registry import TOOL_MAP

    for tool in ("execute_command", "delete_scene"):
        description = TOOL_MAP[tool].description
        assert "no tool" in description
        assert "intent 'scene'" in description


def test_scenes_are_activated_through_execute_command() -> None:
    """A dedicated activate_scene chat tool was scene.turn_on under a second
    name; execute_command's allowlist already carries it."""
    from custom_components.selora_ai.tool_registry import TOOL_MAP

    assert "activate_scene" not in TOOL_MAP
    assert "scene.turn_on" in TOOL_MAP["execute_command"].description


def test_a_restore_copy_takes_the_scene_tools_terms() -> None:
    """The display prefix comes off, or create_scene would add it twice; id and
    editor metadata go, since no tool takes them."""
    from custom_components.selora_ai.scene_utils import _restorable

    entry = {
        "id": "selora_ai_scene_1",
        "name": "[Selora AI] Evening",
        "icon": "mdi:sofa",
        "entities": {"light.lamp": {"state": "on"}},
        "metadata": {"light.lamp": {"entity_only": True}},
    }

    assert _restorable(entry, selora=True) == {
        "name": "Evening",
        "icon": "mdi:sofa",
        "entities": {"light.lamp": {"state": "on"}},
        # Flagged for the tool to say so, rather than dropped silently.
        "_left_out": ["metadata"],
    }
