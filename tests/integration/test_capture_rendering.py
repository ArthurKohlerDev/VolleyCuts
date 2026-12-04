"""Real local export tests using a synthetic timestamp-marked stream."""

import asyncio
import ctypes
import os
import subprocess
import time
import array
from dataclasses import dataclass
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from volleycuts.capture.rendering import LocalClipService
from volleycuts.capture.runner import Toolchain
from volleycuts.capture.service import CaptureService
from volleycuts.capture.sources import SyntheticSource
from volleycuts.clips.download import _validate_mp4_stream
from volleycuts.clips.winfiles import ManagedRead
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.web.clips import router_for_clips


@dataclass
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


def _sample_marker(ffmpeg: Path, path: Path, seek: float) -> tuple[int, int, int]:
    result = subprocess.run(
        [
            str(ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{seek:.3f}",
            "-i",
            str(path),
            "-an",
            "-frames:v",
            "1",
            "-vf",
            "crop=8:8:20:20",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert len(result.stdout) == 8 * 8 * 3
    channels = tuple(sum(result.stdout[offset::3]) // 64 for offset in range(3))
    return channels


def _sample_audio_level(ffmpeg: Path, path: Path, seek: float) -> float:
    result = subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-ss",
            f"{seek:.3f}",
            "-i",
            str(path),
            "-t",
            "0.15",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-f",
            "f32le",
            "pipe:1",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    values = array.array("f", result.stdout)
    assert values
    return (sum(value * value for value in values) / len(values)) ** 0.5


def _assert_av_marker(ffmpeg, path, marker):
    before, after = marker - 0.3, marker + 0.3
    red = _sample_marker(ffmpeg, path, before)
    blue = _sample_marker(ffmpeg, path, after)
    assert red[0] > 150 and red[2] < 120, red
    assert blue[2] > 150 and blue[0] < 120, blue
    assert _sample_audio_level(ffmpeg, path, before) < 0.01
    assert _sample_audio_level(ffmpeg, path, after) > 0.04


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR"), reason="FFmpeg test tools not configured"
)
def test_synthetic_capture_exports_last_seconds_and_event_cut(tmp_path, monkeypatch):
    async def exercise():
        from volleycuts.capture import rendering

        trees = []
        process_tree = rendering.ProcessTree

        class TrackingTree(process_tree):
            def __init__(self):
                super().__init__()
                trees.append(self)

        monkeypatch.setattr(rendering, "ProcessTree", TrackingTree)
        resource_metrics = {"cpu_seconds": 0.0, "peak_working_set_bytes": 0, "last_cpu": {}}
        database = initialize_database(tmp_path)
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        toolchain = Toolchain(
            streamlink_python="python",
            ffmpeg=(tools_dir / "ffmpeg.exe").resolve(),
            ffprobe=(tools_dir / "ffprobe.exe").resolve(),
        )
        capture = CaptureService(
            CaptureStore(database),
            OfflineMonitor(),
            tmp_path,
            environment="test",
            toolchain=toolchain,
        )
        capture.update_config(
            {
                "enabled": True,
                "consent": True,
                "auto_start": False,
                "quality": "720p",
                "buffer_seconds": 45,
                "max_bytes": 128 * 1024**2,
                "min_free_bytes": 0,
                "directory": "",
            }
        )
        repository = ClipRepository(database)
        local = LocalClipService(capture, repository, tmp_path)
        source = SyntheticSource(640, 360, 30, marker_change_pts=20.0)
        try:
            await local.start()
            await capture.start_synthetic(source=source)
            deadline = asyncio.get_running_loop().time() + 55
            while (
                capture.status()["continuous_seconds"] < 32
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.2)
            assert capture.status()["continuous_seconds"] >= 32
            initial_rows = await asyncio.to_thread(capture.store.timeline_rows)
            first_marker_pts = source.marker_change_pts + initial_rows[0]["video_start"]

            last = await local.request_last("synthetic-last-seconds", 30)
            assert last["state"] == "RESERVED"
            rendered_last = await _wait_ready(local, last["id"], trees, resource_metrics)
            last_clip = repository.get(last["id"])
            assert rendered_last["state"] == last_clip["state"] == "READY"
            assert last_clip["origin"] == "LOCAL_CAPTURE"
            assert 29.5 <= last_clip["actual_duration"] <= 30.5
            last_path = Path(last_clip["storage_root"]) / last_clip["relative_path"]
            _validate_file(last_path)
            assert repository.approval(last["id"], "APPROVED")
            colors = (
                _sample_marker(toolchain.ffmpeg, last_path, 0.5),
                _sample_marker(toolchain.ffmpeg, last_path, 29.0),
            )
            assert (colors[0][0] > 150 and colors[0][2] < 120) == (
                last["start_pts"] + 0.5 < first_marker_pts
            ), colors
            assert (colors[1][2] > 150 and colors[1][0] < 120) == (
                last["start_pts"] + 29.0 >= first_marker_pts
            ), colors
            _assert_av_marker(toolchain.ffmpeg, last_path, first_marker_pts - last["start_pts"])

            rows = await asyncio.to_thread(capture.store.timeline_rows)
            newest = rows[-1]
            event = await local.request_event(
                request_key="synthetic-event-cut",
                broadcaster_id=newest["broadcaster_id"],
                stream_id=newest["stream_id"],
                epoch=newest["epoch"],
                timeline_group=newest["timeline_group"],
                event_pts=newest["video_end"] - 0.5,
                before_seconds=25,
                after_seconds=5,
            )
            assert event["state"] == "WAITING_MEDIA"
            capture_count = capture.status()["segments"]
            started = time.perf_counter()
            rendered_event = await _wait_ready(
                local, event["id"], trees, resource_metrics, timeout=45
            )
            elapsed = time.perf_counter() - started
            event_clip = repository.get(event["id"])
            assert rendered_event["state"] == event_clip["state"] == "READY"
            assert 29.5 <= event_clip["actual_duration"] <= 30.5
            event_path = Path(event_clip["storage_root"]) / event_clip["relative_path"]
            _validate_file(event_path)
            _assert_av_marker(toolchain.ffmpeg, event_path, first_marker_pts - event["start_pts"])
            assert repository.approval(event["id"], "REJECTED")
            assert capture.state == "CAPTURING"
            assert capture.status()["segments"] >= capture_count
            assert capture.store.summary()["reserved_segments"] == 0
            assert [row["origin"] for row in repository.list()[:2]] == [
                "LOCAL_CAPTURE",
                "LOCAL_CAPTURE",
            ]
            media_app = FastAPI()
            media_app.include_router(router_for_clips(SimpleNamespace(repo=repository)))
            with TestClient(media_app) as client:
                served = client.get(f"/api/v1/clips/{last['id']}/media")
                assert served.status_code == 200
                assert len(served.content) == last_clip["file_size"]
                ranged = client.get(
                    f"/api/v1/clips/{last['id']}/media", headers={"Range": "bytes=0-63"}
                )
                assert ranged.status_code == 206 and len(ranged.content) == 64
                downloaded = client.get(f"/api/v1/clips/{event['id']}/media?download=true")
                assert downloaded.status_code == 200
                assert "attachment" in downloaded.headers["content-disposition"]
            print(
                "Synthetic clip export: "
                f"requested=30.00s/{event_clip['requested_duration']:.2f}s, "
                f"actual={last_clip['actual_duration']:.3f}s/{event_clip['actual_duration']:.3f}s, "
                f"event_render_wall={elapsed:.2f}s, "
                f"event_processing_seconds={rendered_event['render_seconds']:.3f}, "
                "av_marker_tolerance=0.3s, output_bytes="
                f"{last_clip['file_size'] + event_clip['file_size']}, "
                f"ffmpeg_cpu_seconds={resource_metrics['cpu_seconds']:.3f}, "
                f"peak_process_working_set_bytes={resource_metrics['peak_working_set_bytes']}, "
                f"capture_segments={capture.status()['segments']}, "
                f"managed_media_bytes={capture.status()['buffer_bytes'] + last_clip['file_size'] + event_clip['file_size']}"
            )
        finally:
            capture_runner = capture.runner
            await local.close()
            await capture.stop(manual=False)
            await capture.close()
            assert all(not tree.processes for tree in trees)
            if capture_runner and capture_runner.tree:
                assert all(p.returncode is not None for p in capture_runner.tree.processes)

    asyncio.run(exercise())


async def _wait_ready(
    service: LocalClipService,
    identifier: str,
    trees: list,
    metrics: dict,
    timeout: float = 45,
):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        job = await service.get(identifier)
        if job["state"] in {"READY", "FAILED", "CANCELLED"}:
            if job["state"] != "READY":
                print("synthetic render failure:", job["error_category"], flush=True)
            assert job["state"] == "READY", job
            return job
        _sample_render_processes(trees, metrics)
        await asyncio.sleep(0.05)
    pytest.fail("local render did not finish before the test timeout")


def _validate_file(path: Path):
    opened = ManagedRead(path)
    try:
        size = opened.file.seek(0, os.SEEK_END)
        _validate_mp4_stream(opened.file, size)
    finally:
        opened.close()


def _sample_render_processes(trees: list, metrics: dict):
    if os.name != "nt":
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class FileTime(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(ProcessMemoryCounters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    for tree in trees:
        if tree is None:  # A runner can exist briefly before its process tree is attached.
            continue
        for process in tree.processes:
            handle = kernel32.OpenProcess(0x0400 | 0x0010, False, process.pid)
            if not handle:
                continue
            try:
                created, exited, kernel, user = FileTime(), FileTime(), FileTime(), FileTime()
                if kernel32.GetProcessTimes(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel),
                    ctypes.byref(user),
                ):
                    cpu = (
                        (kernel.high << 32) + kernel.low + (user.high << 32) + user.low
                    ) / 10_000_000
                    previous = metrics["last_cpu"].get(process.pid, 0.0)
                    metrics["cpu_seconds"] += max(0.0, cpu - previous)
                    metrics["last_cpu"][process.pid] = cpu
                memory = ProcessMemoryCounters()
                memory.cb = ctypes.sizeof(memory)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb):
                    metrics["peak_working_set_bytes"] = max(
                        metrics["peak_working_set_bytes"], memory.PeakWorkingSetSize
                    )
            finally:
                kernel32.CloseHandle(handle)
