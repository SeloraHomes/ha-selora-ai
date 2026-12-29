"""VersionStore — every kept version of an automation or a scene.

One store per ``VersionKind``, backed by HA's Store API. No custom SQLite —
the data volume (a home's automations or scenes × 20 versions) does not
justify schema management overhead. What differs between kinds — the storage
key, the id's name, how two versions are compared, what is counted — is the
kind's; the history itself (versions, lineage, retirement, outside edits) is
the same code for both, so a third kind is a new ``VersionKind``, not a copy.

Data layout in storage:
    {
        "records": {
            "<subject_id>": {
                "<id_field>": str,          # "automation_id" / "scene_id"
                "current_version_id": str,
                "versions": [Version, ...],
                "lineage": [LineageEntry, ...],  # ordered chronologically
            }
        },
        "session_index": {
            "<session_id>": [subject_id, ...]  # reverse index
        },
        "retired": {
            # A deleted subject's record, with "retired_at", kept so a
            # restore under its old id picks the history back up. Readers
            # never see it; pruned by age and count.
            "<subject_id>": VersionRecord,
        }
    }

LineageEntry shape:
    {
        "version_id": str,
        "session_id": str | None,
        "message_index": int | None,   # position in session message list
        "action": str,                 # see ``LineageEntry.action``
        "timestamp": str,              # ISO datetime
    }

Every edit lands here, whoever made it: Selora's own writes call
``add_version`` with their message and session, and ``version_watch`` records
what anything else changed (Home Assistant's editors, a hand edit of the file)
through ``async_observe``. The two can see the same edit — ``async_observe``
runs after the reload Selora's write triggers — so whichever comes second
recognises the first: an observed version with nothing new is not recorded,
and Selora's own version adopts the observed one it would otherwise repeat.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import difflib
import logging
from typing import TYPE_CHECKING, Any
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.storage import Store
from homeassistant.util.json import json_loads
import yaml

from .const import (
    AUTOMATION_STORE_KEY,
    MAX_RETIRED_AUTOMATIONS,
    MAX_VERSIONS_PER_AUTOMATION,
    RETIRED_AUTOMATION_DAYS,
    SCENE_VERSION_STORE_KEY,
)
from .telemetry import record_activity
from .version_changes import (
    CHANGES_FORMAT,
    SCENE_CHANGES_FORMAT,
    compute_scene_changes,
    compute_version_changes,
)
from .version_summaries import schedule_version_summary

if TYPE_CHECKING:
    from .types import (
        LineageEntry,
        Version,
        VersionChange,
        VersionMetadata,
        VersionRecord,
        VersionStoreData,
    )

_LOGGER = logging.getLogger(__name__)

_STORE_VERSION = 1

# Versions nobody wrote through Selora: the first one seen in the file, and an
# edit made anywhere else. They carry no message, are not counted, and a
# Selora write of the same content takes them over (``add_version``).
ACTION_IMPORTED = "imported"
ACTION_EDITED_OUTSIDE = "edited_outside"
_OBSERVED_ACTIONS = frozenset({ACTION_IMPORTED, ACTION_EDITED_OUTSIDE})


@dataclass(frozen=True)
class VersionKind:
    """What one kind of versioned subject needs of the shared store."""

    name: str
    store_key: str
    # The key the subject's id is kept under in records, versions, metadata.
    id_field: str
    compute_changes: Callable[[dict[str, Any] | None, dict[str, Any]], list[VersionChange] | None]
    # Bumped whenever ``compute_changes`` changes; older versions are redone.
    changes_format: int
    # Fields that are not how the subject BEHAVES: never shown to the model
    # writing a summary, which narrates each as though it were the edit.
    not_behaviour: frozenset[str]
    # Telemetry counters, or None where something else already counts it.
    created_counter: str | None = None
    refined_counter: str | None = None
    deleted_counter: str | None = None


AUTOMATION = VersionKind(
    name="automation",
    store_key=AUTOMATION_STORE_KEY,
    id_field="automation_id",
    compute_changes=compute_version_changes,
    changes_format=CHANGES_FORMAT,
    # `initial_state` is the enabled flag Selora sets on accept, `id` is
    # plumbing, and `description` is prose restating the rule.
    not_behaviour=frozenset({"id", "initial_state", "description"}),
    created_counter="automations_created",
    refined_counter="automations_refined",
    deleted_counter="automations_deleted",
)

# Scene creation is counted by SceneStore, which knows a scene from a refresh.
SCENE = VersionKind(
    name="scene",
    store_key=SCENE_VERSION_STORE_KEY,
    id_field="scene_id",
    compute_changes=compute_scene_changes,
    changes_format=SCENE_CHANGES_FORMAT,
    # `metadata` is the scene editor's bookkeeping, `id` plumbing.
    not_behaviour=frozenset({"id", "metadata"}),
)


def version_yaml(data: dict[str, Any]) -> str:
    """The YAML a version shows for ``data``, as its file would hold it.

    Through JSON first: a dict the YAML writer has touched holds ruamel's
    quoted-string subclasses, which ``safe_dump`` refuses.
    """
    return yaml.safe_dump(
        json_loads(json_bytes(data)),
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
    )


def _backfill_changes(data: VersionStoreData, kind: VersionKind) -> bool:
    """Fill in ``changes`` where it is missing or from an older comparison.

    Runs once per version per ``changes_format``: the result is saved with
    the format it was computed under. The oldest kept version gets None, since
    its predecessor may have been evicted. Returns whether anything changed.
    """
    filled = False
    for record in data.get("records", {}).values():
        versions = record.get("versions", [])
        for i, version in enumerate(versions):
            if version.get("changes_format") == kind.changes_format:
                continue
            before = versions[i - 1].get("data") if i else None
            version["changes"] = kind.compute_changes(before, version.get("data") or {})
            version["changes_format"] = kind.changes_format
            filled = True
    return filled


def _prune_retired(data: VersionStoreData) -> bool:
    """Drop retired records past their age or beyond the count. True if any went.

    Auto-purged records count apart, so a purge never drops the history of a
    subject the user deleted (and may restore from the trash)."""
    retired = data.get("retired")
    if not retired:
        return False
    cutoff = (datetime.now(UTC) - timedelta(days=RETIRED_AUTOMATION_DAYS)).isoformat()
    newest_first = sorted(
        retired.items(), key=lambda item: item[1].get("retired_at", ""), reverse=True
    )
    seen: dict[bool, int] = {}
    keep: dict[str, VersionRecord] = {}
    for subject_id, record in newest_first:
        if record.get("retired_at", "") < cutoff:
            continue
        bucket = bool(record.get("retired_automatically"))
        seen[bucket] = seen.get(bucket, 0) + 1
        if seen[bucket] <= MAX_RETIRED_AUTOMATIONS:
            keep[subject_id] = record
    if len(keep) == len(retired):
        return False
    data["retired"] = keep
    return True


class VersionStore:
    """Version and lifecycle store for one kind of subject."""

    def __init__(self, hass: HomeAssistant, kind: VersionKind) -> None:
        self._hass = hass
        self.kind = kind
        self._store: Store[VersionStoreData] = Store(
            hass, version=_STORE_VERSION, key=kind.store_key
        )
        self._data: VersionStoreData | None = None
        # Every change made here is numbered, and each subject remembers its
        # last one, so a scan of the file can tell what changed after it read
        # it (``write_mark``) and leave that alone.
        self._writes = 0
        self._last_write: dict[str, int] = {}

    def _touch(self, subject_id: str) -> None:
        self._writes += 1
        self._last_write[subject_id] = self._writes

    def write_mark(self) -> int:
        """The number of the last change, taken before a scan reads the file."""
        return self._writes

    def _changed_after(self, subject_id: str, mark: int | None) -> bool:
        return mark is not None and self._last_write.get(subject_id, 0) > mark

    async def _ensure_loaded(self) -> None:
        if self._data is None:
            raw = await self._store.async_load()
            if isinstance(raw, dict):
                self._data = raw
                # Migrate: ensure top-level session_index exists
                if "session_index" not in self._data:
                    self._data["session_index"] = {}
                # Migrate: ensure every record has a lineage list
                for record in self._data.get("records", {}).values():
                    if "lineage" not in record:
                        record["lineage"] = []
                backfilled = _backfill_changes(self._data, self.kind)
                if _prune_retired(self._data) or backfilled:
                    await self._store.async_save(self._data)
            else:
                self._data = {"records": {}, "session_index": {}}
            # Migrate: drop the abandoned "drafts" bucket. Draft rows were
            # never surfaced in the panel, so entries written by earlier
            # versions had no reachable delete path and accumulated here.
            # Popping on load lets the next save persist the cleanup.
            self._data.pop("drafts", None)  # type: ignore[misc]

    async def _get_loaded_data(self) -> VersionStoreData:
        await self._ensure_loaded()
        if self._data is None:
            raise RuntimeError(f"{self.kind.name} version store failed to load")
        return self._data

    def _count(self, counter: str | None) -> None:
        if counter:
            record_activity(self._hass, counter)

    # ── Version management ───────────────────────────────────────────────

    async def add_version(
        self,
        subject_id: str,
        yaml_text: str,
        data: dict[str, Any],
        message: str,
        session_id: str | None = None,
        *,
        action: str | None = None,
        message_index: int | None = None,
    ) -> str:
        """Append a new immutable version record and update current_version_id.

        Returns the new version_id.
        Creates the record if this is the first version.

        A LineageEntry is always appended to track every change.  When
        session_id is provided the entry is also added to the session_index
        so sessions can be reverse-looked-up by subject.

        When no action is given, the newest version was only observed in the
        file and this one changes nothing against it, it is the same edit
        seen first by ``version_watch``: that version becomes this one, with
        its message and session, instead of the history showing the edit
        twice. A restore (an explicit action) is always a version of its own.
        """
        # The version keeps what the store will save, not the caller's dict:
        # writing the YAML file wraps strings such as "on" in ruamel's
        # quoted scalars in place, which nothing reading the version
        # expects until a restart reloads it from JSON (a YAML dump of it
        # raises), and a later edit of that dict would rewrite this version.
        data = json_loads(json_bytes(data))
        data_store = await self._get_loaded_data()
        now = datetime.now(UTC).isoformat()
        records: dict[str, VersionRecord] = data_store["records"]
        record = records.get(subject_id)
        previous = record["versions"] if record else []
        # Only an ordinary write: a restore is an event of its own in the history.
        observed = action is None and self._observed_twin(record, data)
        is_new = record is None or (
            observed and len(previous) == 1 and record["lineage"][-1]["action"] == ACTION_IMPORTED
        )

        # Resolve action label when not explicitly provided
        resolved_action: str = action or (
            "created" if is_new else ("refined" if session_id else "updated")
        )

        if observed and record is not None:
            version = previous[-1]
            version_id = version["version_id"]
            version.update(
                {"yaml": yaml_text, "data": data, "message": message, "session_id": session_id}
            )
            version["action"] = resolved_action
            entry = record["lineage"][-1]
            entry.update(
                {
                    "session_id": session_id,
                    "message_index": message_index,
                    "action": resolved_action,
                }
            )
        else:
            version_id = str(uuid.uuid4())
            version = {
                "version_id": version_id,
                self.kind.id_field: subject_id,  # type: ignore[misc]
                "created_at": now,
                "yaml": yaml_text,
                "data": data,
                "message": message,
                "session_id": session_id,
                "action": resolved_action,
                "changes": self.kind.compute_changes(
                    previous[-1].get("data") if previous else None, data
                ),
                "changes_format": self.kind.changes_format,
            }
            if record is None:
                record = {
                    self.kind.id_field: subject_id,  # type: ignore[misc]
                    "current_version_id": version_id,
                    "versions": [version],
                    "lineage": [],
                }
                records[subject_id] = record
            else:
                # Migrate existing records that pre-date lineage support
                record.setdefault("lineage", [])
                versions_list = record["versions"]
                versions_list.append(version)
                # Keep only the latest N versions. Older YAML bodies are evicted
                # to cap storage growth on refinement-heavy workflows; the
                # lineage entries below preserve the audit trail.
                if len(versions_list) > MAX_VERSIONS_PER_AUTOMATION:
                    del versions_list[: len(versions_list) - MAX_VERSIONS_PER_AUTOMATION]
                record["current_version_id"] = version_id

            # Append lineage entry (always — even for non-session edits)
            lineage_entry: LineageEntry = {
                "version_id": version_id,
                "session_id": session_id,
                "message_index": message_index,
                "action": resolved_action,
                "timestamp": now,
            }
            record["lineage"].append(lineage_entry)

        # Maintain session → subjects reverse index
        if session_id:
            session_index: dict[str, list[str]] = data_store.setdefault("session_index", {})
            touched = session_index.setdefault(session_id, [])
            if subject_id not in touched:
                touched.append(subject_id)

        await self._store.async_save(data_store)
        self._touch(subject_id)

        # Anonymous activity telemetry (opt-in, no-op otherwise). The
        # resolved action distinguishes a brand-new subject from a
        # refinement of an existing one; an observed one is nobody's action
        # in Selora.
        if resolved_action == "created":
            self._count(self.kind.created_counter)
        elif resolved_action in ("refined", "updated"):
            self._count(self.kind.refined_counter)

        # The written summary is an LLM call, so it is fired off rather than
        # awaited: the save has already landed and must not wait on it. A
        # version that changed nothing (a first one) has nothing to summarise.
        if version.get("changes"):
            schedule_version_summary(self._hass, self, subject_id, version_id)

        return version_id

    def _observed_twin(self, record: VersionRecord | None, data: dict[str, Any]) -> bool:
        """Whether the newest version was observed and ``data`` adds nothing."""
        if record is None or not record["versions"] or not record.get("lineage"):
            return False
        if record["lineage"][-1].get("action") not in _OBSERVED_ACTIONS:
            return False
        newest = record["versions"][-1]
        if record["lineage"][-1].get("version_id") != newest["version_id"]:
            return False
        return self.kind.compute_changes(newest.get("data"), data) == []

    async def async_observe(
        self, subject_id: str, data: dict[str, Any], *, since: int | None = None
    ) -> bool:
        """Record the subject as its file holds it, if that is news.

        Called for every entry of the file after a reload. A subject seen for
        the first time gets its first version (a deleted one whose history is
        kept gets that history back); one whose newest version already means
        the same is left alone — which is also how Selora's own writes, saved
        before the reload, are not recorded twice. True when a version was
        added.

        ``since`` is the scan's ``write_mark``: a subject changed after it
        was changed after the file was read, so what the scan read of it is
        older than its history and is left out.
        """
        if self._changed_after(subject_id, since):
            return False
        data_store = await self._get_loaded_data()
        record = data_store["records"].get(subject_id)
        revived = record is None and await self.revive_record(subject_id)
        if revived:
            record = data_store["records"][subject_id]
        if record is not None and record["versions"]:
            newest = record["versions"][-1].get("data")
            if self.kind.compute_changes(newest, data) == []:
                if revived:
                    await self._store.async_save(data_store)
                return False
        action = ACTION_EDITED_OUTSIDE if record is not None else ACTION_IMPORTED
        await self.add_version(subject_id, version_yaml(data), data, "", action=action)
        return True

    async def async_retire_missing(
        self, present: set[str], *, since: int | None = None
    ) -> list[str]:
        """Retire every record whose subject is no longer in the file.

        A subject deleted anywhere but Selora — Selora retires its own
        deletes as it makes them — keeps its history the same way, so a
        restore under its old id picks it back up. A subject written after
        the scan read the file (``since``) is not in what it read, and stays.
        """
        data_store = await self._get_loaded_data()
        gone = [
            sid
            for sid in data_store["records"]
            if sid not in present and not self._changed_after(sid, since)
        ]
        for subject_id in gone:
            await self.retire_record(subject_id)
        return gone

    async def get_record(self, subject_id: str) -> VersionRecord | None:
        """Return the full record for a subject, or None if not tracked."""
        data_store = await self._get_loaded_data()
        return data_store["records"].get(subject_id)

    async def get_versions(self, subject_id: str) -> list[Version]:
        """Return ordered version list for a subject (oldest first)."""
        record = await self.get_record(subject_id)
        return record["versions"] if record else []

    async def get_version(self, subject_id: str, version_id: str) -> Version | None:
        """Return one kept version, or None if it is unknown or evicted."""
        versions = await self.get_versions(subject_id)
        return next((v for v in versions if v["version_id"] == version_id), None)

    async def get_diff(self, subject_id: str, version_id_a: str, version_id_b: str) -> str | None:
        """Return a unified diff between two versions.

        Returns None if either version_id is not found.
        """
        va = await self.get_version(subject_id, version_id_a)
        vb = await self.get_version(subject_id, version_id_b)
        if not va or not vb:
            return None
        diff = difflib.unified_diff(
            va["yaml"].splitlines(keepends=True),
            vb["yaml"].splitlines(keepends=True),
            fromfile=f"version:{version_id_a[:8]}",
            tofile=f"version:{version_id_b[:8]}",
        )
        return "".join(diff)

    async def async_set_version_summary(
        self,
        subject_id: str,
        version_id: str,
        summary: str,
        language: str,
    ) -> bool:
        """Store the written summary of one version. False if it is gone."""
        version = await self.get_version(subject_id, version_id)
        if version is None:
            return False
        version["summary"] = summary
        version["summary_language"] = language
        await self._store.async_save(await self._get_loaded_data())
        return True

    # ── Lifecycle ────────────────────────────────────────────────────────

    async def purge_record(self, subject_id: str) -> bool:
        """Permanently remove one record and all its versions."""
        data_store = await self._get_loaded_data()
        records = data_store["records"]
        if subject_id not in records:
            return False
        del records[subject_id]
        await self._store.async_save(data_store)
        self._touch(subject_id)
        self._count(self.kind.deleted_counter)
        return True

    async def retire_record(self, subject_id: str, *, automatic: bool = False) -> bool:
        """Take a deleted subject's record out of view, keeping its history.

        ``revive_record`` puts it back when the subject is made again under
        the same id; otherwise it is pruned with the other retired records.
        ``automatic`` as in :func:`trash.async_trash`.
        """
        data_store = await self._get_loaded_data()
        record = data_store["records"].pop(subject_id, None)
        if record is None:
            return False
        record["retired_at"] = datetime.now(UTC).isoformat()
        if automatic:
            record["retired_automatically"] = True
        else:
            record.pop("retired_automatically", None)
        data_store.setdefault("retired", {})[subject_id] = record
        _prune_retired(data_store)
        await self._store.async_save(data_store)
        self._touch(subject_id)
        self._count(self.kind.deleted_counter)
        return True

    async def purge_retired(self, subject_id: str) -> bool:
        """Drop a deleted subject's kept history: it is gone for good."""
        data_store = await self._get_loaded_data()
        if data_store.get("retired", {}).pop(subject_id, None) is None:
            return False
        await self._store.async_save(data_store)
        self._touch(subject_id)
        return True

    async def _unexpired_retired(self) -> dict[str, VersionRecord]:
        """Retired records, pruned first: a running hub outlives the deadline."""
        data_store = await self._get_loaded_data()
        if _prune_retired(data_store):
            await self._store.async_save(data_store)
        return data_store.get("retired", {})

    async def is_retired(self, subject_id: str) -> bool:
        """Return whether a deleted subject's history is still kept."""
        return subject_id in await self._unexpired_retired()

    async def revive_record(self, subject_id: str) -> bool:
        """Bring a retired record back, unless the id is in use again.

        Not saved here: the caller's next ``add_version`` saves it.
        """
        retired = await self._unexpired_retired()
        data_store = await self._get_loaded_data()
        if subject_id not in retired or subject_id in data_store["records"]:
            return False
        record = retired.pop(subject_id)
        record.pop("retired_at", None)
        record.pop("retired_automatically", None)
        data_store["records"][subject_id] = record
        self._touch(subject_id)
        return True

    # ── Metadata helpers ─────────────────────────────────────────────────

    async def get_metadata(self, subject_id: str) -> VersionMetadata | None:
        """Return lightweight metadata (no version YAML). None if not tracked."""
        record = await self.get_record(subject_id)
        if not record:
            return None
        return {  # type: ignore[return-value,misc]
            self.kind.id_field: subject_id,
            "version_count": len(record["versions"]),
            "current_version_id": record["current_version_id"],
        }

    async def version_counts(self) -> dict[str, int]:
        """Every tracked subject's number of kept versions, for list payloads."""
        data_store = await self._get_loaded_data()
        return {sid: len(r["versions"]) for sid, r in data_store["records"].items()}

    # ── Lineage ──────────────────────────────────────────────────────────

    async def get_lineage(self, subject_id: str) -> list[LineageEntry]:
        """Return the chronological lineage list for a subject."""
        record = await self.get_record(subject_id)
        if not record:
            return []
        return list(record.get("lineage", []))

    async def get_session_subjects(self, session_id: str) -> list[str]:
        """Return subject ids touched by a given session (via reverse index)."""
        data_store = await self._get_loaded_data()
        return list(data_store.get("session_index", {}).get(session_id, []))
