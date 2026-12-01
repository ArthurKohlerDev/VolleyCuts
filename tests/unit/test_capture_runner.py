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
