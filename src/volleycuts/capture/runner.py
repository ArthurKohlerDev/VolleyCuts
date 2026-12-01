"""A continuous capture epoch with bounded, incremental segment validation."""

import asyncio
import inspect
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from volleycuts.capture.probe import (
    ProbeError,
    decode_segment_managed,
    inspect_segment_managed,
)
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
        import shutil as shutil_module

        ffmpeg, ffprobe = shutil_module.which("ffmpeg"), shutil_module.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise CaptureFailure("tools_missing")
        return cls(sys.executable, Path(ffmpeg).resolve(), Path(ffprobe).resolve())


class CaptureRunner:
    """Run one immutable epoch; discovery and validation memory remain bounded."""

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
        on_pressure=None,
    ):
        self.root, self.tools, self.source = root, tools, source
        self.quality, self.stream_id, self.broadcaster_id = quality, stream_id, broadcaster_id
        self.epoch, self.sequence, self.on_segment = epoch, sequence, on_segment
        self.max_bytes, self.min_free_bytes = max_bytes, min_free_bytes
        self.max_seconds = (
            max_seconds  # Retained for call compatibility; retention is non-stopping.
        )
        self.startup_timeout, self.no_media_timeout = startup_timeout, no_media_timeout
        self.on_pressure = on_pressure
        self.tree: ProcessTree | None = None
        self.first_segment = asyncio.Event()
        self.stopped = asyncio.Event()
        self.failure = None
        self.last_media = time.monotonic()
        self.started_at = None
        self._last_out_time_us = -1
        self._pending_bytes = 0
        self.pending_segments = 0
        self._persisted_sequence = sequence
        self._next_to_enqueue = sequence
        self._validation_queue: asyncio.Queue[tuple[int, Path] | None] = asyncio.Queue(maxsize=3)
        self._progress_task = None
        self._stderr_tasks = []
        self._pump_task = None
        self._watch_task = None
        self._scanner_task = None
        self._worker_task = None
        self._capture_processes = []
        self._directory: Path | None = None

    @property
    def validation_pending(self) -> int:
        return self._validation_queue._unfinished_tasks

    @property
    def pending_bytes(self) -> int:
        return self._pending_bytes

    def _available(self):
        if shutil.disk_usage(self.root).free < self.min_free_bytes:
            raise CaptureFailure("disk_reserve")

    def _ffmpeg_args(self, directory: Path):
        pattern = str(directory / "segment-%06d.ts")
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
            args += list(self.source.ffmpeg_inputs()) + [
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
            pattern,
        ]
        return args

    async def _progress(self, reader):
        try:
            while line := await reader.readline():
                if not line.startswith(b"out_time_us="):
                    continue
                try:
                    observed = int(line.partition(b"=")[2].strip())
                except ValueError:
                    continue
                if observed > self._last_out_time_us:
                    self._last_out_time_us = observed
                    self.last_media = time.monotonic()
        except (asyncio.CancelledError, OSError):
            raise

    async def _start_pipeline(self, directory: Path):
        self.tree = ProcessTree()
        synthetic = isinstance(self.source, SyntheticSource)
        ffmpeg = await self.tree.spawn(
            *self._ffmpeg_args(directory),
            stdin=asyncio.subprocess.DEVNULL if synthetic else asyncio.subprocess.PIPE,
        )
        self._capture_processes.append(ffmpeg)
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
            self._capture_processes.append(streamlink)
            self._stderr_tasks.append(asyncio.create_task(drain_stderr(streamlink.stderr)))
            self._pump_task = asyncio.create_task(
                pump(streamlink.stdout, ffmpeg.stdin, lambda: None)
            )
        self._watch_task = asyncio.create_task(self._watch(ffmpeg))
        self._scanner_task = asyncio.create_task(self._scan(directory))
        self._worker_task = asyncio.create_task(self._validate_queue())

    async def run(self):
        """Capture until stopped, then finalize the active segment and drain validation."""
        await asyncio.to_thread(self._available)
        try:
            with managed_capture_epoch(self.root, self.epoch) as directory:
                self._directory = directory
                self.started_at = time.monotonic()
                await self._start_pipeline(directory)
                startup = asyncio.create_task(self.first_segment.wait())
                stop = asyncio.create_task(self.stopped.wait())
                done, pending = await asyncio.wait(
                    (startup, stop),
                    timeout=self.startup_timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                if not done:
                    self.failure = self.failure or "startup_timeout"
                    self.stopped.set()
                if startup in done and startup.result() and not self.stopped.is_set():
                    await self.stopped.wait()
                self.stopped.set()
                await self._stop_pipeline()
                if self._scanner_task and not self._scanner_task.done():
                    self._scanner_task.cancel()
                    await asyncio.gather(self._scanner_task, return_exceptions=True)
                await self._enqueue_finalized(directory)
                await self._validation_queue.join()
                if self._worker_task:
                    await self._validation_queue.put(None)
                    await self._worker_task
                await self._cancel_watchers()
                if self.tree:
                    await asyncio.shield(self.tree.close())
                await asyncio.to_thread(self._cleanup_partial, directory)
        except asyncio.CancelledError:
            self.stopped.set()
            await self._stop_pipeline()
            if self._scanner_task and not self._scanner_task.done():
                self._scanner_task.cancel()
                await asyncio.gather(self._scanner_task, return_exceptions=True)
            if self._worker_task and not self._worker_task.done():
                self._worker_task.cancel()
                await asyncio.gather(self._worker_task, return_exceptions=True)
            await self._cancel_watchers()
            if self.tree:
                await asyncio.shield(self.tree.close())
            if self._directory:
                await asyncio.to_thread(self._cleanup_partial, self._directory)
            raise
        except CaptureFailure as exc:
            self.failure = exc.category
        except (OSError, ProcessError):
            self.failure = "process_failure"
        finally:
            self.stopped.set()
            if self.tree and not self.tree.closed:
                await self._stop_pipeline()
                for task in (self._scanner_task, self._worker_task):
                    if task and not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                await self._cancel_watchers()
                await asyncio.shield(self.tree.close())
                if self._directory:
                    await asyncio.to_thread(self._cleanup_partial, self._directory)
            try:
                await asyncio.to_thread(remove_empty_capture_epoch, self.root, self.epoch)
            except (OSError, UnsafePathError):
                self.failure = self.failure or "cleanup_failed"

    async def _stop_pipeline(self):
        if self._pump_task and not self._pump_task.done():
            self._pump_task.cancel()
            await asyncio.gather(self._pump_task, return_exceptions=True)
        if self.tree and self._capture_processes:
            await asyncio.shield(self.tree.stop(self._capture_processes))

    async def _watch(self, ffmpeg):
        while not self.stopped.is_set():
            if ffmpeg.returncode is not None:
                self.failure = self.failure or "ffmpeg_exited"
                self.stopped.set()
                return
            if (
                len(self._capture_processes) > 1
                and self._capture_processes[1].returncode is not None
            ):
                self.failure = self.failure or "source_exited"
                self.stopped.set()
                return
            if time.monotonic() - self.last_media > self.no_media_timeout:
                self.failure = self.failure or "media_timeout"
                self.stopped.set()
                return
            try:
                await asyncio.to_thread(self._available)
                if self.on_pressure and not await self.on_pressure(self._pending_bytes):
                    self.failure = self.failure or "reservation_backpressure"
                    self.stopped.set()
                    return
            except (CaptureFailure, OSError) as exc:
                self.failure = self.failure or (
                    exc.category if isinstance(exc, CaptureFailure) else "storage_error"
                )
                self.stopped.set()
                return
            await asyncio.sleep(0.5)

    @staticmethod
    def _sequence_from(path: Path) -> int | None:
        match = re.fullmatch(r"segment-([0-9]{6})\.ts", path.name)
        return int(match.group(1)) if match else None

    async def _update_pending_bytes(self, directory: Path):
        start = self._persisted_sequence

        def measure():
            total = 0
            for path in directory.iterdir():
                number = self._sequence_from(path)
                if number is not None and number >= start and not path.is_symlink():
                    total += path.stat().st_size
            count = sum(
                1
                for path in directory.iterdir()
                if (number := self._sequence_from(path)) is not None
                and number >= start
                and not path.is_symlink()
            )
            return total, count

        self._pending_bytes, self.pending_segments = await asyncio.to_thread(measure)

    async def _scan(self, directory: Path):
        try:
            while not self.stopped.is_set():
                while (directory / f"segment-{self._next_to_enqueue + 1:06d}.ts").exists():
                    path = directory / f"segment-{self._next_to_enqueue:06d}.ts"
                    if not path.is_file() or path.is_symlink():
                        raise CaptureFailure("invalid_segment_path")
                    await self._validation_queue.put((self._next_to_enqueue, path))
                    self._next_to_enqueue += 1
                await self._update_pending_bytes(directory)
                await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            raise
        except (OSError, CaptureFailure) as exc:
            self.failure = exc.category if isinstance(exc, CaptureFailure) else "storage_error"
            self.stopped.set()

    async def _enqueue_finalized(self, directory: Path):
        while (directory / f"segment-{self._next_to_enqueue + 1:06d}.ts").exists():
            path = directory / f"segment-{self._next_to_enqueue:06d}.ts"
            if not path.is_file() or path.is_symlink():
                raise CaptureFailure("invalid_segment_path")
            await self._validation_queue.put((self._next_to_enqueue, path))
            self._next_to_enqueue += 1

    async def _validate_queue(self):
        while True:
            item = await self._validation_queue.get()
            try:
                if item is None:
                    return
                sequence, path = item
                await self._validate_one(sequence, path)
            except asyncio.CancelledError:
                raise
            except (CaptureFailure, ProbeError, OSError, UnsafePathError) as exc:
                self.failure = self.failure or (
                    exc.category if isinstance(exc, CaptureFailure) else "invalid_segment"
                )
                self.stopped.set()
            except Exception:
                self.failure = self.failure or "segment_failure"
                self.stopped.set()
            finally:
                self._validation_queue.task_done()

    async def _validate_one(self, number: int, path: Path):
        if self.tree is None:
            raise CaptureFailure("process_failure")
        relative = f"{self.epoch}/{path.name}"
        try:
            probe = await inspect_segment_managed(
                self.root, relative, self.tools.ffprobe, self.tree
            )
            await decode_segment_managed(self.root, relative, self.tools.ffmpeg, self.tree)
        except ProbeError:
            try:
                await asyncio.to_thread(remove_temporary, path)
            except (OSError, UnsafePathError):
                pass
            raise CaptureFailure("invalid_segment") from None
        duration = max(probe.video_end - probe.video_start, probe.audio_end - probe.audio_start)
        result = self.on_segment(
            stream_id=self.stream_id,
            broadcaster_id=self.broadcaster_id,
            epoch=self.epoch,
            sequence=number,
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
            root_path=str(self.root),
            width=probe.width,
            height=probe.height,
            sample_rate=probe.sample_rate,
            channels=probe.channels,
        )
        if inspect.isawaitable(result):
            await result
        self._persisted_sequence = number + 1
        await self._update_pending_bytes(self._directory)
        self.first_segment.set()

    async def _cancel_watchers(self):
        tasks = [self._progress_task, self._pump_task, self._watch_task, *self._stderr_tasks]
        for task in tasks:
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in tasks if task), return_exceptions=True)

    def _cleanup_partial(self, directory: Path):
        try:
            with managed_capture_epoch(self.root, self.epoch, create=False) as managed:
                entries = tuple(managed.iterdir())
                for entry in entries:
                    number = self._sequence_from(entry)
                    if number is not None and number >= self._persisted_sequence:
                        remove_temporary(entry)
        except UnsafePathError:
            if not directory.exists():
                return
            self.failure = self.failure or "cleanup_failed"
        except OSError:
            self.failure = self.failure or "cleanup_failed"
