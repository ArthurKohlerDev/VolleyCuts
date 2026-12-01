"""End-to-end test of the real VolleyCuts capture service with generated local media."""

import asyncio
import os
from pathlib import Path

import pytest

from volleycuts.capture.probe import decode_segment, inspect_segment
from volleycuts.capture.runner import CaptureRunner, Toolchain
from volleycuts.capture.service import CaptureService
from volleycuts.capture.sources import SyntheticSource
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.database import initialize_database
from volleycuts.clips.winfiles import managed_directories


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR"), reason="FFmpeg test tools not configured"
)
def test_service_captures_and_indexes_local_audio_video(tmp_path):
    async def exercise():
        database = initialize_database(tmp_path)
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])

        class OfflineMonitor:
            stream = None

            class Repo:
                @staticmethod
                def config():
                    return None

            repo = Repo()

            @staticmethod
            def status():
                return {"state": "DISABLED", "live_state": "OFFLINE"}

        service = CaptureService(
            CaptureStore(database),
            OfflineMonitor(),
            tmp_path,
            environment="test",
            toolchain=Toolchain(
                streamlink_python="python",
                ffmpeg=(tools_dir / "ffmpeg.exe").resolve(),
                ffprobe=(tools_dir / "ffprobe.exe").resolve(),
            ),
        )
        service.update_config(
            {
                "enabled": True,
                "consent": True,
                "auto_start": False,
                "quality": "720p60",
                "buffer_seconds": 15,
                "max_bytes": 8 * 1024 * 1024,
                "min_free_bytes": 0,
                "directory": "",
            }
        )
        runner = None
        try:
            await service.start_synthetic(source=SyntheticSource(640, 360, 30))
            runner = service.runner
            deadline = asyncio.get_running_loop().time() + 15
            while (
                service.store.summary()["segments"] < 2
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.1)
            assert service.store.summary()["segments"] >= 2
            assert service.status()["state"] == "CAPTURING"
        finally:
            if service.runner:
                runner = service.runner
            await service.stop(manual=False)

        assert runner is not None and runner.tree is not None
        assert not runner.tree.alive
        rows = service.segments()
        assert len(rows) >= 2
        summary = service.store.summary()
        assert summary["segments"] == len(rows)
        assert summary["bytes"] > 0 and summary["seconds"] > 2
        print(
            "Integrated synthetic capture: "
            f"segments={summary['segments']}, media_seconds={summary['seconds']:.2f}, "
            f"bytes={summary['bytes']}"
        )
        for row in rows:
            assert row["integrity"] == "decoded"
            assert row["video_codec"] == "h264" and row["audio_codec"] == "aac"
            assert 1.3 < row["duration"] < 3.5
            result = inspect_segment(
                tmp_path / "capture_buffer",
                row["relative_path"],
                (tools_dir / "ffprobe.exe").resolve(),
            )
            assert result.size == row["size"]
            decode_segment(
                tmp_path / "capture_buffer",
                row["relative_path"],
                (tools_dir / "ffmpeg.exe").resolve(),
            )
        db = initialize_database(tmp_path)
        assert db == database
        assert service.status()["buffer_bytes"] == summary["bytes"]
        assert service.status()["state"] == "WAITING_STREAM"
        assert (
            list((tmp_path / "capture_buffer" / "originals" / rows[0]["epoch"]).glob("*.csv")) == []
        )

    asyncio.run(exercise())


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR"), reason="FFmpeg test tools not configured"
)
def test_startup_timeout_reaps_processes_and_removes_unindexed_media(tmp_path):
    async def exercise():
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        root = tmp_path / "startup-timeout"
        with managed_directories(root):
            pass

        async def record(**_values):
            return None

        runner = CaptureRunner(
            root=root,
            tools=Toolchain(
                streamlink_python="python",
                ffmpeg=(tools_dir / "ffmpeg.exe").resolve(),
                ffprobe=(tools_dir / "ffprobe.exe").resolve(),
            ),
            source=SyntheticSource(640, 360, 30),
            quality="720p60",
            stream_id="test-stream",
            broadcaster_id="test-broadcaster",
            epoch="c" * 32,
            sequence=0,
            on_segment=record,
            max_bytes=8 * 1024 * 1024,
            min_free_bytes=0,
            startup_timeout=0.1,
            no_media_timeout=5,
        )
        await runner.run()
        assert runner.failure == "startup_timeout"
        assert runner.tree is not None and not runner.tree.alive
        assert not (root / "originals" / ("c" * 32)).exists()

    asyncio.run(exercise())
