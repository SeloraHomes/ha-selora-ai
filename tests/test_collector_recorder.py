"""The collector's history read, against a real recorder."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.selora_ai.collector import DataCollector


@pytest.fixture(autouse=True)
def _enable_custom_component(recorder_db_url: str, enable_custom_integrations: None) -> None:
    """Overrides the repo-wide one: the recorder's database must be set up
    before ``hass``."""


@pytest.fixture
async def recorder(recorder_mock: Any, hass: HomeAssistant) -> HomeAssistant:
    return hass


async def test_recorded_changes_are_collected(recorder: HomeAssistant) -> None:
    for state in ("on", "off", "on"):
        recorder.states.async_set("light.desk", state, {"brightness": 10})
        recorder.states.async_set("sensor.power", state + "1")
    await async_wait_recording_done(recorder)

    history = await DataCollector(recorder, MagicMock())._collect_recorder_history()

    by_entity: dict[str, list[str]] = {}
    for record in history:
        assert record["last_changed"].endswith("+00:00")
        by_entity.setdefault(record["entity_id"], []).append(record["state"])
    assert by_entity == {"light.desk": ["on", "off", "on"], "sensor.power": ["on1", "off1", "on1"]}
