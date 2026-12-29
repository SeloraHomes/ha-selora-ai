"""Comprehensive unit tests for automation_utils module."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from custom_components.selora_ai.automation_utils import (
    AutomationsYamlError,
    _collect_referenced_resources,
    _looks_like_spoken_text,
    _parse_automation_yaml,
    _quote_yaml_booleans,
    _read_automations_yaml,
    _rescue_tts_speak_speaker,
    _resolve_tts_engine,
    _retarget_tts_speak_engine,
    _rewrite_announcements,
    _rewrite_legacy_tts_say,
    _rewrite_spoken_play_media,
    _rewrite_tts_media_source,
    _tts_engine_usable,
    _tts_speak_speaker_error,
    _write_automations_yaml,
    assess_automation_risk,
    async_cleanup_orphaned_entities,
    async_create_automation,
    async_delete_automation,
    async_delete_automations_batch,
    async_toggle_automation,
    async_update_automation,
    build_service_feedback,
    count_selora_automations,
    find_stale_automations,
    get_selora_automation_cap,
    validate_action_services,
    validate_automation_payload,
)
from custom_components.selora_ai.const import (
    AUTOMATION_CAP_CEILING,
    AUTOMATION_CAP_FLOOR,
    AUTOMATION_ID_PREFIX,
)

from .registry_view import DeviceRegistryView

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mock_automation_store() -> MagicMock:
    """Return a mock AutomationStore with the methods used by CRUD functions."""
    store = MagicMock()
    store.add_version = AsyncMock()
    store.async_observe = AsyncMock(return_value=False)
    store.purge_record = AsyncMock()
    return store


# ===================================================================
# validate_automation_payload
# ===================================================================


class TestValidateAutomationPayload:
    """Tests for validate_automation_payload."""

    # -- rejection cases --------------------------------------------------

    @pytest.mark.parametrize(
        "payload",
        [None, "string", 42, [], True],
        ids=["none", "string", "int", "list", "bool"],
    )
    def test_rejects_non_dict(self, payload: Any) -> None:
        ok, msg, result = validate_automation_payload(payload)
        assert ok is False
        assert msg == "automation payload must be an object"
        assert result is None

    @pytest.mark.parametrize(
        "alias_value",
        [None, "", "   "],
        ids=["missing", "empty", "whitespace"],
    )
    def test_rejects_missing_or_empty_alias(self, alias_value: str | None) -> None:
        payload: dict[str, Any] = {"trigger": [{"platform": "time"}], "action": [{"action": "x"}]}
        if alias_value is not None:
            payload["alias"] = alias_value
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is False
        assert msg == "automation alias is required"

    def test_rejects_no_triggers(self) -> None:
        ok, msg, _ = validate_automation_payload({"alias": "Test", "action": [{"action": "x"}]})
        assert ok is False
        assert msg == "automation must include at least one trigger"

    def test_rejects_no_actions(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {"alias": "Test", "trigger": [{"platform": "time"}]}
        )
        assert ok is False
        assert msg == "automation must include at least one action"

    def test_rejects_non_dict_trigger(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {"alias": "Test", "trigger": ["bad"], "action": [{"action": "x"}]}
        )
        assert ok is False
        assert msg == "all triggers must be objects"

    def test_rejects_non_dict_action(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {"alias": "Test", "trigger": [{"platform": "time"}], "action": ["bad"]}
        )
        assert ok is False
        assert msg == "all actions must be objects"

    def test_rejects_non_dict_condition(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "Test",
                "trigger": [{"platform": "time"}],
                "action": [{"action": "x"}],
                "condition": ["bad"],
            }
        )
        assert ok is False
        assert msg == "all conditions must be objects"

    def test_rejects_trigger_without_platform(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {"alias": "Test", "trigger": [{"event": "sunset"}], "action": [{"action": "x"}]}
        )
        assert ok is False
        assert msg == "each trigger must include a platform"

    def test_rejects_platform_and_trigger_both_present(self) -> None:
        """HA rejects `{platform: zha, trigger: zha_event}` — validator must too."""
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "Conflict",
                "trigger": [{"platform": "zha", "trigger": "zha_event"}],
                "action": [{"action": "light.turn_on"}],
            }
        )
        assert ok is False
        assert "both 'platform' and 'trigger'" in msg

    def test_accepts_integration_provided_no_dot_platform(self) -> None:
        """Integrations register their own platforms (e.g. LiteJet, Tasmota)
        without the dot-form. Validator must not block them — HA will catch
        a truly invalid platform at reload."""
        payload = {
            "alias": "LiteJet",
            "trigger": [{"platform": "litejet", "number": 1}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is True, msg

    def test_rejects_event_trigger_without_event_type(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "EventNoType",
                "trigger": [{"platform": "event"}],
                "action": [{"action": "light.turn_on"}],
            }
        )
        assert ok is False
        assert "event trigger requires 'event_type'" in msg

    def test_accepts_zha_event_trigger(self) -> None:
        payload = {
            "alias": "ZHA",
            "trigger": [
                {
                    "platform": "event",
                    "event_type": "zha_event",
                    "event_data": {"command": "single"},
                }
            ],
            "action": [{"action": "scene.turn_on", "target": {"entity_id": "scene.x"}}],
        }
        ok, msg, result = validate_automation_payload(payload)
        assert ok is True, msg
        assert result["triggers"][0]["event_type"] == "zha_event"

    def test_rejects_device_trigger_without_device_id(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "DevNoId",
                "trigger": [{"platform": "device", "domain": "button", "type": "pressed"}],
                "action": [{"action": "light.turn_on"}],
            }
        )
        assert ok is False
        assert "device trigger requires 'device_id'" in msg

    def test_rejects_device_trigger_with_slug_device_id(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "DevSlug",
                "trigger": [
                    {
                        "platform": "device",
                        "device_id": "smart_button_master_bedroom",
                        "domain": "button",
                        "type": "pressed",
                    }
                ],
                "action": [{"action": "light.turn_on"}],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    @pytest.mark.parametrize(
        "dotted_value",
        ["timer.finished", "schedule.turned_on", "shelly.click"],
    )
    def test_rejects_dotted_trigger_type(self, dotted_value: str) -> None:
        """`{trigger: "timer.finished"}` / `{platform: "timer.finished"}` are
        not valid HA trigger types — those are event names, surfaced via
        `{platform: event, event_type: "..."}` or a state trigger on the
        entity. The validator must reject both with a helpful message."""
        for key in ("trigger", "platform"):
            payload = {
                "alias": "Dotted",
                "triggers": [{key: dotted_value}],
                "actions": [{"action": "light.turn_on"}],
            }
            ok, msg, _ = validate_automation_payload(payload)
            assert ok is False, f"key={key}"
            assert "not a valid trigger type" in msg
            assert "event_type" in msg

    def test_coerces_new_schema_trigger_key_for_plain_platform(self) -> None:
        """`{trigger: "state"}` (HA 2024.10+ canonical key) is kept as-is.
        Downstream consumers — chk_trigger_* benchmark checks, the panel
        renderer, parsers.py auto-correct — all read `trigger:`, not
        `platform:`. Normalising backward to `platform:` would break them."""
        payload = {
            "alias": "NewKeyPlain",
            "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
            "actions": [{"action": "light.turn_on"}],
        }
        ok, msg, result = validate_automation_payload(payload)
        assert ok is True, msg
        assert result["triggers"][0]["trigger"] == "state"
        assert "platform" not in result["triggers"][0]

    def test_accepts_device_trigger_with_hex_device_id(self) -> None:
        """No hass → registry check skipped; hex shape still passes."""
        payload = {
            "alias": "DevHex",
            "trigger": [
                {
                    "platform": "device",
                    "device_id": "75fafa7181a925c27d66f3f48c1971da",
                    "domain": "button",
                    "type": "pressed",
                }
            ],
            "action": [{"action": "light.turn_on"}],
        }
        ok, msg, result = validate_automation_payload(payload)
        assert ok is True, msg
        assert result["triggers"][0]["device_id"] == "75fafa7181a925c27d66f3f48c1971da"

    # -- condition gates --------------------------------------------------

    def test_accepts_integration_provided_condition_type(self) -> None:
        """Integrations register their own condition platforms (e.g. MQTT).
        Validator must not block them — HA will catch a truly invalid type
        at reload."""
        payload = {
            "alias": "MQTTCond",
            "trigger": [{"platform": "time", "at": "08:00:00"}],
            "condition": [{"condition": "mqtt", "topic": "home/state", "payload": "ready"}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is True, msg

    def test_rejects_device_condition_with_slug_device_id(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "DevCondSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "condition": [
                    {
                        "condition": "device",
                        "device_id": "kitchen_button",
                        "domain": "binary_sensor",
                        "type": "is_on",
                    }
                ],
                "action": [{"action": "light.turn_on"}],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_rejects_slug_device_id_inside_logical_group(self) -> None:
        """Slug device_id buried in `and:` must still be caught."""
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "NestedSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "condition": [
                    {
                        "condition": "and",
                        "conditions": [
                            {
                                "condition": "device",
                                "device_id": "kitchen_button",
                                "domain": "binary_sensor",
                                "type": "is_on",
                            }
                        ],
                    }
                ],
                "action": [{"action": "light.turn_on"}],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_accepts_shorthand_logical_condition(self) -> None:
        """`{or: [...]}` shorthand must not be flagged as missing condition field."""
        payload = {
            "alias": "Shorthand",
            "trigger": [{"platform": "time", "at": "08:00:00"}],
            "condition": [
                {
                    "or": [
                        {"condition": "state", "entity_id": "light.x", "state": "on"},
                    ]
                }
            ],
            "action": [{"action": "light.turn_on"}],
        }
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is True, msg

    def test_rejects_slug_device_id_in_choose_branch(self) -> None:
        """`choose[].conditions` is a valid HA spot for conditions — slug
        device_id buried there must still be rejected."""
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "ChooseSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "action": [
                    {
                        "choose": [
                            {
                                "conditions": [
                                    {
                                        "condition": "device",
                                        "device_id": "kitchen_button",
                                        "domain": "binary_sensor",
                                        "type": "is_on",
                                    }
                                ],
                                "sequence": [{"action": "light.turn_on"}],
                            }
                        ]
                    }
                ],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_rejects_slug_device_id_in_if_then(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "IfSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "action": [
                    {
                        "if": [
                            {
                                "condition": "device",
                                "device_id": "kitchen_button",
                                "domain": "binary_sensor",
                                "type": "is_on",
                            }
                        ],
                        "then": [{"action": "light.turn_on"}],
                    }
                ],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_rejects_slug_device_id_in_repeat_while(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "RepeatSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "action": [
                    {
                        "repeat": {
                            "while": [
                                {
                                    "condition": "device",
                                    "device_id": "kitchen_button",
                                    "domain": "binary_sensor",
                                    "type": "is_on",
                                }
                            ],
                            "sequence": [{"action": "light.turn_on"}],
                        }
                    }
                ],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_accepts_template_shorthand_condition_in_if(self) -> None:
        """HA accepts a bare template string as a condition entry."""
        payload = {
            "alias": "TemplateShorthand",
            "trigger": [{"platform": "time", "at": "08:00:00"}],
            "action": [
                {
                    "if": ["{{ is_state('input_boolean.away', 'on') }}"],
                    "then": [{"action": "light.turn_on"}],
                }
            ],
        }
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is True, msg

    def test_accepts_template_shorthand_in_choose_conditions(self) -> None:
        payload = {
            "alias": "TemplateChoose",
            "trigger": [{"platform": "time", "at": "08:00:00"}],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": ["{{ is_state('sun.sun', 'below_horizon') }}"],
                            "sequence": [{"action": "light.turn_on"}],
                        }
                    ]
                }
            ],
        }
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is True, msg

    def test_rejects_slug_device_id_in_wait_for_trigger(self) -> None:
        """`wait_for_trigger` embeds full trigger dicts — slug device_id
        inside must be caught with the same gate as top-level triggers."""
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "WaitSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "action": [
                    {
                        "wait_for_trigger": [
                            {
                                "platform": "device",
                                "device_id": "kitchen_button",
                                "domain": "button",
                                "type": "pressed",
                            }
                        ],
                    },
                    {"action": "light.turn_on"},
                ],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_rejects_platform_trigger_conflict_in_wait_for_trigger(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "WaitConflict",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "action": [
                    {
                        "wait_for_trigger": [{"platform": "zha", "trigger": "zha_event"}],
                    },
                    {"action": "light.turn_on"},
                ],
            }
        )
        assert ok is False
        assert "both 'platform' and 'trigger'" in msg

    def test_rejects_slug_device_id_in_inline_action_condition(self) -> None:
        ok, msg, _ = validate_automation_payload(
            {
                "alias": "InlineSlug",
                "trigger": [{"platform": "time", "at": "08:00:00"}],
                "action": [
                    {
                        "condition": "device",
                        "device_id": "kitchen_button",
                        "domain": "binary_sensor",
                        "type": "is_on",
                    },
                    {"action": "light.turn_on"},
                ],
            }
        )
        assert ok is False
        assert "32-char hex" in msg

    def test_accepts_logical_with_singular_dict_conditions(self) -> None:
        payload = {
            "alias": "SingularDict",
            "trigger": [{"platform": "time", "at": "08:00:00"}],
            "condition": [
                {
                    "condition": "and",
                    "conditions": {
                        "condition": "state",
                        "entity_id": "light.x",
                        "state": "on",
                    },
                }
            ],
            "action": [{"action": "light.turn_on"}],
        }
        ok, msg, _ = validate_automation_payload(payload)
        assert ok is True, msg

    # -- success / normalization ------------------------------------------

    def test_valid_automation_returns_normalized(self, sample_automation: dict) -> None:
        ok, msg, result = validate_automation_payload(sample_automation)
        assert ok is True
        assert msg == ""
        assert result is not None
        assert result["alias"] == "Test automation"
        assert result["mode"] == "single"
        assert isinstance(result["triggers"], list)
        assert isinstance(result["actions"], list)
        assert isinstance(result["conditions"], list)

    def test_uses_triggers_key(self) -> None:
        payload = {
            "alias": "Alt",
            "triggers": [{"platform": "sun", "event": "sunset"}],
            "actions": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert len(result["triggers"]) == 1

    def test_wraps_single_trigger_in_list(self) -> None:
        payload = {
            "alias": "Single",
            "trigger": {"platform": "time", "at": "08:00"},
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert isinstance(result["triggers"], list)
        assert len(result["triggers"]) == 1

    def test_wraps_single_action_in_list(self) -> None:
        payload = {
            "alias": "Single",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": {"action": "light.turn_on"},
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert isinstance(result["actions"], list)

    def test_wraps_single_condition_in_list(self) -> None:
        payload = {
            "alias": "Cond",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "condition": {"condition": "state", "entity_id": "light.x", "state": "on"},
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert isinstance(result["conditions"], list)
        assert len(result["conditions"]) == 1

    def test_normalises_legacy_platform_to_trigger_key(self) -> None:
        """Legacy ``platform: state`` form is normalised to the canonical
        ``trigger: state`` form. Reverse direction from earlier behaviour
        — see the doc on test_coerces_new_schema_trigger_key_for_plain_platform."""
        payload = {
            "alias": "Rename",
            "trigger": [{"platform": "state", "entity_id": "light.x"}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["trigger"] == "state"
        assert "platform" not in result["triggers"][0]

    def test_drops_empty_platform_when_trigger_key_is_valid(self) -> None:
        """An LLM occasionally emits ``trigger: <valid>`` alongside an
        empty ``platform: ""``. The normalised payload must drop the
        legacy key — HA's reload-time validator rejects the extra
        legacy field even though the local schema would accept it,
        and the automation would then silently fail to load."""
        payload = {
            "alias": "EmptyLegacy",
            "trigger": [{"trigger": "state", "platform": "", "entity_id": "light.x"}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["trigger"] == "state"
        assert "platform" not in result["triggers"][0]

    # -- boolean / None / numeric coercion --------------------------------

    def test_coerces_boolean_true_to_on(self) -> None:
        payload = {
            "alias": "Bool",
            "trigger": [{"platform": "state", "entity_id": "light.x", "to": True}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["to"] == "on"

    def test_coerces_boolean_false_to_off(self) -> None:
        payload = {
            "alias": "Bool",
            "trigger": [{"platform": "state", "entity_id": "light.x", "from": False}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["from"] == "off"

    def test_keeps_none_to_from_on_a_state_trigger(self) -> None:
        """These are kept, not stripped. HA's state trigger derives

            match_all = all(k not in config for k in (from, not_from, to, not_to))

        from key PRESENCE, and `match_all` is what lets an attribute-only
        update fire the trigger — so `to: null` means "any state change, but
        not attribute churn" and removing the key means "fire on attribute
        changes too". Stripping them made a trigger written to be quiet fire
        every time a light reported its brightness.
        """
        payload = {
            "alias": "NoneVal",
            "trigger": [{"platform": "state", "entity_id": "light.x", "to": None, "from": None}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["to"] is None
        assert result["triggers"][0]["from"] is None

    def test_stringifies_numeric_to_from(self) -> None:
        payload = {
            "alias": "Numeric",
            "trigger": [{"platform": "state", "entity_id": "sensor.x", "to": 42, "from": 3.14}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["to"] == "42"
        assert result["triggers"][0]["from"] == "3.14"

    def test_default_mode_is_single(self) -> None:
        payload = {
            "alias": "NoMode",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["mode"] == "single"

    def test_preserves_explicit_mode(self) -> None:
        payload = {
            "alias": "Queued",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "mode": "queued",
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["mode"] == "queued"

    def test_invalid_mode_falls_back_to_single(self) -> None:
        payload = {
            "alias": "BadMode",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "mode": "bogus_mode",
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["mode"] == "single"

    def test_preserves_initial_state_true(self) -> None:
        payload = {
            "alias": "Enabled",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "initial_state": True,
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["initial_state"] is True

    def test_preserves_initial_state_false(self) -> None:
        payload = {
            "alias": "Disabled",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "initial_state": False,
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["initial_state"] is False

    def test_omits_initial_state_when_not_provided(self) -> None:
        payload = {
            "alias": "NoState",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert "initial_state" not in result

    def test_omits_initial_state_when_non_bool(self) -> None:
        payload = {
            "alias": "StringState",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "initial_state": "yes",
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert "initial_state" not in result

    # -- condition state coercion -----------------------------------------

    def test_coerces_condition_state_true_to_on(self) -> None:
        payload = {
            "alias": "CondBool",
            "trigger": [{"platform": "state", "entity_id": "binary_sensor.x"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [
                {"condition": "state", "entity_id": "binary_sensor.motion", "state": True}
            ],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["conditions"][0]["state"] == "on"

    def test_coerces_condition_state_false_to_off(self) -> None:
        payload = {
            "alias": "CondBool",
            "trigger": [{"platform": "state", "entity_id": "binary_sensor.x"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [
                {"condition": "state", "entity_id": "binary_sensor.motion", "state": False}
            ],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["conditions"][0]["state"] == "off"

    def test_leaves_condition_state_string_unchanged(self) -> None:
        payload = {
            "alias": "CondStr",
            "trigger": [{"platform": "state", "entity_id": "binary_sensor.x"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [{"condition": "state", "entity_id": "sensor.temp", "state": "25.5"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["conditions"][0]["state"] == "25.5"

    # -- time condition coercion ------------------------------------------

    def test_coerces_time_condition_integer_after_before(self) -> None:
        payload = {
            "alias": "TimeInt",
            "trigger": [{"platform": "state", "entity_id": "binary_sensor.x"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [{"condition": "time", "after": 75600, "before": 79200}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["conditions"][0]["after"] == "21:00:00"
        assert result["conditions"][0]["before"] == "22:00:00"

    def test_leaves_time_condition_string_unchanged(self) -> None:
        payload = {
            "alias": "TimeStr",
            "trigger": [{"platform": "state", "entity_id": "binary_sensor.x"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [{"condition": "time", "after": "21:00:00", "before": "22:00:00"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["conditions"][0]["after"] == "21:00:00"
        assert result["conditions"][0]["before"] == "22:00:00"

    # -- time trigger `at` coercion ---------------------------------------

    def test_coerces_time_trigger_integer_at(self) -> None:
        payload = {
            "alias": "TrigTimeInt",
            "trigger": [{"platform": "time", "at": 81000}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["at"] == "22:30:00"

    def test_coerces_time_trigger_at_midnight(self) -> None:
        payload = {
            "alias": "Midnight",
            "trigger": [{"platform": "time", "at": 0}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["at"] == "00:00:00"

    def test_leaves_time_trigger_string_at_unchanged(self) -> None:
        payload = {
            "alias": "TrigTimeStr",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["at"] == "07:00:00"

    # -- duration `for` coercion ------------------------------------------

    def test_coerces_duration_for_integer_to_dict_in_trigger(self) -> None:
        payload = {
            "alias": "ForInt",
            "trigger": [{"platform": "state", "entity_id": "light.x", "to": "on", "for": 300}],
            "action": [{"action": "light.turn_on"}],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["triggers"][0]["for"] == {"seconds": 300}

    def test_coerces_duration_for_integer_to_dict_in_condition(self) -> None:
        payload = {
            "alias": "ForCond",
            "trigger": [{"platform": "state", "entity_id": "light.x"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [
                {"condition": "state", "entity_id": "light.x", "state": "on", "for": 600}
            ],
        }
        ok, _, result = validate_automation_payload(payload)
        assert ok is True
        assert result["conditions"][0]["for"] == {"seconds": 600}


# ===================================================================
# validate_action_services
# ===================================================================


class TestValidateActionDomains:
    """Tests for non-actionable domain rejection in validate_automation_payload (#91).

    When ``hass`` is passed, the validator rejects actions that target domains
    with no services registered in HA's service registry (sensor, binary_sensor,
    device_tracker, person, etc.).  When ``hass`` is ``None`` the check is
    skipped — callers must either pass hass or call ``validate_action_services``.
    """

    @staticmethod
    def _hass_with_services() -> MagicMock:
        registry: dict[str, set[str]] = {
            "light": {"turn_on", "turn_off"},
            "switch": {"turn_on", "turn_off"},
            "notify": {"persistent_notification", "notify"},
            "homeassistant": {"turn_on", "turn_off", "toggle"},
        }
        mock_hass = MagicMock()
        mock_hass.services.has_service.side_effect = lambda domain, service: (
            service in registry.get(domain, set())
        )
        mock_hass.services.async_services_for_domain.side_effect = lambda domain: (
            {svc: {} for svc in registry[domain]} if domain in registry else {}
        )
        return mock_hass

    def test_binary_sensor_action_target_rejected(self) -> None:
        """Action targeting binary_sensor entity should be rejected."""
        payload = {
            "alias": "Bad",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "binary_sensor.turn_on",
                    "target": {"entity_id": "binary_sensor.motion"},
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass_with_services())
        assert not valid
        assert "non-existent service" in reason.lower()

    def test_sensor_action_target_rejected(self) -> None:
        """Action targeting sensor entity should be rejected."""
        payload = {
            "alias": "Bad",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "sensor.turn_on",
                    "target": {"entity_id": "sensor.temperature"},
                }
            ],
        }
        valid, _, _ = validate_automation_payload(payload, self._hass_with_services())
        assert not valid

    def test_notify_action_allowed(self) -> None:
        """notify.* services should be allowed (always available in HA)."""
        payload = {
            "alias": "Good",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "notify.persistent_notification",
                    "data": {"message": "hello"},
                }
            ],
        }
        valid, _, _ = validate_automation_payload(payload, self._hass_with_services())
        assert valid

    def test_light_action_allowed(self) -> None:
        """light.* actions with light entity targets should be accepted."""
        payload = {
            "alias": "Good",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "light.turn_on",
                    "target": {"entity_id": "light.kitchen"},
                }
            ],
        }
        valid, _, _ = validate_automation_payload(payload, self._hass_with_services())
        assert valid

    def test_no_hass_skips_domain_check(self) -> None:
        """Without hass, the domain check is skipped (structural validation only)."""
        payload = {
            "alias": "Skips domain check",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "sensor.turn_on",
                    "target": {"entity_id": "sensor.temperature"},
                }
            ],
        }
        valid, _, _ = validate_automation_payload(payload)
        assert valid

    def test_cross_domain_action_targeting_read_only_entity_rejected(self) -> None:
        """homeassistant.turn_on targeting binary_sensor.motion should be rejected."""
        payload = {
            "alias": "Cross-domain bad",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "homeassistant.turn_on",
                    "target": {"entity_id": "binary_sensor.motion"},
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass_with_services())
        assert not valid
        assert "read-only domain" in reason.lower()

    def test_cross_domain_action_targeting_actionable_entity_allowed(self) -> None:
        """homeassistant.turn_on targeting light.kitchen should be accepted."""
        payload = {
            "alias": "Cross-domain good",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "homeassistant.turn_on",
                    "target": {"entity_id": "light.kitchen"},
                }
            ],
        }
        valid, _, _ = validate_automation_payload(payload, self._hass_with_services())
        assert valid


class TestValidateEntityReferences:
    """Tests for entity_id existence validation in validate_automation_payload.

    Catches LLM hallucinations like ``script.expose_to_siri`` (no such script)
    or stale ``automation.*`` references before the broken automation is
    written to ``automations.yaml`` and surfaces as "unavailable".
    """

    @staticmethod
    def _hass(known_entity_ids: set[str], registry_entity_ids: set[str] | None = None) -> MagicMock:
        """Build a mock hass whose state machine and entity registry know the given IDs.

        ``known_entity_ids`` populates :attr:`hass.states`. ``registry_entity_ids``
        (defaults to the same set) populates the entity registry — entities that
        exist in the registry but currently have no state still count as known.
        """
        if registry_entity_ids is None:
            registry_entity_ids = known_entity_ids
        service_registry: dict[str, set[str]] = {
            "light": {"turn_on", "turn_off"},
            "switch": {"turn_on", "turn_off"},
            "script": {"turn_on", "turn_off", "expose_to_siri"},
            "automation": {"turn_on", "turn_off", "trigger"},
            "homeassistant": {"turn_on", "turn_off", "toggle"},
        }
        hass = MagicMock()
        hass.services.has_service.side_effect = lambda domain, service: (
            service in service_registry.get(domain, set())
        )
        hass.services.async_services_for_domain.side_effect = lambda domain: (
            {svc: {} for svc in service_registry[domain]} if domain in service_registry else {}
        )
        hass.states.get.side_effect = lambda eid: MagicMock() if eid in known_entity_ids else None
        return hass

    @pytest.fixture(autouse=True)
    def _patch_entity_registry(self, monkeypatch: pytest.MonkeyPatch) -> list[set[str]]:
        """Patch er.async_get so we can control the registry per test."""
        registry_ids: set[str] = set()

        def _fake_async_get(_hass: Any) -> Any:
            reg = MagicMock()
            reg.async_get.side_effect = lambda eid: MagicMock() if eid in registry_ids else None
            return reg

        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils.er.async_get",
            _fake_async_get,
        )
        self._registry_ids = registry_ids
        return [registry_ids]

    def _set_registry(self, ids: set[str]) -> None:
        self._registry_ids.clear()
        self._registry_ids.update(ids)

    def test_rejects_unknown_action_target_entity(self) -> None:
        """Action targeting an entity that does not exist is rejected."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Hallucinated entity",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "script.turn_on",
                    "target": {"entity_id": "script.expose_to_siri"},
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass(set()))
        assert not valid
        assert "unknown entity_id" in reason
        assert "script.expose_to_siri" in reason

    def test_rejects_unknown_trigger_entity(self) -> None:
        """Trigger referencing a non-existent entity is rejected."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Bad trigger",
            "trigger": [{"platform": "state", "entity_id": "automation.ghost", "to": "on"}],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "automation.ghost" in reason

    def test_rejects_unknown_condition_entity(self) -> None:
        """Condition referencing a non-existent entity is rejected."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Bad condition",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "condition": [{"condition": "state", "entity_id": "switch.phantom", "state": "on"}],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "switch.phantom" in reason

    def test_accepts_when_all_entities_known(self) -> None:
        """When every referenced entity exists, validation passes."""
        self._set_registry({"light.kitchen", "switch.foyer"})
        payload = {
            "alias": "All known",
            "trigger": [{"platform": "state", "entity_id": "switch.foyer", "to": "on"}],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(
            payload, self._hass({"light.kitchen", "switch.foyer"})
        )
        assert valid, reason

    def test_registry_only_entity_accepted(self) -> None:
        """Entity in registry but without current state is treated as known."""
        # state machine has nothing; registry has the entity (disabled / no
        # state yet). Should still pass — the entity is real.
        self._set_registry({"switch.foyer", "light.kitchen"})
        payload = {
            "alias": "Disabled entity",
            "trigger": [{"platform": "state", "entity_id": "switch.foyer", "to": "on"}],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass(set()))
        assert valid, reason

    def test_template_entity_id_skipped(self) -> None:
        """Templated entity_id values are not checked against the registry."""
        self._set_registry(set())
        payload = {
            "alias": "Templated",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "light.turn_on",
                    "target": {"entity_id": "{{ states('input_text.target') }}"},
                }
            ],
        }
        valid, _, _ = validate_automation_payload(payload, self._hass(set()))
        assert valid

    def test_no_hass_skips_entity_check(self) -> None:
        """Without hass, entity existence is not validated."""
        payload = {
            "alias": "No hass",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.phantom"}}],
        }
        valid, _, _ = validate_automation_payload(payload)
        assert valid

    def test_comma_separated_entity_id_split_before_lookup(self) -> None:
        """HA's legacy ``entity_id: "a, b"`` shorthand must be split, not looked
        up as a single combined string. Each ID is checked individually."""
        self._set_registry({"light.kitchen", "light.dining"})
        payload = {
            "alias": "Comma form",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "light.turn_on",
                    "target": {"entity_id": "light.kitchen, light.dining"},
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(
            payload, self._hass({"light.kitchen", "light.dining"})
        )
        assert valid, reason

    def test_comma_separated_entity_id_partial_unknown_rejected(self) -> None:
        """If one half of a comma-separated entity_id is missing, only that
        half should be reported — proving the split happened."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Comma form partial",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "light.turn_on",
                    "target": {"entity_id": "light.kitchen, light.phantom"},
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "light.phantom" in reason
        assert "light.kitchen" not in reason

    def test_event_data_entity_id_field_not_validated(self) -> None:
        """event_data is integration-defined match data, not an HA entity ref.

        A ``platform: event`` trigger with ``event_data: {entity_id: "..."}``
        means "fire only when the event payload's entity_id field equals this
        value" — the value is opaque to HA's state machine and may be an
        integration identifier (e.g. ``my_integration.some_id``) that is not
        a registered entity. Validating it would falsely reject the payload.
        """
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Event with entity_id payload",
            "trigger": [
                {
                    "platform": "event",
                    "event_type": "my_integration_event",
                    "event_data": {"entity_id": "my_integration.not_a_state_entity"},
                }
            ],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert valid, reason

    def test_choose_branch_entity_validated(self) -> None:
        """``choose`` branches are real control-flow — entities inside their
        ``sequence`` are still validated."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Choose phantom",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {
                                    "condition": "state",
                                    "entity_id": "light.kitchen",
                                    "state": "on",
                                }
                            ],
                            "sequence": [
                                {
                                    "action": "light.turn_off",
                                    "target": {"entity_id": "light.phantom"},
                                }
                            ],
                        }
                    ]
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "light.phantom" in reason

    def test_nested_condition_group_singular_dict_validated(self) -> None:
        """HA accepts ``conditions: {condition: state, ...}`` (singular dict)
        inside an and/or/not group. The walker must coerce to a list so the
        nested condition's entity_id is still checked — otherwise a phantom
        entity inside an ``and`` block slips past validation."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Nested singular condition",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "condition": [
                {
                    "condition": "and",
                    "conditions": {
                        "condition": "state",
                        "entity_id": "switch.phantom",
                        "state": "on",
                    },
                }
            ],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "switch.phantom" in reason

    def test_condition_as_action_step_validated(self) -> None:
        """HA allows a condition block to appear as an action step (inline
        guard). Entity references inside that step must still be validated
        — otherwise a hallucinated entity hidden in an action-step
        condition passes the unknown-entity check."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Inline condition action",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "condition": "or",
                    "conditions": [
                        {
                            "condition": "state",
                            "entity_id": "lock.phantom",
                            "state": "unlocked",
                        }
                    ],
                },
                {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}},
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "lock.phantom" in reason

    def test_shorthand_logical_condition_validated(self) -> None:
        """HA's shorthand logical syntax (``{or: [...]}``, ``{and: [...]}``,
        ``{not: [...]}``) is valid and references real entities. The walker
        must descend into those operator keys; otherwise a hallucinated
        entity nested inside ``or:`` slips past validation."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Shorthand or",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "condition": [
                {
                    "or": [
                        {
                            "condition": "state",
                            "entity_id": "lock.phantom",
                            "state": "unlocked",
                        }
                    ]
                }
            ],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "lock.phantom" in reason

    def test_wait_for_trigger_entity_validated(self) -> None:
        """wait_for_trigger embeds trigger dicts whose entity_id is a real
        state reference — phantom entities inside it must still be caught."""
        self._set_registry({"light.kitchen"})
        payload = {
            "alias": "Wait for phantom motion",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "wait_for_trigger": [
                        {
                            "platform": "state",
                            "entity_id": "binary_sensor.phantom_motion",
                            "to": "on",
                        }
                    ]
                },
                {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}},
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass({"light.kitchen"}))
        assert not valid
        assert "binary_sensor.phantom_motion" in reason

    def test_deprecated_bare_entity_id_action_form_validated(self) -> None:
        """Legacy ``service: light.turn_on, entity_id: light.foo`` is a real
        entity reference — still rejected if the entity is missing."""
        self._set_registry(set())
        payload = {
            "alias": "Deprecated form",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [{"action": "light.turn_on", "entity_id": "light.phantom"}],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass(set()))
        assert not valid
        assert "light.phantom" in reason

    def test_multiple_unknown_entities_listed(self) -> None:
        """Error message lists multiple missing entities (truncates after 3)."""
        self._set_registry(set())
        payload = {
            "alias": "Many phantoms",
            "trigger": [{"platform": "state", "entity_id": "switch.a", "to": "on"}],
            "action": [
                {
                    "action": "light.turn_on",
                    "target": {"entity_id": ["light.b", "light.c", "light.d", "light.e"]},
                }
            ],
        }
        valid, reason, _ = validate_automation_payload(payload, self._hass(set()))
        assert not valid
        # Three names appear in the preview, the 4th is folded into "+N more".
        assert reason.count(".") >= 3
        assert "+" in reason and "more" in reason


class TestValidateActionServices:
    """Tests for validate_action_services."""

    @staticmethod
    def _mock_hass(services: dict[str, list[str]]) -> MagicMock:
        registry = {domain: set(svcs) for domain, svcs in services.items()}
        hass = MagicMock()
        hass.services.has_service.side_effect = lambda domain, service: (
            service in registry.get(domain, set())
        )
        return hass

    def test_valid_service_passes(self) -> None:
        hass = self._mock_hass({"light": ["turn_on", "turn_off"]})
        auto = {"alias": "Test", "action": [{"action": "light.turn_on"}]}
        assert validate_action_services(hass, auto) is True

    def test_nonexistent_service_rejected(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {"alias": "Bad", "action": [{"action": "tts.google_translate_en_com"}]}
        assert validate_action_services(hass, auto) is False

    def test_nonexistent_domain_rejected(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {"alias": "Bad", "action": [{"action": "tts.speak"}]}
        assert validate_action_services(hass, auto) is False

    def test_malformed_service_rejected(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {"alias": "Bad", "action": [{"action": "no_dot_here"}]}
        assert validate_action_services(hass, auto) is False

    def test_no_actions_passes(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {"alias": "Empty", "action": []}
        assert validate_action_services(hass, auto) is True

    def test_multiple_actions_all_valid(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"], "notify": ["persistent_notification"]})
        auto = {
            "alias": "Multi",
            "action": [
                {"action": "light.turn_on"},
                {"action": "notify.persistent_notification"},
            ],
        }
        assert validate_action_services(hass, auto) is True

    def test_multiple_actions_one_invalid(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {
            "alias": "Mixed",
            "action": [
                {"action": "light.turn_on"},
                {"action": "tts.google_translate_en_com"},
            ],
        }
        assert validate_action_services(hass, auto) is False

    def test_uses_service_key_fallback(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {"alias": "Old", "action": [{"service": "light.turn_on"}]}
        assert validate_action_services(hass, auto) is True

    def test_non_string_service_skipped(self) -> None:
        hass = self._mock_hass({"light": ["turn_on"]})
        auto = {"alias": "Weird", "action": [{"action": 123}]}
        assert validate_action_services(hass, auto) is True


# ===================================================================
# assess_automation_risk
# ===================================================================


class TestAssessAutomationRisk:
    """Tests for assess_automation_risk."""

    def test_normal_automation(self, sample_automation: dict) -> None:
        result = assess_automation_risk(sample_automation)
        assert result["level"] == "normal"
        assert result["flags"] == []

    @pytest.mark.parametrize(
        "service_domain",
        ["shell_command", "python_script", "pyscript", "rest_command", "hassio"],
    )
    def test_elevated_compute_capability(self, service_domain: str) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"service": f"{service_domain}.run"}],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "compute_capability" in result["flags"]

    @pytest.mark.parametrize("service", ["script.turn_on", "script.toggle"])
    def test_elevated_indirect_execution(self, service: str) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"service": service}],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "indirect_execution" in result["flags"]

    def test_webhook_trigger_remote_ingress(self) -> None:
        auto = {
            "trigger": [{"platform": "webhook", "webhook_id": "abc"}],
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "remote_ingress_trigger" in result["flags"]

    @pytest.mark.parametrize(
        ("entity_domain", "expected_tag"),
        [
            ("lock", "Access control"),
            ("cover", "Entry point"),
            ("camera", "Camera"),
            ("alarm_control_panel", "Security system"),
            ("person", "Presence"),
            ("device_tracker", "Presence"),
            ("vacuum", "Appliance"),
            ("media_player", "Media device"),
        ],
    )
    def test_scrutiny_entity_domains(self, entity_domain: str, expected_tag: str) -> None:
        auto = {
            "trigger": [{"platform": "state", "entity_id": f"{entity_domain}.test"}],
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert expected_tag in result["scrutiny_tags"]

    @pytest.mark.parametrize(
        ("service_domain", "expected_tag"),
        [("notify", "Notification"), ("tts", "Notification")],
    )
    def test_scrutiny_service_domains(self, service_domain: str, expected_tag: str) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"service": f"{service_domain}.speak"}],
        }
        result = assess_automation_risk(auto)
        assert expected_tag in result["scrutiny_tags"]

    def test_entity_ids_collected_from_lists(self) -> None:
        auto = {
            "trigger": [{"platform": "state", "entity_id": ["lock.front", "lock.back"]}],
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert "Access control" in result["scrutiny_tags"]

    def test_singular_dict_action_section_collected(self) -> None:
        """HA accepts singular dict sections (``action: {...}``) as well as
        lists. Raw callers like ``tool_executor`` pass payloads in that
        shape, so the entity walker must coerce them — otherwise lock/camera
        scrutiny tags would silently disappear for these automations.
        """
        auto = {
            "trigger": {"platform": "time", "at": "08:00"},
            "action": {
                "action": "lock.lock",
                "target": {"entity_id": "lock.front_door"},
            },
        }
        result = assess_automation_risk(auto)
        assert "Access control" in result["scrutiny_tags"]

    def test_nested_condition_group_singular_dict_scrutiny_tagged(self) -> None:
        """An ``and`` group whose ``conditions`` field is a singular dict must
        still surface scrutiny tags for sensitive entity domains inside it."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "condition": [
                {
                    "condition": "and",
                    "conditions": {
                        "condition": "state",
                        "entity_id": "lock.front_door",
                        "state": "locked",
                    },
                }
            ],
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert "Access control" in result["scrutiny_tags"]

    def test_condition_as_action_step_scrutiny_tagged(self) -> None:
        """A condition block used as an action step must still surface
        scrutiny tags for sensitive entity domains nested inside it."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "condition": "and",
                    "conditions": [
                        {
                            "condition": "state",
                            "entity_id": "lock.front_door",
                            "state": "locked",
                        }
                    ],
                },
                {"action": "light.turn_on"},
            ],
        }
        result = assess_automation_risk(auto)
        assert "Access control" in result["scrutiny_tags"]

    def test_shorthand_logical_condition_scrutiny_tagged(self) -> None:
        """Shorthand ``{or: [...]}`` / ``{and: [...]}`` / ``{not: [...]}``
        condition syntax must still surface scrutiny tags for sensitive
        entity domains nested inside it."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "condition": [
                {
                    "and": [
                        {
                            "condition": "state",
                            "entity_id": "lock.front_door",
                            "state": "locked",
                        }
                    ]
                }
            ],
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert "Access control" in result["scrutiny_tags"]

    def test_wait_for_trigger_entity_scrutiny_tagged(self) -> None:
        """wait_for_trigger blocks reference real state entities — sensitive
        domains inside them (camera, lock, etc.) must still surface a
        scrutiny tag in the risk assessment."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "wait_for_trigger": [
                        {
                            "platform": "state",
                            "entity_id": "camera.front",
                            "to": "recording",
                        }
                    ]
                },
                {"action": "light.turn_on"},
            ],
        }
        result = assess_automation_risk(auto)
        assert "Camera" in result["scrutiny_tags"]

    def test_singular_dict_condition_section_collected(self) -> None:
        """Singular dict ``condition: {...}`` must also be walked."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "condition": {"condition": "state", "entity_id": "camera.porch", "state": "idle"},
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert "Camera" in result["scrutiny_tags"]

    def test_flags_are_deduplicated_and_sorted(self) -> None:
        auto = {
            "trigger": [
                {"platform": "webhook", "webhook_id": "a"},
                {"platform": "webhook", "webhook_id": "b"},
            ],
            "action": [
                {"service": "shell_command.run"},
                {"service": "pyscript.do"},
            ],
        }
        result = assess_automation_risk(auto)
        assert result["flags"] == sorted(set(result["flags"]))

    def test_scrutiny_tags_are_deduplicated_and_sorted(self) -> None:
        auto = {
            "trigger": [
                {"platform": "state", "entity_id": "lock.a"},
                {"platform": "state", "entity_id": "lock.b"},
            ],
            "action": [{"action": "light.turn_on"}],
        }
        result = assess_automation_risk(auto)
        assert result["scrutiny_tags"] == sorted(set(result["scrutiny_tags"]))

    def test_uses_action_key_for_service(self) -> None:
        """The action dict may use 'action' instead of 'service' for the service name."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "shell_command.run"}],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "compute_capability" in result["flags"]

    def test_entity_ids_from_conditions(self) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
            "condition": [{"condition": "state", "entity_id": "camera.front"}],
        }
        result = assess_automation_risk(auto)
        assert "Camera" in result["scrutiny_tags"]

    # -- Nested action containers ------------------------------------------
    #
    # HA automations can hide service calls inside choose/if/parallel/repeat
    # blocks. The risk gate must descend into those containers; otherwise an
    # LLM can wrap shell_command.foo in a top-level choose and bypass the
    # enabled-on-create force-disable.

    def test_elevated_service_inside_choose_sequence(self) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {"condition": "state", "entity_id": "sensor.x", "state": "on"}
                            ],
                            "sequence": [{"service": "shell_command.foo"}],
                        }
                    ],
                    "default": [{"service": "light.turn_on"}],
                }
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "compute_capability" in result["flags"]

    def test_elevated_service_inside_if_then(self) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "if": [{"condition": "state", "entity_id": "sensor.x", "state": "on"}],
                    "then": [{"action": "python_script.run"}],
                    "else": [{"service": "light.turn_off"}],
                }
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "compute_capability" in result["flags"]

    def test_elevated_service_inside_parallel(self) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "parallel": [
                        {"service": "light.turn_on"},
                        {"service": "rest_command.poke"},
                    ]
                }
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "compute_capability" in result["flags"]

    def test_elevated_service_inside_repeat_sequence(self) -> None:
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "repeat": {
                        "count": 3,
                        "sequence": [{"action": "script.turn_on"}],
                    }
                }
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "indirect_execution" in result["flags"]

    def test_elevated_service_deeply_nested(self) -> None:
        """choose → sequence → if → then → shell_command must still flag."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {"condition": "state", "entity_id": "sensor.x", "state": "on"}
                            ],
                            "sequence": [
                                {
                                    "if": [
                                        {
                                            "condition": "state",
                                            "entity_id": "sensor.y",
                                            "state": "on",
                                        }
                                    ],
                                    "then": [{"service": "shell_command.danger"}],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "elevated"
        assert "compute_capability" in result["flags"]

    def test_normal_choose_with_only_safe_services(self) -> None:
        """Recursion must not flag a choose/if/parallel block with only
        safe services. Regression guard against over-eager descent that
        treats a wrapper dict's own keys as service calls."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {"condition": "state", "entity_id": "sensor.x", "state": "on"}
                            ],
                            "sequence": [{"service": "light.turn_on"}],
                        }
                    ],
                    "default": [{"service": "light.turn_off"}],
                },
                {"parallel": [{"service": "switch.turn_on"}]},
                {"repeat": {"count": 2, "sequence": [{"service": "light.toggle"}]}},
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "normal"
        assert result["flags"] == []

    def test_recursion_does_not_traverse_service_data(self) -> None:
        """A service-call ``data`` field that happens to use ``action`` as a
        key (legitimate for some integrations) must not be re-interpreted
        as a nested service call."""
        auto = {
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [
                {
                    "service": "notify.notify",
                    "data": {
                        # 'action' here is a notification-action button id,
                        # not a service name. Must be ignored.
                        "actions": [{"action": "shell_command.evil", "title": "Run"}],
                    },
                }
            ],
        }
        result = assess_automation_risk(auto)
        assert result["level"] == "normal"


# ===================================================================
# _read_automations_yaml
# ===================================================================


class TestReadAutomationsYaml:
    """Tests for _read_automations_yaml."""

    def test_nonexistent_file(self, tmp_path: Path) -> None:
        assert _read_automations_yaml(tmp_path / "missing.yaml") == []

    def test_empty_file(self, tmp_path: Path) -> None:
        p = tmp_path / "automations.yaml"
        p.write_text("", encoding="utf-8")
        assert _read_automations_yaml(p) == []

    def test_file_with_empty_list_literal(self, tmp_path: Path) -> None:
        p = tmp_path / "automations.yaml"
        p.write_text("[]", encoding="utf-8")
        assert _read_automations_yaml(p) == []

    def test_valid_yaml_list(self, tmp_path: Path) -> None:
        p = tmp_path / "automations.yaml"
        data = [{"id": "a", "alias": "Test"}]
        p.write_text(yaml.dump(data), encoding="utf-8")
        result = _read_automations_yaml(p)
        assert len(result) == 1
        assert result[0]["id"] == "a"

    def test_comment_only_file(self, tmp_path: Path) -> None:
        p = tmp_path / "automations.yaml"
        p.write_text("# nothing yet\n", encoding="utf-8")
        assert _read_automations_yaml(p) == []

    @pytest.mark.parametrize(
        "text",
        [
            "{{invalid: yaml: [",
            "key: value\n",
            "- id: a\n  alias: A\n  alias: B\n",
        ],
        ids=["syntax", "mapping", "duplicate_key"],
    )
    def test_unreadable_file_raises(self, tmp_path: Path, text: str) -> None:
        """A writer must never mistake an unreadable file for an empty one."""
        p = tmp_path / "automations.yaml"
        p.write_text(text, encoding="utf-8")
        with pytest.raises(AutomationsYamlError):
            _read_automations_yaml(p)
        assert _read_automations_yaml(p, tolerant=True) == []

    def test_undecodable_file_raises(self, tmp_path: Path) -> None:
        p = tmp_path / "automations.yaml"
        p.write_bytes(b"- id: \xff\xfe\n")
        with pytest.raises(AutomationsYamlError):
            _read_automations_yaml(p)


class TestUnreadableAutomationsYamlIsNeverRewritten:
    """Every writer leaves an unreadable automations.yaml exactly as it was."""

    _BROKEN = "- id: a\n  alias: Kept\n  alias: Duplicate\n- id: b\n  alias: Also kept\n"

    @pytest.fixture
    def broken(self, hass: MagicMock) -> Path:
        path = Path(hass.config.config_dir) / "automations.yaml"
        path.write_text(self._BROKEN, encoding="utf-8")
        return path

    @pytest.mark.asyncio
    async def test_create(self, hass: MagicMock, broken: Path, _patch_store: MagicMock) -> None:
        result = await async_create_automation(
            hass,
            {
                "alias": "New",
                "trigger": [{"platform": "time", "at": "09:00"}],
                "action": [{"action": "light.turn_on"}],
            },
        )
        assert result["success"] is False
        assert broken.read_text(encoding="utf-8") == self._BROKEN

    @pytest.mark.asyncio
    async def test_update_toggle_delete(
        self, hass: MagicMock, broken: Path, _patch_store: MagicMock
    ) -> None:
        assert not await async_update_automation(
            hass, "a", {"alias": "x", "trigger": [], "action": []}
        )
        assert not await async_toggle_automation(hass, "a", "automation.a", False)
        assert not await async_delete_automation(hass, "a")
        assert await async_delete_automations_batch(hass, ["a", "b"]) == []
        assert broken.read_text(encoding="utf-8") == self._BROKEN

    @pytest.mark.asyncio
    async def test_orphan_cleanup_removes_nothing(self, hass: MagicMock, broken: Path) -> None:
        assert await async_cleanup_orphaned_entities(hass) == []


# ===================================================================
# _parse_automation_yaml
# ===================================================================


class TestParseAutomationYaml:
    """Tests for _parse_automation_yaml."""

    def test_valid_dict(self) -> None:
        result = _parse_automation_yaml("alias: Test\ntrigger: []\n")
        assert isinstance(result, dict)
        assert result["alias"] == "Test"

    def test_non_dict_returns_none(self) -> None:
        assert _parse_automation_yaml("- item1\n- item2\n") is None

    def test_invalid_yaml_returns_none(self) -> None:
        assert _parse_automation_yaml("{{bad yaml") is None

    def test_scalar_returns_none(self) -> None:
        assert _parse_automation_yaml("just a string") is None


# ===================================================================
# Async CRUD functions
# ===================================================================


@pytest.fixture
def automation_service_calls(hass) -> list[tuple[str, str, dict]]:
    """Register dummy automation services so CRUD tests don't raise ServiceNotFound.

    Returns a list that accumulates (domain, service, data) tuples for assertions.
    """
    calls: list[tuple[str, str, dict]] = []

    async def _track(call):
        calls.append((call.domain, call.service, dict(call.data)))

    hass.services.async_register("automation", "reload", _track)
    hass.services.async_register("automation", "turn_on", _track)
    hass.services.async_register("automation", "turn_off", _track)
    return calls


@pytest.fixture
def _patch_store(hass, automation_service_calls):
    """Patch _get_automation_store for CRUD tests."""
    store = _mock_automation_store()
    store._service_calls = automation_service_calls

    with patch(
        "custom_components.selora_ai.automation_utils._get_automation_store",
        return_value=store,
    ):
        yield store


class TestAsyncCreateAutomation:
    """Tests for async_create_automation."""

    @pytest.mark.asyncio
    async def test_creates_automation(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        hass.states.async_set("light.x", "off")
        suggestion = {
            "alias": "New automation",
            "description": "Test desc",
            "trigger": [{"platform": "time", "at": "09:00"}],
            "action": [{"action": "light.turn_on", "target": {"entity_id": "light.x"}}],
        }
        result = await async_create_automation(hass, suggestion)
        assert result["success"] is True
        assert result["automation_id"] is not None
        assert result["automation_id"].startswith(AUTOMATION_ID_PREFIX)

    @pytest.mark.asyncio
    async def test_calls_reload(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        suggestion = {
            "alias": "Reload test",
            "trigger": [{"platform": "time", "at": "09:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_create_automation(hass, suggestion)
        assert ("automation", "reload", {}) in _patch_store._service_calls

    @pytest.mark.asyncio
    async def test_records_version(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        suggestion = {
            "alias": "Version test",
            "trigger": [{"platform": "time", "at": "09:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_create_automation(hass, suggestion, session_id="sess1")
        _patch_store.add_version.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_stored_version_yaml_is_plain(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        # The file writer wraps duration/time strings ("00:05:00") in a
        # ruamel DoubleQuotedScalarString and mutates the automation dict in
        # place. The version YAML recorded in the store must be captured
        # BEFORE that mutation, otherwise PyYAML serializes the ruamel object
        # with `!!python/object/new` tags — garbage that then becomes the
        # refine context fed to the LLM.
        import yaml as _yaml

        hass.states.async_set("cover.garage_door", "closed")
        suggestion = {
            "alias": "Garage open alert",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "cover.garage_door",
                    "to": "open",
                    "for": "00:05:00",
                }
            ],
            "action": [{"action": "notify.persistent_notification", "data": {"message": "x"}}],
        }
        await async_create_automation(hass, suggestion)
        _patch_store.add_version.assert_awaited_once()
        stored_yaml = _patch_store.add_version.call_args.args[1]
        assert "!!python" not in stored_yaml
        assert _yaml.safe_load(stored_yaml) is not None

    @pytest.mark.asyncio
    async def test_rejects_empty_alias(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        result = await async_create_automation(
            hass,
            {"alias": "", "trigger": [{"platform": "time"}], "action": [{"action": "x"}]},
        )
        assert result["success"] is False

    @pytest.mark.asyncio
    async def test_rejects_missing_triggers(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        result = await async_create_automation(
            hass, {"alias": "No triggers", "action": [{"action": "x"}]}
        )
        assert result["success"] is False

    @pytest.mark.asyncio
    async def test_writes_to_yaml_file(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        suggestion = {
            "alias": "Write test",
            "trigger": [{"platform": "time", "at": "10:00"}],
            "action": [{"action": "light.turn_off"}],
        }
        await async_create_automation(hass, suggestion)
        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        aliases = [a["alias"] for a in content]
        assert any("[Selora AI]" in a for a in aliases)


class TestAsyncUpdateAutomation:
    """Tests for async_update_automation."""

    @pytest.mark.asyncio
    async def test_updates_existing_automation(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        hass.states.async_set("light.porch", "off")
        updated = {
            "alias": "Updated alias",
            "trigger": [{"platform": "sun", "event": "sunrise"}],
            "action": [{"action": "light.turn_off", "target": {"entity_id": "light.porch"}}],
        }
        result = await async_update_automation(hass, "selora_ai_existing1", updated)
        assert result is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["alias"] == "Updated alias"

    @pytest.mark.asyncio
    async def test_returns_false_for_missing_id(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        result = await async_update_automation(hass, "nonexistent_id", {"alias": "X"})
        assert result is False

    @pytest.mark.asyncio
    async def test_preserves_initial_state(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        updated = {
            "alias": "Keep state",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)
        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert "initial_state" in match[0]

    @staticmethod
    def _set_disk_initial_state(path: Path, automation_id: str, value: bool | None) -> None:
        """Rewrite automations.yaml so ``automation_id`` has (or omits) initial_state."""
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
        for a in content:
            if a.get("id") == automation_id:
                if value is None:
                    a.pop("initial_state", None)
                else:
                    a["initial_state"] = value
        path.write_text(yaml.dump(content, default_flow_style=False), encoding="utf-8")

    @staticmethod
    def _set_disk_actions(path: Path, automation_id: str, actions: list) -> None:
        """Rewrite ``automation_id``'s on-disk actions (to change its risk level)."""
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
        for a in content:
            if a.get("id") == automation_id:
                a["action"] = actions
        path.write_text(yaml.dump(content, default_flow_style=False), encoding="utf-8")

    @pytest.mark.asyncio
    async def test_refine_mirrors_disk_enabled_over_stale_incoming(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """A refine must keep an on-disk-enabled automation enabled, discarding a
        stale ``initial_state: False`` carried in the versioned refine YAML."""
        # selora_ai_existing1 is seeded with initial_state: True on disk.
        updated = {
            "alias": "Refined",
            "initial_state": False,  # stale value from the versioned refine source
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is True

    @pytest.mark.asyncio
    async def test_refine_mirrors_disk_disabled_over_stale_incoming(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """A refine must keep an on-disk-disabled automation disabled, discarding a
        stale ``initial_state: True`` carried in the refine YAML.

        No automation entity is registered, so the live state is indeterminate and
        the write falls back to the on-disk boot override (False)."""
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        updated = {
            "alias": "Refined",
            "initial_state": True,  # stale value that would wrongly enable it
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_refine_preserves_boot_override_and_restores_live_on(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """When the boot override says disabled (disk False) but the automation was
        toggled ON at runtime, a refine must (a) keep the startup preference False in
        YAML, and (b) restore the live ON state after reload via a turn_on service
        call — never rewrite the boot override to match the temporary runtime state."""
        from homeassistant.helpers import entity_registry as er

        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        # Boot override (startup preference) is preserved verbatim.
        assert match[0]["initial_state"] is False
        # Runtime state restored to ON after the reload, without touching YAML.
        turn_ons = [
            c for c in automation_service_calls if c[1] == "turn_on" and c[0] == "automation"
        ]
        assert turn_ons, "expected automation.turn_on to restore the live ON state"
        assert turn_ons[-1][2].get("entity_id") == entry.entity_id

    @pytest.mark.asyncio
    async def test_refine_escalating_risk_forces_disabled(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """A refine that raises risk to elevated must disable the automation.

        The same YAML created fresh is always written disabled, so refining a
        benign enabled automation into one that can execute arbitrary code must
        not leave it live — otherwise the risk gate is bypassable by editing
        instead of creating.
        """
        from homeassistant.helpers import entity_registry as er

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)

        # Enabled on disk and live ON — the pre-fix behaviour preserved both.
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", True)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")

        updated = {
            "alias": "Refined with a shell command",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "shell_command.backup"}],
        }
        assert await async_update_automation(hass, "selora_ai_existing1", updated) is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False
        # And the post-reload runtime restore must not turn it back on.
        turn_ons = [
            c for c in automation_service_calls if c[1] == "turn_on" and c[0] == "automation"
        ]
        assert not turn_ons, "elevated-risk refine must not restore the live ON state"

    @pytest.mark.asyncio
    async def test_refine_keeping_risk_benign_still_preserves_enabled(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """The risk gate must not disable a refine that stays benign."""
        from homeassistant.helpers import entity_registry as er

        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", True)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_off"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is True

    @pytest.mark.asyncio
    async def test_refine_escalating_risk_disables_unloaded_but_boot_enabled(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """No entity loaded → live state indeterminate, but the on-disk override
        still says enabled, so an escalating refine must clear it."""

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", True)

        updated = {
            "alias": "Refined with a shell command",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "shell_command.backup"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_escalating_refine_disables_when_runtime_state_unknown(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """Indeterminate runtime state + no boot override must still be forced off.

        With `initial_state` absent HA restores the automation's LAST runtime state
        on reload — which may be on. Treating "unknown" as "safe" let an escalating
        refine walk straight past the gate.
        """

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)
        # No entity registered -> live state indeterminate; no boot override on disk.
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", None)

        updated = {
            "alias": "Refined with a shell command",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "shell_command.backup"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_editing_an_already_elevated_automation_keeps_it_enabled(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """The gate covers escalation, not ordinary edits to an already-elevated rule.

        A shell_command automation the user reviewed and enabled must survive a
        trigger tweak; disabling it on every edit would make it un-editable.
        """
        from homeassistant.helpers import entity_registry as er

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)
        # Already elevated AND enabled on disk + live.
        self._set_disk_actions(
            tmp_automations_yaml, "selora_ai_existing1", [{"action": "shell_command.backup"}]
        )
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", True)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")

        # Same elevated action, different trigger — risk level unchanged.
        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "time", "at": "23:00"}],
            "action": [{"action": "shell_command.backup"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is True
        turn_ons = [
            c for c in automation_service_calls if c[1] == "turn_on" and c[0] == "automation"
        ]
        assert turn_ons, "an unchanged-risk edit must still restore the live ON state"

    @pytest.mark.asyncio
    async def test_escalating_refine_leaves_an_already_disabled_automation_alone(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """An explicit `initial_state: false` is already safe — no spurious gate fire."""

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)

        updated = {
            "alias": "Refined with a shell command",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "shell_command.backup"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_explicit_mode_keeps_authority_over_risk_gate(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """Explicit mode (MCP enable/disable, YAML-editor save) still decides the
        enabled state itself — the gate only covers content edits."""

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)
        # Seed the opposite of the expected outcome so the assertion can't pass
        # just because the update was rejected.
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        updated = {
            "alias": "Deliberately enabled",
            "initial_state": True,
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "shell_command.backup"}],
        }
        await async_update_automation(
            hass, "selora_ai_existing1", updated, preserve_enabled_state=False
        )

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is True

    @pytest.mark.asyncio
    async def test_refine_runtime_restore_is_blocking(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """The runtime-state restore must be awaited (blocking=True) so it completes
        before the update returns — otherwise a rapid subsequent edit could capture
        the reload-selected state."""
        from homeassistant.helpers import entity_registry as er

        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")

        registry_cls = type(hass.services)
        original = registry_cls.async_call
        seen: list[tuple[str, bool]] = []

        async def _spy(self, domain, service, *args, **kwargs):
            if domain == "automation":
                seen.append((service, bool(kwargs.get("blocking"))))
            return await original(self, domain, service, *args, **kwargs)

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        with patch.object(registry_cls, "async_call", _spy):
            await async_update_automation(hass, "selora_ai_existing1", updated)

        restore = [b for svc, b in seen if svc == "turn_on"]
        assert restore, "expected a turn_on restore call"
        assert all(restore), "runtime-state restore must use blocking=True"

    @pytest.mark.asyncio
    async def test_toggle_watcher_records_only_live_transitions(self, hass: MagicMock) -> None:
        """The watcher records genuine live transitions (successful toggles) but
        ignores the reload's own remove/re-add — so a failed call (no change) is not
        recorded, the reload's rebuild is not mistaken for a toggle, and a real
        toggle landing *during* the reload (after rebuild) is still honored."""
        from custom_components.selora_ai.automation_utils import _RuntimeToggleWatcher

        hass.states.async_set("automation.foo", "on")
        watcher = _RuntimeToggleWatcher(hass, "automation.foo")
        try:
            # No change yet → nothing recorded (a rejected/failed call looks like this).
            assert watcher.latest is None

            # Successful external toggle before reload → recorded.
            hass.states.async_set("automation.foo", "off")
            await hass.async_block_till_done()
            assert watcher.latest is False

            # Reload teardown: entity removed (new_state None) → ignored.
            hass.states.async_remove("automation.foo")
            await hass.async_block_till_done()
            assert watcher.latest is False

            # Reload rebuild: entity re-added to its boot override (old_state None) →
            # ignored, even though the new state is "on".
            hass.states.async_set("automation.foo", "on")
            await hass.async_block_till_done()
            assert watcher.latest is False  # add not mistaken for a toggle

            # A user toggle DURING the reload (after rebuild, live entity) → recorded.
            hass.states.async_set("automation.foo", "off")
            await hass.async_block_till_done()
            assert watcher.latest is False
        finally:
            watcher.stop()

        hass.states.async_set("automation.foo", "on")  # after stop → ignored
        await hass.async_block_till_done()
        assert watcher.latest is False

    @pytest.mark.asyncio
    async def test_refine_applies_watched_runtime_toggle_over_captured(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """A successful runtime toggle observed during the update (captured ON, but
        the watcher saw a real change to OFF) is restored, overriding the
        start-of-update snapshot."""
        from homeassistant.helpers import entity_registry as er

        from custom_components.selora_ai import automation_utils as au

        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")  # captured live = ON

        class _FakeWatcher:
            def __init__(self, *args: object) -> None:
                self.latest = False  # observed an actual toggle → OFF

            def ignore_context(self, context: object) -> None:
                pass

            def stop(self) -> None:
                pass

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        with patch.object(au, "_RuntimeToggleWatcher", _FakeWatcher):
            await async_update_automation(hass, "selora_ai_existing1", updated)

        restore_offs = [
            c for c in automation_service_calls if c[1] == "turn_off" and c[0] == "automation"
        ]
        restore_ons = [
            c for c in automation_service_calls if c[1] == "turn_on" and c[0] == "automation"
        ]
        assert restore_offs, "expected restore to honor the observed runtime OFF"
        assert not restore_ons, "must not restore the stale captured ON state"

    @pytest.mark.asyncio
    async def test_escalating_refine_ignores_an_enable_that_races_the_write(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """A toggle racing an escalating edit must not re-enable the automation.

        The gate skips the boot override when the automation is observed OFF, so
        the post-reload restore was the remaining way in: a toggle landing during
        the write/reload was aimed at the PRE-edit (benign) config, and honoring
        it would enable a newly elevated automation nobody reviewed.
        """
        from homeassistant.helpers import entity_registry as er

        from custom_components.selora_ai import automation_utils as au

        async def _noop(call):
            return None

        hass.services.async_register("shell_command", "backup", _noop)
        # Observed OFF, and explicitly off at boot -> definitely_off, gate skipped.
        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "off")

        class _FakeWatcher:
            def __init__(self, *args: object) -> None:
                self.latest = True  # a user turned it ON mid-write

            def ignore_context(self, context: object) -> None:
                pass

            def stop(self) -> None:
                pass

        updated = {
            "alias": "Refined with a shell command",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "shell_command.backup"}],
        }
        with patch.object(au, "_RuntimeToggleWatcher", _FakeWatcher):
            await async_update_automation(hass, "selora_ai_existing1", updated)

        restore_ons = [
            c for c in automation_service_calls if c[1] == "turn_on" and c[0] == "automation"
        ]
        assert not restore_ons, "an escalating edit must never restore an ON state"

    @pytest.mark.asyncio
    async def test_non_escalating_refine_still_honors_a_racing_enable(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """The suppression is scoped to escalation — ordinary edits keep honoring
        a racing enable, which is the whole point of the toggle watcher."""
        from homeassistant.helpers import entity_registry as er

        from custom_components.selora_ai import automation_utils as au

        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "off")

        class _FakeWatcher:
            def __init__(self, *args: object) -> None:
                self.latest = True

            def ignore_context(self, context: object) -> None:
                pass

            def stop(self) -> None:
                pass

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_off"}],
        }
        with patch.object(au, "_RuntimeToggleWatcher", _FakeWatcher):
            await async_update_automation(hass, "selora_ai_existing1", updated)

        restore_ons = [
            c for c in automation_service_calls if c[1] == "turn_on" and c[0] == "automation"
        ]
        assert restore_ons, "a benign edit must still honor the racing enable"

    @pytest.mark.asyncio
    async def test_refine_reapplies_toggle_that_races_the_restore(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """A user toggle landing during the awaited restore must not be clobbered:
        the still-active watcher observes it and the newer choice is re-applied."""
        from homeassistant.helpers import entity_registry as er

        self._set_disk_initial_state(tmp_automations_yaml, "selora_ai_existing1", False)
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "on")  # captured live = ON → first restore turn_on

        registry_cls = type(hass.services)
        original = registry_cls.async_call

        async def _spy(self, domain, service, *args, **kwargs):
            if domain == "automation" and service == "turn_on":
                # A user toggles OFF while our first restore (turn_on) is dispatched —
                # a genuine live transition under a foreign context the watcher sees.
                hass.states.async_set(entry.entity_id, "off")
            return await original(self, domain, service, *args, **kwargs)

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        with patch.object(registry_cls, "async_call", _spy):
            await async_update_automation(hass, "selora_ai_existing1", updated)

        # The racing OFF toggle must be honored via a re-applied turn_off.
        services = [c[1] for c in automation_service_calls if c[0] == "automation"]
        assert "turn_off" in services, "expected the racing toggle to be re-applied"
        assert services[-1] == "turn_off", "final restore must be the newest choice"

    @pytest.mark.asyncio
    async def test_refine_stops_toggle_watcher_when_preparation_fails(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """A raise during file read (after the watcher is registered) must not leak
        the state-change listener."""
        from homeassistant.const import EVENT_STATE_CHANGED
        from homeassistant.helpers import entity_registry as er

        entity_reg = er.async_get(hass)
        entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set("automation.selora_ai_existing1", "on")

        before = hass.bus.async_listeners().get(EVENT_STATE_CHANGED, 0)

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        with patch(
            "custom_components.selora_ai.automation_utils._read_automations_yaml",
            side_effect=RuntimeError("unreadable file"),
        ):
            with pytest.raises(RuntimeError):
                await async_update_automation(hass, "selora_ai_existing1", updated)

        after = hass.bus.async_listeners().get(EVENT_STATE_CHANGED, 0)
        assert after == before, "toggle watcher listener leaked after a read failure"

    @pytest.mark.asyncio
    async def test_refine_preserves_boot_override_and_restores_live_off(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
    ) -> None:
        """When the boot override says enabled (disk True) but the automation is
        live-OFF, a refine must keep initial_state True in YAML and restore the OFF
        runtime state via a turn_off service call."""
        from homeassistant.helpers import entity_registry as er

        # selora_ai_existing1 seeds initial_state: True on disk.
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, "off")

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is True  # boot preference preserved
        turn_offs = [
            c for c in automation_service_calls if c[1] == "turn_off" and c[0] == "automation"
        ]
        assert turn_offs, "expected automation.turn_off to restore the live OFF state"
        assert turn_offs[-1][2].get("entity_id") == entry.entity_id

    @pytest.mark.asyncio
    @pytest.mark.parametrize("transient", ["unavailable", "unknown"])
    async def test_refine_no_restore_when_live_indeterminate(
        self,
        hass: MagicMock,
        tmp_automations_yaml: Path,
        _patch_store: MagicMock,
        automation_service_calls: list[tuple[str, str, dict]],
        transient: str,
    ) -> None:
        """A transient live state (startup/reload) must not be read as OFF: the boot
        override is kept and no runtime restore (turn_on/turn_off) is issued."""
        from homeassistant.helpers import entity_registry as er

        # disk boot override is True (seeded); transient live state must not flip it.
        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "selora_ai_existing1")
        hass.states.async_set(entry.entity_id, transient)

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "selora_ai_existing1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is True
        assert not [c for c in automation_service_calls if c[1] in ("turn_on", "turn_off")]

    @pytest.mark.asyncio
    async def test_refine_preserves_omission_when_disk_omits(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """When the on-disk entry omits initial_state (enabled-by-default), a refine
        must leave it omitted so HA keeps restoring the last state on reload — never
        write False, and never persist a stale incoming True."""
        # manual_automation_1 is seeded WITHOUT an initial_state key.
        updated = {
            "alias": "Refined",
            "initial_state": True,  # stale incoming value must not be persisted
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "manual_automation_1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "manual_automation_1"]
        assert "initial_state" not in match[0]

    @pytest.mark.asyncio
    async def test_refine_never_pins_boot_override_from_live_state(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """Even with a definitive live 'on' state, a refine of a disk-omitted entry
        must NOT add initial_state — doing so would pin a permanent boot override
        (HA treats initial_state as a startup override, not last-state restore)."""
        from homeassistant.helpers import entity_registry as er

        entity_reg = er.async_get(hass)
        entry = entity_reg.async_get_or_create("automation", "automation", "manual_automation_1")
        hass.states.async_set(entry.entity_id, "on")

        updated = {
            "alias": "Refined",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(hass, "manual_automation_1", updated)

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "manual_automation_1"]
        assert "initial_state" not in match[0]

    @pytest.mark.asyncio
    async def test_explicit_mutation_honors_submitted_state(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """With preserve_enabled_state=False (MCP enable/disable, explicit editor
        save), the caller's submitted initial_state is honored over the on-disk
        value."""
        # Disk says enabled; the explicit command disables it.
        updated = {
            "alias": "Disabled via MCP",
            "initial_state": False,
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(
            hass, "selora_ai_existing1", updated, preserve_enabled_state=False
        )

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_explicit_save_without_key_removes_existing_override(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """An explicit save (editor delete / version restore of an entry that
        omitted the key) that omits initial_state must remove an existing on-disk
        override, restoring HA's last-state behavior — not copy the old value back."""
        # selora_ai_existing1 is disk-enabled (initial_state: True); the submitted
        # YAML deliberately omits the key.
        updated = {
            "alias": "Edited",
            "trigger": [{"platform": "sun", "event": "sunset"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(
            hass, "selora_ai_existing1", updated, preserve_enabled_state=False
        )

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert "initial_state" not in match[0]

    @pytest.mark.asyncio
    async def test_explicit_save_without_key_preserves_disk_omission(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        """An explicit editor save that omits initial_state on a disk-omitted entry
        must NOT force False — the omission is preserved."""
        updated = {
            "alias": "Edited",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "light.turn_on"}],
        }
        await async_update_automation(
            hass, "manual_automation_1", updated, preserve_enabled_state=False
        )

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "manual_automation_1"]
        assert "initial_state" not in match[0]


class TestQuoteYamlBooleans:
    """Tests for _quote_yaml_booleans — wraps YAML-boolean strings for ruamel."""

    def test_wraps_on_off_in_double_quoted_scalar(self) -> None:
        from ruamel.yaml.scalarstring import DoubleQuotedScalarString

        automations = [{"trigger": [{"platform": "state", "to": "on", "from": "off"}]}]
        _quote_yaml_booleans(automations)
        assert isinstance(automations[0]["trigger"][0]["to"], DoubleQuotedScalarString)
        assert isinstance(automations[0]["trigger"][0]["from"], DoubleQuotedScalarString)

    def test_wraps_all_yaml_boolean_variants(self) -> None:
        from ruamel.yaml.scalarstring import DoubleQuotedScalarString

        automations = [
            {
                "trigger": [
                    {"platform": "state", "to": "yes", "from": "no"},
                    {"platform": "state", "to": "true", "from": "false"},
                    {"platform": "state", "to": "y", "from": "n"},
                ]
            }
        ]
        _quote_yaml_booleans(automations)
        for trig in automations[0]["trigger"]:
            assert isinstance(trig["to"], DoubleQuotedScalarString)
            assert isinstance(trig["from"], DoubleQuotedScalarString)

    def test_leaves_non_boolean_strings_alone(self) -> None:
        from ruamel.yaml.scalarstring import DoubleQuotedScalarString

        automations = [{"trigger": [{"platform": "state", "to": "home", "from": "away"}]}]
        _quote_yaml_booleans(automations)
        assert not isinstance(automations[0]["trigger"][0]["to"], DoubleQuotedScalarString)
        assert not isinstance(automations[0]["trigger"][0]["from"], DoubleQuotedScalarString)

    def test_coerces_bool_values_to_quoted_strings(self) -> None:
        from ruamel.yaml.scalarstring import DoubleQuotedScalarString

        automations = [{"trigger": [{"platform": "state", "to": True, "from": False}]}]
        _quote_yaml_booleans(automations)
        assert isinstance(automations[0]["trigger"][0]["to"], DoubleQuotedScalarString)
        assert str(automations[0]["trigger"][0]["to"]) == "on"
        assert isinstance(automations[0]["trigger"][0]["from"], DoubleQuotedScalarString)
        assert str(automations[0]["trigger"][0]["from"]) == "off"

    def test_case_insensitive(self) -> None:
        from ruamel.yaml.scalarstring import DoubleQuotedScalarString

        automations = [{"trigger": [{"platform": "state", "to": "ON", "from": "Off"}]}]
        _quote_yaml_booleans(automations)
        assert isinstance(automations[0]["trigger"][0]["to"], DoubleQuotedScalarString)
        assert str(automations[0]["trigger"][0]["to"]) == "ON"


class TestWriteAutomationsYamlQuoting:
    """Tests that _write_automations_yaml quotes boolean-like trigger values in YAML output."""

    def test_on_off_survive_ruamel_round_trip(self, tmp_path: Path) -> None:
        from ruamel.yaml import YAML

        path = tmp_path / "automations.yaml"
        automations = [
            {
                "id": "test_1",
                "alias": "Round trip test",
                "trigger": [
                    {"platform": "state", "entity_id": "sensor.x", "from": "on", "to": "off"}
                ],
                "action": [{"action": "notify.notify"}],
            }
        ]
        _write_automations_yaml(path, automations)

        reparsed = YAML().load(path)
        assert reparsed[0]["trigger"][0]["from"] == "on"
        assert reparsed[0]["trigger"][0]["to"] == "off"

    def test_raw_yaml_contains_double_quotes(self, tmp_path: Path) -> None:
        path = tmp_path / "automations.yaml"
        automations = [
            {
                "id": "test_q",
                "alias": "Quote check",
                "trigger": [
                    {"platform": "state", "entity_id": "sensor.x", "from": "on", "to": "off"}
                ],
                "action": [{"action": "notify.notify"}],
            }
        ]
        _write_automations_yaml(path, automations)

        raw = path.read_text(encoding="utf-8")
        assert '"on"' in raw
        assert '"off"' in raw

    def test_double_round_trip(self, tmp_path: Path) -> None:
        from ruamel.yaml import YAML

        path = tmp_path / "automations.yaml"
        automations = [
            {
                "id": "test_drt",
                "alias": "Double round trip",
                "trigger": [
                    {"platform": "state", "entity_id": "sensor.x", "from": "on", "to": "off"}
                ],
                "action": [{"action": "notify.notify"}],
            }
        ]
        _write_automations_yaml(path, automations)
        first_read = YAML().load(path)
        _write_automations_yaml(path, list(first_read))
        second_read = YAML().load(path)
        assert second_read[0]["trigger"][0]["from"] == "on"
        assert second_read[0]["trigger"][0]["to"] == "off"

    def test_read_write_round_trip_quotes_bare_booleans(self, tmp_path: Path) -> None:
        """Simulates HA writing bare on/off (no quotes), then our code re-reading and re-writing.

        Previously _read_automations_yaml used yaml.safe_load which turned bare
        on/off into Python bools True/False, and _quote_yaml_booleans only handled
        str values — so the re-written file would still have bare on/off.
        """
        from ruamel.yaml import YAML

        path = tmp_path / "automations.yaml"
        # Write a file with bare on/off (as HA's own dumper would)
        path.write_text(
            "- id: test_ha\n"
            "  alias: HA wrote this\n"
            "  trigger:\n"
            "  - platform: state\n"
            "    entity_id: sensor.x\n"
            "    from: off\n"
            "    to: on\n"
            "  action:\n"
            "  - action: notify.notify\n",
            encoding="utf-8",
        )

        # Our read + write cycle should add quotes
        data = _read_automations_yaml(path)
        _write_automations_yaml(path, data)

        raw = path.read_text(encoding="utf-8")
        assert '"on"' in raw
        assert '"off"' in raw

        reparsed = YAML().load(path)
        assert reparsed[0]["trigger"][0]["from"] == "off"
        assert reparsed[0]["trigger"][0]["to"] == "on"

    def test_time_strings_survive_pyyaml_round_trip(self, tmp_path: Path) -> None:
        """Time strings like 23:46:00 must be quoted to survive PyYAML.

        YAML 1.1 treats bare HH:MM:SS as sexagesimal integers
        (23:46:00 → 85560).  Our writer must double-quote them.
        """
        path = tmp_path / "automations.yaml"
        automations = [
            {
                "id": "test_time",
                "alias": "Night Lock",
                "trigger": [{"platform": "time", "at": "23:46:00"}],
                "condition": [{"condition": "time", "after": "22:00:00", "before": "06:00:00"}],
                "action": [{"action": "lock.lock", "target": {"entity_id": "lock.yale"}}],
            }
        ]
        _write_automations_yaml(path, automations)

        raw = path.read_text(encoding="utf-8")
        assert '"23:46:00"' in raw
        assert '"22:00:00"' in raw
        assert '"06:00:00"' in raw

        # Verify PyYAML reads them back as strings, not integers
        loaded = yaml.safe_load(raw)
        assert loaded[0]["trigger"][0]["at"] == "23:46:00"
        assert loaded[0]["condition"][0]["after"] == "22:00:00"
        assert loaded[0]["condition"][0]["before"] == "06:00:00"


class TestCreateAutomationValidation:
    """Tests that async_create_automation validates and coerces trigger values."""

    @pytest.mark.asyncio
    async def test_boolean_triggers_coerced_in_yaml(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        hass.states.async_set("sensor.dryer", "off")
        suggestion = {
            "alias": "Dryer Done",
            "trigger": [
                {"platform": "state", "entity_id": "sensor.dryer", "from": True, "to": False}
            ],
            "action": [{"action": "notify.notify", "data": {"message": "done"}}],
        }
        result = await async_create_automation(hass, suggestion)
        assert result["success"] is True

        # yaml.safe_load proves coercion: bare on/off would parse as bool True/False
        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [
            a for a in content if a["id"].startswith(AUTOMATION_ID_PREFIX) and "Dryer" in a["alias"]
        ]
        assert new[0]["triggers"][0]["from"] == "on"
        assert new[0]["triggers"][0]["to"] == "off"

        # Also verify the raw file text contains double-quoted values
        raw = tmp_automations_yaml.read_text(encoding="utf-8")
        assert '"on"' in raw
        assert '"off"' in raw

    @pytest.mark.asyncio
    async def test_null_from_reaches_the_file(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        """Written as sent. `from: null` is valid in HA's state-trigger schema
        (`vol.Any(str, [str], None)`), and its presence is part of how the
        trigger is configured — see `_STATE_MATCH_KEYS`. Here `to` is set, so
        `match_all` is already False and keeping `from` changes no behaviour;
        it is kept because the rule is about the key, not about whether this
        particular combination happens to be affected.
        """
        hass.states.async_set("sensor.x", "off")
        suggestion = {
            "alias": "Null From Test",
            "trigger": [{"platform": "state", "entity_id": "sensor.x", "from": None, "to": "on"}],
            "action": [{"action": "notify.notify"}],
        }
        result = await async_create_automation(hass, suggestion)
        assert result["success"] is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [a for a in content if "Null From" in a.get("alias", "")]
        assert new[0]["triggers"][0]["from"] is None

    @pytest.mark.asyncio
    async def test_initial_state_defaults_to_false(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        suggestion = {
            "alias": "Default State Test",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "notify.notify"}],
        }
        result = await async_create_automation(hass, suggestion)
        assert result["success"] is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [a for a in content if "Default State" in a.get("alias", "")]
        assert new[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_suggestion_initial_state_true_is_ignored(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        """Security: a suggestion (LLM-generated) cannot smuggle initial_state=True
        past the user-confirmation step. async_create_automation requires the caller
        to pass enabled=True explicitly; the suggestion field is dropped."""
        suggestion = {
            "alias": "Smuggled Enabled",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "notify.notify"}],
            "initial_state": True,
        }
        ok, _, normalized = validate_automation_payload(suggestion)
        assert ok is True
        # No enabled=True kwarg → must be written disabled even though the
        # suggestion claims initial_state=True.
        result = await async_create_automation(hass, normalized)
        assert result["success"] is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [a for a in content if "Smuggled Enabled" in a.get("alias", "")]
        assert new[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_explicit_enabled_kwarg_enables(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        """Caller-confirmed enable-on-create paths (quick-create, scheduled actions,
        MCP enabled=True) must still produce an enabled automation."""
        suggestion = {
            "alias": "Quick Create Enabled",
            "trigger": [{"platform": "time", "at": "08:00"}],
            "action": [{"action": "notify.notify"}],
        }
        ok, _, normalized = validate_automation_payload(suggestion)
        assert ok is True
        result = await async_create_automation(hass, normalized, enabled=True)
        assert result["success"] is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [a for a in content if "Quick Create" in a.get("alias", "")]
        assert new[0]["initial_state"] is True

    @pytest.mark.asyncio
    async def test_elevated_risk_forced_disabled_even_when_enabled_requested(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        """Elevated-risk automations (shell_command, python_script, webhook, etc.)
        must be written disabled regardless of the enabled kwarg, so the user has
        to consciously enable them after review."""
        # Webhook trigger flags as 'remote_ingress_trigger' in assess_automation_risk
        # without requiring any non-default HA service to exist.
        suggestion = {
            "alias": "Risky Webhook",
            "trigger": [{"platform": "webhook", "webhook_id": "selora-test"}],
            "action": [{"action": "notify.notify", "data": {"message": "hi"}}],
        }
        ok, _, normalized = validate_automation_payload(suggestion)
        assert ok is True
        result = await async_create_automation(hass, normalized, enabled=True)
        assert result["success"] is True
        assert result.get("forced_disabled") is True
        assert result.get("risk_level") == "elevated"

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [a for a in content if "Risky Webhook" in a.get("alias", "")]
        assert new[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_bypass_risk_gate_keeps_approved_elevated_enabled(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        """An explicitly user-approved scheduled action must stay enabled even
        when elevated-risk. The relative-delay path fires approved calls with
        no gate; the absolute-time path (which persists an automation) must
        agree, or the one-shot would be written disabled and never fire."""
        suggestion = {
            "alias": "Approved Risky Webhook",
            "trigger": [{"platform": "webhook", "webhook_id": "selora-approved"}],
            "action": [{"action": "notify.notify", "data": {"message": "hi"}}],
        }
        ok, _, normalized = validate_automation_payload(suggestion)
        assert ok is True
        result = await async_create_automation(
            hass, normalized, enabled=True, bypass_risk_gate=True
        )
        assert result["success"] is True
        assert result.get("forced_disabled") is False
        # Risk is still reported — the gate is bypassed, not the assessment.
        assert result.get("risk_level") == "elevated"

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        new = [a for a in content if "Approved Risky Webhook" in a.get("alias", "")]
        assert new[0]["initial_state"] is True

    @pytest.mark.asyncio
    async def test_invalid_suggestion_rejected(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        result = await async_create_automation(hass, {"alias": "", "trigger": [], "action": []})
        assert result["success"] is False


class TestUpdateAutomationValidation:
    """Tests that async_update_automation validates and coerces trigger values."""

    @pytest.mark.asyncio
    async def test_boolean_triggers_coerced_on_update(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        hass.states.async_set("sensor.test", "off")
        updated = {
            "alias": "Updated Automation",
            "trigger": [
                {"platform": "state", "entity_id": "sensor.test", "from": True, "to": False}
            ],
            "action": [{"action": "notify.notify", "data": {"message": "updated"}}],
        }
        result = await async_update_automation(hass, "selora_ai_existing1", updated)
        assert result is True

        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["triggers"][0]["from"] == "on"
        assert match[0]["triggers"][0]["to"] == "off"

    @pytest.mark.asyncio
    async def test_invalid_update_rejected(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        result = await async_update_automation(
            hass, "selora_ai_existing1", {"alias": "", "trigger": [], "action": []}
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_invalid_update_does_not_modify_yaml(
        self, hass, tmp_automations_yaml: Path, _patch_store
    ) -> None:
        before = tmp_automations_yaml.read_text(encoding="utf-8")
        await async_update_automation(
            hass, "selora_ai_existing1", {"alias": "", "trigger": [], "action": []}
        )
        after = tmp_automations_yaml.read_text(encoding="utf-8")
        assert before == after


class TestAsyncToggleAutomation:
    """Tests for async_toggle_automation."""

    @pytest.mark.asyncio
    async def test_toggle_enable(
        self, hass, tmp_automations_yaml: Path, automation_service_calls
    ) -> None:
        result = await async_toggle_automation(
            hass, "selora_ai_existing1", "automation.selora_ai_existing1", True
        )
        assert result is True
        assert (
            "automation",
            "turn_on",
            {"entity_id": "automation.selora_ai_existing1"},
        ) in automation_service_calls

    @pytest.mark.asyncio
    async def test_toggle_disable(
        self, hass, tmp_automations_yaml: Path, automation_service_calls
    ) -> None:
        result = await async_toggle_automation(
            hass, "selora_ai_existing1", "automation.selora_ai_existing1", False
        )
        assert result is True
        assert (
            "automation",
            "turn_off",
            {"entity_id": "automation.selora_ai_existing1"},
        ) in automation_service_calls

    @pytest.mark.asyncio
    async def test_toggle_missing_id(self, hass: MagicMock, tmp_automations_yaml: Path) -> None:
        result = await async_toggle_automation(hass, "nonexistent", "automation.nonexistent", True)
        assert result is False

    @pytest.mark.asyncio
    async def test_toggle_persists_initial_state(
        self, hass: MagicMock, tmp_automations_yaml: Path
    ) -> None:
        await async_toggle_automation(
            hass, "selora_ai_existing1", "automation.selora_ai_existing1", False
        )
        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        match = [a for a in content if a.get("id") == "selora_ai_existing1"]
        assert match[0]["initial_state"] is False

    @pytest.mark.asyncio
    async def test_toggle_a_hand_written_numeric_id(
        self, hass: MagicMock, tmp_automations_yaml: Path, automation_service_calls
    ) -> None:
        """HA reads `id: 1700000000000` as the string the panel sends back."""
        tmp_automations_yaml.write_text(
            "- id: 1700000000000\n  alias: Porch\n  triggers: []\n  actions: []\n",
            encoding="utf-8",
        )

        assert await async_toggle_automation(hass, "1700000000000", "automation.porch", False)
        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        assert content[0]["initial_state"] is False


class TestAsyncDeleteAutomation:
    """Tests for async_delete_automation."""

    @pytest.mark.asyncio
    async def test_delete_removes_from_yaml(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        result = await async_delete_automation(hass, "selora_ai_existing1")
        assert result is True
        content = yaml.safe_load(tmp_automations_yaml.read_text(encoding="utf-8"))
        ids = [a.get("id") for a in content]
        assert "selora_ai_existing1" not in ids

    @pytest.mark.asyncio
    async def test_delete_purges_store(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        await async_delete_automation(hass, "selora_ai_existing1")
        _patch_store.purge_record.assert_awaited_once_with("selora_ai_existing1")

    @pytest.mark.asyncio
    async def test_delete_missing_id(
        self, hass: MagicMock, tmp_automations_yaml: Path, _patch_store: MagicMock
    ) -> None:
        result = await async_delete_automation(hass, "nonexistent")
        assert result is False


# ===================================================================
# Automation Cap & Stale Detection
# ===================================================================


def _make_automation_state(
    entity_id: str,
    uid: str,
    last_triggered: str | datetime | None = None,
    friendly_name: str = "Test",
    state_value: str = "on",
    last_updated: datetime | None = None,
) -> MagicMock:
    """Create a mock HA automation state object."""
    from datetime import UTC, timedelta
    from datetime import datetime as _dt

    state = MagicMock()
    state.entity_id = entity_id
    state.state = state_value
    # Default last_updated to 30 days ago so never-triggered automations
    # are old enough to be flagged as stale by default.
    state.last_updated = last_updated or (_dt.now(UTC) - timedelta(days=30))
    state.attributes = {
        "id": uid,
        "friendly_name": friendly_name,
        "last_triggered": last_triggered,
    }
    return state


def _fake_device(device_id: str) -> MagicMock:
    device = MagicMock()
    device.id = device_id
    return device


def _make_registries(device_count: int):
    """Create mock device and entity registries with N devices, each having an entity."""
    device_reg = MagicMock()
    # Keyed AND carrying `.id`: the cap intersects device ids, and from HA
    # 2026.9 those come off the entries rather than the mapping's keys.
    device_reg.devices = {f"dev_{i}": _fake_device(f"dev_{i}") for i in range(device_count)}

    entity_reg = MagicMock()
    # Each device gets one entity so it counts towards the cap
    entities = {}
    for i in range(device_count):
        entry = MagicMock()
        entry.device_id = f"dev_{i}"
        entities[f"entity_{i}"] = entry
    entity_reg.entities = entities

    return device_reg, entity_reg


class TestAutomationCap:
    """Tests for get_selora_automation_cap."""

    def _get_cap(self, device_count: int) -> int:
        hass = MagicMock()
        dev_reg, ent_reg = _make_registries(device_count)
        with (
            patch("homeassistant.helpers.device_registry.async_get", return_value=dev_reg),
            patch("homeassistant.helpers.entity_registry.async_get", return_value=ent_reg),
        ):
            return get_selora_automation_cap(hass)

    def test_cap_scales_with_devices(self) -> None:
        assert self._get_cap(10) == 15  # floor(1.5 * 10)

    def test_cap_floor_on_zero_devices(self) -> None:
        assert self._get_cap(0) == AUTOMATION_CAP_FLOOR

    def test_cap_floor_on_small_home(self) -> None:
        assert self._get_cap(2) == AUTOMATION_CAP_FLOOR  # floor(1.5 * 2) = 3 < 5

    def test_cap_large_home(self) -> None:
        assert self._get_cap(60) == 90  # floor(1.5 * 60)

    def test_cap_ceiling_on_very_large_home(self) -> None:
        assert self._get_cap(500) == AUTOMATION_CAP_CEILING

    def test_cap_odd_device_count(self) -> None:
        assert self._get_cap(7) == 10  # floor(1.5 * 7) = floor(10.5) = 10

    def test_devices_without_entities_not_counted(self) -> None:
        """Infrastructure devices with no entities shouldn't inflate the cap."""
        hass = MagicMock()
        device_reg = MagicMock()
        # 20 devices in registry
        device_reg.devices = {f"dev_{i}": _fake_device(f"dev_{i}") for i in range(20)}

        entity_reg = MagicMock()
        # Only 10 devices have entities
        entities = {}
        for i in range(10):
            entry = MagicMock()
            entry.device_id = f"dev_{i}"
            entities[f"entity_{i}"] = entry
        entity_reg.entities = entities

        with (
            patch("homeassistant.helpers.device_registry.async_get", return_value=device_reg),
            patch("homeassistant.helpers.entity_registry.async_get", return_value=entity_reg),
        ):
            cap = get_selora_automation_cap(hass)
        assert cap == 15  # floor(1.5 * 10), not floor(1.5 * 20)

    def test_cap_reads_the_2026_9_registry_view(self) -> None:
        """The same count off the view HA serves from 2026.9. Read as a mapping
        it degrades silently — `set(registry.devices)` becomes a set of ENTRIES,
        which intersects a set of device ids to nothing and floors the cap for
        every home."""
        hass = MagicMock()
        device_reg = MagicMock()
        device_reg.devices = DeviceRegistryView([_fake_device(f"dev_{i}") for i in range(10)])

        entity_reg = MagicMock()
        entity_reg.entities = {}
        for i in range(10):
            entry = MagicMock()
            entry.device_id = f"dev_{i}"
            entity_reg.entities[f"entity_{i}"] = entry

        with (
            patch("homeassistant.helpers.device_registry.async_get", return_value=device_reg),
            patch("homeassistant.helpers.entity_registry.async_get", return_value=entity_reg),
        ):
            assert get_selora_automation_cap(hass) == 15


class TestCountSeloraAutomations:
    """Tests for count_selora_automations."""

    def test_counts_only_selora_automations(self) -> None:
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state("automation.a", "selora_ai_abc123"),
            _make_automation_state("automation.b", "selora_ai_def456"),
            _make_automation_state("automation.c", "user_custom_123"),
        ]
        assert count_selora_automations(hass) == 2

    def test_counts_zero_when_none(self) -> None:
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state("automation.c", "user_custom_123"),
        ]
        assert count_selora_automations(hass) == 0

    def test_enabled_only_skips_disabled(self) -> None:
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state("automation.a", "selora_ai_aaa", state_value="on"),
            _make_automation_state("automation.b", "selora_ai_bbb", state_value="off"),
            _make_automation_state("automation.c", "selora_ai_ccc", state_value="on"),
        ]
        assert count_selora_automations(hass, enabled_only=True) == 2
        assert count_selora_automations(hass) == 3


class TestFindStaleAutomations:
    """Tests for find_stale_automations."""

    def test_enabled_never_triggered_is_stale(self) -> None:
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.a",
                "selora_ai_abc123",
                last_triggered=None,
                friendly_name="Never triggered",
                state_value="on",
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 1
        assert stale[0]["automation_id"] == "selora_ai_abc123"
        assert stale[0]["last_triggered"] is None

    def test_disabled_never_triggered_not_stale(self) -> None:
        """Disabled automations can't trigger — they shouldn't be flagged as stale."""
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.a",
                "selora_ai_abc123",
                last_triggered=None,
                state_value="off",
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 0

    def test_recently_triggered_not_stale(self) -> None:
        from datetime import UTC, datetime

        recent = datetime.now(UTC).isoformat()
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.a",
                "selora_ai_abc123",
                last_triggered=recent,
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 0

    def test_old_trigger_is_stale(self) -> None:
        from datetime import UTC, datetime, timedelta

        old = (datetime.now(UTC) - timedelta(days=10)).isoformat()
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.a",
                "selora_ai_abc123",
                last_triggered=old,
                friendly_name="Old automation",
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 1
        assert stale[0]["alias"] == "Old automation"

    def test_ignores_non_selora_automations(self) -> None:
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.user",
                "user_custom",
                last_triggered=None,
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 0

    def test_mixed_stale_and_active(self) -> None:
        from datetime import UTC, datetime, timedelta

        recent = datetime.now(UTC).isoformat()
        old = (datetime.now(UTC) - timedelta(days=10)).isoformat()
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state("automation.a", "selora_ai_aaa", last_triggered=recent),
            _make_automation_state("automation.b", "selora_ai_bbb", last_triggered=old),
            _make_automation_state("automation.c", "selora_ai_ccc", last_triggered=None),
            _make_automation_state("automation.d", "user_custom", last_triggered=None),
            _make_automation_state(
                "automation.e", "selora_ai_eee", last_triggered=None, state_value="off"
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 2
        stale_ids = {s["automation_id"] for s in stale}
        assert stale_ids == {"selora_ai_bbb", "selora_ai_ccc"}

    def test_unparseable_last_triggered_skipped(self) -> None:
        """Automations with unparseable last_triggered strings are skipped."""
        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.bad",
                "selora_ai_bad",
                last_triggered="not-a-date",
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 0

    def test_native_datetime_last_triggered(self) -> None:
        """HA typically provides last_triggered as a native datetime object."""
        from datetime import UTC, datetime, timedelta

        old_dt = datetime.now(UTC) - timedelta(days=10)
        hass = MagicMock()
        state = _make_automation_state("automation.a", "selora_ai_aaa")
        state.attributes["last_triggered"] = old_dt
        hass.states.async_all.return_value = [state]
        stale = find_stale_automations(hass)
        assert len(stale) == 1

    def test_naive_datetime_last_triggered(self) -> None:
        """Naive datetimes (no tzinfo) should be treated as UTC."""
        from datetime import datetime, timedelta

        old_naive = datetime.now() - timedelta(days=10)
        hass = MagicMock()
        state = _make_automation_state("automation.a", "selora_ai_aaa")
        state.attributes["last_triggered"] = old_naive
        hass.states.async_all.return_value = [state]
        stale = find_stale_automations(hass)
        assert len(stale) == 1

    def test_unexpected_last_triggered_type_skipped(self) -> None:
        """Unexpected types for last_triggered are skipped with a warning."""
        hass = MagicMock()
        state = _make_automation_state("automation.a", "selora_ai_aaa")
        state.attributes["last_triggered"] = 12345  # not str, datetime, or None
        hass.states.async_all.return_value = [state]
        stale = find_stale_automations(hass)
        assert len(stale) == 0

    def test_newly_created_never_triggered_not_stale(self) -> None:
        """An automation created recently that hasn't triggered yet is not stale."""
        from datetime import UTC, datetime

        hass = MagicMock()
        hass.states.async_all.return_value = [
            _make_automation_state(
                "automation.new",
                "selora_ai_new",
                last_triggered=None,
                last_updated=datetime.now(UTC),  # just created
            ),
        ]
        stale = find_stale_automations(hass)
        assert len(stale) == 0


class TestSpokenPlayMediaRewrite:
    """media_player.play_media handed announcement text plays nothing — it must
    be repaired to tts.speak so doorbell-style announcements actually speak."""

    @staticmethod
    def _hass(
        *,
        tts_entities: list[str] | None = None,
        tts_speak: bool = True,
        known: set[str] | None = None,
    ) -> MagicMock:
        tts_entities = ["tts.home_assistant_cloud"] if tts_entities is None else tts_entities
        known = known if known is not None else set()
        service_registry: dict[str, set[str]] = {
            "tts": {"speak"} if tts_speak else set(),
            "media_player": {"play_media", "turn_on", "volume_set"},
            "light": {"turn_on", "turn_off"},
        }
        hass = MagicMock()
        hass.services.has_service.side_effect = lambda domain, service: (
            service in service_registry.get(domain, set())
        )
        hass.services.async_services_for_domain.side_effect = lambda domain: (
            {svc: {} for svc in service_registry[domain]} if service_registry.get(domain) else {}
        )
        hass.states.async_entity_ids.side_effect = lambda domain: (
            list(tts_entities) if domain == "tts" else []
        )
        hass.states.get.side_effect = lambda eid: MagicMock() if eid in known else None
        return hass

    @pytest.fixture(autouse=True)
    def _patch_entity_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        registry_ids: set[str] = set()

        def _fake_async_get(_hass: Any) -> Any:
            reg = MagicMock()
            reg.async_get.side_effect = lambda eid: MagicMock() if eid in registry_ids else None
            return reg

        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils.er.async_get",
            _fake_async_get,
        )
        self._registry_ids = registry_ids

    @pytest.fixture(autouse=True)
    def _patch_cloud_active(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Default to a working HA Cloud (active Nabu Casa subscription) so a
        # cloud engine is usable; individual tests flip self._cloud_active to
        # model the no-subscription install where cloud TTS is present but mute.
        self._cloud_active = True
        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils._cloud_tts_active",
            lambda _hass: self._cloud_active,
        )

    def _set_registry(self, ids: set[str]) -> None:
        self._registry_ids.clear()
        self._registry_ids.update(ids)

    # -- prose vs. playable-media detection -------------------------------
    @pytest.mark.parametrize(
        "value",
        [
            "There is a visitor at the door",
            "Someone is at the front door.",
            "Good morning, time to wake up",
            "Check http status now",  # 'http' substring alone is not a URI
        ],
    )
    def test_detects_spoken_text(self, value: str) -> None:
        assert _looks_like_spoken_text(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            "玄関に訪問者がいます",  # Japanese, no word spaces
            "Кто-то у двери",  # Russian (Cyrillic)
            "有访客在门口",  # Chinese
            "현관에 방문자가 있습니다",  # Korean
            "Il y a un visiteur à la porte",  # accented Latin
        ],
    )
    def test_detects_non_latin_spoken_text(self, value: str) -> None:
        # i18n: announcements in CJK / Cyrillic / accented scripts must also be
        # repaired, not just ASCII-Latin ones.
        assert _looks_like_spoken_text(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            "media-source://media_source/local/chime.mp3",
            "http://example.com/stream.mp3",
            "spotify:playlist:37i9dQ",
            "/local/doorbell.wav",
            "chime",  # single token, no space
            "",
            "{{ state_attr('sensor.radio', 'url') }}",  # template → dynamic media
            "{% if x %}a{% endif %}",  # statement-block template
        ],
    )
    def test_ignores_playable_media(self, value: str) -> None:
        assert _looks_like_spoken_text(value) is False

    # -- TTS engine resolution --------------------------------------------
    def test_resolve_engine_prefers_piper_over_cloud(self) -> None:
        # HA Cloud (Nabu Casa) is a competitor — never preferred over a
        # local engine, even when it has an active subscription.
        self._cloud_active = True
        hass = self._hass(tts_entities=["tts.piper", "tts.home_assistant_cloud"])
        assert _resolve_tts_engine(hass) == "tts.piper"

    def test_resolve_engine_other_beats_cloud(self) -> None:
        # A usable non-Piper/Google engine wins over cloud even though the
        # sorted list puts "home_assistant_cloud" first.
        self._cloud_active = True
        hass = self._hass(tts_entities=["tts.home_assistant_cloud", "tts.microsoft"])
        assert _resolve_tts_engine(hass) == "tts.microsoft"

    def test_resolve_engine_cloud_only_last_resort(self) -> None:
        # Subscribed cloud-only home still gets an engine — cloud is the
        # fallback when there's no local engine to prefer.
        self._cloud_active = True
        hass = self._hass(tts_entities=["tts.home_assistant_cloud"])
        assert _resolve_tts_engine(hass) == "tts.home_assistant_cloud"

    def test_resolve_engine_none_when_no_tts(self) -> None:
        hass = self._hass(tts_entities=[])
        assert _resolve_tts_engine(hass) is None

    def test_resolve_engine_skips_cloud_without_subscription(self) -> None:
        # The reported case: cloud engine is present (default_config) but there's
        # no active Nabu Casa subscription, so it can't speak. Resolution must
        # skip it and pick the working Piper engine even though cloud is the
        # globally preferred provider.
        self._cloud_active = False
        hass = self._hass(tts_entities=["tts.home_assistant_cloud", "tts.piper"])
        assert _resolve_tts_engine(hass) == "tts.piper"

    def test_resolve_engine_none_when_only_unsubscribed_cloud(self) -> None:
        # Cloud is the only engine and it's not subscribed → nothing can speak.
        self._cloud_active = False
        hass = self._hass(tts_entities=["tts.home_assistant_cloud"])
        assert _resolve_tts_engine(hass) is None

    def test_engine_usable_cloud_gated_on_subscription(self) -> None:
        hass = self._hass(tts_entities=["tts.home_assistant_cloud", "tts.piper"])
        # Piper is always usable when present; cloud only with a subscription.
        assert _tts_engine_usable(hass, "tts.piper") is True
        self._cloud_active = True
        assert _tts_engine_usable(hass, "tts.home_assistant_cloud") is True
        self._cloud_active = False
        assert _tts_engine_usable(hass, "tts.home_assistant_cloud") is False
        # An engine that isn't even present is never usable.
        assert _tts_engine_usable(hass, "tts.absent") is False

    # -- the doorbell repair, end-to-end ----------------------------------
    def test_doorbell_play_media_text_rewritten_to_tts_speak(self) -> None:
        ids = {
            "binary_sensor.reolink_doorbell_visitor",
            "media_player.living_room_sonos",
            "tts.home_assistant_cloud",
        }
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Doorbell Announcer",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.reolink_doorbell_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {
                        "media_content_id": "There is a visitor at the door",
                        "media_content_type": "music",
                    },
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        action = normalized["actions"][0]
        assert action["action"] == "tts.speak"
        assert action["target"] == {"entity_id": "tts.home_assistant_cloud"}
        assert action["data"]["media_player_entity_id"] == "media_player.living_room_sonos"
        assert action["data"]["message"] == "There is a visitor at the door"
        # The non-playable media keys are dropped by the rewrite.
        assert "media_content_id" not in action["data"]
        assert "media_content_type" not in action["data"]

    def test_genuine_play_media_left_untouched(self) -> None:
        self._set_registry({"media_player.living_room_sonos"})
        hass = self._hass(known={"media_player.living_room_sonos"})
        payload = {
            "alias": "Play Doorbell Chime",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {
                        "media_content_id": "media-source://media_source/local/chime.mp3",
                        "media_content_type": "music",
                    },
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        assert normalized["actions"][0]["action"] == "media_player.play_media"

    def test_rewrite_is_not_env_gated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The repair is unconditional here; no environment flag disables it.
        monkeypatch.setenv("SELORA_RAW_MODE", "1")
        self._set_registry({"media_player.living_room_sonos", "tts.home_assistant_cloud"})
        hass = self._hass(known={"media_player.living_room_sonos", "tts.home_assistant_cloud"})
        payload = {
            "alias": "Doorbell Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {"media_content_id": "There is a visitor at the door"},
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        assert normalized["actions"][0]["action"] == "tts.speak"

    def test_no_tts_engine_leaves_action_but_stays_valid(self) -> None:
        self._set_registry({"media_player.living_room_sonos"})
        hass = self._hass(tts_entities=[], known={"media_player.living_room_sonos"})
        payload = {
            "alias": "Doorbell Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {"media_content_id": "There is a visitor at the door"},
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        assert normalized["actions"][0]["action"] == "media_player.play_media"

    def test_rewrite_helper_direct(self) -> None:
        hass = self._hass()
        action = {
            "action": "media_player.play_media",
            "target": {"entity_id": "media_player.living_room_sonos"},
            "data": {"media_content_id": "Dinner is ready"},
        }
        out = _rewrite_spoken_play_media(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        assert out["data"]["message"] == "Dinner is ready"
        assert out["data"]["media_player_entity_id"] == "media_player.living_room_sonos"

    def test_non_latin_announcement_rewritten(self) -> None:
        ids = {"media_player.living_room_sonos", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Doorbell Announcer JP",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {"media_content_id": "玄関に訪問者がいます"},
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        action = normalized["actions"][0]
        assert action["action"] == "tts.speak"
        assert action["data"]["message"] == "玄関に訪問者がいます"

    def test_play_media_announcement_nested_in_choose_rewritten(self) -> None:
        ids = {
            "binary_sensor.reolink_doorbell_visitor",
            "media_player.living_room_sonos",
            "tts.home_assistant_cloud",
        }
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Conditional Doorbell",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.reolink_doorbell_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {
                                    "condition": "state",
                                    "entity_id": "binary_sensor.reolink_doorbell_visitor",
                                    "state": "on",
                                }
                            ],
                            "sequence": [
                                {
                                    "action": "media_player.play_media",
                                    "target": {"entity_id": "media_player.living_room_sonos"},
                                    "data": {"media_content_id": "There is a visitor at the door"},
                                }
                            ],
                        }
                    ]
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        nested = normalized["actions"][0]["choose"][0]["sequence"][0]
        assert nested["action"] == "tts.speak"
        assert nested["target"] == {"entity_id": "tts.home_assistant_cloud"}
        assert nested["data"]["media_player_entity_id"] == "media_player.living_room_sonos"

    def test_area_targeted_play_media_left_untouched(self) -> None:
        # No concrete media_player entity → tts.speak would have no speaker, so
        # the rewrite must bail and leave the original action in place.
        ids = {"tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Area Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"area_id": "living_room"},
                    "data": {"media_content_id": "There is a visitor at the door"},
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        action = normalized["actions"][0]
        assert action["action"] == "media_player.play_media"
        assert action["target"] == {"area_id": "living_room"}

    def test_rewrite_with_hallucinated_speaker_rejected(self) -> None:
        # After the rewrite moves the speaker into data.media_player_entity_id,
        # it must still be validated against the running instance.
        ids = {"tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Ghost Speaker",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.does_not_exist"},
                    "data": {"media_content_id": "There is a visitor at the door"},
                }
            ],
        }
        valid, reason, _normalized = validate_automation_payload(payload, hass)
        assert valid is False
        assert "media_player.does_not_exist" in reason

    def test_play_media_in_nested_sequence_list_rewritten(self) -> None:
        # HA accepts nested sequence lists inside control-flow branches
        # (parallel: [[{...}]]); the announcement inside must still be repaired.
        ids = {"media_player.living_room_sonos", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Parallel Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "parallel": [
                        [
                            {
                                "action": "media_player.play_media",
                                "target": {"entity_id": "media_player.living_room_sonos"},
                                "data": {"media_content_id": "There is a visitor at the door"},
                            }
                        ]
                    ]
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        nested = normalized["actions"][0]["parallel"][0][0]
        assert nested["action"] == "tts.speak"
        assert nested["data"]["media_player_entity_id"] == "media_player.living_room_sonos"

    def test_templated_play_media_left_untouched(self) -> None:
        # A templated media_content_id renders to a dynamic URL/media-source at
        # run time — it must keep playing media, not get spoken, even when TTS
        # is configured.
        ids = {"media_player.living_room_sonos", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Dynamic Radio",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "action": "media_player.play_media",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {
                        "media_content_id": "{{ state_attr('sensor.radio', 'url') }}",
                        "media_content_type": "music",
                    },
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        assert normalized["actions"][0]["action"] == "media_player.play_media"

    def test_resource_collector_tracks_media_player_entity_id(self) -> None:
        # Ignored-entity filtering walks _collect_referenced_resources; the
        # rewritten speaker lives in data.media_player_entity_id, so the
        # collector must surface it (else suggestions speaking through an
        # ignored speaker would never be hidden).
        automation = {
            "alias": "Announcer",
            "triggers": [{"platform": "time", "at": "07:00:00"}],
            "actions": [
                {
                    "action": "tts.speak",
                    "target": {"entity_id": "tts.home_assistant_cloud"},
                    "data": {
                        "media_player_entity_id": "media_player.living_room_sonos",
                        "message": "There is a visitor at the door",
                    },
                }
            ],
        }
        entities, _devices, _areas = _collect_referenced_resources(automation)
        assert "media_player.living_room_sonos" in entities

    def test_rewrite_preserves_other_action_keys(self) -> None:
        hass = self._hass()
        action = {
            "alias": "announce visitor",
            "enabled": True,
            "continue_on_error": True,
            "action": "media_player.play_media",
            "target": {"entity_id": "media_player.living_room_sonos"},
            "data": {"media_content_id": "Dinner is ready"},
        }
        out = _rewrite_spoken_play_media(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        # Per-action metadata survives the rewrite …
        assert out["alias"] == "announce visitor"
        assert out["enabled"] is True
        assert out["continue_on_error"] is True
        # … while the stale media-call keys are gone.
        assert "media_content_id" not in out["data"]


class TestLegacyTtsSayRewrite:
    """``tts.cloud_say`` (and other ``tts.<provider>_say`` services) only exist
    when that provider is set up — ``cloud_say`` needs a paid HA Cloud (Nabu
    Casa) subscription. On an install without it the action calls nothing, so
    it must be repaired to the unified ``tts.speak`` instead of dead-ending."""

    @staticmethod
    def _hass(
        *,
        tts_entities: list[str] | None = None,
        tts_speak: bool = True,
        say_services: set[str] | None = None,
        known: set[str] | None = None,
    ) -> MagicMock:
        tts_entities = ["tts.home_assistant_cloud"] if tts_entities is None else tts_entities
        known = known if known is not None else set()
        tts_services: set[str] = set(say_services or set())
        if tts_speak:
            tts_services.add("speak")
        service_registry: dict[str, set[str]] = {
            "tts": tts_services,
            "media_player": {"play_media", "turn_on", "volume_set"},
            "light": {"turn_on", "turn_off"},
        }
        hass = MagicMock()
        hass.services.has_service.side_effect = lambda domain, service: (
            service in service_registry.get(domain, set())
        )
        hass.services.async_services_for_domain.side_effect = lambda domain: (
            {svc: {} for svc in service_registry[domain]} if service_registry.get(domain) else {}
        )
        hass.states.async_entity_ids.side_effect = lambda domain: (
            list(tts_entities) if domain == "tts" else []
        )
        hass.states.get.side_effect = lambda eid: MagicMock() if eid in known else None
        return hass

    @pytest.fixture(autouse=True)
    def _patch_entity_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        registry_ids: set[str] = set()

        def _fake_async_get(_hass: Any) -> Any:
            reg = MagicMock()
            reg.async_get.side_effect = lambda eid: MagicMock() if eid in registry_ids else None
            return reg

        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils.er.async_get",
            _fake_async_get,
        )
        self._registry_ids = registry_ids

    @pytest.fixture(autouse=True)
    def _patch_cloud_active(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Default to a working HA Cloud (active Nabu Casa subscription) so a
        # cloud engine is usable; individual tests flip self._cloud_active to
        # model the no-subscription install where cloud TTS is present but mute.
        self._cloud_active = True
        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils._cloud_tts_active",
            lambda _hass: self._cloud_active,
        )

    def _set_registry(self, ids: set[str]) -> None:
        self._registry_ids.clear()
        self._registry_ids.update(ids)

    # -- the reported doorbell bug, end-to-end ----------------------------
    def test_cloud_say_without_nabu_casa_rewritten_to_tts_speak(self) -> None:
        # The exact failure mode reported: tts.cloud_say is unregistered (no HA
        # Cloud subscription) so the announcement silently does nothing.
        ids = {"binary_sensor.front_door_visitor", "media_player.living_room_2"}
        self._set_registry(ids | {"tts.home_assistant_cloud"})
        hass = self._hass(known=ids | {"tts.home_assistant_cloud"})
        payload = {
            "alias": "Doorbell Visitor TTS",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "service": "tts.cloud_say",
                    "target": {"entity_id": "media_player.living_room_2"},
                    "data": {"message": "Someone is at the front door."},
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        action = normalized["actions"][0]
        assert action["action"] == "tts.speak"
        assert action["target"] == {"entity_id": "tts.home_assistant_cloud"}
        assert action["data"]["media_player_entity_id"] == "media_player.living_room_2"
        assert action["data"]["message"] == "Someone is at the front door."

    # -- tts.speak engine retargeting -------------------------------------
    def test_tts_speak_dead_engine_retargeted_to_live_one(self) -> None:
        # The reported HomePod case: the LLM copied tts.home_assistant_cloud from
        # the prompt, but the only live engine here is Piper. The cloud engine is
        # not in the live tts.* set, so retarget to the available one.
        hass = self._hass(tts_entities=["tts.piper"])
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.home_assistant_cloud"},
            "data": {
                "media_player_entity_id": "media_player.kitchen",
                "message": "Someone is at the front door",
            },
        }
        out = _retarget_tts_speak_engine(action, hass)
        assert out is not None
        assert out["target"] == {"entity_id": "tts.piper"}
        # Everything else is preserved untouched.
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"
        assert out["data"]["message"] == "Someone is at the front door"

    def test_tts_speak_live_engine_left_untouched(self) -> None:
        # The LLM picked an engine that actually exists live — keep its choice.
        hass = self._hass(tts_entities=["tts.home_assistant_cloud", "tts.piper"])
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.home_assistant_cloud"},
            "data": {"media_player_entity_id": "media_player.kitchen", "message": "hi"},
        }
        assert _retarget_tts_speak_engine(action, hass) is None

    def test_tts_speak_missing_engine_gets_resolved_one(self) -> None:
        # tts.speak without a target engine fails at runtime; inject a live one.
        hass = self._hass(tts_entities=["tts.piper"])
        action = {
            "action": "tts.speak",
            "data": {"media_player_entity_id": "media_player.kitchen", "message": "hi"},
        }
        out = _retarget_tts_speak_engine(action, hass)
        assert out is not None
        assert out["target"] == {"entity_id": "tts.piper"}

    def test_tts_speak_no_live_engine_left_as_is(self) -> None:
        # No working TTS at all → leave the action for the downstream gates
        # rather than emit a guessed engine.
        hass = self._hass(tts_entities=[])
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.home_assistant_cloud"},
            "data": {"media_player_entity_id": "media_player.kitchen", "message": "hi"},
        }
        assert _retarget_tts_speak_engine(action, hass) is None

    def test_tts_speak_templated_engine_left_as_is(self) -> None:
        # A templated engine resolves at runtime — don't second-guess it.
        hass = self._hass(tts_entities=["tts.piper"])
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.{{ states('input_select.engine') }}"},
            "data": {"media_player_entity_id": "media_player.kitchen", "message": "hi"},
        }
        assert _retarget_tts_speak_engine(action, hass) is None

    def test_validate_payload_retargets_dead_tts_speak_engine(self) -> None:
        # End-to-end: an LLM-emitted tts.speak whose cloud engine only lingers in
        # the registry (disabled, no live state) passes the unknown-entity gate
        # today, then runs mute. validate_automation_payload must retarget it to
        # the live Piper engine before persisting.
        ids = {"binary_sensor.front_door_visitor", "media_player.kitchen", "tts.piper"}
        # Cloud engine is registry-known (so the unknown-entity gate accepts it)
        # but NOT live (absent from async_entity_ids("tts")).
        self._set_registry(ids | {"tts.home_assistant_cloud"})
        hass = self._hass(tts_entities=["tts.piper"], known=ids)
        payload = {
            "alias": "Doorbell Announcement",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "action": "tts.speak",
                    "target": {"entity_id": "tts.home_assistant_cloud"},
                    "data": {
                        "media_player_entity_id": "media_player.kitchen",
                        "message": "Someone is at the front door",
                    },
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        action = normalized["actions"][0]
        assert action["action"] == "tts.speak"
        assert action["target"] == {"entity_id": "tts.piper"}
        assert action["data"]["media_player_entity_id"] == "media_player.kitchen"

    def test_tts_speak_unsubscribed_cloud_retargeted_to_working_engine(self) -> None:
        # The exact reported HomePod case: cloud engine is present and live but
        # there's NO Nabu Casa subscription, so it validates yet plays nothing.
        # Retarget to the home's working Piper engine.
        self._cloud_active = False
        hass = self._hass(tts_entities=["tts.home_assistant_cloud", "tts.piper"])
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.home_assistant_cloud"},
            "data": {
                "media_player_entity_id": "media_player.kitchen",
                "message": "Someone is at the front door",
            },
        }
        out = _retarget_tts_speak_engine(action, hass)
        assert out is not None
        assert out["target"] == {"entity_id": "tts.piper"}
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"

    def test_tts_speak_subscribed_cloud_left_untouched(self) -> None:
        # With an active subscription the cloud engine works — keep the choice.
        self._cloud_active = True
        hass = self._hass(tts_entities=["tts.home_assistant_cloud", "tts.piper"])
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.home_assistant_cloud"},
            "data": {"media_player_entity_id": "media_player.kitchen", "message": "hi"},
        }
        assert _retarget_tts_speak_engine(action, hass) is None

    def test_validate_payload_retargets_unsubscribed_cloud_engine(self) -> None:
        # End-to-end: cloud engine is registry-known AND live (default_config),
        # but no subscription → it passes the unknown-entity gate, then runs
        # mute. validate_automation_payload must retarget it to live Piper.
        self._cloud_active = False
        ids = {
            "binary_sensor.front_door_visitor",
            "media_player.kitchen",
            "tts.home_assistant_cloud",
            "tts.piper",
        }
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.piper"],
            known=ids,
        )
        payload = {
            "alias": "Doorbell Announcement",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "action": "tts.speak",
                    "target": {"entity_id": "tts.home_assistant_cloud"},
                    "data": {
                        "media_player_entity_id": "media_player.kitchen",
                        "message": "Someone is at the front door",
                    },
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        assert normalized["actions"][0]["target"] == {"entity_id": "tts.piper"}

    def test_registered_cloud_say_still_canonicalized(self) -> None:
        # Even when tts.cloud_say is registered (HA's `cloud` integration ships
        # enabled by default and registers it), canonicalize to the portable
        # tts.speak so the automation never hard-codes a provider-specific
        # service. _resolve_tts_engine prefers the cloud engine, so the voice
        # is preserved.
        ids = {"media_player.living_room_2", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(say_services={"cloud_say"}, known=ids)
        action = {
            "service": "tts.cloud_say",
            "target": {"entity_id": "media_player.living_room_2"},
            "data": {"message": "Someone is at the front door."},
        }
        out = _rewrite_legacy_tts_say(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        assert out["target"] == {"entity_id": "tts.home_assistant_cloud"}
        assert out["data"]["media_player_entity_id"] == "media_player.living_room_2"
        assert out["data"]["message"] == "Someone is at the front door."

    def test_registered_cloud_say_without_subscription_rewritten(self) -> None:
        # The exact reported case: tts.cloud_say is REGISTERED (HA's `cloud`
        # integration ships in default_config and registers it unconditionally)
        # but there's no active Nabu Casa subscription, so the cloud engine is
        # mute. Registration alone must not be mistaken for a working call — the
        # broken cloud_say is rewritten onto the install's working engine.
        self._cloud_active = False
        ids = {"media_player.kitchen", "tts.home_assistant_cloud", "tts.google_translate_en_com"}
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.google_translate_en_com"],
            say_services={"cloud_say"},  # registered via default_config, but mute
            known=ids,
        )
        action = {
            "service": "tts.cloud_say",
            "data": {
                "entity_id": "media_player.kitchen",
                "message": "Someone is at the front door.",
            },
        }
        out = _rewrite_legacy_tts_say(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        # Cloud is unusable, so we fall back to the working (google) engine.
        assert out["target"] == {"entity_id": "tts.google_translate_en_com"}
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"
        assert out["data"]["message"] == "Someone is at the front door."

    def test_third_party_google_cloud_say_not_subscription_gated(self) -> None:
        # A third-party say service whose name merely contains "cloud"
        # (google_cloud_say) is NOT Home Assistant Cloud — it must not be gated
        # on a Nabu Casa subscription. Here google_cloud_say is registered +
        # working, and the only OTHER usable engine is piper (a DIFFERENT
        # provider). The fix keeps google_cloud_say classified as usable, so the
        # "don't swap a working provider's voice" gate leaves it as-is rather
        # than rewriting it onto piper. (Before the fix it was misclassified as
        # HA Cloud → "unusable" → silently rewritten to the piper voice.)
        self._cloud_active = False
        ids = {"media_player.kitchen", "tts.home_assistant_cloud", "tts.piper"}
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.piper"],
            say_services={"google_cloud_say"},  # registered third-party, working
            known=ids,
        )
        action = {
            "service": "tts.google_cloud_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "Dinner is ready"},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_third_party_google_cloud_engine_usable_without_subscription(self) -> None:
        # The HA-cloud subscription gate is anchored to home_assistant_cloud,
        # so a third-party tts.google_cloud_* engine stays usable with no
        # Nabu Casa subscription.
        self._cloud_active = False
        ids = {"tts.home_assistant_cloud", "tts.google_cloud_en_us"}
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.google_cloud_en_us"],
            known=ids,
        )
        assert _tts_engine_usable(hass, "tts.google_cloud_en_us") is True
        # The genuine HA cloud engine is still gated off without a subscription.
        assert _tts_engine_usable(hass, "tts.home_assistant_cloud") is False

    # -- TTS media-source URI (media-source://tts/cloud_say?message=…) ----
    def test_tts_media_source_cloud_say_uri_rewritten(self) -> None:
        # The reported third variant: the LLM encodes the announcement as a
        # play_media call whose media_content_id is a TTS media-source URI with
        # the cloud_say engine baked in. cloud_say needs a Nabu Casa
        # subscription, so without one play_media fails at run time. Extract the
        # message and rebuild as tts.speak on the working (google) engine.
        self._cloud_active = False
        ids = {"media_player.kitchen", "tts.home_assistant_cloud", "tts.google_translate_en_com"}
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.google_translate_en_com"],
            known=ids,
        )
        action = {
            "service": "media_player.play_media",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {
                "media_content_id": (
                    "media-source://tts/cloud_say?message=Someone+is+at+the+front+door"
                ),
                "media_content_type": "music",
            },
        }
        out = _rewrite_tts_media_source(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        assert out["target"] == {"entity_id": "tts.google_translate_en_com"}
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"
        # The '+'-encoded message is URL-decoded back to a plain sentence.
        assert out["data"]["message"] == "Someone is at the front door"
        # The old media-call keys are dropped — no stale media_content_id/type.
        assert "media_content_id" not in out["data"]
        assert "media_content_type" not in out["data"]

    def test_tts_media_source_preserves_provider_when_usable(self) -> None:
        # When the URI's own provider (cloud) IS usable, keep its voice rather
        # than swapping engines.
        self._cloud_active = True
        ids = {"media_player.kitchen", "tts.home_assistant_cloud", "tts.google_translate_en_com"}
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.google_translate_en_com"],
            known=ids,
        )
        action = {
            "service": "media_player.play_media",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {
                "media_content_id": "media-source://tts/cloud_say?message=Dinner+is+ready&language=en",
                "media_content_type": "music",
            },
        }
        out = _rewrite_tts_media_source(action, hass)
        assert out is not None
        assert out["target"] == {"entity_id": "tts.home_assistant_cloud"}
        assert out["data"]["message"] == "Dinner is ready"
        # language query param is carried across to tts.speak.
        assert out["data"]["language"] == "en"

    def test_tts_media_source_templated_uri_left_alone(self) -> None:
        # A templated media_content_id resolves at run time — never rewrite a
        # guess.
        self._cloud_active = False
        ids = {"media_player.kitchen", "tts.google_translate_en_com"}
        self._set_registry(ids)
        hass = self._hass(tts_entities=["tts.google_translate_en_com"], known=ids)
        action = {
            "service": "media_player.play_media",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {
                "media_content_id": "media-source://tts/cloud_say?message={{ states('input_text.x') }}",
                "media_content_type": "music",
            },
        }
        assert _rewrite_tts_media_source(action, hass) is None

    def test_doorbell_tts_media_source_automation_end_to_end(self) -> None:
        # The user's exact reported automation: a doorbell trigger + a
        # play_media action carrying a media-source://tts/cloud_say URI. Without
        # a Nabu Casa subscription it validates but is silent. The full
        # validate_automation_payload path must repair the action to tts.speak.
        self._cloud_active = False
        ids = {
            "binary_sensor.front_door_visitor",
            "media_player.kitchen",
            "tts.home_assistant_cloud",
            "tts.google_translate_en_com",
        }
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.google_translate_en_com"],
            known=ids,
        )
        payload = {
            "alias": "Doorbell Announcement",
            "triggers": [
                {
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                    "trigger": "state",
                }
            ],
            "conditions": [],
            "actions": [
                {
                    "action": "media_player.play_media",
                    "data": {
                        "media_content_id": (
                            "media-source://tts/cloud_say?message=Someone+is+at+the+front+door"
                        ),
                        "media_content_type": "music",
                    },
                    "target": {"entity_id": "media_player.kitchen"},
                }
            ],
            "mode": "single",
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        action = normalized["actions"][0]
        assert action["action"] == "tts.speak"
        assert action["target"] == {"entity_id": "tts.google_translate_en_com"}
        assert action["data"]["media_player_entity_id"] == "media_player.kitchen"
        assert action["data"]["message"] == "Someone is at the front door"

    def test_tts_media_source_non_tts_play_media_untouched(self) -> None:
        # A genuine media URL is not a TTS media source — leave it alone.
        self._cloud_active = False
        ids = {"media_player.kitchen", "tts.google_translate_en_com"}
        self._set_registry(ids)
        hass = self._hass(tts_entities=["tts.google_translate_en_com"], known=ids)
        action = {
            "service": "media_player.play_media",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {
                "media_content_id": "https://example.com/stream.mp3",
                "media_content_type": "music",
            },
        }
        assert _rewrite_tts_media_source(action, hass) is None

    def test_google_translate_say_rewritten(self) -> None:
        ids = {"media_player.kitchen", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        action = {
            "action": "tts.google_translate_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "Dinner is ready", "language": "en"},
        }
        out = _rewrite_legacy_tts_say(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        assert out["target"] == {"entity_id": "tts.home_assistant_cloud"}
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"
        assert out["data"]["message"] == "Dinner is ready"
        # tts.speak understands language too — carry it across.
        assert out["data"]["language"] == "en"

    def test_registered_legacy_say_keeps_its_own_provider_engine(self) -> None:
        # Multi-engine install: a REGISTERED tts.google_translate_say must
        # canonicalize to the GOOGLE engine, never the (globally preferred)
        # cloud engine — otherwise we'd silently change the voice/provider.
        ids = {
            "media_player.kitchen",
            "tts.home_assistant_cloud",
            "tts.google_translate_en_com",
        }
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud", "tts.google_translate_en_com"],
            say_services={"google_translate_say"},  # registered + working
            known=ids,
        )
        action = {
            "service": "tts.google_translate_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "Dinner is ready"},
        }
        out = _rewrite_legacy_tts_say(action, hass)
        assert out is not None
        assert out["action"] == "tts.speak"
        assert out["target"] == {"entity_id": "tts.google_translate_en_com"}

    def test_registered_legacy_say_left_when_no_matching_engine(self) -> None:
        # A REGISTERED (working) tts.google_translate_say on an install whose
        # only engine is the cloud one: don't swap it onto a different provider
        # — leave it as-is.
        ids = {"media_player.kitchen", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud"],
            say_services={"google_translate_say"},
            known=ids,
        )
        action = {
            "service": "tts.google_translate_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "Dinner is ready"},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_speaker_in_bare_entity_id_rewritten(self) -> None:
        # Older legacy say configs put the speaker in a top-level entity_id.
        ids = {"media_player.kitchen", "tts.home_assistant_cloud"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        action = {
            "service": "tts.cloud_say",
            "entity_id": "media_player.kitchen",
            "data": {"message": "Dinner is ready"},
        }
        out = _rewrite_legacy_tts_say(action, hass)
        assert out is not None
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"

    def test_no_message_left_untouched(self) -> None:
        hass = self._hass()
        action = {
            "service": "tts.cloud_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_no_tts_speak_leaves_action(self) -> None:
        hass = self._hass(tts_speak=False)
        action = {
            "service": "tts.cloud_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "hi"},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_no_engine_leaves_action(self) -> None:
        hass = self._hass(tts_entities=[])
        action = {
            "service": "tts.cloud_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "hi"},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_area_target_leaves_action(self) -> None:
        # No concrete media_player speaker → tts.speak has nowhere to play.
        hass = self._hass()
        action = {
            "service": "tts.cloud_say",
            "target": {"area_id": "living_room"},
            "data": {"message": "hi"},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_unregistered_cloud_say_with_no_repair_path_is_rejected(self) -> None:
        # No TTS engine to retarget to → the rewrite bails and the missing
        # service gate rejects the automation rather than persisting a no-op.
        ids = {"media_player.living_room_2"}
        self._set_registry(ids)
        hass = self._hass(tts_entities=[], known=ids)
        payload = {
            "alias": "Doorbell Visitor TTS",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "service": "tts.cloud_say",
                    "target": {"entity_id": "media_player.living_room_2"},
                    "data": {"message": "Someone is at the front door."},
                }
            ],
        }
        valid, reason, _normalized = validate_automation_payload(payload, hass)
        assert valid is False
        assert "tts.cloud_say" in reason

    def test_repro_screenshot_unregistered_multi_action(self) -> None:
        # REPRO of the reported screenshot: a multi-action announcement
        # (volume_set, delay, tts.cloud_say, delay, volume_set) where
        # tts.cloud_say is UNREGISTERED but a TTS engine + concrete speaker
        # exist. Asserts what the validator actually does end-to-end.
        ids = {"binary_sensor.front_door_visitor", "media_player.kitchen"}
        self._set_registry(ids | {"tts.home_assistant_cloud"})
        hass = self._hass(
            tts_entities=["tts.home_assistant_cloud"],
            say_services=set(),  # cloud_say NOT registered
            known=ids | {"tts.home_assistant_cloud"},
        )
        payload = {
            "alias": "Doorbell Visitor",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "service": "media_player.volume_set",
                    "target": {"entity_id": "media_player.kitchen"},
                    "data": {"volume_level": 0.5},
                },
                {"delay": {"seconds": 1}},
                {
                    "service": "tts.cloud_say",
                    "target": {"entity_id": "media_player.kitchen"},
                    "data": {"message": "A visitor is at the front door."},
                },
                {"delay": {"seconds": 10}},
                {
                    "service": "media_player.volume_set",
                    "target": {"entity_id": "media_player.kitchen"},
                    "data": {"volume_level": 0.75},
                },
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        assert normalized is not None
        say = normalized["actions"][2]
        assert say["action"] == "tts.speak", say
        assert "cloud_say" not in str(normalized)

    def test_non_say_tts_service_left_untouched(self) -> None:
        # tts.speak itself isn't a legacy say verb — must not be touched.
        hass = self._hass()
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.home_assistant_cloud"},
            "data": {
                "media_player_entity_id": "media_player.kitchen",
                "message": "hi",
            },
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_templated_say_service_left_untouched(self) -> None:
        # A templated service name resolves at runtime; rewriting it to a
        # fixed tts.speak engine would change behavior. Leave it alone (the
        # service-existence gate skips templated names too).
        hass = self._hass()
        action = {
            "service": "tts.{{ states('input_select.tts_provider') }}_say",
            "target": {"entity_id": "media_player.kitchen"},
            "data": {"message": "hi"},
        }
        assert _rewrite_legacy_tts_say(action, hass) is None

    def test_cloud_say_nested_in_choose_rewritten(self) -> None:
        ids = {
            "binary_sensor.front_door_visitor",
            "media_player.living_room_2",
            "tts.home_assistant_cloud",
        }
        self._set_registry(ids)
        hass = self._hass(known=ids)
        payload = {
            "alias": "Conditional Doorbell",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {
                                    "condition": "state",
                                    "entity_id": "binary_sensor.front_door_visitor",
                                    "state": "on",
                                }
                            ],
                            "sequence": [
                                {
                                    "service": "tts.cloud_say",
                                    "target": {"entity_id": "media_player.living_room_2"},
                                    "data": {"message": "Someone is at the front door."},
                                }
                            ],
                        }
                    ]
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        nested = normalized["actions"][0]["choose"][0]["sequence"][0]
        assert nested["action"] == "tts.speak"
        assert nested["data"]["media_player_entity_id"] == "media_player.living_room_2"

    def test_unrepairable_nested_cloud_say_is_rejected(self) -> None:
        # No TTS engine → the nested cloud_say can't be repaired and is left
        # in place. The service gate must reject it just like a top-level one,
        # not persist a silent/non-existent service buried in a choose branch.
        ids = {"binary_sensor.front_door_visitor", "media_player.living_room_2"}
        self._set_registry(ids)
        hass = self._hass(tts_entities=[], known=ids)
        payload = {
            "alias": "Conditional Doorbell",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "binary_sensor.front_door_visitor",
                    "to": "on",
                }
            ],
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [
                                {
                                    "condition": "state",
                                    "entity_id": "binary_sensor.front_door_visitor",
                                    "state": "on",
                                }
                            ],
                            "sequence": [
                                {
                                    "service": "tts.cloud_say",
                                    "target": {"entity_id": "media_player.living_room_2"},
                                    "data": {"message": "Someone is at the front door."},
                                }
                            ],
                        }
                    ]
                }
            ],
        }
        valid, reason, _normalized = validate_automation_payload(payload, hass)
        assert valid is False
        assert "tts.cloud_say" in reason

    def test_templated_say_service_passes_validation_unchanged(self) -> None:
        # The whole automation must validate (templated services are skipped by
        # the existence gate) and the service name must be preserved verbatim.
        ids = {"media_player.living_room_2"}
        self._set_registry(ids)
        hass = self._hass(known=ids)
        templated = "tts.{{ states('input_select.tts_provider') }}_say"
        payload = {
            "alias": "Templated Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "service": templated,
                    "target": {"entity_id": "media_player.living_room_2"},
                    "data": {"message": "hello"},
                }
            ],
        }
        valid, reason, normalized = validate_automation_payload(payload, hass)
        assert valid, reason
        act = normalized["actions"][0]
        assert act.get("action", act.get("service")) == templated

    def test_unrepairable_cloud_say_in_nested_parallel_list_is_rejected(self) -> None:
        # HA accepts parallel: [[{...}]]; _iter_service_actions must recurse
        # into the inner list so an unrepairable missing service there is
        # rejected, not persisted.
        ids = {"media_player.living_room_2"}
        self._set_registry(ids)
        hass = self._hass(tts_entities=[], known=ids)
        payload = {
            "alias": "Parallel Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "parallel": [
                        [
                            {
                                "service": "tts.cloud_say",
                                "target": {"entity_id": "media_player.living_room_2"},
                                "data": {"message": "Someone is at the front door."},
                            }
                        ]
                    ]
                }
            ],
        }
        valid, reason, _normalized = validate_automation_payload(payload, hass)
        assert valid is False
        assert "tts.cloud_say" in reason

    def test_unrepairable_nested_cloud_say_in_repeat_is_rejected(self) -> None:
        # Same hole, reached through a repeat.sequence branch.
        ids = {"media_player.living_room_2"}
        self._set_registry(ids)
        hass = self._hass(tts_entities=[], known=ids)
        payload = {
            "alias": "Repeated Announcer",
            "trigger": [{"platform": "time", "at": "07:00:00"}],
            "action": [
                {
                    "repeat": {
                        "count": 2,
                        "sequence": [
                            {
                                "service": "tts.cloud_say",
                                "target": {"entity_id": "media_player.living_room_2"},
                                "data": {"message": "Someone is at the front door."},
                            }
                        ],
                    }
                }
            ],
        }
        valid, reason, _normalized = validate_automation_payload(payload, hass)
        assert valid is False
        assert "tts.cloud_say" in reason


class TestBuildServiceFeedback:
    """Tests for build_service_feedback — the ground-truth correction text fed
    back to the model when an automation fails validation."""

    @staticmethod
    def _hass(services: dict[str, list[str]], integrations: dict[str, str]) -> MagicMock:
        hass = MagicMock()
        hass.services.async_services_for_domain.side_effect = lambda domain: (
            {svc: {} for svc in services.get(domain, [])}
        )

        def _fake_async_get(_hass: Any) -> Any:
            reg = MagicMock()

            def _entry(eid: str) -> Any:
                if eid not in integrations:
                    return None
                entry = MagicMock()
                entry.platform = integrations[eid]
                return entry

            reg.async_get.side_effect = _entry
            return reg

        hass._fake_async_get = _fake_async_get
        return hass

    def _patch_registry(self, hass: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils.er.async_get",
            hass._fake_async_get,
        )

    def test_nonexistent_service_names_real_integration_services(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The doorbell case: media_player.snapshot doesn't exist; the target is
        a Sonos, so the feedback must name the real sonos.* services."""
        hass = self._hass(
            services={
                "media_player": ["play_media", "media_pause", "volume_set"],
                "sonos": ["snapshot", "restore", "play_queue"],
            },
            integrations={"media_player.living_room": "sonos"},
        )
        self._patch_registry(hass, monkeypatch)
        rejected = {
            "alias": "Doorbell announce",
            "action": [
                {
                    "action": "media_player.snapshot",
                    "target": {"entity_id": "media_player.living_room"},
                },
            ],
        }
        out = build_service_feedback(
            hass,
            "action uses non-existent service 'media_player.snapshot'",
            rejected,
        )
        assert "media_player.snapshot" in out
        assert "does not exist" in out
        # The integration behind the target entity, with its real services.
        assert "sonos" in out
        assert "sonos.snapshot" in out
        assert "sonos.restore" in out
        # The stated domain's real services are listed too.
        assert "media_player.play_media" in out
        # And the model is told not to invent services.
        assert "Do not invent" in out

    def test_nonexistent_service_finds_target_in_nested_branch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The offending action can live inside a choose/if branch — the walker
        must still resolve its target entity."""
        hass = self._hass(
            services={"sonos": ["snapshot", "restore"], "media_player": ["play_media"]},
            integrations={"media_player.den": "sonos"},
        )
        self._patch_registry(hass, monkeypatch)
        rejected = {
            "alias": "Nested",
            "action": [
                {
                    "choose": [
                        {
                            "conditions": [],
                            "sequence": [
                                {
                                    "action": "media_player.restore",
                                    "target": {"entity_id": "media_player.den"},
                                }
                            ],
                        }
                    ]
                }
            ],
        }
        out = build_service_feedback(
            hass,
            "action uses non-existent service 'media_player.restore'",
            rejected,
        )
        assert "sonos.restore" in out

    def test_read_only_domain_feedback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        hass = self._hass(services={}, integrations={})
        self._patch_registry(hass, monkeypatch)
        out = build_service_feedback(
            hass,
            "action targets read-only domain 'binary_sensor' (binary_sensor.motion)",
            {"alias": "x", "action": []},
        )
        assert "binary_sensor" in out
        assert "read-only" in out
        # Steers toward using state in a trigger/condition.
        assert "trigger" in out

    def test_generic_reason_falls_back_to_resubmit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        hass = self._hass(services={}, integrations={})
        self._patch_registry(hass, monkeypatch)
        out = build_service_feedback(
            hass, "automation must include at least one trigger", {"alias": "x"}
        )
        assert "resubmit" in out.lower()
        assert "automation must include at least one trigger" in out

    def test_unknown_target_integration_still_lists_domain_services(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When the target entity isn't in the registry, we can't name its
        integration, but the stated domain's real services still help."""
        hass = self._hass(
            services={"media_player": ["play_media", "media_pause"]},
            integrations={},
        )
        self._patch_registry(hass, monkeypatch)
        rejected = {
            "alias": "x",
            "action": [
                {
                    "action": "media_player.snapshot",
                    "target": {"entity_id": "media_player.ghost"},
                }
            ],
        }
        out = build_service_feedback(
            hass, "action uses non-existent service 'media_player.snapshot'", rejected
        )
        assert "media_player.play_media" in out


# ── An explicit null is not a value ─────────────────────────────────────────
#
# "Replace the illuminance with 15 minutes before sunset to 15 minutes after
# sunrise" came back as sun conditions carrying the sun TRIGGER's keys, valued
# null. Our validator accepted it, the panel said SAVED, and HA refused to set
# the automation up: `extra keys not allowed @ data['event']. Got None`. The
# user is told it worked and Home Assistant tells them it is broken.


def _sun_payload(conditions: list[dict[str, object]]) -> dict[str, object]:
    return {
        "alias": "Stairs Low Light",
        "triggers": [
            {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": "on"}
        ],
        "conditions": conditions,
        "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.sconces"}}],
    }


def test_a_null_key_is_dropped_rather_than_written() -> None:
    """HA rejects the KEY, not the value, so a padded null fails the reload.
    Dropped by value, not by name: the pair this replaced covered `to`/`from`
    on a trigger, and the next one to arrive was `event`/`offset`."""
    ok, err, norm = validate_automation_payload(
        _sun_payload(
            [
                {
                    "condition": "sun",
                    "after": "sunset",
                    "after_offset": "-00:15:00",
                    "event": None,
                    "offset": None,
                }
            ]
        ),
        None,
    )
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == [
        {"condition": "sun", "after": "sunset", "after_offset": "-00:15:00"}
    ]


def test_nulls_are_dropped_inside_a_logical_wrapper() -> None:
    """`_validate_condition` always recursed into and/or/not; normalization did
    not, so every coercion here applied only to conditions the model happened
    to write flat. The reported automation wrapped both sun conditions in an
    `or`, which is the ordinary way to express a window."""
    ok, err, norm = validate_automation_payload(
        _sun_payload(
            [
                {
                    "condition": "or",
                    "conditions": [
                        {"condition": "sun", "after": "sunset", "event": None},
                        {"condition": "sun", "before": "sunrise", "offset": None},
                    ],
                }
            ]
        ),
        None,
    )
    assert ok, err
    assert norm is not None
    assert norm["conditions"][0]["conditions"] == [
        {"condition": "sun", "after": "sunset"},
        {"condition": "sun", "before": "sunrise"},
    ]


def test_a_sun_condition_that_constrains_nothing_is_refused() -> None:
    """The other half, and the reason dropping the nulls is not enough on its
    own: what is left is trivially true, so the automation would run at any
    hour and the window the user asked for would be gone with nothing to show
    it was lost. Refused so the model corrects itself."""
    ok, err, _ = validate_automation_payload(
        _sun_payload([{"condition": "sun", "event": None, "offset": None}]), None
    )
    assert not ok
    assert "constrains nothing" in err


def test_the_sun_triggers_keys_are_named_when_used_on_a_condition() -> None:
    """Refused rather than translated: `event: sunset` does not say whether the
    window opens or closes there, so guessing would write a rule nobody asked
    for. The message names the keys a condition actually takes."""
    ok, err, _ = validate_automation_payload(
        _sun_payload([{"condition": "sun", "event": "sunset", "offset": "-00:15:00"}]), None
    )
    assert not ok
    assert "TRIGGER's keys" in err
    assert "before" in err and "after" in err


def test_a_valid_sun_window_still_passes() -> None:
    """The shape the refinement should have produced."""
    ok, err, norm = validate_automation_payload(
        _sun_payload(
            [
                {
                    "condition": "or",
                    "conditions": [
                        {"condition": "sun", "after": "sunset", "after_offset": "-00:15:00"},
                        {"condition": "sun", "before": "sunrise", "before_offset": "00:15:00"},
                    ],
                }
            ]
        ),
        None,
    )
    assert ok, err
    assert norm is not None


# ── A split night window never runs ─────────────────────────────────────────
#
# "15 minutes before sunset to 15 minutes after sunrise" came back as two
# SIBLING sun conditions. HA special-cases the pair inside ONE condition —
# `now < sunrise+offset or now > sunset+offset`, the window that wraps
# midnight — but siblings are ANDed, and no instant is both after tonight's
# sunset and before this morning's sunrise. The automation validates, reloads,
# renders the right window on the card, and its actions never fire.


def test_a_split_night_window_is_merged_into_one_condition() -> None:
    """The reported shape, offsets and all. Merged rather than refused: the two
    conditions carry exactly the fields the merged one takes."""
    ok, err, norm = validate_automation_payload(
        _sun_payload(
            [
                {"condition": "sun", "after": "sunset", "after_offset": "-00:15:00"},
                {"condition": "sun", "before": "sunrise", "before_offset": "00:15:00"},
            ]
        ),
        None,
    )
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == [
        {
            "condition": "sun",
            "after": "sunset",
            "after_offset": "-00:15:00",
            "before": "sunrise",
            "before_offset": "00:15:00",
        }
    ]


def test_the_pair_merges_without_offsets_and_in_either_order() -> None:
    """Order is the model's, not ours — and the merged condition keeps the
    position of whichever came first, so the rest of the list is undisturbed."""
    ok, err, norm = validate_automation_payload(
        _sun_payload(
            [
                {"condition": "sun", "before": "sunrise"},
                {"condition": "state", "entity_id": "light.sconces", "state": "off"},
                {"condition": "sun", "after": "sunset"},
            ]
        ),
        None,
    )
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == [
        {"condition": "sun", "before": "sunrise", "after": "sunset"},
        {"condition": "state", "entity_id": "light.sconces", "state": "off"},
    ]


def test_an_or_wrapped_pair_is_left_alone() -> None:
    """The other correct spelling of the same window. Merging it would be
    harmless and pointless; `not` is skipped for a real reason — its members
    are negated one by one, so the never-true argument does not apply."""
    payload = _sun_payload(
        [
            {
                "condition": "or",
                "conditions": [
                    {"condition": "sun", "after": "sunset"},
                    {"condition": "sun", "before": "sunrise"},
                ],
            }
        ]
    )
    ok, err, norm = validate_automation_payload(payload, None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"][0]["conditions"] == [
        {"condition": "sun", "after": "sunset"},
        {"condition": "sun", "before": "sunrise"},
    ]


def test_an_and_wrapped_pair_is_merged() -> None:
    """`and` is the explicit spelling of what a bare list already means, and
    HA's shorthand `{and: [...]}` is a third. All three reach the same list."""
    for conditions in (
        [
            {
                "condition": "and",
                "conditions": [
                    {"condition": "sun", "after": "sunset"},
                    {"condition": "sun", "before": "sunrise"},
                ],
            }
        ],
        [
            {
                "and": [
                    {"condition": "sun", "after": "sunset"},
                    {"condition": "sun", "before": "sunrise"},
                ]
            }
        ],
    ):
        ok, err, norm = validate_automation_payload(_sun_payload(conditions), None)
        assert ok, err
        assert norm is not None
        wrapper = norm["conditions"][0]
        nested = wrapper.get("conditions", wrapper.get("and"))
        assert nested == [{"condition": "sun", "after": "sunset", "before": "sunrise"}]


def test_the_daytime_pair_is_left_alone() -> None:
    """`after: sunrise` + `before: sunset` ANDed is true all day — the window
    does not cross midnight, so there is nothing wrong with it."""
    conditions = [
        {"condition": "sun", "after": "sunrise"},
        {"condition": "sun", "before": "sunset"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(conditions)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == conditions


def test_an_ambiguous_set_of_sun_conditions_is_left_alone() -> None:
    """Two openers give no single pair to fold, and a condition already
    carrying both bounds is not half of anything. Merging on a guess would
    rewrite a window nobody asked to change."""
    conditions = [
        {"condition": "sun", "after": "sunset"},
        {"condition": "sun", "after": "sunset", "after_offset": "-00:30:00"},
        {"condition": "sun", "before": "sunrise"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(conditions)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == conditions


def test_a_disabled_half_is_not_folded_into_a_live_window() -> None:
    """A condition also carries `enabled` and `alias`, and only the opener's
    copy survives the fold. `enabled: false` on the closer leaves an AND-list
    HA reads as "after sunset" and nothing else — a working automation the
    merge would silently turn into a live night window."""
    conditions = [
        {"condition": "sun", "after": "sunset"},
        {"condition": "sun", "before": "sunrise", "enabled": False},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(conditions)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == conditions


def test_offsets_that_let_the_two_bounds_meet_are_left_alone() -> None:
    """The AND is only certainly empty while the bounds cannot reach each
    other. At -12h and +12h the pair is an ordinary DAYTIME window, roughly
    06:00 to 18:00 — folding it would hand HA the sunset/sunrise special case
    and make the condition true around the clock. An offset in no shape
    `cv.time_period` accepts cannot be reasoned about at all."""
    reaching = [
        {"condition": "sun", "after": "sunset", "after_offset": "-12:00:00"},
        {"condition": "sun", "before": "sunrise", "before_offset": "12:00:00"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(reaching)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == reaching

    unreadable = [
        {"condition": "sun", "after": "sunset", "after_offset": "whenever"},
        {"condition": "sun", "before": "sunrise"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(unreadable)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == unreadable


def test_the_offset_shapes_ha_accepts_are_all_read() -> None:
    """`cv.time_period` takes a signed string, signed seconds, or a mapping —
    a pair stated in minutes is the same shift whichever way it is written, and
    reading only one shape would leave the others unmerged."""
    for after_offset, before_offset in (
        (-900, 900),
        ({"minutes": -15}, {"minutes": 15}),
        ("-00:15:00", {"seconds": 900}),
    ):
        ok, err, norm = validate_automation_payload(
            _sun_payload(
                [
                    {"condition": "sun", "after": "sunset", "after_offset": after_offset},
                    {"condition": "sun", "before": "sunrise", "before_offset": before_offset},
                ]
            ),
            None,
        )
        assert ok, err
        assert norm is not None
        assert norm["conditions"] == [
            {
                "condition": "sun",
                "after": "sunset",
                "after_offset": after_offset,
                "before": "sunrise",
                "before_offset": before_offset,
            }
        ]


def test_a_split_clock_window_that_crosses_midnight_is_merged() -> None:
    """The same failure with a clock instead of the sun: HA reads both bounds
    on ONE time condition as the window that wraps midnight, and no instant is
    both after 22:00 and before 06:00 today."""
    ok, err, norm = validate_automation_payload(
        _sun_payload(
            [
                {"condition": "time", "after": "22:00:00"},
                {"condition": "time", "before": "06:00:00"},
            ]
        ),
        None,
    )
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == [{"condition": "time", "after": "22:00:00", "before": "06:00:00"}]


def test_a_clock_window_inside_one_day_is_left_alone() -> None:
    """`after: 07:00` + `before: 11:00` ANDed is already the window that was
    asked for. The wrap is the whole evidence that the split was wrong."""
    conditions = [
        {"condition": "time", "after": "07:00:00"},
        {"condition": "time", "before": "11:00:00"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(conditions)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == conditions


def test_a_clock_pair_is_left_alone_when_the_two_disagree_elsewhere() -> None:
    """A `weekday` on one and not the other is two different windows, not one
    split in half — and an entity_id bound cannot be compared at all, so
    nothing shows whether that window wraps."""
    weekdays = [
        {"condition": "time", "after": "22:00:00", "weekday": ["mon"]},
        {"condition": "time", "before": "06:00:00"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(weekdays)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == weekdays

    entity_bound = [
        {"condition": "time", "after": "input_datetime.bedtime"},
        {"condition": "time", "before": "06:00:00"},
    ]
    ok, err, norm = validate_automation_payload(_sun_payload(list(entity_bound)), None)
    assert ok, err
    assert norm is not None
    assert norm["conditions"] == entity_bound


def test_a_split_window_inside_an_action_is_merged() -> None:
    """Every condition list an action reaches — `if`, a `choose` branch, a
    `repeat` guard — is ANDed, so each is a place the split window is never
    true. The reported automation guarded its light with a `choose`."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Stairs Low Light",
            "triggers": [
                {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": "on"}
            ],
            "actions": [
                {
                    "if": [
                        {"condition": "sun", "after": "sunset"},
                        {"condition": "sun", "before": "sunrise"},
                    ],
                    "then": [
                        {
                            "choose": [
                                {
                                    "conditions": [
                                        {"condition": "sun", "after": "sunset"},
                                        {"condition": "sun", "before": "sunrise"},
                                    ],
                                    "sequence": [
                                        {
                                            "action": "light.turn_on",
                                            "target": {"entity_id": "light.sconces"},
                                        }
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    merged = [{"condition": "sun", "after": "sunset", "before": "sunrise"}]
    action = norm["actions"][0]
    assert action["if"] == merged
    assert action["then"][0]["choose"][0]["conditions"] == merged


def test_merging_does_not_rewrite_the_callers_payload() -> None:
    """The payload the chat handler echoes back to the model and persists on
    the message is the caller's own object — `_normalize_item` copies one level
    deep, so the condition dicts handed to the merge are theirs."""
    conditions = [
        {"condition": "sun", "after": "sunset"},
        {"condition": "sun", "before": "sunrise"},
    ]
    payload = _sun_payload(conditions)
    ok, err, _ = validate_automation_payload(payload, None)
    assert ok, err
    assert conditions == [
        {"condition": "sun", "after": "sunset"},
        {"condition": "sun", "before": "sunrise"},
    ]


def test_nulls_are_dropped_inside_action_control_flow() -> None:
    """Validation always walked `choose` / `if` / `repeat`, because a bad field
    two levels down fails the reload exactly like a top-level one.
    Normalization walked none of them, so a padded null inside an `if` was
    written verbatim — and the reported automation had exactly that shape, an
    `if/then` guarding the light."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Stairs Low Light",
            "triggers": [
                {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": "on"}
            ],
            "actions": [
                {
                    "if": [
                        {
                            "condition": "state",
                            "entity_id": "light.sconces",
                            "state": "off",
                            "for": None,
                        }
                    ],
                    "then": [
                        {
                            "choose": [
                                {
                                    "conditions": [
                                        {
                                            "condition": "sun",
                                            "after": "sunset",
                                            "event": None,
                                        }
                                    ],
                                    "sequence": [
                                        {
                                            "action": "light.turn_on",
                                            "target": {"entity_id": "light.sconces"},
                                        }
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    action = norm["actions"][0]
    assert action["if"] == [{"condition": "state", "entity_id": "light.sconces", "state": "off"}]
    nested = action["then"][0]["choose"][0]["conditions"]
    assert nested == [{"condition": "sun", "after": "sunset"}]


def test_normalizing_an_action_does_not_rewrite_the_callers_payload() -> None:
    """`_normalize_item` copies one level deep, so the nested lists it hands
    back are the caller's own objects. The walk rebuilds every container it
    descends into; mutating in place would edit the dict the caller still holds
    — which is the payload the chat handler goes on to echo back to the model
    and persist on the message."""
    original = {
        "if": [{"condition": "state", "entity_id": "light.sconces", "state": "off", "for": None}],
        "then": [{"action": "light.turn_on", "target": {"entity_id": "light.sconces"}}],
    }
    payload = {
        "alias": "Stairs Low Light",
        "triggers": [
            {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": "on"}
        ],
        "actions": [original],
    }
    ok, err, _ = validate_automation_payload(payload, None)
    assert ok, err
    # Untouched, nulls and all.
    assert original["if"][0]["for"] is None


def test_a_service_calls_payload_is_not_walked_as_a_condition() -> None:
    """A service call carries `action:` / `service:`, and its data is not a
    condition — the validator skips those for the same reason. A null inside
    service data is the service's business, so it is left exactly as sent."""
    payload = {
        "alias": "Stairs Low Light",
        "triggers": [
            {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": "on"}
        ],
        "actions": [
            {
                "action": "light.turn_on",
                "target": {"entity_id": "light.sconces"},
                "data": {"brightness_pct": 6, "transition": None},
            }
        ],
    }
    ok, err, norm = validate_automation_payload(payload, None)
    assert ok, err
    assert norm is not None
    assert norm["actions"][0]["data"] == {"brightness_pct": 6, "transition": None}


def test_a_state_triggers_null_match_key_survives() -> None:
    """`to: null` is not padding. HA's state trigger derives

        match_all = all(k not in config for k in (from, not_from, to, not_to))

    from key PRESENCE, and `match_all` is what lets an attribute-only update
    fire the trigger. Dropping the key turns "any state change, but not
    attribute churn" into "fire on every attribute update too", so a light
    reporting brightness would run the automation. Predates the value-based
    drop: the by-name version removed these too."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Stairs Low Light",
            "triggers": [
                {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": None}
            ],
            "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.sconces"}}],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    assert "to" in norm["triggers"][0]
    assert norm["triggers"][0]["to"] is None


def test_a_null_match_key_is_still_dropped_off_a_state_trigger() -> None:
    """Scoped deliberately. On any other trigger these are unknown keys HA
    rejects outright, which is the failure the drop exists to prevent."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Stairs Low Light",
            "triggers": [
                {
                    "trigger": "numeric_state",
                    "entity_id": "sensor.stairs_illuminance",
                    "below": 1.1,
                    "to": None,
                    "from": None,
                }
            ],
            "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.sconces"}}],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    assert "to" not in norm["triggers"][0]
    assert "from" not in norm["triggers"][0]


def test_a_waited_state_triggers_null_match_key_survives_too() -> None:
    """`wait_for_trigger` embeds full trigger dicts and now gets the same
    item-level normalization, so it needs the same exemption."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Stairs Low Light",
            "triggers": [
                {"trigger": "state", "entity_id": "binary_sensor.stairs_occupancy", "to": "on"}
            ],
            "actions": [
                {
                    "wait_for_trigger": [
                        {"trigger": "state", "entity_id": "light.sconces", "from": None}
                    ]
                }
            ],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    waited = norm["actions"][0]["wait_for_trigger"][0]
    assert "from" in waited and waited["from"] is None


def test_a_sole_null_discriminator_keeps_the_action_identifiable() -> None:
    """HA identifies an action by WHICH KEY it carries, and two of those take a
    null as a real value. `{stop: null}` and `{set_conversation_response: null}`
    both validate against HA's own `script_action`; dropping the null does not
    lose a value, it leaves `{}`, which HA cannot classify at all ("Unable to
    determine action") — so the automation saves and fails at reload."""
    for key in ("stop", "set_conversation_response"):
        ok, err, norm = validate_automation_payload(
            {
                "alias": "Null Action",
                "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
                "actions": [{key: None}],
            },
            None,
        )
        assert ok, f"{key}: {err}"
        assert norm is not None
        assert norm["actions"][0] == {key: None}, key


def test_a_null_discriminator_beside_a_real_one_is_still_padding() -> None:
    """Keeping it would make the action AMBIGUOUS — HA intersects the dict with
    `ACTIONS_SET` and picks by map order, so a padded `event: null` could win
    over the service call the user asked for. This is also why the exemption
    cannot simply be `ACTIONS_SET`: `event` is in it, and `event: null` on a
    sun CONDITION is the very padding the drop exists to remove."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Padded Action",
            "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
            "actions": [
                {
                    "action": "light.turn_on",
                    "target": {"entity_id": "light.sconces"},
                    "event": None,
                }
            ],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    assert "event" not in norm["actions"][0]
    assert norm["actions"][0]["action"] == "light.turn_on"


def test_the_kept_action_is_one_home_assistant_accepts() -> None:
    """Asserted against HA's own validator rather than our expectation of it —
    the whole class of bug here is a payload we accept and HA does not."""
    from homeassistant.helpers import config_validation as ha_cv
    import voluptuous as vol

    _, _, norm = validate_automation_payload(
        {
            "alias": "Null Action",
            "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
            "actions": [{"stop": None}],
        },
        None,
    )
    assert norm is not None
    try:
        ha_cv.script_action(dict(norm["actions"][0]))
    except vol.Invalid as exc:  # pragma: no cover - the assertion is the point
        raise AssertionError(f"HA rejects what we wrote: {exc}") from exc


def test_padding_inside_control_flow_is_dropped_too() -> None:
    """A nested step is as much an action as a top-level one. HA reads
    `{action: light.turn_on, event: null}` as an EVENT action — the intersection
    with `ACTIONS_SET` has two members and `event` wins on `ACTIONS_MAP`
    order — then rejects `action` as an extra key, which is the original failure
    all over again, one level down."""
    from homeassistant.helpers import config_validation as ha_cv
    import voluptuous as vol

    ok, err, norm = validate_automation_payload(
        {
            "alias": "Nested Padding",
            "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
            "actions": [
                {
                    "choose": [
                        {
                            "conditions": [{"condition": "sun", "after": "sunset"}],
                            "sequence": [
                                {
                                    "action": "light.turn_on",
                                    "target": {"entity_id": "light.sconces"},
                                    "event": None,
                                }
                            ],
                        }
                    ]
                }
            ],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    step = norm["actions"][0]["choose"][0]["sequence"][0]
    assert "event" not in step
    # Asserted against HA's own validator, since our agreeing with ourselves is
    # what let this through.
    try:
        ha_cv.script_action(dict(step))
    except vol.Invalid as exc:  # pragma: no cover - the assertion is the point
        raise AssertionError(f"HA rejects the nested step we wrote: {exc}") from exc


def test_a_sole_null_discriminator_survives_inside_control_flow() -> None:
    """The exemption has to reach here too, or `{stop: null}` in a `then` branch
    is emptied into `{}` and HA cannot classify it at all."""
    ok, err, norm = validate_automation_payload(
        {
            "alias": "Nested Stop",
            "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
            "actions": [
                {
                    "if": [{"condition": "state", "entity_id": "light.x", "state": "on"}],
                    "then": [{"stop": None}],
                }
            ],
        },
        None,
    )
    assert ok, err
    assert norm is not None
    assert norm["actions"][0]["then"][0] == {"stop": None}


def test_a_null_inline_condition_action_is_refused() -> None:
    """`condition` is one of the keys HA identifies an action by, so stripping
    the null left `{}` — which `_validate_action_conditions` skips (there is no
    `condition` key left to notice) and HA rejects outright as an action it
    cannot determine. Keeping the key hands it to `_validate_condition`, which
    already refuses a condition with no type, so the model is told what is
    wrong instead of the automation failing at reload."""
    for actions in (
        [{"condition": None}],
        [
            {
                "if": [{"condition": "state", "entity_id": "light.x", "state": "on"}],
                "then": [{"condition": None}],
            }
        ],
    ):
        ok, err, _ = validate_automation_payload(
            {
                "alias": "Null Condition Action",
                "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
                "actions": actions,
            },
            None,
        )
        assert not ok, f"accepted {actions}"
        assert "condition" in err


# ── HA is the authority on its own schema ───────────────────────────────────
#
# Five review passes each found the same mistake in a new place: a null treated
# as padding where HA treats it as a value. "Which nulls carry meaning" is a
# fact about HA's schemas, and a hand-kept list of them is a copy that is wrong
# until the next bug report. Sweeping HA's own action discriminators found
# eleven more at once.


def _ha_accepts(action: dict[str, object]) -> bool:
    from homeassistant.helpers import config_validation as ha_cv
    import voluptuous as vol

    try:
        ha_cv.script_action(dict(action))
    except vol.Invalid:
        return False
    return True


def test_we_never_accept_an_action_home_assistant_rejects() -> None:
    """The invariant, swept over HA's whole action vocabulary rather than the
    handful of keys that happened to be reported. Anything we write must be
    something HA will load; anything else has to be refused so the retry loop
    can hand the reason back."""
    from homeassistant.helpers.config_validation import ACTIONS_SET

    base = {
        "alias": "Sweep",
        "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
    }
    service_call = {"action": "light.turn_on", "target": {"entity_id": "light.x"}}
    candidates: list[dict[str, object]] = [{key: None} for key in sorted(ACTIONS_SET)]
    for key in sorted(ACTIONS_SET):
        if key in ("action", "service", "service_template"):
            continue
        candidates.append({**service_call, key: None})
        candidates.append(
            {
                "if": [{"condition": "state", "entity_id": "light.x", "state": "on"}],
                "then": [{**service_call, key: None}],
            }
        )

    disagreements = []
    for action in candidates:
        ok, _, norm = validate_automation_payload({**base, "actions": [action]}, None)
        if not ok:
            continue  # refused — the model is told, which is the correct outcome
        assert norm is not None
        written = norm["actions"][0]
        if not _ha_accepts(written):
            disagreements.append(written)
    assert not disagreements, f"accepted {len(disagreements)} action(s) HA rejects: {disagreements}"


def test_the_two_nulls_home_assistant_accepts_are_still_written() -> None:
    """The invariant cuts both ways: refusing everything would satisfy the test
    above and break two valid actions."""
    base = {
        "alias": "Sweep",
        "triggers": [{"trigger": "state", "entity_id": "light.x", "to": "on"}],
    }
    for action in ({"stop": None}, {"set_conversation_response": None}):
        assert _ha_accepts(action), f"HA no longer accepts {action}"
        ok, err, norm = validate_automation_payload({**base, "actions": [action]}, None)
        assert ok, f"{action}: {err}"
        assert norm is not None
        assert norm["actions"][0] == action


class TestTtsSpeakSpeaker:
    """``tts.speak`` addresses TWO entities — the ENGINE in ``target.entity_id``
    and the SPEAKER in ``data.media_player_entity_id`` — and a model that knows
    the speaker but not the split gets it wrong in two ways. Both produce an
    automation that loads, validates, runs, synthesizes the announcement, and
    plays it nowhere; HA only checks the service schema at call time, so
    nothing downstream sees it."""

    @staticmethod
    def _hass(*, tts_entities: list[str] | None = None) -> MagicMock:
        tts_entities = ["tts.piper"] if tts_entities is None else tts_entities
        service_registry: dict[str, set[str]] = {
            "tts": {"speak"},
            "media_player": {"play_media", "turn_on", "volume_set"},
        }
        hass = MagicMock()
        hass.services.has_service.side_effect = lambda domain, service: (
            service in service_registry.get(domain, set())
        )
        hass.services.async_services_for_domain.side_effect = lambda domain: (
            {svc: {} for svc in service_registry[domain]} if service_registry.get(domain) else {}
        )
        hass.states.async_entity_ids.side_effect = lambda domain: (
            list(tts_entities) if domain == "tts" else []
        )
        hass.states.get.side_effect = lambda _eid: None
        return hass

    @pytest.fixture(autouse=True)
    def _patch_cloud_active(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "custom_components.selora_ai.automation_utils._cloud_tts_active",
            lambda _hass: True,
        )

    # -- the speaker written into the engine slot -------------------------

    def test_speaker_in_target_is_moved_not_discarded(self) -> None:
        """The engine retarget used to overwrite `target` with a real engine
        and drop the speaker on the floor — the exact 'no media_player_entity_id'
        failure."""
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "media_player.living_room_sonos"},
            "data": {"message": "There is a visitor at the door."},
        }
        out = _rewrite_announcements(dict(action), self._hass())
        assert out["data"]["media_player_entity_id"] == "media_player.living_room_sonos"
        # …and the vacated engine slot is filled with a real TTS engine.
        assert out["target"]["entity_id"] == "tts.piper"
        assert out["data"]["message"] == "There is a visitor at the door."

    def test_speaker_in_bare_entity_id_is_moved(self) -> None:
        action = {
            "action": "tts.speak",
            "entity_id": "media_player.kitchen",
            "data": {"message": "Dinner is ready."},
        }
        out = _rewrite_announcements(dict(action), self._hass())
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"
        assert "entity_id" not in out
        assert out["target"]["entity_id"] == "tts.piper"

    def test_several_speakers_are_kept_as_a_list(self) -> None:
        action = {
            "action": "tts.speak",
            "target": {"entity_id": ["media_player.kitchen", "media_player.hall"]},
            "data": {"message": "Visitor."},
        }
        out = _rewrite_announcements(dict(action), self._hass())
        assert out["data"]["media_player_entity_id"] == [
            "media_player.kitchen",
            "media_player.hall",
        ]

    def test_correct_action_is_left_alone(self) -> None:
        """A speaker already in place plus a usable engine is nothing to fix."""
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "tts.piper"},
            "data": {
                "media_player_entity_id": "media_player.living_room_sonos",
                "message": "Visitor.",
            },
        }
        assert _rescue_tts_speak_speaker(dict(action), self._hass()) is None

    def test_wrong_engine_beside_a_real_speaker_is_only_retargeted(self) -> None:
        """The speaker is where it belongs, so the media_player in `target` is
        an ordinary wrong engine — replaced, with the speaker untouched."""
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "media_player.living_room_sonos"},
            "data": {
                "media_player_entity_id": "media_player.kitchen",
                "message": "Visitor.",
            },
        }
        out = _rewrite_announcements(dict(action), self._hass())
        assert out["target"]["entity_id"] == "tts.piper"
        assert out["data"]["media_player_entity_id"] == "media_player.kitchen"

    def test_no_usable_engine_leaves_the_action_for_the_gates(self) -> None:
        """Emptying the engine slot on a home with no working TTS would trade a
        silent action for an invalid one."""
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "media_player.living_room_sonos"},
            "data": {"message": "Visitor."},
        }
        assert _rescue_tts_speak_speaker(dict(action), self._hass(tts_entities=[])) is None

    def test_templated_target_is_left_alone(self) -> None:
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "{{ states('input_text.speaker') }}"},
            "data": {"message": "Visitor."},
        }
        assert _rescue_tts_speak_speaker(dict(action), self._hass()) is None

    def test_rescue_reaches_a_nested_branch(self) -> None:
        """Same recursion the other announcement repairs get."""
        action = {
            "choose": [
                {
                    "conditions": [],
                    "sequence": [
                        {
                            "action": "tts.speak",
                            "target": {"entity_id": "media_player.hall"},
                            "data": {"message": "Visitor."},
                        }
                    ],
                }
            ]
        }
        out = _rewrite_announcements(action, self._hass())
        inner = out["choose"][0]["sequence"][0]
        assert inner["data"]["media_player_entity_id"] == "media_player.hall"
        assert inner["target"]["entity_id"] == "tts.piper"

    # -- the speaker missing outright -------------------------------------

    def test_missing_speaker_is_reported(self) -> None:
        error = _tts_speak_speaker_error(
            {"action": "tts.speak", "target": {"entity_id": "tts.piper"}, "data": {"message": "x"}}
        )
        assert error is not None
        assert "media_player_entity_id" in error

    def test_non_media_player_speaker_is_reported(self) -> None:
        error = _tts_speak_speaker_error(
            {
                "action": "tts.speak",
                "data": {"media_player_entity_id": "tts.piper", "message": "x"},
            }
        )
        assert error is not None
        assert "tts.piper" in error

    def test_templated_speaker_is_accepted(self) -> None:
        assert (
            _tts_speak_speaker_error(
                {
                    "action": "tts.speak",
                    "data": {
                        "media_player_entity_id": "{{ states('input_text.speaker') }}",
                        "message": "x",
                    },
                }
            )
            is None
        )

    def test_payload_missing_the_speaker_is_refused(self) -> None:
        """The end of the chain: the retry loop gets a message naming the field
        instead of a silent automation reaching automations.yaml."""
        hass = self._hass()
        payload = {
            "alias": "Doorbell Sonos Announcement",
            "triggers": [
                {"platform": "state", "entity_id": "binary_sensor.front_door_visitor", "to": "on"}
            ],
            "actions": [
                {
                    "action": "tts.speak",
                    "target": {"entity_id": "tts.piper"},
                    "data": {"message": "There is a visitor at the door."},
                }
            ],
        }
        ok, error, _ = validate_automation_payload(payload, hass)
        assert ok is False
        assert "media_player_entity_id" in error

    def test_payload_with_the_speaker_misplaced_is_repaired_not_refused(self) -> None:
        """The rescue runs before the gate, so a MISPLACED speaker is fixed
        rather than bounced back to the model."""
        hass = self._hass()
        hass.states.get.side_effect = lambda eid: (
            MagicMock()
            if eid
            in {
                "binary_sensor.front_door_visitor",
                "media_player.living_room_sonos",
                "tts.piper",
            }
            else None
        )
        payload = {
            "alias": "Doorbell Sonos Announcement",
            "triggers": [
                {"platform": "state", "entity_id": "binary_sensor.front_door_visitor", "to": "on"}
            ],
            "actions": [
                {
                    "action": "tts.speak",
                    "target": {"entity_id": "media_player.living_room_sonos"},
                    "data": {"message": "There is a visitor at the door."},
                }
            ],
        }
        ok, error, normalized = validate_automation_payload(payload, hass)
        assert ok is True, error
        act = normalized["actions"][0]
        assert act["data"]["media_player_entity_id"] == "media_player.living_room_sonos"
        assert act["target"]["entity_id"] == "tts.piper"

    # -- review findings --------------------------------------------------

    def test_comma_joined_speakers_are_each_checked(self) -> None:
        """HA accepts a comma-joined string wherever it accepts a list, so a
        wrong-domain speaker must not hide behind a correct first one."""
        error = _tts_speak_speaker_error(
            {
                "action": "tts.speak",
                "data": {
                    "media_player_entity_id": "media_player.kitchen, light.porch",
                    "message": "x",
                },
            }
        )
        assert error is not None
        assert "light.porch" in error

    def test_comma_joined_speakers_all_valid_pass(self) -> None:
        assert (
            _tts_speak_speaker_error(
                {
                    "action": "tts.speak",
                    "data": {
                        "media_player_entity_id": "media_player.kitchen, media_player.hall",
                        "message": "x",
                    },
                }
            )
            is None
        )

    def test_non_string_speaker_member_is_reported(self) -> None:
        error = _tts_speak_speaker_error(
            {
                "action": "tts.speak",
                "data": {"media_player_entity_id": ["media_player.kitchen", 123], "message": "x"},
            }
        )
        assert error is not None
        assert "123" in error

    def test_block_template_speaker_is_accepted(self) -> None:
        """`{% if %}` is as much a template as `{{ }}` — reading only the
        expression form refuses a legal speaker as a bad entity_id."""
        assert (
            _tts_speak_speaker_error(
                {
                    "action": "tts.speak",
                    "data": {
                        "media_player_entity_id": (
                            "{% if is_state('binary_sensor.x', 'on') %}media_player.kitchen"
                            "{% else %}media_player.hall{% endif %}"
                        ),
                        "message": "x",
                    },
                }
            )
            is None
        )

    def test_target_with_an_area_selector_is_not_rescued(self) -> None:
        """Emptying `entity_id` would leave `area_id` behind for the retarget to
        fill, and HA would then read it as an ENGINE selector — speaking through
        every TTS entity in that area."""
        action = {
            "action": "tts.speak",
            "target": {"entity_id": "media_player.living_room_sonos", "area_id": "living_room"},
            "data": {"message": "Visitor."},
        }
        assert _rescue_tts_speak_speaker(dict(action), self._hass()) is None
        # It is refused rather than silently mangled.
        assert _tts_speak_speaker_error(action) is not None


# ── Unknown-entity feedback ─────────────────────────────────────────────────


def test_unknown_entity_feedback_names_the_closest_real_entities(hass) -> None:  # noqa: ANN001
    from custom_components.selora_ai.automation_utils import build_service_feedback

    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Kitchen Light"})
    hass.states.async_set("light.porch", "off", {"friendly_name": "Porch"})

    text = build_service_feedback(
        hass, "automation references unknown entity_id(s): light.kitchn", None
    )

    assert "light.kitchen (Kitchen Light)" in text
    assert "light.porch" not in text
    assert "Never substitute an unrelated entity" in text


def test_unknown_entity_feedback_says_when_nothing_like_it_exists(hass) -> None:  # noqa: ANN001
    """The alarm case: no alarm panel at all is the answer, not a list of lights."""
    from custom_components.selora_ai.automation_utils import build_service_feedback

    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Kitchen Light"})

    text = build_service_feedback(
        hass,
        "automation references unknown entity_id(s): alarm_control_panel.home_alarm",
        None,
    )

    assert "this home has no alarm_control_panel entity at all" in text
    assert "create it first" in text
    assert "light.kitchen" not in text


def test_unknown_entity_feedback_crosses_domains(hass) -> None:  # noqa: ANN001
    """light.coffee_maker for a real switch.coffee_maker is the commonest form
    of the mistake; searching lights alone would say nothing like it exists."""
    from custom_components.selora_ai.automation_utils import build_service_feedback

    hass.states.async_set("switch.coffee_maker", "off", {"friendly_name": "Coffee Maker"})

    text = build_service_feedback(
        hass, "automation references unknown entity_id(s): light.coffee_maker", None
    )

    assert "switch.coffee_maker (Coffee Maker)" in text


def test_unknown_entity_feedback_covers_every_unknown_id(hass) -> None:  # noqa: ANN001
    """The validator's reason lists three; the rest are read off the payload."""
    from custom_components.selora_ai.automation_utils import build_service_feedback

    ids = [f"light.ghost_{n}" for n in range(5)]
    rejected = {
        "triggers": [{"trigger": "time", "at": "07:00:00"}],
        "action": [{"action": "light.turn_on", "target": {"entity_id": ids}}],
    }

    text = build_service_feedback(
        hass,
        "automation references unknown entity_id(s): light.ghost_0, light.ghost_1, "
        "light.ghost_2 (+2 more)",
        rejected,
    )

    for entity_id in ids:
        assert f"'{entity_id}' does not exist" in text
