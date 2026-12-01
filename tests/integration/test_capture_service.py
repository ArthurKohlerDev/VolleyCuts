"""End-to-end test of the real VolleyCuts capture service with generated local media."""

import asyncio
import ctypes
import os
from pathlib import Path
from ctypes import wintypes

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
        assert summary["gaps"] == 0
        assert service.status()["continuous_seconds"] >= 2.5
        print(
            "Integrated synthetic capture: "
            f"segments={summary['segments']}, media_seconds={summary['seconds']:.2f}, "
            f"continuous_seconds={service.status()['continuous_seconds']:.2f}, "
            f"gaps={summary['gaps']}, bytes={summary['bytes']}"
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
        assert service.status()["state"] == "WAITING_STREAM", {
            "error": service.error,
            "runner_failure": runner.failure,
        }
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


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR") or os.name != "nt",
    reason="10-minute capture endurance requires local FFmpeg on Windows",
)
def test_service_endures_ten_minutes_with_circular_retention(tmp_path):
    async def exercise():
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        database = initialize_database(tmp_path)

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

        tools = Toolchain(
            streamlink_python="python",
            ffmpeg=(tools_dir / "ffmpeg.exe").resolve(),
            ffprobe=(tools_dir / "ffprobe.exe").resolve(),
        )
        service = CaptureService(
            CaptureStore(database),
            OfflineMonitor(),
            tmp_path,
            environment="test",
            toolchain=tools,
        )
        maximum_bytes = 512 * 1024**2
        service.update_config(
            {
                "enabled": True,
                "consent": True,
                "auto_start": False,
                "quality": "720p60",
                "buffer_seconds": 180,
                "max_bytes": maximum_bytes,
                "min_free_bytes": 0,
                "directory": "",
            }
        )
        root = tmp_path / "capture_buffer"
        samples = []
        peak_storage = 0
        previous_cpu = None
        previous_clock = None
        peak_cpu_percent = 0.0
        peak_working_set = 0

        class FileTime(ctypes.Structure):
            _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

        class MemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("page_faults", wintypes.DWORD),
                ("peak_working_set", ctypes.c_size_t),
                ("working_set", ctypes.c_size_t),
                ("peak_paged_pool", ctypes.c_size_t),
                ("paged_pool", ctypes.c_size_t),
                ("peak_nonpaged_pool", ctypes.c_size_t),
                ("nonpaged_pool", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t),
                ("peak_pagefile", ctypes.c_size_t),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(FileTime),
            ctypes.POINTER(FileTime),
            ctypes.POINTER(FileTime),
            ctypes.POINTER(FileTime),
        ]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(MemoryCounters),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

        def read_process_metrics(pid):
            handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
            if not handle:
                return None
            try:
                created, exited, kernel_time, user_time = (
                    FileTime(),
                    FileTime(),
                    FileTime(),
                    FileTime(),
                )
                counters = MemoryCounters()
                counters.cb = ctypes.sizeof(counters)
                if not kernel.GetProcessTimes(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel_time),
                    ctypes.byref(user_time),
                ) or not psapi.GetProcessMemoryInfo(
                    handle, ctypes.byref(counters), ctypes.sizeof(counters)
                ):
                    return None
                cpu_ticks = ((kernel_time.high << 32) | kernel_time.low) + (
                    (user_time.high << 32) | user_time.low
                )
                return cpu_ticks / 10_000_000, counters.peak_working_set
            finally:
                kernel.CloseHandle(handle)

        def physical_bytes():
            return sum(
                path.stat().st_size
                for path in root.glob("originals/*/segment-*.ts")
                if path.is_file() and not path.is_symlink()
            )

        runner = None
        started = asyncio.get_running_loop().time()
        capture_started = None
        try:
            await service.start_synthetic(source=SyntheticSource(1280, 720, 30))
            capture_started = asyncio.get_running_loop().time()
            runner = service.runner
            deadline = capture_started + 600
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(min(10, max(0, deadline - asyncio.get_running_loop().time())))
                now = asyncio.get_running_loop().time()
                summary = service.store.summary()
                on_disk = await asyncio.to_thread(physical_bytes)
                peak_storage = max(peak_storage, on_disk)
                if runner and runner.tree and runner.tree.processes:
                    measured = await asyncio.to_thread(
                        read_process_metrics, runner.tree.processes[0].pid
                    )
                    if measured:
                        cpu_seconds, working_set = measured
                        if previous_cpu is not None and previous_clock is not None:
                            peak_cpu_percent = max(
                                peak_cpu_percent,
                                100
                                * (cpu_seconds - previous_cpu)
                                / max(0.001, now - previous_clock),
                            )
                        previous_cpu, previous_clock = cpu_seconds, now
                        peak_working_set = max(peak_working_set, working_set)
                samples.append(
                    {
                        "elapsed_seconds": round(now - capture_started, 1),
                        "stored_seconds": round(summary["seconds"], 2),
                        "segments": summary["segments"],
                        "removed": summary["removed_segments"],
                        "physical_bytes": on_disk,
                    }
                )
        finally:
            await service.stop(manual=False)
        elapsed = asyncio.get_running_loop().time() - started
        capture_seconds = (
            asyncio.get_running_loop().time() - capture_started if capture_started else 0.0
        )
        summary = service.store.summary()
        status = service.status()
        remaining_processes = sum(
            1
            for process in (runner.tree.processes if runner and runner.tree else ())
            if process.returncode is None
        )
        report = {
            "elapsed_seconds": round(elapsed, 1),
            "capture_seconds": round(capture_seconds, 1),
            "produced_segments": summary["segments"] + summary["removed_segments"],
            "retained_segments": summary["segments"],
            "removed_segments": summary["removed_segments"],
            "peak_physical_bytes": peak_storage,
            "stored_seconds": round(summary["seconds"], 2),
            "continuous_seconds": round(status["continuous_seconds"], 2),
            "encoder_peak_cpu_percent": round(peak_cpu_percent, 1),
            "encoder_peak_working_set_mib": round(peak_working_set / 1024**2, 1),
            "gaps": summary["gaps"],
            "failure": runner.failure if runner else "runner_missing",
            "remaining_processes": remaining_processes,
            "samples": len(samples),
        }
        print(f"VolleyCuts 10-minute service capture: {report}")
        assert capture_seconds >= 600
        assert report["produced_segments"] >= 250
        assert report["removed_segments"] > 0
        assert report["peak_physical_bytes"] <= maximum_bytes + 32 * 1024**2
        assert 150 <= report["continuous_seconds"] <= 180
        assert report["encoder_peak_cpu_percent"] > 0
        assert report["encoder_peak_working_set_mib"] > 0
        assert report["failure"] is None
        assert report["remaining_processes"] == 0

    asyncio.run(exercise())
