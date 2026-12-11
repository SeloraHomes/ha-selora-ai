"""Tests for the atomic insights export contract.

The guarantees under test are the ones the Selora OS host relies on:
  * the manifest points to a complete, checksum-verifiable artifact
  * published artifacts are immutable (no torn reads across a re-publish)
  * retention prunes old generations, leaving the newest intact
  * orphaned tmp files from a crash are swept
  * staleness is computable (the "HA went silent" host signal)
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import gzip
import hashlib
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import HomeAssistant
import pytest

from custom_components.selora_ai.insights_export import (
    InsightsExporter,
    _health_block,
    _prune_artifacts,
    _publish_blocking,
)


def _publish(base: Path, seq: int, *, retention: int = 3, collection=None) -> dict:
    base_dir = base
    artifact_dir = base / "exports"
    manifest_path = base / "manifest.json"
    collection = collection or {"status": "ok", "partial_reason": None}
    generated = datetime.now(UTC)
    envelope = {
        "schema_version": 1,
        "sequence": seq,
        "generated_at": generated.isoformat(),
        "signals": [{"signal_id": "flapping:light.x", "severity": "warning"}],
        "insights": [],
        "inventory": {"entities": 1},
        "collection": collection,
    }
    return _publish_blocking(
        base_dir,
        artifact_dir,
        manifest_path,
        seq,
        envelope,
        {"signals_active": 1},
        {"integration_version": "0.0.0", "ha_version": "test"},
        collection,
        generated.isoformat(),
        (generated + timedelta(seconds=900)).isoformat(),
        900,
        retention,
    )


def test_export_artifacts_and_dirs_are_owner_only(tmp_path):
    """The export carries household identities + state, so its dir is 0o700 and
    the artifact + manifest are 0o600 — not the world-readable umask default."""
    import stat

    _publish(tmp_path, 1000)
    artifact_dir = tmp_path / "exports"
    artifact = next(artifact_dir.glob("insights-*.json.gz"))
    manifest = tmp_path / "manifest.json"

    assert stat.S_IMODE(artifact_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(artifact.stat().st_mode) == 0o600
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o600


def test_manifest_points_to_verifiable_complete_artifact(tmp_path):
    manifest = _publish(tmp_path, 1000)

    manifest_file = tmp_path / "manifest.json"
    assert manifest_file.exists()
    on_disk = json.loads(manifest_file.read_text())
    assert on_disk == manifest
    assert manifest["status"] == "complete"
    assert manifest["sequence"] == 1000

    artifact = tmp_path / manifest["artifact"]["path"]
    assert artifact.exists()
    payload = artifact.read_bytes()
    # sha and size in the manifest match the artifact bytes exactly.
    assert hashlib.sha256(payload).hexdigest() == manifest["artifact"]["sha256"]
    assert len(payload) == manifest["artifact"]["size_bytes"]
    # The envelope round-trips.
    envelope = json.loads(gzip.decompress(payload))
    assert envelope["sequence"] == 1000
    assert envelope["signals"][0]["signal_id"] == "flapping:light.x"


def test_partial_collection_marks_manifest_partial(tmp_path):
    manifest = _publish(
        tmp_path, 1, collection={"status": "partial", "partial_reason": "insight_build_failed"}
    )
    assert manifest["status"] == "partial"
    assert manifest["collection"]["partial_reason"] == "insight_build_failed"


def test_published_artifacts_are_immutable(tmp_path):
    """A re-publish must never mutate an already-published artifact — this is
    what makes the host's copy race-free."""
    m1 = _publish(tmp_path, 1, retention=5)
    artifact1 = tmp_path / m1["artifact"]["path"]
    bytes_before = artifact1.read_bytes()

    _publish(tmp_path, 2, retention=5)

    assert artifact1.exists()
    assert artifact1.read_bytes() == bytes_before  # untouched by seq 2


def test_retention_prunes_oldest_keeps_newest(tmp_path):
    for seq in (1, 2, 3):
        _publish(tmp_path, seq, retention=2)

    remaining = sorted(p.name for p in (tmp_path / "exports").glob("insights-*.json.gz"))
    assert len(remaining) == 2
    # Newest two survive; oldest (seq 1) pruned.
    assert remaining[0].endswith("000002.json.gz")
    assert remaining[1].endswith("000003.json.gz")

    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["sequence"] == 3


def test_prune_keeps_all_when_retention_exceeds_count(tmp_path):
    artifact_dir = tmp_path / "exports"
    artifact_dir.mkdir()
    for seq in (1, 2):
        (artifact_dir / f"insights-{seq:015d}.json.gz").write_bytes(b"x")
    removed = _prune_artifacts(artifact_dir, retention=5)
    assert removed == 0
    assert len(list(artifact_dir.glob("*.json.gz"))) == 2


def test_sweep_orphan_tmp_removes_only_tmp(tmp_path):
    exporter = _stub_exporter(tmp_path)
    exporter.base_dir.mkdir(parents=True)
    exporter.artifact_dir.mkdir(parents=True)
    (exporter.base_dir / ".tmp-manifest-123.json").write_bytes(b"junk")
    (exporter.artifact_dir / ".tmp-9-42.gz").write_bytes(b"junk")
    keep = exporter.artifact_dir / "insights-000000000000001.json.gz"
    keep.write_bytes(b"real")

    removed = exporter._sweep_orphan_tmp()

    assert removed == 2
    assert keep.exists()
    assert not (exporter.base_dir / ".tmp-manifest-123.json").exists()


def _stub_exporter(tmp_path: Path) -> InsightsExporter:
    """An exporter whose only real dependency is config_dir (for sync path ops)."""
    hass = SimpleNamespace(config=SimpleNamespace(config_dir=str(tmp_path)))
    return InsightsExporter(hass, health_store=None, insights_engine=None)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_exporter_drains_inflight_publish_on_stop(hass: HomeAssistant) -> None:
    """A periodic publish in flight during a reload must be cancelled/drained on
    unload, so the old exporter can't race the replacement one — overwriting the
    manifest with an older generation or colliding on a tmp artifact name."""
    exporter = InsightsExporter(hass, health_store=None, insights_engine=None)  # type: ignore[arg-type]
    started = asyncio.Event()
    release = asyncio.Event()
    state = {"completed": False}

    async def blocking_publish() -> None:
        started.set()
        await release.wait()
        state["completed"] = True

    exporter.async_publish = blocking_publish  # type: ignore[method-assign]

    # Fire a periodic tick the way async_track_time_interval would.
    exporter._periodic_publish(None)
    await asyncio.wait_for(started.wait(), timeout=1)
    assert any(not t.done() for t in exporter._tasks)

    await exporter.async_stop()

    assert exporter._tasks == set()
    assert state["completed"] is False  # cancelled before finishing


_AUDIT = {
    "status": "ok",
    "score": 72,
    "band": "C",
    "generated_at": "2026-07-20T10:00:00+00:00",
    "score_breakdown": {
        "score": 72,
        "device_penalty": 24.5,
        "other_penalty": 3.5,
        "fleet": {"affected": 14, "size": 96, "fraction": 0.146},
        "sections": [
            {
                "check_id": "devices_offline",
                "title": "Devices offline",
                "points": 24.5,
                "count": 14,
                "family": "fleet",
            }
        ],
        "contributions": [
            {
                "check_id": "devices_offline",
                "title": "Sonos Kitchen offline",
                "target": "dev-1",
                "severity": "warning",
                "points": 1.8,
                "family": "fleet",
            }
        ],
    },
}

# The roster is built by insights_roster (covered in test_insights_roster.py);
# these tests patch it out and only care about the keys the exporter reads.
_ROSTER = {
    "truncated": False,
    "integrations": [],
    "apps": [],
    "devices": [],
    "entities": [],
    "unavailable_total": 0,
    "disabled_total": 0,
}


class _FakeStore:
    def __init__(self, audit: dict | None = None) -> None:
        self._audit = audit

    async def next_export_sequence(self, epoch_seconds: int) -> int:
        return epoch_seconds

    async def get_active_signals(self) -> list:
        return []

    async def get_last_audit(self) -> dict | None:
        return self._audit


class _FakeInsights:
    async def async_get_insights(self) -> list:
        return []


@pytest.mark.asyncio
async def test_stop_waits_for_executor_write_to_finish(hass: HomeAssistant) -> None:
    """The atomic manifest write runs on an executor thread that can't be
    cancelled once started. async_stop must WAIT for that write to finish, not
    just cancel the awaiting task — otherwise the stale worker could land its
    lower sequence after the replacement exporter published a newer one."""
    exporter = InsightsExporter(hass, health_store=_FakeStore(), insights_engine=_FakeInsights())  # type: ignore[arg-type]
    # Host opt-in marker so _do_publish proceeds all the way to the write.
    exporter.base_dir.mkdir(parents=True, exist_ok=True)
    exporter.marker_path.write_text("")

    started = threading.Event()
    release = threading.Event()
    completed = threading.Event()

    def blocking_publish(*args: object, **kwargs: object) -> dict:
        started.set()
        release.wait(5)
        completed.set()
        return {"sequence": args[3]}  # seq is the 4th positional arg

    with (
        patch(
            "custom_components.selora_ai.insights_export._publish_blocking",
            blocking_publish,
        ),
        patch(
            "custom_components.selora_ai.insights_export.build_home_roster",
            return_value=_ROSTER,
        ),
    ):
        # Fire a publish and wait until the write is running on the worker thread.
        exporter._periodic_publish(None)
        await hass.async_add_executor_job(started.wait, 5)
        assert exporter._write_future is not None
        assert not exporter._write_future.done()

        # async_stop must block on the in-flight write, not return immediately.
        stop_task = asyncio.create_task(exporter.async_stop())
        await asyncio.sleep(0.05)
        assert not stop_task.done()  # still draining the executor write
        assert not completed.is_set()

        # Let the write finish; only then may async_stop complete.
        release.set()
        await asyncio.wait_for(stop_task, timeout=5)

    assert completed.is_set()  # the write ran to completion before unload returned
    assert exporter._write_future is None


# ── The health score travelling with the roster ────────────────────────


def test_health_block_shapes_a_scored_audit() -> None:
    health = _health_block(_AUDIT)

    assert health["score"] == 72
    assert health["band"] == "C"
    # The audit's own clock, not the publish time — the host ages the score by it.
    assert health["computed_at"] == "2026-07-20T10:00:00+00:00"
    assert health["device_penalty"] == 24.5
    assert health["other_penalty"] == 3.5
    assert health["fleet"] == {"affected": 14, "size": 96, "fraction": 0.146}
    assert [s["check_id"] for s in health["sections"]] == ["devices_offline"]


def test_health_block_drops_per_finding_contributions() -> None:
    """Per-finding rows are the panel's local drill-down and scale with the fleet;
    the host gets the bounded per-check roll-up instead."""
    assert "contributions" not in _health_block(_AUDIT)


def test_health_block_reports_unknown_when_no_audit_has_run() -> None:
    """An unscored home must export a null score, never a fabricated 100 — that
    would read as a clean bill of health for a home nobody has scored."""
    health = _health_block(None)

    assert health["score"] is None
    assert health["band"] == ""
    assert health["computed_at"] is None
    assert health["sections"] == []
    assert health["fleet"] == {"affected": 0, "size": 0, "fraction": 0.0}


def test_health_block_survives_an_audit_with_no_breakdown() -> None:
    """Records come off disk — an older one (or a run that errored before
    scoring) can carry a score with no breakdown, or no score at all."""
    partial = _health_block({"score": 88, "band": "B", "generated_at": "2026-07-20T10:00:00+00:00"})
    assert partial["score"] == 88
    assert partial["device_penalty"] == 0.0
    assert partial["sections"] == []

    unscored = _health_block({"status": "error", "score": None, "score_breakdown": None})
    assert unscored["score"] is None
    assert unscored["band"] == ""
    assert unscored["computed_at"] is None


def test_health_block_drops_a_band_with_no_score_behind_it() -> None:
    """An errored record can keep a stale band after losing its score — exporting
    that would hand the host a grade for a number it was told is unknown."""
    health = _health_block({"score": None, "band": "A"})

    assert health["score"] is None
    assert health["band"] == ""


async def _publish_capturing(hass: HomeAssistant, store: _FakeStore) -> dict:
    """Run a real _do_publish, capturing the envelope + summary handed to the
    (patched-out) atomic write."""
    exporter = InsightsExporter(hass, health_store=store, insights_engine=_FakeInsights())  # type: ignore[arg-type]
    exporter.base_dir.mkdir(parents=True, exist_ok=True)
    exporter.marker_path.write_text("")  # host opt-in
    captured: dict = {}

    def capture(*args: object, **kwargs: object) -> dict:
        # (base_dir, artifact_dir, manifest_path, seq, envelope, summary, ...)
        captured["envelope"] = args[4]
        captured["summary"] = args[5]
        return {"sequence": args[3]}

    with (
        patch("custom_components.selora_ai.insights_export._publish_blocking", capture),
        patch(
            "custom_components.selora_ai.insights_export.build_home_roster",
            return_value=_ROSTER,
        ),
    ):
        await exporter.async_publish()
    return captured


@pytest.mark.asyncio
async def test_publish_sends_the_health_score_with_the_roster(hass: HomeAssistant) -> None:
    captured = await _publish_capturing(hass, _FakeStore(_AUDIT))

    envelope = captured["envelope"]
    assert envelope["health"]["score"] == 72
    assert envelope["health"]["band"] == "C"
    assert "roster" in envelope  # score travels alongside the roster, same publish
    # Mirrored into the small uncompressed manifest so the host can poll the
    # score without copying and gunzipping the artifact.
    assert captured["summary"]["health_score"] == 72


@pytest.mark.asyncio
async def test_manifest_summary_omits_health_score_when_unscored(hass: HomeAssistant) -> None:
    """Absent (not null) in the all-integer summary — absence already reads as
    "unknown" to the host, and null would break its integer typing."""
    captured = await _publish_capturing(hass, _FakeStore(None))

    assert captured["envelope"]["health"]["score"] is None
    assert "health_score" not in captured["summary"]


@pytest.mark.asyncio
async def test_publish_still_exports_when_the_audit_read_fails(hass: HomeAssistant) -> None:
    """The score is best-effort: a failing store read must not cost the host its
    signals, insights, and roster."""

    class _BrokenStore(_FakeStore):
        async def get_last_audit(self) -> dict | None:
            raise OSError("store unreadable")

    captured = await _publish_capturing(hass, _BrokenStore())

    assert captured["envelope"]["health"]["score"] is None
    assert "roster" in captured["envelope"]
    # A best-effort miss is not a partial collection.
    assert captured["envelope"]["collection"]["status"] == "ok"


# ── The producer block must not read the manifest on the event loop ─────────


async def test_the_integration_version_comes_from_the_loader(hass) -> None:
    """`_do_publish` runs on the event loop, so opening manifest.json there
    stalls it and trips HA's blocking-call detector — which logged a traceback
    pointing at us on every scheduled export. The loader already has this
    manifest parsed, since the integration asking is the one that is loaded."""
    from custom_components.selora_ai.insights_export import _async_integration_version

    version = await _async_integration_version(hass)

    assert version != "unknown"
    # The real manifest value, not a placeholder.
    import json
    import pathlib

    manifest = json.loads(
        (pathlib.Path("custom_components/selora_ai") / "manifest.json").read_text()
    )
    assert version == manifest["version"]


def test_the_export_module_never_opens_the_manifest_itself() -> None:
    """A file read here is invisible to every test — the export succeeds, the
    version is right, and only a running Home Assistant complains. So the
    absence of the read is what gets asserted.

    `telemetry` reads it directly and is fine: it goes through an executor.
    """
    import pathlib

    source = pathlib.Path("custom_components/selora_ai/insights_export.py").read_text()
    # The QUOTED filename: a read has to name the file as a string, while the
    # comments that explain why it does not are prose.
    assert '"manifest.json"' not in source
    assert "'manifest.json'" not in source


# ── Battery forecast ─────────────────────────────────────────────────────────

_FORECAST = {
    "generated_at": "2026-10-09T06:00:00+00:00",
    "items": [
        {
            "entity_id": "sensor.front_door_battery",
            "device_id": "dev1",
            "level": 34,
            "drain_per_day": 0.21,
            "depleted_at": "2027-03-20T00:00:00+00:00",
            "depleted_range": {
                "earliest": "2027-02-01T00:00:00+00:00",
                "latest": "2027-06-01T00:00:00+00:00",
            },
            "confidence": "medium",
            "since": "2026-06-01T00:00:00+00:00",
            "points": 9,
        }
    ],
}


@pytest.mark.asyncio
async def test_publish_sends_the_battery_forecast_next_to_health(hass: HomeAssistant) -> None:
    with patch(
        "custom_components.selora_ai.insights_export.BatteryForecaster.async_get",
        return_value=_FORECAST,
    ):
        envelope = (await _publish_capturing(hass, _FakeStore(_AUDIT)))["envelope"]

    assert envelope["battery_forecast"] == _FORECAST
    keys = list(envelope)
    assert keys.index("battery_forecast") == keys.index("health") + 1
    assert envelope["schema_version"] == 2  # additive: no version bump


@pytest.mark.asyncio
async def test_an_unknown_battery_forecast_is_omitted_not_empty(hass: HomeAssistant) -> None:
    """An empty ``items`` means "nothing to replace"; a forecast that couldn't
    be computed must not claim that."""
    with patch(
        "custom_components.selora_ai.insights_export.BatteryForecaster.async_get",
        return_value=None,
    ):
        envelope = (await _publish_capturing(hass, _FakeStore(_AUDIT)))["envelope"]

    assert "battery_forecast" not in envelope


@pytest.mark.asyncio
async def test_a_truncated_roster_keeps_the_whole_battery_forecast(hass: HomeAssistant) -> None:
    with (
        patch(
            "custom_components.selora_ai.insights_export.BatteryForecaster.async_get",
            return_value=_FORECAST,
        ),
        patch.dict(_ROSTER, {"truncated": True}),
    ):
        envelope = (await _publish_capturing(hass, _FakeStore(_AUDIT)))["envelope"]

    assert envelope["collection"]["roster_truncated"] is True
    assert envelope["battery_forecast"] == _FORECAST


_CAMERA_REPORT = {
    "frigate_name": "front_door",
    "name": "Front Door",
    "device_id": "dev-front-door",
    "entity_id": "camera.front_door",
    "enabled": True,
    "detect": {"width": 3840, "height": 2160, "fps": 5},
    "streams": [
        {"roles": ["record"], "width": 3840, "height": 2160, "codec": "h265", "readable": True},
        {"roles": ["detect"], "width": 3840, "height": 2160, "codec": "h265", "readable": True},
    ],
    "streams_measured_at": "2026-11-18T06:00:00+00:00",
    "stats": {"camera_fps": 5.0, "skipped_fps": 0.0, "detect_cpu": 146.8},
    "issues": ["detect_above_720p", "detect_stream_heavy"],
}


@pytest.mark.asyncio
async def test_publish_sends_the_cameras_of_the_last_audit(hass: HomeAssistant) -> None:
    captured = await _publish_capturing(hass, _FakeStore({**_AUDIT, "cameras": [_CAMERA_REPORT]}))

    assert captured["envelope"]["cameras"] == [_CAMERA_REPORT]


@pytest.mark.asyncio
async def test_a_home_without_frigate_exports_no_cameras(hass: HomeAssistant) -> None:
    """Absent, not empty: an empty list would say Frigate has no cameras."""
    for audit in (_AUDIT, {**_AUDIT, "cameras": None}, None):
        captured = await _publish_capturing(hass, _FakeStore(audit))

        assert "cameras" not in captured["envelope"]


@pytest.mark.asyncio
async def test_publish_exports_the_redacted_system_log(hass: HomeAssistant) -> None:
    from homeassistant.components.system_log import DATA_SYSTEM_LOG  # noqa: PLC0415

    record = {
        "name": "homeassistant.components.lutron_caseta",
        "message": ["Connect call failed ('192.168.86.241', 8081)"],
        "level": "WARNING",
        "timestamp": 1_790_000_000.0,
        "exception": "",
        "count": 187,
        "first_occurred": 1_789_999_000.0,
    }
    hass.data[DATA_SYSTEM_LOG] = SimpleNamespace(records=SimpleNamespace(to_list=lambda: [record]))

    envelope = (await _publish_capturing(hass, _FakeStore(None)))["envelope"]

    (entry,) = envelope["system_log"]["entries"]
    assert entry["domain"] == "lutron_caseta"
    assert entry["count"] == 187
    assert entry["messages"][0]["template"] == "Connect call failed (<str>, <n>)"
    assert "192.168" not in json.dumps(envelope["system_log"])


@pytest.mark.asyncio
async def test_publish_omits_system_log_when_it_cannot_be_read(hass: HomeAssistant) -> None:
    """Absent means unknown; an empty list would claim nothing was logged."""
    from homeassistant.components.system_log import DATA_SYSTEM_LOG  # noqa: PLC0415

    hass.data.pop(DATA_SYSTEM_LOG, None)

    envelope = (await _publish_capturing(hass, _FakeStore(None)))["envelope"]

    assert "system_log" not in envelope
    assert "roster" in envelope


@pytest.mark.asyncio
async def test_publish_survives_a_failing_system_log(hass: HomeAssistant) -> None:
    with patch(
        "custom_components.selora_ai.insights_export.collect_system_log",
        side_effect=RuntimeError("boom"),
    ):
        envelope = (await _publish_capturing(hass, _FakeStore(None)))["envelope"]

    assert "system_log" not in envelope
    assert "roster" in envelope


@pytest.mark.asyncio
async def test_unreadable_repairs_are_left_out_not_emptied(hass: HomeAssistant) -> None:
    """An empty list would tell Connect no repairs are open; unknown is no key."""
    store = _FakeStore(None)
    exporter = InsightsExporter(hass, health_store=store, insights_engine=_FakeInsights())  # type: ignore[arg-type]
    exporter.base_dir.mkdir(parents=True, exist_ok=True)
    exporter.marker_path.write_text("")
    captured: dict = {}

    def capture(*args: object, **kwargs: object) -> dict:
        captured["envelope"] = args[4]
        return {"sequence": args[3]}

    with (
        patch("custom_components.selora_ai.insights_export._publish_blocking", capture),
        patch(
            "custom_components.selora_ai.insights_export.async_open_repairs",
            side_effect=RuntimeError("boom"),
        ),
    ):
        await exporter.async_publish()

    assert "repairs" not in captured["envelope"]["roster"]
    assert "integrations" in captured["envelope"]["roster"]
