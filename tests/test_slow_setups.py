"""The "Slow to start" check: integrations that held up the last restart."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.health_store import HealthStore
from custom_components.selora_ai.insights_checks import async_run_checks

from .conftest import MockStore

_TIMINGS = "custom_components.selora_ai.insights_checks.async_get_setup_timings"


@pytest.fixture
def health_store(hass: HomeAssistant) -> Iterator[HealthStore]:
    with patch("custom_components.selora_ai.health_store.Store") as mock_cls:
        mock_cls.return_value = MockStore()
        hs = HealthStore(hass)
        hs._store = MockStore()
        hass.data.setdefault(DOMAIN, {})["e1"] = {"health_store": hs}
        yield hs


async def _slow(hass: HomeAssistant, timings: dict[str, float]) -> list[dict]:
    with patch(_TIMINGS, return_value=timings):
        results = {r["check_id"]: r for r in await async_run_checks(hass)}
    return results["slow_setups"]["findings"]


@pytest.mark.asyncio
async def test_an_integration_past_the_threshold_gets_a_card(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="hue").add_to_hass(hass)
    MockConfigEntry(domain="sonos").add_to_hass(hass)

    findings = await _slow(hass, {"hue": 45.4, "sonos": 3.1})

    assert len(findings) == 1
    finding = findings[0]
    assert finding["severity"] == "info"
    assert finding["category"] == "improvement"
    assert "45 seconds" in finding["detail"]
    assert finding["link"] == "/config/integrations/integration/hue"
    assert {"label": "Start time", "value": "45.4 s"} in finding["technical"]
    # Nothing to exclude: Ignore would hide no device and the card would stay.
    assert finding["entities"] == []


@pytest.mark.asyncio
async def test_minutes_of_a_restart_is_a_warning(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="hue").add_to_hass(hass)

    (finding,) = await _slow(hass, {"hue": 150.0})

    assert finding["severity"] == "warning"


@pytest.mark.asyncio
async def test_only_integrations_the_owner_added(hass: HomeAssistant) -> None:
    """A YAML-only or core integration (recorder after a database migration)
    is not something the owner can update or reconfigure from Settings, and
    Selora does not report on itself."""
    MockConfigEntry(domain=DOMAIN).add_to_hass(hass)
    MockConfigEntry(domain="hue", disabled_by=ConfigEntryDisabler.USER).add_to_hass(hass)

    assert await _slow(hass, {"recorder": 200.0, DOMAIN: 60.0, "hue": 60.0}) == []


@pytest.mark.asyncio
async def test_a_failing_integration_has_its_error_card_instead(
    hass: HomeAssistant, health_store: HealthStore
) -> None:
    MockConfigEntry(domain="spotify").add_to_hass(hass)
    await health_store.record_signal(
        kind="integration_error",
        target="spotify",
        target_kind="integration",
        severity="critical",
        evidence={"reason": "setup_error"},
    )

    assert await _slow(hass, {"spotify": 90.0}) == []


@pytest.mark.asyncio
async def test_no_timings_is_clear(hass: HomeAssistant) -> None:
    """Integrations reloaded after startup are not timed: nothing to report."""
    MockConfigEntry(domain="hue").add_to_hass(hass)

    with patch(_TIMINGS, return_value={}):
        results = {r["check_id"]: r for r in await async_run_checks(hass)}

    assert results["slow_setups"]["status"] == "clear"
