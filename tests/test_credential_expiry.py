"""Predicting when an integration's sign-in expires, and warning before it does."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import datetime, timedelta
import json
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.selora_ai import credential_expiry
from custom_components.selora_ai.const import DOMAIN
from custom_components.selora_ai.health_events import NOTIFY_CHECKS
from custom_components.selora_ai.health_store import HealthStore
from custom_components.selora_ai.insights_checks import (
    async_run_checks,
    score_breakdown_from_findings,
)

from .conftest import MockStore

START = datetime(2026, 1, 1, 12, tzinfo=dt_util.UTC)


def _jwt(claims: dict[str, Any]) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part(claims)}.c2lnbmF0dXJlLXZhbHVl"


@pytest.fixture
def health_store(hass: HomeAssistant) -> Iterator[HealthStore]:
    with patch("custom_components.selora_ai.health_store.Store") as mock_cls:
        mock_cls.return_value = MockStore()
        hs = HealthStore(hass)
        hs._store = MockStore()
        hass.data.setdefault(DOMAIN, {})["e1"] = {"health_store": hs}
        yield hs


def _entry(hass: HomeAssistant, domain: str, data: dict[str, Any], **kw: Any) -> MockConfigEntry:
    entry = MockConfigEntry(domain=domain, title=kw.pop("title", domain), data=data, **kw)
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    return entry


def _expire(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.mock_state(hass, ConfigEntryState.SETUP_ERROR, reason="Invalid authentication")


async def _findings(hass: HomeAssistant) -> list[dict[str, Any]]:
    results = {r["check_id"]: r for r in await async_run_checks(hass)}
    return list(results["expiring_credentials"]["findings"])


def test_jwt_expiry_reads_exp_without_verifying() -> None:
    exp = int((START + timedelta(days=30)).timestamp())
    assert credential_expiry.jwt_expiry(_jwt({"exp": exp})) == START + timedelta(days=30)
    assert credential_expiry.jwt_expiry(_jwt({"sub": "me"})) is None
    assert credential_expiry.jwt_expiry(_jwt({"exp": True})) is None
    assert credential_expiry.jwt_expiry("a" * 64) is None
    assert credential_expiry.jwt_expiry("not.a.jwt") is None
    assert credential_expiry.jwt_expiry("aaaaaaaaaa.!!!!!!!!!!.bbbb") is None


async def test_learns_lifetime_from_a_rejected_login(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    entry = _entry(hass, "rivian", {"api_key": "opaque"})
    records: dict[str, Any] = {}
    assert credential_expiry.observe(hass, records, START)
    assert records[entry.entry_id]["since"] == START.isoformat()
    assert not credential_expiry.observe(hass, records, START + timedelta(days=1))

    _expire(hass, entry)
    credential_expiry.observe(hass, records, START + timedelta(days=40))
    credential_expiry.observe(hass, records, START + timedelta(days=41))
    # Held until the owner signs in again: an outage read as a rejected
    # login would otherwise teach a lifetime.
    assert records[entry.entry_id]["lifetimes"] == []
    assert records[entry.entry_id]["pending_lifetime"] == timedelta(days=40).total_seconds()

    # Signing in again starts the next lifetime, learning the last one.
    later = START + timedelta(days=42)
    freezer.move_to(later)
    hass.config_entries.async_update_entry(entry, data={"api_key": "new"})
    entry.mock_state(hass, ConfigEntryState.LOADED)
    # Seen a week late (the hub was off): dated from the change, not the scan.
    credential_expiry.observe(hass, records, later + timedelta(days=7))
    assert records[entry.entry_id]["since"] == later.isoformat()
    assert records[entry.entry_id]["failed"] is False
    assert records[entry.entry_id]["lifetimes"] == [timedelta(days=40).total_seconds()]
    assert "pending_lifetime" not in records[entry.entry_id]

    (pred,) = credential_expiry.predict(hass, records, later)
    assert pred.expires_at == later + timedelta(days=40)
    assert not pred.exact


async def test_a_login_error_that_clears_itself_teaches_nothing(
    hass: HomeAssistant, health_store: HealthStore, freezer: FrozenDateTimeFactory
) -> None:
    """A cloud outage answering 401, then working again on the same data:
    the credential never expired, so nothing is learned or warned about."""
    freezer.move_to(START)
    entry = _entry(hass, "rivian", {"api_key": "opaque"}, title="Rivian")
    records = await health_store.get_credentials()
    credential_expiry.observe(hass, records, START)

    entry.mock_state(hass, ConfigEntryState.SETUP_RETRY, reason="401 Unauthorized")
    credential_expiry.observe(hass, records, START + timedelta(days=20))
    entry.mock_state(hass, ConfigEntryState.LOADED)
    assert credential_expiry.observe(hass, records, START + timedelta(days=20, hours=1))
    assert records[entry.entry_id]["failed"] is False
    assert "pending_lifetime" not in records[entry.entry_id]
    await health_store.set_credentials(records)

    freezer.move_to(START + timedelta(days=21))
    assert await _findings(hass) == []
    assert credential_expiry.predict(hass, records, START + timedelta(days=21)) == []


async def test_a_same_day_failure_is_not_a_lifetime(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    entry = _entry(hass, "rivian", {"password": "typo"})
    records: dict[str, Any] = {}
    credential_expiry.observe(hass, records, START)
    _expire(hass, entry)
    credential_expiry.observe(hass, records, START + timedelta(hours=2))
    assert records[entry.entry_id]["lifetimes"] == []
    assert "pending_lifetime" not in records[entry.entry_id]


async def test_oauth2_and_own_entries_are_left_out(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    exp = int((START + timedelta(days=2)).timestamp())
    _entry(
        hass,
        "acme_oauth",
        {"id_token": _jwt({"exp": exp}), "token": {"access_token": "a", "refresh_token": "r"}},
    )
    _entry(hass, DOMAIN, {"api_key": _jwt({"exp": exp})})
    records: dict[str, Any] = {}
    credential_expiry.observe(hass, records, START)
    assert records == {}
    assert credential_expiry.predict(hass, records, START) == []


async def test_a_token_the_integration_renews_is_left_out(
    hass: HomeAssistant, health_store: HealthStore, freezer: FrozenDateTimeFactory
) -> None:
    """An access token kept beside its refresh token, or issued for hours, is
    renewed without the owner: it would warn from the day it exists."""
    freezer.move_to(START)
    issued = int(START.timestamp())
    _entry(
        hass,
        "letpot_like",
        {"access_token": _jwt({"exp": issued + 3600}), "refresh_token": "r"},
    )
    _entry(
        hass,
        "relogin",
        {"password": "p", "token": _jwt({"iat": issued, "exp": issued + 2 * 86400})},
    )
    assert await _findings(hass) == []
    assert credential_expiry.predict(hass, {}, START) == []


async def test_a_short_token_with_no_way_to_renew_keeps_its_date(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """No refresh token, no password: the owner pastes the next one."""
    freezer.move_to(START)
    issued = int(START.timestamp())
    _entry(hass, "pasted", {"token": _jwt({"iat": issued, "exp": issued + 2 * 86400})})
    (pred,) = credential_expiry.predict(hass, {}, START)
    assert pred.expires_at == START + timedelta(days=2)


def test_a_long_lived_jwt_keeps_its_expiry() -> None:
    issued = int(START.timestamp())
    token = _jwt({"iat": issued, "exp": issued + 90 * 86400})
    assert credential_expiry.jwt_expiry(token) == START + timedelta(days=90)


async def test_removed_entries_are_forgotten(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    entry = _entry(hass, "rivian", {"api_key": "opaque"})
    records: dict[str, Any] = {}
    credential_expiry.observe(hass, records, START)
    await hass.config_entries.async_remove(entry.entry_id)
    assert credential_expiry.observe(hass, records, START)
    assert records == {}


async def test_jwt_expiry_warns_a_week_ahead(
    hass: HomeAssistant, health_store: HealthStore, freezer: FrozenDateTimeFactory
) -> None:
    expires = START + timedelta(days=10)
    entry = _entry(
        hass, "myapi", {"host": "x", "auth": {"jwt": _jwt({"exp": int(expires.timestamp())})}}
    )
    freezer.move_to(START)
    assert await _findings(hass) == []

    freezer.move_to(START + timedelta(days=4))
    (finding,) = await _findings(hass)
    assert finding["severity"] == "warning"
    assert "(in 6 days)" in finding["detail"]
    assert finding["link"] == (
        f"/config/integrations/integration/myapi#config_entry={entry.entry_id}"
    )
    # A warning about the future costs no health points.
    assert score_breakdown_from_findings([finding], total_devices=10)["score"] == 100


@pytest.fixture
def _acme_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    """A documented 60-day lifetime, on a domain core can't try to load."""
    monkeypatch.setitem(credential_expiry._KNOWN_LIFETIMES, "acme_psn", timedelta(days=60))


def test_psn_lifetime_is_documented() -> None:
    assert credential_expiry._KNOWN_LIFETIMES["playstation_network"] == timedelta(days=60)


@pytest.mark.usefixtures("_acme_lifetime")
async def test_known_lifetime_warns_on_the_first_cycle(
    hass: HomeAssistant, health_store: HealthStore, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    _entry(hass, "acme_psn", {"npsso": "x" * 64}, title="PSN")
    records = await health_store.get_credentials()
    credential_expiry.observe(hass, records, START)
    await health_store.set_credentials(records)

    # 60 days, warned 9 days ahead (15% of the lifetime beats a week).
    freezer.move_to(START + timedelta(days=50))
    assert await _findings(hass) == []
    freezer.move_to(START + timedelta(days=52))
    (finding,) = await _findings(hass)
    assert "likely to expire around" in finding["detail"]

    # Past the estimate and still working: say so, then stop after a week.
    freezer.move_to(START + timedelta(days=62))
    (finding,) = await _findings(hass)
    assert "any day now" in finding["detail"]
    freezer.move_to(START + timedelta(days=68))
    assert await _findings(hass) == []


@pytest.mark.usefixtures("_acme_lifetime")
async def test_an_expired_sign_in_is_left_to_integration_errors(
    hass: HomeAssistant, health_store: HealthStore, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    entry = _entry(hass, "acme_psn", {"npsso": "x" * 64})
    records: dict[str, Any] = {}
    credential_expiry.observe(hass, records, START)
    await health_store.set_credentials(records)
    _expire(hass, entry)
    freezer.move_to(START + timedelta(days=59))
    assert await _findings(hass) == []


def test_expiring_sign_ins_are_announced() -> None:
    assert "expiring_credentials" in NOTIFY_CHECKS


async def test_scans_learn_from_a_reauth_and_warn_next_cycle(
    hass: HomeAssistant, health_store: HealthStore, freezer: FrozenDateTimeFactory
) -> None:
    """A coordinator that raises ConfigEntryAuthFailed leaves the entry LOADED
    with a reauth flow open; the scan learns the lifetime from that flow."""
    from homeassistant.config_entries import SOURCE_REAUTH

    from custom_components.selora_ai.health_monitor import HealthMonitor

    freezer.move_to(START)
    entry = _entry(hass, "acme_cloud", {"api_key": "first"}, title="Acme")
    monitor = HealthMonitor(hass, health_store)
    await monitor.async_scan(trigger_audit=False)

    def _progress(
        handler: str, match_context: Any = None, include_uninitialized: bool = False
    ) -> list[dict[str, Any]]:
        if handler == "acme_cloud":
            return [{"context": {"source": SOURCE_REAUTH, "entry_id": entry.entry_id}}]
        return []

    freezer.move_to(START + timedelta(days=30))
    with patch.object(hass.config_entries.flow, "async_progress_by_handler", side_effect=_progress):
        await monitor.async_scan(trigger_audit=False)

    # The owner signs in again; the next 30 days are predicted from the first.
    freezer.move_to(START + timedelta(days=31))
    hass.config_entries.async_update_entry(entry, data={"api_key": "second"})
    await monitor.async_scan(trigger_audit=False)
    assert (await health_store.get_credentials())[entry.entry_id]["lifetimes"] == [
        timedelta(days=30).total_seconds()
    ]

    freezer.move_to(START + timedelta(days=50))
    assert await _findings(hass) == []
    freezer.move_to(START + timedelta(days=55))
    (finding,) = await _findings(hass)
    assert finding["title"] == "Acme needs you to sign in again soon"
