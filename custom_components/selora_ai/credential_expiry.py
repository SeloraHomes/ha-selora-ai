"""When an integration's sign-in will stop working, before it does.

Some integrations keep a credential Home Assistant cannot renew: PlayStation
Network's NPSSO cookie, a long-lived JWT pasted into a form. It works until the
day it expires, then HA asks to sign in again, after the devices went dark.
This module predicts that day so Health can warn first. It never renews
anything: a new credential takes the owner signing in.

Two predictions, in order of trust:

- **Exact**: a JWT in the entry's data whose payload has ``exp``.
- **Learned**: the scan records, per config entry, when its data last changed
  and how long it lasted before HA asked to sign in again. After one such
  cycle the next expiry is predicted from it. ``_KNOWN_LIFETIMES`` seeds a
  domain whose lifetime is documented, so the first cycle is warned about too.

Entries holding a ``refresh_token`` anywhere in their data are left out: core
(OAuth2) or the integration renews them, and they rotate too often for a
lifetime to mean anything.
Nothing derived from a credential leaves this module except its expiry; the
stored fingerprint is a truncated SHA-256, never the data.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigEntryState
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .helpers import is_auth_failure

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .types import CredentialRecord

_LOGGER = logging.getLogger(__name__)

# Credentials documented to last a fixed time from sign-in. PSNAWP: the NPSSO
# yields a refresh token that "lasts about 2 months. After 2 months a new npsso
# code is needed."
_KNOWN_LIFETIMES: dict[str, timedelta] = {
    "playstation_network": timedelta(days=60),
}

# A lifetime shorter than this is a wrong password fixed the same day, not an
# expiry, and would predict a warning every day.
_MIN_LIFETIME = timedelta(days=1)
# The shortest of the last few lifetimes predicts the next: warning early is
# cheaper than warning late.
_KEEP_LIFETIMES = 3

# How far ahead to warn: an exact date gets a week; an estimate gets a week or
# 15% of its lifetime, whichever is longer, since it may be off by days.
WARN_BEFORE = timedelta(days=7)
_ESTIMATE_MARGIN = 0.15

_JWT_RE = re.compile(r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*$")
_MAX_DEPTH = 4


@dataclass(frozen=True)
class CredentialExpiry:
    """A config entry whose sign-in is predicted to expire."""

    entry_id: str
    domain: str
    title: str
    expires_at: datetime
    # The learned or documented lifetime behind an estimate; None when the
    # expiry comes from the token itself.
    lifetime: timedelta | None = None

    @property
    def exact(self) -> bool:
        """Whether the date is the token's own, not an estimate."""
        return self.lifetime is None

    def warn_from(self) -> datetime:
        """When the warning should start."""
        if self.lifetime is None:
            return self.expires_at - WARN_BEFORE
        return self.expires_at - max(WARN_BEFORE, self.lifetime * _ESTIMATE_MARGIN)


def fingerprint(data: Mapping[str, Any]) -> str:
    """A short hash telling one set of credentials from the next."""
    blob = json.dumps(data, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def _holds_key(value: Any, key: str, depth: int = 0) -> bool:
    if depth > _MAX_DEPTH:
        return False
    if isinstance(value, Mapping):
        return key in value or any(_holds_key(item, key, depth + 1) for item in value.values())
    if isinstance(value, list | tuple):
        return any(_holds_key(item, key, depth + 1) for item in value)
    return False


def renews_itself(data: Mapping[str, Any]) -> bool:
    """Whether the entry's data holds a refresh token, which core (OAuth2) or
    the integration uses to renew its credential without the owner."""
    return _holds_key(data, "refresh_token")


def auth_failed(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether HA says the entry's credentials stopped working."""
    if any(entry.async_get_active_flows(hass, {SOURCE_REAUTH})):
        return True
    if entry.state not in (ConfigEntryState.SETUP_ERROR, ConfigEntryState.SETUP_RETRY):
        return False
    return is_auth_failure(
        {"reason": entry.reason, "error_translation_key": entry.error_reason_translation_key}
    )


def _strings(value: Any, depth: int = 0) -> Iterator[str]:
    if depth > _MAX_DEPTH:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item, depth + 1)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item, depth + 1)


def jwt_expiry(token: str, *, renewable: bool = False) -> datetime | None:
    """The ``exp`` of a JWT, read without verifying it; None for anything else.

    With ``renewable`` (the entry keeps a password to sign in again), None
    too for a token issued to last no longer than ``WARN_BEFORE``: it is an
    access token the integration renews, warned about from the day it exists.
    Without a password a short token may be one the owner pastes, so it keeps
    its date.
    """
    if not _JWT_RE.match(token):
        return None
    payload = token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:
        return None
    exp = claims.get("exp") if isinstance(claims, dict) else None
    if isinstance(exp, bool) or not isinstance(exp, int | float):
        return None
    iat = claims.get("iat")
    if (
        renewable
        and not isinstance(iat, bool)
        and isinstance(iat, int | float)
        and exp - iat <= WARN_BEFORE.total_seconds()
    ):
        return None
    try:
        return dt_util.utc_from_timestamp(exp)
    except (OverflowError, OSError, ValueError):
        return None


def _data_expiry(data: Mapping[str, Any], now: datetime) -> datetime | None:
    """The soonest future JWT expiry in an entry's data.

    A JWT already past ``exp`` on an entry that still works is not what signs
    it in, so it is ignored rather than reported as expired.
    """
    renewable = _holds_key(data, "password")
    expiries = [e for s in _strings(data) if (e := jwt_expiry(s, renewable=renewable)) and e > now]
    return min(expiries, default=None)


def observe(
    hass: HomeAssistant,
    records: dict[str, CredentialRecord],
    now: datetime,
) -> bool:
    """Update each entry's record from what the scan sees; True if any changed.

    New data starts a new lifetime. The first time HA asks to sign in again,
    the lifetime that just ended is held as pending; it is learned only when
    new data shows the owner signed in again. An entry that recovers with the
    same data (a server outage read as a rejected login) drops it, since the
    credential never expired.
    """
    changed = False
    live: set[str] = set()
    for entry in hass.config_entries.async_entries():
        if entry.domain == DOMAIN or renews_itself(entry.data):
            continue
        live.add(entry.entry_id)
        fp = fingerprint(entry.data)
        record = records.get(entry.entry_id)
        if record is None or record.get("fingerprint") != fp:
            # Dated from the entry's last change, not this scan: a hub that was
            # off, or upgrading mid-cycle, still predicts this cycle on time.
            since = min(entry.modified_at, now)
            lifetimes = list((record or {}).get("lifetimes", []))
            if record and (pending := record.get("pending_lifetime")):
                lifetimes = [*lifetimes, pending][-_KEEP_LIFETIMES:]
                _LOGGER.debug(
                    "%s sign-in lasted %s before the owner signed in again",
                    entry.domain,
                    timedelta(seconds=pending),
                )
            records[entry.entry_id] = {
                "domain": entry.domain,
                "fingerprint": fp,
                "since": since.isoformat(),
                "failed": False,
                "lifetimes": lifetimes,
            }
            record = records[entry.entry_id]
            changed = True
        failing = auth_failed(hass, entry)
        if record.get("failed"):
            if not failing:
                # Working again on the same data: it never expired.
                record["failed"] = False
                record.pop("pending_lifetime", None)
                changed = True
            continue
        if not failing:
            continue
        record["failed"] = True
        changed = True
        since_dt = dt_util.parse_datetime(record.get("since", ""))
        if since_dt is None:
            continue
        lifetime = now - since_dt
        if lifetime >= _MIN_LIFETIME:
            record["pending_lifetime"] = lifetime.total_seconds()
    for entry_id in set(records) - live:
        del records[entry_id]
        changed = True
    return changed


def predict(
    hass: HomeAssistant,
    records: Mapping[str, CredentialRecord],
    now: datetime,
) -> list[CredentialExpiry]:
    """Every working entry whose sign-in expiry can be predicted."""
    predictions: list[CredentialExpiry] = []
    for entry in hass.config_entries.async_entries():
        if entry.domain == DOMAIN or renews_itself(entry.data):
            continue
        if entry.state is not ConfigEntryState.LOADED:
            continue
        if auth_failed(hass, entry):
            # Already expired: the integration errors check says so.
            continue
        title = entry.title or entry.domain
        if exact := _data_expiry(entry.data, now):
            predictions.append(CredentialExpiry(entry.entry_id, entry.domain, title, exact))
            continue
        record = records.get(entry.entry_id)
        since = dt_util.parse_datetime(record.get("since", "")) if record else None
        if since is None:
            continue
        lifetimes = [timedelta(seconds=s) for s in (record or {}).get("lifetimes", [])]
        lifetime = min(lifetimes, default=None) or _KNOWN_LIFETIMES.get(entry.domain)
        if lifetime is None:
            continue
        predictions.append(
            CredentialExpiry(entry.entry_id, entry.domain, title, since + lifetime, lifetime)
        )
    return predictions
