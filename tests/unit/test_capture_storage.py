import sqlite3
import asyncio
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from volleycuts.capture.service import CaptureService, CaptureServiceError
from volleycuts.capture.timeline import TimelineError
from volleycuts.clips.winfiles import managed_capture_epoch, managed_directories, remove_temporary
from volleycuts.storage.capture import CaptureStorageError, CaptureStore
from volleycuts.storage.database import initialize_database
from volleycuts.storage.render_jobs import RenderJobRepository


def make_store(tmp_path):
    db = initialize_database(tmp_path)
    return CaptureStore(db), db


def add_segment(
    store,
    root,
    epoch,
    sequence,
    start,
    *,
    size=100,
    codec="h264/aac",
    stream_id="stream-1",
    broadcaster_id="broadcaster-1",
):
    relative = f"{epoch}/segment-{sequence:06d}.ts"
    directory = root / "originals" / epoch
    if not directory.exists():
        with managed_capture_epoch(root, epoch):
            pass
    (directory / f"segment-{sequence:06d}.ts").write_bytes(b"m" * size)
    result = store.record(
        stream_id=stream_id,
        broadcaster_id=broadcaster_id,
        epoch=epoch,
        sequence=sequence,
        relative_path=relative,
        size=size,
        video_codec=codec.split("/")[0],
        audio_codec=codec.split("/")[1],
        video_start=start,
        video_end=start + 2,
        audio_start=start,
        audio_end=start + 2,
        duration=2,
        integrity="decoded",
        utc_start=None,
        monotonic_start=None,
        root_path=str(root),
        width=1280,
        height=720,
        sample_rate=48000,
        channels=2,
    )
    return result


def remove_row(row):
    root = Path(row["root_directory"])
    epoch, filename = row["relative_path"].split("/", 1)
    with managed_capture_epoch(root, epoch, create=False) as directory:
        path = directory / filename
        if path.exists():
            remove_temporary(path)


def test_migrations_five_and_six_preserve_v4_rows_as_unresolved(tmp_path):
    database = tmp_path / "volleycuts.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript("""
            CREATE TABLE clips(id TEXT PRIMARY KEY, origin TEXT NOT NULL);
            CREATE TABLE capture_segments (
                id INTEGER PRIMARY KEY, stream_id TEXT NOT NULL, broadcaster_id TEXT NOT NULL,
                epoch TEXT NOT NULL, sequence INTEGER NOT NULL, relative_path TEXT NOT NULL UNIQUE,
                size INTEGER NOT NULL, video_codec TEXT NOT NULL, audio_codec TEXT NOT NULL,
                video_start REAL NOT NULL, video_end REAL NOT NULL, audio_start REAL NOT NULL,
                audio_end REAL NOT NULL, duration REAL NOT NULL, integrity TEXT NOT NULL,
                observed_at TEXT NOT NULL, utc_start TEXT, monotonic_start REAL,
                UNIQUE(epoch,sequence)
            );
            INSERT INTO capture_segments(stream_id,broadcaster_id,epoch,sequence,relative_path,
                size,video_codec,audio_codec,video_start,video_end,audio_start,audio_end,duration,
                integrity,observed_at) VALUES('stream','broadcaster','a',0,'a/segment-000000.ts',
                100,'h264','aac',0,2,0,2,2,'decoded','legacy');
            PRAGMA user_version=4;
        """)
    initialize_database(tmp_path)
    store = CaptureStore(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 12
        assert (
            connection.execute("SELECT storage_root_id FROM capture_segments").fetchone()[0] is None
        )
    assert store.summary()["segments"] == 1


@pytest.mark.parametrize(("max_seconds", "max_bytes"), [(4, 200), (20, 200)])
def test_circular_retention_removes_oldest_until_both_bounds_hold(tmp_path, max_seconds, max_bytes):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "b" * 32
    for number in range(3):
        add_segment(store, root, epoch, number, number * 2, size=100)

    result = store.retain(max_seconds=max_seconds, max_bytes=max_bytes, remove=remove_row)

    summary = store.summary()
    assert [row["sequence"] for row in result["removed"]] == [0]
    assert summary["segments"] == 2
    assert summary["seconds"] == 4
    assert summary["bytes"] == 200
    assert not (root / "originals" / epoch / "segment-000000.ts").exists()
    assert (root / "originals" / epoch / "segment-000001.ts").exists()
    assert summary["removed_segments"] == 1


def test_reservation_protects_files_and_retention_reports_backpressure(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "c" * 32
    add_segment(store, root, epoch, 0, 0)
    add_segment(store, root, epoch, 1, 2)
    lease = store.reserve_window(epoch=epoch, start=0.1, end=1.9)

    result = store.retain(max_seconds=1, max_bytes=1000, remove=remove_row)

    assert result["blocked"] is True
    assert (root / "originals" / epoch / "segment-000000.ts").exists()
    assert store.summary()["reserved_segments"] == 1
    assert store.release_reservation(lease["token"])
    result = store.retain(max_seconds=1, max_bytes=1000, remove=remove_row)
    assert result["blocked"] is False
    assert store.summary()["segments"] == 0


def test_partial_event_reservation_extends_and_releases_atomically(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "e" * 32
    for number in range(3):
        add_segment(store, root, epoch, number, number * 2)

    lease = store.reserve_window(epoch=epoch, start=0.5, end=7.5, allow_partial_end=True)
    assert [row["sequence"] for row in lease["segments"]] == [0, 1, 2]
    add_segment(store, root, epoch, 3, 6)
    rows = store.extend_reservation(lease["token"], end=7.5)
    assert [row["sequence"] for row in rows] == [0, 1, 2, 3]
    assert store.renew_reservation(lease["token"])
    assert store.summary()["reserved_segments"] == 4
    assert store.release_reservation(lease["token"])
    assert store.summary()["reserved_segments"] == 0


def test_reservation_capacity_is_serialized_and_limited(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "d" * 32
    add_segment(store, root, epoch, 0, 0)

    def reserve(_):
        return store.reserve_window(epoch=epoch, start=0.1, end=1.9)["token"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        leases = list(pool.map(reserve, range(8)))
    with pytest.raises(CaptureStorageError, match="reservation_capacity"):
        store.reserve_window(epoch=epoch, start=0.1, end=1.9)
    for token in leases:
        assert store.release_reservation(token)


def test_service_lease_integrates_persistent_reservation_with_timeline(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "3" * 32
    add_segment(store, root, epoch, 0, 0)
    service = CaptureService(store, object(), tmp_path, environment="test")

    async def exercise():
        lease = await service.reserve_window(epoch=epoch, start=0.1, end=1.9)
        assert lease["segments"][0]["root_directory"] == str(root.resolve())
        assert store.summary()["reserved_segments"] == 1
        assert await service.release_window(lease["token"])
        assert store.summary()["reserved_segments"] == 0

    asyncio.run(exercise())


def test_failed_in_memory_lease_releases_database_reservation(tmp_path, monkeypatch):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "8" * 32
    add_segment(store, root, epoch, 0, 0)
    service = CaptureService(store, object(), tmp_path, environment="test")
    service._load_timeline()

    def fail(*_args, **_kwargs):
        raise TimelineError("synthetic failure")

    monkeypatch.setattr(service.timeline, "reserve", fail)

    async def exercise():
        with pytest.raises(CaptureServiceError, match="window_unavailable"):
            await service.reserve_window(epoch=epoch, start=0.1, end=1.9)
        assert store.summary()["reserved_segments"] == 0

    asyncio.run(exercise())


def test_recovery_clears_reservations_from_exited_process(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "4" * 32
    add_segment(store, root, epoch, 0, 0)
    lease = store.reserve_window(epoch=epoch, start=0.1, end=1.9)
    with sqlite3.connect(store.database) as connection:
        connection.execute(
            "UPDATE capture_reservations SET owner_pid=2147483000 WHERE token=?",
            (lease["token"],),
        )
    assert store.recover_reservations() == 1
    assert store.summary()["reserved_segments"] == 0


def test_migration_six_adds_process_identity_without_losing_leases(tmp_path):
    database = tmp_path / "volleycuts.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript("""
            CREATE TABLE clips(id TEXT PRIMARY KEY, origin TEXT NOT NULL);
            CREATE TABLE capture_reservations (
                token TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, owner_pid INTEGER NOT NULL
            );
            INSERT INTO capture_reservations VALUES(
                'legacy-lease', 'created', 'expires', 12345
            );
            PRAGMA user_version=5;
        """)

    initialize_database(tmp_path)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 12
        columns = {row[1] for row in connection.execute("PRAGMA table_info(capture_reservations)")}
        assert {"owner_instance_id", "owner_process_started_at"} <= columns
        assert connection.execute(
            "SELECT token,owner_pid,owner_instance_id,owner_process_started_at "
            "FROM capture_reservations"
        ).fetchone() == ("legacy-lease", 12345, None, None)


def test_recovery_preserves_unknown_process_state_and_pid_reuse_is_detected(tmp_path, monkeypatch):
    import volleycuts.storage.capture as capture_storage

    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "f" * 32
    add_segment(store, root, epoch, 0, 0)
    lease = store.reserve_window(epoch=epoch, start=0.1, end=1.9)
    with sqlite3.connect(store.database) as connection:
        connection.execute(
            """UPDATE capture_reservations SET owner_pid=?,owner_instance_id=?,
            owner_process_started_at=? WHERE token=?""",
            (12345, "other-instance", "win:old-process", lease["token"]),
        )

    monkeypatch.setattr(capture_storage, "_process_status", lambda _pid: ("indeterminate", None))
    assert store.recover_reservations() == 0
    assert store.summary()["reserved_segments"] == 1

    monkeypatch.setattr(
        capture_storage,
        "_process_status",
        lambda _pid: ("active", "win:reused-pid"),
    )
    assert store.recover_reservations() == 1
    assert store.summary()["reserved_segments"] == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows process inspection contract")
def test_recovering_live_windows_owner_does_not_terminate_it(tmp_path):
    from volleycuts.storage.capture import _process_status

    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "9" * 32
    add_segment(store, root, epoch, 0, 0)
    lease = store.reserve_window(epoch=epoch, start=0.1, end=1.9)
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        state, started_at = _process_status(process.pid)
        assert state == "active" and started_at
        with sqlite3.connect(store.database) as connection:
            connection.execute(
                """UPDATE capture_reservations SET owner_pid=?,owner_instance_id=?,
                owner_process_started_at=? WHERE token=?""",
                (process.pid, "synthetic-child-instance", started_at, lease["token"]),
            )

        assert store.recover_reservations() == 0
        assert process.poll() is None
        assert store.summary()["reserved_segments"] == 1

        process.terminate()
        process.wait(timeout=5)
        assert store.recover_reservations() == 1
        assert store.summary()["reserved_segments"] == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


def test_unresolved_legacy_segment_is_never_assigned_to_current_root(tmp_path):
    store, database = make_store(tmp_path)
    root = tmp_path / "current"
    with managed_directories(root):
        pass
    add_segment(store, root, "e" * 32, 0, 0, size=300)
    # Simulate a legacy row that predates the root association.
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE capture_segments SET storage_root_id=NULL")
    result = store.retain(max_seconds=1, max_bytes=100, remove=remove_row)
    assert result["blocked"] is True
    assert store.summary()["segments"] == 1
    assert (root / "originals" / ("e" * 32) / "segment-000000.ts").exists()


def test_recovery_finishes_interrupted_deletion_across_original_root(tmp_path):
    store, database = make_store(tmp_path)
    old_root = tmp_path / "old-root"
    new_root = tmp_path / "new-root"
    with managed_directories(old_root), managed_directories(new_root):
        pass
    epoch = "f" * 32
    add_segment(store, old_root, epoch, 0, 0)
    row = store.claim_oldest_eligible()
    assert row["root_directory"] == str(old_root.resolve())
    # Simulate a crash after the media delete but before SQLite finalization.
    remove_row(row)

    service = CaptureService(store, object(), tmp_path, environment="test")
    service._recover_all_roots(new_root)

    assert store.summary()["segments"] == 0
    assert store.summary()["removed_segments"] == 1
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM capture_roots").fetchone()[0] == 1


def test_recovery_reconciles_registered_file_missing_from_known_root(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "5" * 32
    add_segment(store, root, epoch, 0, 0)
    with managed_capture_epoch(root, epoch, create=False) as directory:
        remove_temporary(directory / "segment-000000.ts")
    service = CaptureService(store, object(), tmp_path, environment="test")

    service._recover_all_roots(root)

    assert store.summary()["segments"] == 0
    assert store.summary()["removed_segments"] == 1


def test_recovery_does_not_treat_an_unavailable_root_as_deleted_media(tmp_path):
    store, _ = make_store(tmp_path)
    missing_root = tmp_path / "disconnected-drive" / "capture"
    with managed_directories(missing_root):
        pass
    add_segment(store, missing_root, "6" * 32, 0, 0)
    missing_root.rename(tmp_path / "offline-root-preserved")
    service = CaptureService(store, object(), tmp_path, environment="test")

    service._recover_all_roots(tmp_path / "new-root")

    assert store.summary()["segments"] == 1
    assert store.roots()[0]["directory"] == str(missing_root.resolve())


def test_timeline_classifies_gaps_codec_changes_and_pts_resets(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "1" * 32
    first = add_segment(store, root, epoch, 0, 0)
    gap = add_segment(store, root, epoch, 1, 4)
    changed = add_segment(store, root, epoch, 2, 6, codec="h265/aac")
    reset = add_segment(store, root, epoch, 3, 0)
    assert first["timeline_status"] == "CONTIGUOUS"
    assert gap["timeline_status"] == "GAP"
    assert changed["timeline_status"] == "FORMAT_CHANGE"
    assert reset["timeline_status"] == "PTS_RESET"
    assert store.summary()["gaps"] == 1
    assert store.summary()["format_changes"] == 1
    assert store.summary()["pts_resets"] == 1
    assert store.timeline_stats()["continuous_seconds"] <= 2


def test_timeline_classifies_overlap_and_identity_change(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    epoch = "7" * 32
    add_segment(store, root, epoch, 0, 0)
    overlap = add_segment(store, root, epoch, 1, 1.95)
    identity = add_segment(store, root, epoch, 2, 3.95, broadcaster_id="different-broadcaster")
    assert overlap["timeline_status"] == "OVERLAP"
    assert identity["timeline_status"] == "IDENTITY_CHANGE"
    assert store.summary()["overlaps"] == 1
    assert store.summary()["gaps"] == 1


def test_failed_physical_delete_keeps_database_record(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    with managed_directories(root):
        pass
    add_segment(store, root, "2" * 32, 0, 0)

    def fail(_row):
        raise OSError("synthetic failure")

    with pytest.raises(OSError, match="synthetic failure"):
        store.retain(max_seconds=1, max_bytes=1000, remove=fail)
    assert store.segments()[0]["retention_state"] == "ACTIVE"
    assert store.summary()["segments"] == 1


def test_queued_event_pins_new_media_before_retention_can_claim_it(tmp_path):
    store, database = make_store(tmp_path)
    root, epoch = tmp_path / "capture", "8" * 32
    with managed_directories(root):
        pass
    for sequence in range(7):
        add_segment(store, root, epoch, sequence, sequence * 2)
    reservation = store.reserve_window(epoch=epoch, start=0, end=20, allow_partial_end=True)
    # Arrival in the gap between initial lease creation and job insertion.
    add_segment(store, root, epoch, 7, 14)
    jobs = RenderJobRepository(database, tmp_path / "clips")
    jobs.enqueue(
        request_key="queued-event",
        mode="EVENT",
        state="WAITING_MEDIA",
        reservation_token=reservation["token"],
        window={
            "broadcaster_id": "broadcaster-1",
            "stream_id": "stream-1",
            "epoch": epoch,
            "timeline_group": epoch,
            "start_pts": 0.0,
            "end_pts": 20.0,
            "event_pts": 13.0,
            "segments": reservation["segments"],
        },
    )
    # No render consumer or polling task is running. Registration itself must
    # protect the arriving post-event row from the immediately following retention.
    assert store.summary()["reserved_segments"] == 8
    assert store.claim_oldest_eligible() is None
    add_segment(store, root, epoch, 8, 16)
    add_segment(store, root, epoch, 9, 18)
    assert store.summary()["reserved_segments"] == 10
    assert store.claim_oldest_eligible() is None
    # A later row outside the requested window remains eligible.
    outside = add_segment(store, root, epoch, 10, 20)
    assert store.claim_oldest_eligible()["id"] == outside["id"]


@pytest.mark.parametrize("start", [2.0, 2.000333, 2.000666])
def test_boundary_reservation_pins_both_sides_when_needed(tmp_path, start):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    epoch = "a" * 32
    add_segment(store, root, epoch, 0, 0)
    add_segment(store, root, epoch, 1, 2.000666)
    lease = store.reserve_window(epoch=epoch, start=start, end=3)
    sequences = [row["sequence"] for row in lease["segments"]]
    assert sequences == ([1] if start == 2.000666 else [0, 1])
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(
            store.retain, max_seconds=1, max_bytes=1000, remove=remove_row
        ).result()
    if start < 2.000666:
        assert result["blocked"] and store.summary()["segments"] == 2
    store.release_reservation(lease["token"])


def test_boundary_rejects_real_gap_outer_edge_and_epoch_change(tmp_path):
    store, _ = make_store(tmp_path)
    root = tmp_path / "capture"
    epoch = "a" * 32
    add_segment(store, root, epoch, 0, 0)
    add_segment(store, root, epoch, 1, 2.2)
    with pytest.raises(CaptureStorageError, match="window_crosses_discontinuity"):
        store.reserve_window(epoch=epoch, start=2.05, end=3)
    with pytest.raises(CaptureStorageError, match="window_unavailable"):
        store.reserve_window(epoch=epoch, start=-0.000333, end=1)
    other = "b" * 32
    add_segment(store, root, other, 0, 4.200666)
    with pytest.raises(CaptureStorageError, match="window_unavailable"):
        store.reserve_window(epoch=other, start=4.200333, end=5)


@pytest.mark.parametrize("duration", [5, 15, 30, 60])
def test_request_last_supported_durations_with_valid_media(tmp_path, duration):
    from types import SimpleNamespace
    from volleycuts.capture.rendering import LocalClipService
    from volleycuts.storage.clips import ClipRepository

    store, db = make_store(tmp_path)
    root = tmp_path / "capture"
    epoch = "c" * 32
    for number in range(31):
        add_segment(store, root, epoch, number, number * 2)
    service = LocalClipService(SimpleNamespace(store=store), ClipRepository(db), tmp_path)
    job = asyncio.run(service.request_last(f"duration-{duration}", duration))
    assert job["state"] == "RESERVED"
    assert job["end_pts"] - job["start_pts"] == duration
    assert store.release_reservation(job["reservation_token"])


def test_last_30_seconds_starts_inside_submillisecond_boundary(tmp_path):
    from types import SimpleNamespace
    from volleycuts.capture.rendering import LocalClipService
    from volleycuts.storage.clips import ClipRepository

    store, db = make_store(tmp_path)
    root = tmp_path / "capture"
    epoch = "d" * 32
    add_segment(store, root, epoch, 0, 0)
    add_segment(store, root, epoch, 1, 2.000666)
    for number in range(2, 16):
        add_segment(store, root, epoch, number, number * 2 + 0.000333)
    service = LocalClipService(SimpleNamespace(store=store), ClipRepository(db), tmp_path)
    job = asyncio.run(service.request_last("boundary-30", 30))
    assert job["state"] == "RESERVED"
    assert [row["sequence"] for row in store.reservation_segments(job["reservation_token"])][
        :2
    ] == [0, 1]
    assert store.release_reservation(job["reservation_token"])
