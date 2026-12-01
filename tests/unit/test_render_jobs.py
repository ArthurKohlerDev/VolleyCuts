import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from volleycuts.capture.rendering import LocalClipService
from volleycuts.clips.winfiles import managed_directories
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.render_jobs import RenderJobError, RenderJobRepository


def test_local_render_jobs_are_idempotent_bounded_and_share_the_library(tmp_path):
    database = initialize_database(tmp_path)
    clips = ClipRepository(database)
    jobs = RenderJobRepository(database, tmp_path / "clips")
    window = {
        "broadcaster_id": "broadcaster-1",
        "stream_id": "stream-1",
        "epoch": "a" * 32,
        "timeline_group": "group-1",
        "start_pts": 10.0,
        "end_pts": 15.0,
        "event_pts": None,
        "segments": [{"id": 1}, {"id": 2}],
    }
    first = jobs.enqueue(
        request_key="test-request-1",
        mode="LAST_SECONDS",
        window=window,
        reservation_token="lease-token",
        state="RESERVED",
    )
    repeated = jobs.enqueue(
        request_key="test-request-1",
        mode="LAST_SECONDS",
        window=window,
        reservation_token="ignored-duplicate-lease",
        state="RESERVED",
    )

    assert first["id"] == repeated["id"]
    assert first["state"] == "RESERVED"
    assert clips.get(first["id"])["origin"] == "LOCAL_CAPTURE"
    assert clips.pending() is None
    assert jobs.list()[0]["reservation_token"] == "lease-token"
    with pytest.raises(RenderJobError, match="idempotency_conflict"):
        jobs.enqueue(
            request_key="test-request-1",
            mode="EVENT",
            window={**window, "event_pts": 12.0},
            reservation_token="another-lease",
            state="RESERVED",
        )

    for index in range(2, 6):
        jobs.enqueue(
            request_key=f"test-request-{index}",
            mode="LAST_SECONDS",
            window={**window, "start_pts": 10.0 + index, "end_pts": 15.0 + index},
            reservation_token=f"lease-{index}",
            state="RESERVED",
        )
    with pytest.raises(RenderJobError, match="queue_full"):
        jobs.enqueue(
            request_key="test-request-6",
            mode="LAST_SECONDS",
            window={**window, "start_pts": 20.0, "end_pts": 25.0},
            reservation_token="lease-6",
            state="RESERVED",
        )
    assert jobs.fail(first["id"], "test_failure")
    with ThreadPoolExecutor(max_workers=4) as pool:
        repeated = list(
            pool.map(
                lambda _: jobs.enqueue(
                    request_key="concurrent-key",
                    mode="LAST_SECONDS",
                    window=window,
                    reservation_token="concurrent-lease",
                    state="RESERVED",
                ),
                range(8),
            )
        )
    assert len({job["id"] for job in repeated}) == 1
    assert len(jobs.active()) == 5


def test_local_render_job_recovery_marks_unfinished_renderer_as_failed(tmp_path):
    database = initialize_database(tmp_path)
    jobs = RenderJobRepository(database, tmp_path / "clips")
    window = {
        "broadcaster_id": "broadcaster-1",
        "stream_id": "stream-1",
        "epoch": "b" * 32,
        "timeline_group": "group-1",
        "start_pts": 0.0,
        "end_pts": 5.0,
        "event_pts": None,
        "segments": [{"id": 1}],
    }
    job = jobs.enqueue(
        request_key="recover-me",
        mode="LAST_SECONDS",
        window=window,
        reservation_token="recovery-lease",
        state="RESERVED",
    )
    assert jobs.update(job["id"], "RENDERING", expected=("RESERVED",))

    assert jobs.recover() == [job["id"]]
    assert jobs.get(job["id"])["state"] == "FAILED"
    assert jobs.get(job["id"])["error_category"] == "interrupted_render"


@pytest.mark.skipif(os.name != "nt", reason="managed output recovery uses Windows handles")
def test_recovery_adopts_published_validating_output(tmp_path):
    database = initialize_database(tmp_path)
    clips = ClipRepository(database)
    jobs = RenderJobRepository(database, tmp_path / "clips")
    window = {
        "broadcaster_id": "broadcaster-1",
        "stream_id": "stream-1",
        "epoch": "c" * 32,
        "timeline_group": "group-1",
        "start_pts": 20.0,
        "end_pts": 25.0,
        "event_pts": None,
        "segments": [{"id": 1}],
    }
    job = jobs.enqueue(
        request_key="crash-after-publish",
        mode="LAST_SECONDS",
        window=window,
        reservation_token="recovery-lease",
        state="RESERVED",
    )
    assert jobs.update(job["id"], "RENDERING", expected=("RESERVED",))

    def box(name: bytes, content: bytes) -> bytes:
        return (len(content) + 8).to_bytes(4, "big") + name + content

    output = box(b"ftyp", b"f" * 16) + box(b"moov", b"m" * 8) + box(b"mdat", b"d" * 24)
    assert jobs.begin_validation(
        job["id"],
        duration=5.0,
        size=len(output),
        width=640,
        height=360,
        render_seconds=1.25,
    )
    assert jobs.recover() == []
    assert jobs.get(job["id"])["state"] == "VALIDATING"
    local = LocalClipService(None, clips, tmp_path)
    with managed_directories(local.root):
        (local.root / "originals" / f"{job['id']}.mp4").write_bytes(output)

    assert local._recover_validating_output(jobs.get(job["id"]))
    recovered = jobs.get(job["id"])
    clip = clips.get(job["id"])
    assert recovered["state"] == clip["state"] == "READY"
    assert clip["relative_path"] == f"originals/{job['id']}.mp4"
    assert clip["actual_duration"] == 5.0
    assert clip["width"] == 640
    assert clip["height"] == 360


@pytest.mark.skipif(os.name != "nt", reason="managed output recovery uses Windows handles")
def test_recovery_rejects_validating_job_without_published_output(tmp_path):
    database = initialize_database(tmp_path)
    clips = ClipRepository(database)
    jobs = RenderJobRepository(database, tmp_path / "clips")
    window = {
        "broadcaster_id": "broadcaster-1",
        "stream_id": "stream-1",
        "epoch": "d" * 32,
        "timeline_group": "group-1",
        "start_pts": 0.0,
        "end_pts": 5.0,
        "event_pts": None,
        "segments": [{"id": 1}],
    }
    job = jobs.enqueue(
        request_key="crash-before-publish",
        mode="LAST_SECONDS",
        window=window,
        reservation_token="missing-output-lease",
        state="RESERVED",
    )
    assert jobs.update(job["id"], "RENDERING", expected=("RESERVED",))
    assert jobs.begin_validation(
        job["id"],
        duration=5.0,
        size=80,
        width=640,
        height=360,
        render_seconds=1.25,
    )
    local = LocalClipService(None, clips, tmp_path)

    assert not local._recover_validating_output(jobs.get(job["id"]))
    assert jobs.fail(job["id"], "interrupted_render")
    assert jobs.get(job["id"])["state"] == "FAILED"


def test_migration_seven_preserves_official_clip_data(tmp_path):
    database = initialize_database(tmp_path)
    with sqlite3.connect(database) as db:
        db.execute("DROP TABLE local_render_jobs")
        db.execute("PRAGMA user_version=6")
        db.execute("""INSERT INTO clips(id,request_key,broadcaster_id,stream_id,title,
            requested_title,requested_duration,origin,requested_at,state,storage_root,
            storage_limit,approval,twitch_id,relative_path,file_size) VALUES(
            'existing','existing-key','b','s','existing title','existing title',30,'manual',
            '2026-12-01T00:00:00+00:00','READY','retained-root',5368709120,'APPROVED',
            'existing-official-id','originals/existing.mp4',1234)""")
    initialize_database(tmp_path)
    row = ClipRepository(database).get("existing")
    assert row["origin"] == "TWITCH_OFFICIAL"
    assert (row["title"], row["approval"], row["file_size"], row["twitch_id"]) == (
        "existing title",
        "APPROVED",
        1234,
        "existing-official-id",
    )
    assert row["relative_path"] == "originals/existing.mp4"


@pytest.mark.skipif(os.name != "nt", reason="managed cleanup uses Windows handles")
def test_local_recovery_preserves_official_download_temporary(tmp_path):
    database = initialize_database(tmp_path)
    clips = ClipRepository(database)
    local = LocalClipService(None, clips, tmp_path)
    job = local.jobs.enqueue(
        request_key="local-interrupted",
        mode="LAST_SECONDS",
        state="RENDERING",
        reservation_token="local-test-lease",
        window={
            "broadcaster_id": "b",
            "stream_id": "s",
            "epoch": "a" * 32,
            "timeline_group": "g",
            "start_pts": 0.0,
            "end_pts": 5.0,
            "event_pts": None,
            "segments": [{"id": 1}],
        },
    )
    official_id = "b" * 32
    with managed_directories(local.root):
        local_part = local.root / "temp" / (job["id"] + ".part")
        official_part = local.root / "temp" / (official_id + ".part")
        local_part.write_bytes(b"incomplete-local-output")
        official_part.write_bytes(b"official-download-in-progress")

    local._recover_temporary_files()

    assert not local_part.exists()
    assert official_part.read_bytes() == b"official-download-in-progress"
