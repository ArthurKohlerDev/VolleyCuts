import asyncio
import time
from types import SimpleNamespace

import pytest

from volleycuts.capture.rendering import LocalClipService, RenderError
from volleycuts.clips.winfiles import managed_capture_epoch
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database


@pytest.mark.parametrize(
    "category",
    [
        "process_exit_failed",
        "output_structure_invalid",
        "insufficient_storage",
        "window_crosses_discontinuity",
        "reservation_lost",
    ],
)
def test_render_failures_release_lease_and_keep_worker_available(tmp_path, category):
    async def exercise():
        released = []
        row = {"video_end": 10.0}
        store = SimpleNamespace(
            release_reservation=lambda token: released.append(token),
            renew_reservation=lambda token: True,
            extend_reservation=lambda token, **kw: [row],
        )
        db = initialize_database(tmp_path)
        service = LocalClipService(SimpleNamespace(store=store), ClipRepository(db), tmp_path)
        await service.start()
        job = service.jobs.enqueue(
            request_key="test-failure",
            mode="LAST_SECONDS",
            state="RESERVED",
            reservation_token="test-lease",
            window={
                "broadcaster_id": "synthetic",
                "stream_id": "synthetic",
                "epoch": "a" * 32,
                "timeline_group": "g",
                "start_pts": 5.0,
                "end_pts": 10.0,
                "event_pts": None,
                "segments": [row],
            },
        )

        async def fail(*args):
            raise RenderError(category)

        service._render = fail
        service.wake.set()
        try:
            async with asyncio.timeout(5):
                while "test-lease" not in released:
                    await asyncio.sleep(0.01)
            assert service.jobs.get(job["id"])["error_category"] == category
            assert service.clips.get(job["id"])["state"] == "FAILED"
            assert not service.worker.done()
        finally:
            await service.close()

    asyncio.run(exercise())


def test_active_cancellation_keeps_lease_until_renderer_stops(tmp_path):
    async def exercise():
        released, entered, stopped = [], asyncio.Event(), asyncio.Event()
        row = {"video_end": 10.0}
        store = SimpleNamespace(
            release_reservation=lambda token: released.append(token),
            renew_reservation=lambda token: True,
            extend_reservation=lambda token, **kw: [row],
        )
        db = initialize_database(tmp_path)
        service = LocalClipService(SimpleNamespace(store=store), ClipRepository(db), tmp_path)
        await service.start()
        job = service.jobs.enqueue(
            request_key="test-cancel",
            mode="LAST_SECONDS",
            state="RESERVED",
            reservation_token="active-lease",
            window={
                "broadcaster_id": "synthetic",
                "stream_id": "synthetic",
                "epoch": "a" * 32,
                "timeline_group": "g",
                "start_pts": 5.0,
                "end_pts": 10.0,
                "event_pts": None,
                "segments": [row],
            },
        )

        async def render(job, rows, event, token, started):
            entered.set()
            await event.wait()
            assert released == []
            stopped.set()
            raise RenderError("cancelled")

        service._render = render
        service.wake.set()
        try:
            await asyncio.wait_for(entered.wait(), 5)
            assert await service.cancel(job["id"])
            await asyncio.wait_for(stopped.wait(), 5)
            async with asyncio.timeout(5):
                while "active-lease" not in released:
                    await asyncio.sleep(0.01)
            assert service.jobs.get(job["id"])["state"] == "CANCELLED"
        finally:
            await service.close()

    asyncio.run(exercise())


def test_identity_mismatch_releases_new_reservation(tmp_path):
    async def exercise():
        released = []
        store = SimpleNamespace(
            config=lambda: {"directory": ""},
            reserve_window=lambda **kw: {
                "token": "new-lease",
                "segments": [
                    {
                        "broadcaster_id": "other",
                        "stream_id": "s",
                        "timeline_group": "g",
                    }
                ],
            },
            release_reservation=lambda token: released.append(token),
        )
        db = initialize_database(tmp_path)
        service = LocalClipService(SimpleNamespace(store=store), ClipRepository(db), tmp_path)
        with pytest.raises(RenderError, match="timeline_identity_mismatch"):
            await service._enqueue(
                "identity-test",
                "EVENT",
                {
                    "broadcaster_id": "expected",
                    "stream_id": "s",
                    "timeline_group": "g",
                    "epoch": "a" * 32,
                    "start_pts": 0.0,
                    "end_pts": 5.0,
                },
                partial=True,
            )
        assert released == ["new-lease"]
        assert service.jobs.list() == []

    asyncio.run(exercise())


@pytest.mark.parametrize("failure", ["disk_full", "invalid_output", "ffmpeg_failed"])
def test_renderer_cleans_incomplete_outputs(tmp_path, monkeypatch, failure):
    async def exercise():
        from volleycuts.clips import local_storage

        db = initialize_database(tmp_path)
        capture = SimpleNamespace(toolchain=SimpleNamespace(ffmpeg="unused", ffprobe="unused"))
        service = LocalClipService(capture, ClipRepository(db), tmp_path)
        epoch = "e" * 32
        root = tmp_path / "capture"
        with managed_capture_epoch(root, epoch) as folder:
            (folder / "segment-000000.ts").write_bytes(b"synthetic-input")
        job = {
            "id": "f" * 32,
            "epoch": epoch,
            "start_pts": 0.0,
            "end_pts": 5.0,
            "storage_root": str(service.root),
            "storage_limit": 1024**3,
            "min_free_bytes": 0,
        }
        rows = [
            {
                "epoch": epoch,
                "root_directory": str(root),
                "relative_path": epoch + "/segment-000000.ts",
                "size": 15,
                "video_start": 0.0,
            }
        ]
        if failure == "disk_full":
            monkeypatch.setattr(
                local_storage.shutil,
                "disk_usage",
                lambda path: SimpleNamespace(free=0),
            )
            expected = "local_storage_low_space"
        else:

            async def run_child(*args, **kwargs):
                if failure == "ffmpeg_failed":
                    raise RenderError("process_exit_failed")
                (service.root / "temp" / (job["id"] + ".part")).write_bytes(b"invalid" * 20)

            async def probe(*args):
                return {
                    "format": {"duration": "5"},
                    "streams": [
                        {"codec_type": "video", "codec_name": "h264", "width": 640, "height": 360},
                        {"codec_type": "audio", "codec_name": "aac"},
                    ],
                }

            service._run_child = run_child
            service._probe = probe
            expected = (
                "process_exit_failed" if failure == "ffmpeg_failed" else "output_structure_invalid"
            )
        with pytest.raises(RenderError, match=expected):
            await service._render(job, rows, asyncio.Event(), "test-lease", time.monotonic())
        assert not (service.root / "temp").exists() or not list((service.root / "temp").iterdir())
        assert not (service.root / "originals").exists() or not list(
            (service.root / "originals").iterdir()
        )

    asyncio.run(exercise())
