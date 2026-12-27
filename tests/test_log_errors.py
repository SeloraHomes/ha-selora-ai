"""The "Errors in the log" check: integrations that keep logging errors."""

from __future__ import annotations

from collections.abc import Iterator
import logging
import time
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.health_store import HealthStore
from custom_components.selora_ai.insights_checks import async_run_checks

from .conftest import MockStore

_RECORDS = "custom_components.selora_ai.insights_checks.system_log_records"


@pytest.fixture
def health_store(hass: HomeAssistant) -> Iterator[HealthStore]:
    with patch("custom_components.selora_ai.health_store.Store") as mock_cls:
        mock_cls.return_value = MockStore()
        hs = HealthStore(hass)
        hs._store = MockStore()
        hass.data.setdefault(DOMAIN, {})["e1"] = {"health_store": hs}
        yield hs


def _record(
    name: str, count: int, *, level: str = "ERROR", age: float = 60.0, message: str = "boom"
) -> dict[str, Any]:
    now = time.time()
    return {
        "name": name,
        "message": [message],
        "level": level,
        "count": count,
        "timestamp": now - age,
        "first_occurred": now - age - 3600,
    }


async def _findings(hass: HomeAssistant, records: list[dict[str, Any]]) -> list[dict]:
    with patch(_RECORDS, return_value=records):
        results = {r["check_id"]: r for r in await async_run_checks(hass)}
    return results["log_errors"]["findings"]


@pytest.mark.asyncio
async def test_repeating_errors_get_a_card(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="hue").add_to_hass(hass)

    (finding,) = await _findings(
        hass,
        [
            _record("homeassistant.components.hue.light", 8, message="Bridge at 192.168.1.5 gone"),
            _record("homeassistant.components.hue", 4),
        ],
    )

    assert finding["severity"] == "info"
    assert "12 errors" in finding["detail"]
    assert finding["link"] == "/config/logs"
    technical = {row["label"]: row["value"] for row in finding["technical"]}
    # The most repeated line, redacted as the export sends it.
    assert "192.168.1.5" not in technical["Most repeated"]
    assert technical["Logger"] == "homeassistant.components.hue"


@pytest.mark.asyncio
async def test_a_logger_named_after_a_host_is_redacted(hass: HomeAssistant) -> None:
    """Libraries name loggers after the device they talk to; the technical
    details go to the model with Ask, so the name is cleaned as the export's."""
    MockConfigEntry(domain="hue").add_to_hass(hass)
    with patch(
        "custom_components.selora_ai.insights_checks._integration_loggers",
        return_value={"hue": ["aiohue"]},
    ):
        (finding,) = await _findings(hass, [_record("aiohue.192.168.1.5.events", 20)])

    logger = {row["label"]: row["value"] for row in finding["technical"]}["Logger"]
    assert "192.168.1.5" not in logger


@pytest.mark.asyncio
async def test_a_library_logger_counts_for_its_integration(hass: HomeAssistant) -> None:
    """Third-party libraries log under their own names; the manifest's
    ``loggers`` tie them to the integration, as Home Assistant's dialog does."""
    MockConfigEntry(domain="hue").add_to_hass(hass)
    with patch(
        "custom_components.selora_ai.insights_checks._integration_loggers",
        return_value={"hue": ["aiohue"]},
    ):
        (finding,) = await _findings(hass, [_record("aiohue.v2", 150)])

    assert finding["severity"] == "warning"


@pytest.mark.asyncio
async def test_not_a_card(hass: HomeAssistant, health_store: HealthStore) -> None:
    """Warnings, a few errors, errors that stopped a day ago, Selora's own,
    an integration the owner didn't add, and one already failing."""
    MockConfigEntry(domain="hue").add_to_hass(hass)
    MockConfigEntry(domain="sonos").add_to_hass(hass)
    MockConfigEntry(domain="spotify").add_to_hass(hass)
    MockConfigEntry(domain="zha").add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN).add_to_hass(hass)
    await health_store.record_signal(
        kind="integration_error",
        target="spotify",
        target_kind="integration",
        severity="critical",
        evidence={"reason": "setup_error"},
    )

    assert (
        await _findings(
            hass,
            [
                _record("homeassistant.components.hue", 500, level="WARNING"),
                _record("homeassistant.components.sonos", 9),
                _record("homeassistant.components.zha", 50, age=2 * 86400),
                _record(f"custom_components.{DOMAIN}", 50),
                _record("homeassistant.components.template", 50),
                _record("homeassistant.components.spotify", 50),
            ],
        )
        == []
    )


@pytest.mark.asyncio
async def test_reads_home_assistants_system_log(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="hue").add_to_hass(hass)
    assert await async_setup_component(hass, "system_log", {})
    logger = logging.getLogger("homeassistant.components.hue")
    for _ in range(10):
        logger.error("Bridge unreachable")
    await hass.async_block_till_done()

    results = {r["check_id"]: r for r in await async_run_checks(hass)}

    (finding,) = results["log_errors"]["findings"]
    assert "10 errors" in finding["detail"]


@pytest.mark.asyncio
async def test_without_system_log_there_is_nothing_to_report(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="hue").add_to_hass(hass)

    results = {r["check_id"]: r for r in await async_run_checks(hass)}

    assert results["log_errors"]["status"] == "clear"
