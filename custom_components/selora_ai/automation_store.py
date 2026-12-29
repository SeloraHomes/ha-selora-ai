"""AutomationStore — the version history of automations.

The ``AUTOMATION`` kind of ``version_store.VersionStore``; the history itself,
and its storage layout, are documented there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .version_store import AUTOMATION, VersionStore

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .types import LineageEntry


class AutomationStore(VersionStore):
    """Version and lifecycle store for automations."""

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass, AUTOMATION)

    async def get_automation_lineage(self, automation_id: str) -> list[LineageEntry]:
        """Return the chronological lineage list for an automation."""
        return await self.get_lineage(automation_id)

    async def get_session_automations(self, session_id: str) -> list[str]:
        """Return automation_ids touched by a given session (via reverse index)."""
        return await self.get_session_subjects(session_id)
