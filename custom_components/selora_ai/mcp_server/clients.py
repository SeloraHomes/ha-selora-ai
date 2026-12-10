"""Which app an MCP call comes from — ChatGPT, Claude, Cursor — for the person.

The server is stateless, so a tool call carries no memory of the ``initialize``
that introduced its client. Each ``initialize`` names the client
(``clientInfo.name``); it is remembered under the credential AND the request's
User-Agent, which tells two apps sharing one Selora account apart. A tool call
looks that pair up, then falls back to recognising the User-Agent itself, then
to the credential's latest client.

Self-reported, so a label and never an identity: a grant binds to the
credential, which the panel shows beside the app name.

:class:`SeenApps` keeps the apps the household itself connected lately (an
installer's support session is not theirs), so the Health tab can offer
"Ask Claude" beside "Ask Selora AI". It survives a restart because an app only
introduces itself when it opens a conversation, and Health is often opened
before that.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import timedelta
from typing import TYPE_CHECKING, Final

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import (
    DOMAIN,
    MCP_SEEN_APPS_DAYS,
    MCP_SEEN_APPS_MAX,
    MCP_SEEN_APPS_STORE_KEY,
    MCP_SEEN_APPS_STORE_VERSION,
)
from ..helpers import sanitize_untrusted_text

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..types import SeenMcpApp

_DATA_KEY: Final = "mcp_clients"
_MAX_REMEMBERED: Final = 200
_MAX_NAME: Final = 40

# Substring of a client name or User-Agent → the name people know. Ordered:
# "claude-code" before "claude", "codex" (OpenAI's coding agent) before "openai".
_KNOWN: Final = (
    ("codex", "Codex"),
    ("openai", "ChatGPT"),
    ("chatgpt", "ChatGPT"),
    ("claude-code", "Claude Code"),
    ("claude code", "Claude Code"),
    ("claude", "Claude"),
    ("anthropic", "Claude"),
    ("cursor", "Cursor"),
    ("windsurf", "Windsurf"),
    ("copilot", "GitHub Copilot"),
    ("visual studio code", "VS Code"),
    ("vscode", "VS Code"),
    ("gemini", "Gemini"),
    ("grok", "Grok"),
    ("x.ai", "Grok"),
    ("mistral", "Le Chat"),
    ("le chat", "Le Chat"),
    ("n8n", "n8n"),
)


def _known(raw: str) -> str | None:
    lowered = raw.lower()
    return next((name for needle, name in _KNOWN if needle in lowered), None)


def friendly_client(raw: object) -> str | None:
    """A client's name as people know it, or its own (sanitized) name."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    return _known(raw) or sanitize_untrusted_text(raw.strip(), _MAX_NAME) or None


def _memory(hass: HomeAssistant) -> OrderedDict[tuple[str, str], str]:
    return hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_KEY, OrderedDict())


def remember(
    hass: HomeAssistant, credential_key: str, user_agent: str, client_name: object
) -> None:
    """Note the client an ``initialize`` introduced."""
    if (name := friendly_client(client_name)) is None:
        return
    memory = _memory(hass)
    memory.pop((credential_key, user_agent), None)
    memory[(credential_key, user_agent)] = name
    while len(memory) > _MAX_REMEMBERED:
        memory.popitem(last=False)


def recall(hass: HomeAssistant, credential_key: str, user_agent: str) -> str | None:
    """The app this credential is being used from, if anything says."""
    memory = _memory(hass)
    if name := memory.get((credential_key, user_agent)):
        return name
    if user_agent and (name := _known(user_agent)):
        return name
    latest = [n for (key, _), n in memory.items() if key == credential_key]
    return latest[-1] if latest else None


class SeenApps:
    """The AI apps that connected over MCP lately, newest first."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, dict[str, str]]] = Store(
            hass, MCP_SEEN_APPS_STORE_VERSION, MCP_SEEN_APPS_STORE_KEY
        )
        self._seen: dict[str, str] = {}

    async def async_load(self) -> None:
        """Read what was seen before the restart."""
        raw = await self._store.async_load()
        apps = raw.get("apps") if isinstance(raw, dict) else None
        if isinstance(apps, dict):
            self._seen = {
                name: when
                for name, when in apps.items()
                if isinstance(name, str) and isinstance(when, str)
            }

    def note(self, name: str) -> None:
        """Record that ``name`` connected now.

        The time in memory is always the latest, since Health offers only the
        most recent apps and an app used all day must not fall behind one used
        once this morning. The file is written at most once a day per app:
        every ``initialize`` writing it would be a write per chat.
        """
        now = dt_util.utcnow()
        previous = self._seen.pop(name, "")
        self._seen[name] = now.isoformat()
        if previous[:10] == now.date().isoformat():
            return
        while len(self._seen) > MCP_SEEN_APPS_MAX:
            oldest = min(self._seen, key=lambda n: self._seen[n])
            del self._seen[oldest]
        self._hass.async_create_task(
            self._store.async_save({"apps": dict(self._seen)}),
            "selora_ai_save_mcp_seen_apps",
        )

    def recent(self) -> list[SeenMcpApp]:
        """Apps seen in the last ``MCP_SEEN_APPS_DAYS`` days, newest first."""
        cutoff = dt_util.utcnow() - timedelta(days=MCP_SEEN_APPS_DAYS)
        # Names are mapped again on the way out, so an app stored under its
        # raw name before ``_KNOWN`` learned it shows as people know it.
        latest: dict[str, str] = {}
        for raw, when in self._seen.items():
            seen_at = dt_util.parse_datetime(when)
            if seen_at is None or seen_at < cutoff:
                continue
            name = _known(raw) or raw
            latest[name] = max(when, latest.get(name, ""))
        apps: list[SeenMcpApp] = [{"name": n, "last_seen": w} for n, w in latest.items()]
        apps.sort(key=lambda a: a["last_seen"], reverse=True)
        return apps


def note_seen(hass: HomeAssistant, client_name: object) -> None:
    """Record a household app's ``initialize``, if the store is up."""
    seen: SeenApps | None = hass.data.get(DOMAIN, {}).get("mcp_seen_apps")
    if seen is not None and (name := friendly_client(client_name)) is not None:
        seen.note(name)


def recent_apps(hass: HomeAssistant) -> list[SeenMcpApp]:
    """The apps to offer on the Health tab; empty before setup."""
    seen: SeenApps | None = hass.data.get(DOMAIN, {}).get("mcp_seen_apps")
    return seen.recent() if seen is not None else []
