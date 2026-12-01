"""A single bounded capture epoch backed by real Streamlink/FFmpeg processes."""

import asyncio
import csv
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from volleycuts.capture.probe import ProbeError, decode_segment, inspect_segment
from volleycuts.capture.processes import ProcessError, ProcessTree, drain_stderr, pump
from volleycuts.capture.sources import SyntheticSource
from volleycuts.clips.winfiles import (
    UnsafePathError,
    managed_capture_epoch,
    remove_empty_capture_epoch,
    remove_temporary,
)


class CaptureFailure(Exception):
    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


@dataclass(frozen=True)
class Toolchain:
    streamlink_python: str
    ffmpeg: Path
    ffprobe: Path

    @classmethod
    def discover(cls):
        ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise CaptureFailure("tools_missing")
        return cls(sys.executable, Path(ffmpeg).resolve(), Path(ffprobe).resolve())


class CaptureRunner:
    def __init__(
        self,
        *,
        root: Path,
        tools: Toolchain,
        source,
        quality: str,
        stream_id: str,
        broadcaster_id: str,
        epoch: str,
        sequence: int,
        on_segment,
        max_bytes: int,
        min_free_bytes: int,
        max_seconds: int = 180,
        startup_timeout: float = 30,
        no_media_timeout: float = 20,
    ):
        self.root, self.tools, self.source = root, tools, source
        self.quality, self.stream_id, self.broadcaster_id = quality, stream_id, broadcaster_id
        self.epoch, self.sequence, self.on_segment = epoch, sequence, on_segment
        self.max_bytes, self.min_free_bytes = max_bytes, min_free_bytes
        self.max_seconds = max_seconds
        self.startup_timeout, self.no_media_timeout = startup_timeout, no_media_timeout
        self.tree = None
        self.first_segment = asyncio.Event()
        self.stopped = asyncio.Event()
        self.failure = None
        self.last_media = time.monotonic()
        self.started_at = None
        self._observed = set()
        self._active_bytes = 0
        self._observed_duration = 0.0
        self._progress_task = None
        self._stderr_tasks = []
        self._pump_task = None
        self._watch_task = None
        self.index_path = None
        self._scanner_task = None

    def _available(self):
        usage = shutil.disk_usage(self.root)
        if usage.free < self.min_free_bytes:
            raise CaptureFailure("disk_reserve")

    def _ffmpeg_args(self, directory: Path):
        pattern = str(directory / "segment-%06d.ts")
        index = directory / "segments.csv"
        self.index_path = index
        args = [
            str(self.tools.ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-n",
            "-progress",
            "pipe:1",
        ]
        if isinstance(self.source, SyntheticSource):
            args += list(self.source.ffmpeg_inputs())
            args += [
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-g",
                "60",
                "-keyint_min",
                "60",
                "-sc_threshold",
                "0",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
            ]
        else:
            args += [
                "-f",
                "mpegts",
                "-i",
                "pipe:0",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-c",
                "copy",
            ]
        args += [
            "-f",
            "segment",
            "-segment_time",
            "2",
            "-segment_start_number",
            str(self.sequence),
            "-segment_format",
            "mpegts",
            "-segment_list_type",
            "csv",
            "-segment_list_size",
            "0",
            "-segment_list",
            str(index),
            pattern,
        ]
        return args

    async def _progress(self, reader):
        try:
            while line := await reader.readline():
                if line.startswith(b"out_time_") and line.partition(b"=")[2].strip() not in {
                    b"",
                    b"N/A",
                }:
                    self.last_media = time.monotonic()
        except (asyncio.CancelledError, OSError):
            raise

    async def run(self):
        """Run until stopped, a media/size limit is reached, or a child fails."""
        await asyncio.to_thread(self._available)
        try:
            with managed_capture_epoch(self.root, self.epoch) as directory:
                self.started_at = time.monotonic()
                try:
                    self.tree = ProcessTree()
                    synthetic = isinstance(self.source, SyntheticSource)
                    ffmpeg = await self.tree.spawn(
                        *self._ffmpeg_args(directory),
                        stdin=asyncio.subprocess.DEVNULL if synthetic else asyncio.subprocess.PIPE,
                    )
                    self._stderr_tasks.append(asyncio.create_task(drain_stderr(ffmpeg.stderr)))
                    self._progress_task = asyncio.create_task(self._progress(ffmpeg.stdout))
                    if not synthetic:
                        streamlink = await self.tree.spawn(
                            self.tools.streamlink_python,
                            "-m",
                            "streamlink",
                            "--no-config",
                            "--no-plugin-sideloading",
                            "--quiet",
                            "--stdout",
                            self.source.streamlink_url,
                            self.source.streamlink_quality(self.quality),
                        )
                        self._stderr_tasks.append(
                            asyncio.create_task(drain_stderr(streamlink.stderr))
                        )
                        self._pump_task = asyncio.create_task(
                            pump(streamlink.stdout, ffmpeg.stdin, self._mark_media)
                        )
                    self._watch_task = asyncio.create_task(self._watch(ffmpeg))
                    self._scanner_task = asyncio.create_task(self._scan(directory))
                    started = time.monotonic()
                    while not self.stopped.is_set() and not self.first_segment.is_set():
                        if time.monotonic() - started > self.startup_timeout:
                            self.failure = "startup_timeout"
                            self.stopped.set()
                            break
                        await asyncio.sleep(0.1)
                    await self._scanner_task
                finally:
                    if self.tree:
                        await asyncio.shield(self.tree.close())
                    await self._cancel_watchers()
                    if self._scanner_task and not self._scanner_task.done():
                        self._scanner_task.cancel()
                        await asyncio.gather(self._scanner_task, return_exceptions=True)
                    await asyncio.to_thread(self._cleanup_partial, directory)
        except asyncio.CancelledError:
            raise
        except CaptureFailure as exc:
            self.failure = exc.category
        except (OSError, ProcessError):
            self.failure = "process_failure"
        finally:
            self.stopped.set()
            try:
                await asyncio.to_thread(remove_empty_capture_epoch, self.root, self.epoch)
            except (OSError, UnsafePathError):
                self.failure = self.failure or "cleanup_failed"

    def _mark_media(self):
        self.last_media = time.monotonic()

    async def _watch(self, ffmpeg):
        while not self.stopped.is_set():
            if ffmpeg.returncode is not None:
                self.failure = "ffmpeg_exited"
                self.stopped.set()
                return
            if (
                self.tree
                and len(self.tree.processes) > 1
                and self.tree.processes[1].returncode is not None
            ):
                self.failure = "source_exited"
                self.stopped.set()
                return
            if time.monotonic() - self.last_media > self.no_media_timeout:
                self.failure = "media_timeout"
                self.stopped.set()
                return
            if self.started_at and time.monotonic() - self.started_at >= self.max_seconds:
                self.failure = "provisional_duration_limit"
                self.stopped.set()
                return
            try:
                await asyncio.to_thread(self._available)
            except (CaptureFailure, OSError) as exc:
                self.failure = exc.category if isinstance(exc, CaptureFailure) else "storage_error"
                self.stopped.set()
                return
            await asyncio.sleep(0.5)

    async def _scan(self, directory: Path):
        try:
            while not self.stopped.is_set():
                if self.index_path and await asyncio.to_thread(self.index_path.exists):
                    # FFmpeg appends a row only after it closes each segment.
                    raw = await asyncio.to_thread(self.index_path.read_bytes)
                    if len(raw) > 1024 * 1024:
                        raise CaptureFailure("segment_index_limit")
                    for line in raw.splitlines():
                        try:
                            row = next(csv.reader([line.decode("utf-8")]))
                            filename, start, end = row
                            if not filename or not filename.lower().endswith(".ts"):
                                continue
                            name = filename
                            if (
                                Path(name).name != name
                                or not name.startswith("segment-")
                                or len(name) != len("segment-000000.ts")
                            ):
                                continue
                            number = int(name[8:14])
                        except (ValueError, UnicodeError, csv.Error):
                            continue
                        if name in self._observed:
                            continue
                        if number < 0 or self.sequence + number >= 1_000_000:
                            raise CaptureFailure("segment_sequence_limit")
                        relative = f"{self.epoch}/{name}"
                        path = directory / name
                        safe_file, symlink, size = await asyncio.to_thread(
                            lambda: (path.is_file(), path.is_symlink(), path.stat().st_size)
                        )
                        if not safe_file or symlink:
                            raise CaptureFailure("invalid_segment_path")
                        self._active_bytes += size
                        if self._active_bytes > self.max_bytes:
                            raise CaptureFailure("provisional_size_limit")
                        try:
                            probe = await asyncio.to_thread(
                                inspect_segment, self.root, relative, self.tools.ffprobe
                            )
                            await asyncio.to_thread(
                                decode_segment, self.root, relative, self.tools.ffmpeg
                            )
                        except ProbeError:
                            # The segment is complete but malformed: do not publish its metadata.
                            try:
                                remove_temporary(path)
                            except OSError:
                                pass
                            raise CaptureFailure("invalid_segment") from None
                        duration = max(
                            probe.video_end - probe.video_start,
                            probe.audio_end - probe.audio_start,
                        )
                        if self._observed_duration + duration > self.max_seconds:
                            try:
                                remove_temporary(path)
                            except OSError:
                                pass
                            raise CaptureFailure("provisional_duration_limit")
                        await self.on_segment(
                            stream_id=self.stream_id,
                            broadcaster_id=self.broadcaster_id,
                            epoch=self.epoch,
                            sequence=self.sequence + number,
                            relative_path=relative,
                            size=probe.size,
                            video_codec=probe.video_codec,
                            audio_codec=probe.audio_codec,
                            video_start=probe.video_start,
                            video_end=probe.video_end,
                            audio_start=probe.audio_start,
                            audio_end=probe.audio_end,
                            duration=duration,
                            integrity="decoded",
                            utc_start=None,
                            monotonic_start=None,
                        )
                        self._observed_duration += duration
                        self._observed.add(name)
                        self.first_segment.set()

                def segment_entries():
                    return tuple(
                        entry
                        for entry in directory.iterdir()
                        if entry.name.startswith("segment-") and entry.suffix == ".ts"
                    )

                total = 0
                for entry in await asyncio.to_thread(segment_entries):
                    symlink, size = await asyncio.to_thread(
                        lambda: (entry.is_symlink(), entry.stat().st_size)
                    )
                    if symlink:
                        raise CaptureFailure("unsafe_segment")
                    total += size
                if total > self.max_bytes:
                    raise CaptureFailure("provisional_size_limit")
                if self.stopped.is_set():
                    break
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            raise
        except (OSError, CaptureFailure) as exc:
            self.failure = exc.category if isinstance(exc, CaptureFailure) else "storage_error"
            self.stopped.set()
        except Exception:
            self.failure = "segment_failure"
            self.stopped.set()

    async def _cancel_watchers(self):
        tasks = [self._progress_task, self._pump_task, self._watch_task, *self._stderr_tasks]
        for task in tasks:
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in tasks if task), return_exceptions=True)

    def _cleanup_partial(self, directory: Path):
        try:
            entries = tuple(directory.iterdir())
        except OSError:
            self.failure = self.failure or "cleanup_failed"
            return
        for entry in entries:
            if entry.name == "segments.csv" or (
                entry.name.startswith("segment-")
                and entry.suffix == ".ts"
                and entry.name not in self._observed
            ):
                try:
                    remove_temporary(entry)
                except OSError:
                    self.failure = self.failure or "cleanup_failed"
