import asyncio
import time
from pathlib import Path

import pytest

from volleycuts.capture.runner import CaptureFailure, CaptureRunner, Toolchain
from volleycuts.capture.sources import SyntheticSource


def test_toolchain_discovery_fails_safely_when_tools_are_missing(monkeypatch):
    from volleycuts.capture import runner

    monkeypatch.setattr(runner.shutil, "which", lambda _name: None)
    with pytest.raises(CaptureFailure) as failure:
        Toolchain.discover()
    assert failure.value.category == "tools_missing"
    assert "not found" not in str(failure.value)


def test_runner_stops_when_media_activity_disappears(tmp_path):
    class RunningProcess:
        returncode = None

    async def exercise():
        runner = CaptureRunner(
            root=tmp_path,
            tools=Toolchain(
                "python", Path("ffmpeg.exe").absolute(), Path("ffprobe.exe").absolute()
            ),
            source=SyntheticSource(640, 360, 30),
            quality="720p60",
            stream_id="test-stream",
            broadcaster_id="test-broadcaster",
            epoch="b" * 32,
            sequence=0,
            on_segment=lambda **_values: None,
            max_bytes=8 * 1024 * 1024,
            min_free_bytes=0,
            no_media_timeout=0.01,
        )
        runner.last_media = time.monotonic() - 1
        await runner._watch(RunningProcess())
        assert runner.failure == "media_timeout"
        assert runner.stopped.is_set()

    asyncio.run(exercise())


def test_repeated_progress_without_media_timestamp_advance_trips_watchdog(tmp_path):
    class Reader:
        def __init__(self):
            self.lines = [b"out_time_us=5000000\n", b"out_time_us=5000000\n", b""]

        async def readline(self):
            return self.lines.pop(0)

    class RunningProcess:
        returncode = None

    async def exercise():
        capture = CaptureRunner(
            root=tmp_path,
            tools=Toolchain(
                "python", Path("ffmpeg.exe").absolute(), Path("ffprobe.exe").absolute()
            ),
            source=SyntheticSource(640, 360, 30),
            quality="720p60",
            stream_id="test-stream",
            broadcaster_id="test-broadcaster",
            epoch="a" * 32,
            sequence=0,
            on_segment=lambda **_values: None,
            max_bytes=8 * 1024 * 1024,
            min_free_bytes=0,
            no_media_timeout=0.01,
        )
        capture._last_out_time_us = 5_000_000
        capture.last_media = time.monotonic() - 1
        await capture._progress(Reader())
        await capture._watch(RunningProcess())
        assert capture.failure == "media_timeout"
        assert capture.stopped.is_set()

    asyncio.run(exercise())


def test_validation_queue_is_bounded_and_runner_has_no_growing_index(tmp_path):
    capture = CaptureRunner(
        root=tmp_path,
        tools=Toolchain("python", Path("ffmpeg.exe").absolute(), Path("ffprobe.exe").absolute()),
        source=SyntheticSource(640, 360, 30),
        quality="720p60",
        stream_id="test-stream",
        broadcaster_id="test-broadcaster",
        epoch="9" * 32,
        sequence=0,
        on_segment=lambda **_values: None,
        max_bytes=8 * 1024 * 1024,
        min_free_bytes=0,
    )
    assert capture._validation_queue.maxsize == 3
    assert not hasattr(capture, "_observed")
    assert not hasattr(capture, "index_path")
