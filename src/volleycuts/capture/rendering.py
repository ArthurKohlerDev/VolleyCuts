"""Persistent local clip extraction over reserved, validated capture segments."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from pathlib import Path

from volleycuts.capture.processes import ProcessError, ProcessTree, drain_stderr
from volleycuts.capture.runner import Toolchain
from volleycuts.clips.download import DownloadError, _validate_mp4_stream, checked_directory
from volleycuts.clips.download import managed_usage
from volleycuts.clips.winfiles import (
    ManagedOutput,
    ManagedRead,
    UnsafePathError,
    managed_capture_epoch,
    managed_directories,
    remove_temporary,
)
from volleycuts.storage.capture import CaptureStorageError
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.render_jobs import ACTIVE_STATES, RenderJobError, RenderJobRepository
from volleycuts.storage.local_clips import LocalStorageRepository, LocalStorageError
from volleycuts.clips.local_storage import (
    inspect_destination,
    local_directory,
    separate_from_buffer,
    volume_serial,
    MIN_OUTPUT,
)


class RenderError(Exception):
    """Sanitized local rendering failure."""

    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


class LocalClipService:
    QUEUE_WAIT_SECONDS = 90
    RENDER_TIMEOUT_SECONDS = 180
    MAX_OUTPUT_BYTES = 536870912

    def __init__(self, capture, clips: ClipRepository, data_dir: Path):
        self.capture, self.clips, self.data_dir = capture, clips, data_dir
        self.root = (data_dir / "clips").absolute()
        self.jobs = RenderJobRepository(clips.path, self.root)
        self.storage = LocalStorageRepository(clips.path)
        self.destination_lock = asyncio.Lock()
        self.last_storage_error = None
        self.recovery_at = 0.0
        self.worker: asyncio.Task | None = None
        self.lease_worker: asyncio.Task | None = None
        self.wake = asyncio.Event()
        self.current_id: str | None = None
        self._cancel_events: dict[str, asyncio.Event] = {}

    async def start(self):
        previous_jobs = await asyncio.to_thread(self.jobs.active)
        await asyncio.to_thread(self.jobs.recover)
        for job in previous_jobs:
            if job["state"] not in {"RENDERING", "VALIDATING"}:
                continue
            if job["state"] == "VALIDATING":
                await asyncio.to_thread(self._recover_validation, job)
            if job["reservation_token"]:
                await asyncio.to_thread(
                    self.capture.store.release_reservation, job["reservation_token"]
                )
        await asyncio.to_thread(self._recover_temporary_files)
        for job in await asyncio.to_thread(self.jobs.active):
            if job["state"] in {"REQUESTED", "WAITING_MEDIA", "RESERVED"}:
                token = job["reservation_token"]
                rows = (
                    await asyncio.to_thread(self.capture.store.reservation_segments, token)
                    if token
                    else []
                )
                if not rows or not await asyncio.to_thread(
                    self.capture.store.renew_reservation, token
                ):
                    await asyncio.to_thread(self.jobs.fail, job["id"], "media_unavailable")
                    if token:
                        await asyncio.to_thread(self.capture.store.release_reservation, token)
        self.worker = asyncio.create_task(self._run())
        self.lease_worker = asyncio.create_task(self._renew_queued_leases())

    async def _renew_queued_leases(self):
        while True:
            for job in await asyncio.to_thread(self.jobs.active):
                if job["state"] in {"REQUESTED", "WAITING_MEDIA", "RESERVED"}:
                    token = job["reservation_token"]
                    if not token or not await asyncio.to_thread(
                        self.capture.store.renew_reservation, token
                    ):
                        event = self._cancel_events.get(job["id"])
                        if event:
                            event.set()
                        await asyncio.to_thread(self.jobs.fail, job["id"], "reservation_lost")
            await asyncio.sleep(30)

    def _recover_validating_output(self, job: dict) -> bool:
        root = Path(job["storage_root"])
        observed_serial = volume_serial(root)
        if job.get("volume_serial") and observed_serial != job["volume_serial"]:
            raise LocalStorageError("local_storage_volume_changed")
        size = job.get("file_size")
        duration = job.get("rendered_duration")
        width, height = job.get("width"), job.get("height")
        if (
            not isinstance(size, int)
            or not 64 <= size <= self.MAX_OUTPUT_BYTES
            or not self._number(duration)
            or duration <= 0
            or not isinstance(width, int)
            or not isinstance(height, int)
            or width <= 0
            or height <= 0
        ):
            return False
        target = root / "originals" / f"{job['id']}.mp4"
        try:
            with managed_directories(root):
                opened = ManagedRead(target)
                try:
                    actual_size = os.fstat(opened.file.fileno()).st_size
                    if actual_size != size:
                        return False
                    _validate_mp4_stream(opened.file, actual_size)
                finally:
                    opened.close()
            return self.jobs.recover_ready(job["id"])
        except (DownloadError, OSError, UnsafePathError, TypeError, ValueError):
            return False

    def _recover_validation(self, job: dict) -> None:
        try:
            if not self._recover_validating_output(job):
                self.jobs.fail(job["id"], "interrupted_render")
                # Never delete an already published MP4 during startup recovery.
        except LocalStorageError as error:
            self.last_storage_error = str(error)
            # The HD may return: keep the validation record for later adoption.

    def _recover_temporary_files(self):
        jobs = self.jobs.list(5000)
        roots = {Path(job["storage_root"]) for job in jobs}
        for root in roots:
            try:
                if not root.exists():
                    continue
                expected = {
                    j["volume_serial"]
                    for j in jobs
                    if Path(j["storage_root"]) == root and j.get("volume_serial")
                }
                if expected and expected != {volume_serial(root)}:
                    continue
                with managed_directories(root):
                    for entry in (root / "temp").iterdir():
                        if re.fullmatch(r"[0-9a-f]{32}\.part", entry.name):
                            job = self.jobs.get(entry.stem)
                            if (
                                job
                                and Path(job["storage_root"]) == root
                                and job["state"] != "VALIDATING"
                            ):
                                remove_temporary(entry)
            except (OSError, UnsafePathError, LocalStorageError):
                self.last_storage_error = "local_storage_unavailable"

    def _destination(self, config: dict) -> tuple[Path, dict]:
        root = local_directory(config["directory"] or str(self.root))
        buffers = [self.data_dir.absolute() / "capture_buffer"]
        if self.capture and hasattr(self.capture, "store"):
            cfg = self.capture.store.config()
            if cfg.get("directory"):
                buffers.append(Path(cfg["directory"]))
            if hasattr(self.capture.store, "roots"):
                buffers += [Path(row["directory"]) for row in self.capture.store.roots()]
        separate_from_buffer(root.resolve(), [p.resolve() for p in buffers])
        return root, config

    def storage_status(self) -> dict:
        config = self.storage.config()
        root = Path(config["directory"] or str(self.root))
        result = {
            "directory": str(root),
            "mp4_directory": str(root / "originals"),
            "storage_limit": config["storage_limit"],
            "min_free_bytes": config["min_free_bytes"],
            "using_default": not bool(config["directory"]),
            "verified_at": config["verified_at"],
            "active_jobs": len(self.jobs.active()),
            "free_bytes": None,
            "used_bytes": None,
            "error": None,
            "last_error": self.last_storage_error,
        }
        try:
            root, _ = self._destination(config)
            info = inspect_destination(
                root,
                expected_serial=config["volume_serial"],
                limit=config["storage_limit"],
                minimum_free=config["min_free_bytes"],
            )
            result.update(free_bytes=info["free_bytes"], used_bytes=info["used_bytes"])
        except LocalStorageError as error:
            result["error"] = str(error)
            result.update(free_bytes=error.free_bytes, used_bytes=error.used_bytes)
        return result

    async def configure_storage(
        self, *, directory: str, storage_limit: int, min_free_bytes: int
    ) -> dict:
        async with self.destination_lock:
            if await asyncio.to_thread(self.jobs.active):
                raise LocalStorageError("local_storage_busy")
            config = {
                "directory": directory,
                "storage_limit": storage_limit,
                "min_free_bytes": min_free_bytes,
                "volume_serial": None,
            }
            root, _ = await asyncio.to_thread(self._destination, config)
            info = await asyncio.to_thread(
                inspect_destination,
                root,
                expected_serial=None,
                limit=storage_limit,
                minimum_free=min_free_bytes,
                write_probe=True,
            )
            await asyncio.to_thread(
                self.storage.save, str(root), storage_limit, min_free_bytes, info["volume_serial"]
            )
            self.last_storage_error = None
            return await asyncio.to_thread(self.storage_status)

    async def close(self):
        if self.lease_worker:
            self.lease_worker.cancel()
            await asyncio.gather(self.lease_worker, return_exceptions=True)
            self.lease_worker = None
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None
        for job in await asyncio.to_thread(self.jobs.active):
            if job["state"] != "VALIDATING":
                await asyncio.to_thread(self.jobs.fail, job["id"], "interrupted_render")
            if job["reservation_token"]:
                await asyncio.to_thread(
                    self.capture.store.release_reservation, job["reservation_token"]
                )

    @staticmethod
    def _number(value: float) -> bool:
        return isinstance(value, (int, float)) and math.isfinite(value)

    async def request_last(self, request_key: str, duration: float = 30) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", request_key):
            raise RenderError("invalid_request")
        if not self._number(duration) or not 5 <= duration <= 60:
            raise RenderError("invalid_duration")
        existing = await asyncio.to_thread(self.jobs.by_request_key, request_key)
        if existing:
            if existing["mode"] != "LAST_SECONDS" or not math.isclose(
                existing["end_pts"] - existing["start_pts"], duration, abs_tol=1e-6
            ):
                raise RenderError("idempotency_conflict")
            return existing
        rows = await asyncio.to_thread(self.capture.store.timeline_rows)
        if not rows:
            raise RenderError("media_unavailable")
        latest = rows[-1]
        group = latest["timeline_group"]
        if not group:
            raise RenderError("timeline_unresolved")
        end = latest["video_end"]
        start = end - float(duration)
        window = self._window(latest, start, end, None)
        return await self._enqueue(request_key, "LAST_SECONDS", window, partial=False)

    async def request_event(
        self,
        *,
        request_key: str,
        broadcaster_id: str,
        stream_id: str,
        epoch: str,
        timeline_group: str,
        event_pts: float,
        before_seconds: float,
        after_seconds: float,
    ) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", request_key):
            raise RenderError("invalid_request")
        if (
            not self._number(event_pts)
            or not self._number(before_seconds)
            or not self._number(after_seconds)
            or before_seconds < 0
            or after_seconds < 0
            or not 5 <= before_seconds + after_seconds <= 60
            or before_seconds == 0
            or after_seconds == 0
        ):
            raise RenderError("invalid_event_window")
        start, end = event_pts - before_seconds, event_pts + after_seconds
        window = self._window(
            dict(
                broadcaster_id=broadcaster_id,
                stream_id=stream_id,
                epoch=epoch,
                timeline_group=timeline_group,
            ),
            start,
            end,
            event_pts,
        )
        existing = await asyncio.to_thread(self.jobs.by_request_key, request_key)
        if existing:
            fields = (
                "mode",
                "broadcaster_id",
                "stream_id",
                "epoch",
                "timeline_group",
                "start_pts",
                "end_pts",
                "event_pts",
            )
            values = tuple(window[key] for key in fields[1:])
            if tuple(existing[key] for key in fields) != ("EVENT", *values):
                raise RenderError("idempotency_conflict")
            return existing
        rows = await asyncio.to_thread(self.capture.store.timeline_rows)
        if not any(
            (row["broadcaster_id"], row["stream_id"], row["epoch"], row["timeline_group"])
            == (broadcaster_id, stream_id, epoch, timeline_group)
            for row in rows
        ):
            raise RenderError("timeline_unavailable")
        return await self._enqueue(request_key, "EVENT", window, partial=True)

    @staticmethod
    def _window(identity: dict, start: float, end: float, event_pts: float | None) -> dict:
        return {
            "broadcaster_id": identity["broadcaster_id"],
            "stream_id": identity["stream_id"],
            "epoch": identity["epoch"],
            "timeline_group": identity["timeline_group"],
            "start_pts": start,
            "end_pts": end,
            "event_pts": event_pts,
        }

    async def _enqueue(self, request_key: str, mode: str, window: dict, *, partial: bool) -> dict:
        async with self.destination_lock:
            try:
                config = await asyncio.to_thread(self.storage.config)
                root, _ = await asyncio.to_thread(self._destination, config)
                info = await asyncio.to_thread(
                    inspect_destination,
                    root,
                    expected_serial=config["volume_serial"],
                    limit=config["storage_limit"],
                    minimum_free=config["min_free_bytes"],
                    write_probe=True,
                )
                return await self._enqueue_destination(
                    request_key,
                    mode,
                    window,
                    partial=partial,
                    destination={**config, "verified_serial": info["volume_serial"]},
                )
            except LocalStorageError as error:
                self.last_storage_error = str(error)
                raise RenderError(str(error)) from None

    async def _enqueue_destination(
        self, request_key: str, mode: str, window: dict, *, partial: bool, destination: dict
    ) -> dict:
        try:
            reservation = await asyncio.to_thread(
                self.capture.store.reserve_window,
                epoch=window["epoch"],
                start=window["start_pts"],
                end=window["end_pts"],
                allow_partial_end=partial,
            )
            first = reservation["segments"][0]
            if (first["broadcaster_id"], first["stream_id"], first["timeline_group"]) != (
                window["broadcaster_id"],
                window["stream_id"],
                window["timeline_group"],
            ):
                raise RenderError("timeline_identity_mismatch")
            available = reservation["segments"][-1]["video_end"]
            initial_state = "RESERVED" if available >= window["end_pts"] else "WAITING_MEDIA"
            record = await asyncio.to_thread(
                self.jobs.enqueue,
                request_key=request_key,
                mode=mode,
                window={
                    **window,
                    "segments": reservation["segments"],
                },
                reservation_token=reservation["token"],
                state=initial_state,
                destination=destination,
            )
            if record["reservation_token"] != reservation["token"]:
                await asyncio.to_thread(
                    self.capture.store.release_reservation, reservation["token"]
                )
            self.wake.set()
            return record
        except RenderJobError as exc:
            if "reservation" in locals():
                await asyncio.to_thread(
                    self.capture.store.release_reservation, reservation["token"]
                )
            raise RenderError(str(exc)) from None
        except RenderError:
            if "reservation" in locals():
                await asyncio.to_thread(
                    self.capture.store.release_reservation, reservation["token"]
                )
            raise
        except CaptureStorageError as exc:
            raise RenderError(str(exc)) from None

    async def get(self, job_id: str) -> dict | None:
        return await asyncio.to_thread(self.jobs.get, job_id)

    async def list(self) -> list[dict]:
        return await asyncio.to_thread(self.jobs.list)

    async def cancel(self, job_id: str) -> bool:
        job = await asyncio.to_thread(self.jobs.get, job_id)
        if not job or job["state"] not in ACTIVE_STATES:
            return False
        result = await asyncio.to_thread(self.jobs.cancel, job_id)
        if result:
            event = self._cancel_events.get(job_id)
            if event:
                event.set()
            if job["reservation_token"] and job_id != self.current_id:
                await asyncio.to_thread(
                    self.capture.store.release_reservation, job["reservation_token"]
                )
            self.wake.set()
        return result

    async def _run(self):
        while True:
            if time.monotonic() >= self.recovery_at:
                for pending in await asyncio.to_thread(self.jobs.active):
                    if pending["state"] == "VALIDATING":
                        await asyncio.to_thread(self._recover_validation, pending)
                self.recovery_at = time.monotonic() + 10
            job = await asyncio.to_thread(self.jobs.next)
            if not job:
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=0.5)
                except TimeoutError:
                    pass
                continue
            self.current_id = job["id"]
            event = self._cancel_events.setdefault(job["id"], asyncio.Event())
            try:
                await self._process(job, event)
            except asyncio.CancelledError:
                raise
            except RenderError as exc:
                if exc.category.startswith("local_storage_"):
                    self.last_storage_error = exc.category
                state = await asyncio.to_thread(self.jobs.get, job["id"])
                if state and state["cancel_requested"]:
                    await asyncio.to_thread(
                        self.jobs.update,
                        job["id"],
                        "CANCELLED",
                        expected=ACTIVE_STATES,
                        cancel_requested=1,
                    )
                else:
                    await asyncio.to_thread(self.jobs.fail, job["id"], exc.category)
            except (OSError, UnsafePathError, ProcessError):
                await asyncio.to_thread(self.jobs.fail, job["id"], "render_failed")
            except Exception:
                await asyncio.to_thread(self.jobs.fail, job["id"], "render_failed")
            finally:
                latest = await asyncio.to_thread(self.jobs.get, job["id"])
                token = latest.get("reservation_token") if latest else None
                if token:
                    await asyncio.to_thread(self.capture.store.release_reservation, token)
                self._cancel_events.pop(job["id"], None)
                self.current_id = None

    async def _process(self, job: dict, cancel_event: asyncio.Event):
        identifier, token = job["id"], job["reservation_token"]
        if not token:
            raise RenderError("reservation_lost")
        target_end = job["end_pts"]
        deadline = time.monotonic() + self.QUEUE_WAIT_SECONDS
        renewed = 0.0
        while True:
            if cancel_event.is_set():
                raise RenderError("cancelled")
            now = time.monotonic()
            if now - renewed > 30:
                if not await asyncio.to_thread(self.capture.store.renew_reservation, token):
                    raise RenderError("reservation_lost")
                renewed = now
            try:
                rows = await asyncio.to_thread(
                    self.capture.store.extend_reservation, token, end=target_end
                )
            except CaptureStorageError as exc:
                raise RenderError(str(exc)) from None
            if rows and rows[-1]["video_end"] >= target_end:
                break
            if now >= deadline:
                raise RenderError("post_event_timeout")
            await asyncio.sleep(0.5)
        state = await asyncio.to_thread(self.jobs.get, identifier)
        if not state or state["cancel_requested"]:
            raise RenderError("cancelled")
        transitioned = await asyncio.to_thread(
            self.jobs.update,
            identifier,
            "RENDERING",
            expected=("REQUESTED", "WAITING_MEDIA", "RESERVED"),
            segment_count=len(rows),
            actual_start=job["start_pts"],
            actual_end=target_end,
        )
        if not transitioned:
            raise RenderError("reservation_lost")
        started = time.monotonic()
        output = await self._render(job, rows, cancel_event, token, started)
        duration, size, width, height = output
        # READY guarantees that rendering no longer holds the circular buffer.
        await asyncio.to_thread(self.capture.store.release_reservation, token)
        # The renderer publishes only after FFprobe, structural, and decode validation.
        if not await asyncio.to_thread(
            self.jobs.finish,
            identifier,
            duration=duration,
            size=size,
            width=width,
            height=height,
            render_seconds=time.monotonic() - started,
        ):
            await asyncio.to_thread(self._remove_unregistered_output, job)
            raise RenderError("cancelled")

    def _remove_unregistered_output(self, job: dict):
        root = Path(job["storage_root"])
        try:
            if job.get("volume_serial") and volume_serial(root) != job["volume_serial"]:
                return
        except LocalStorageError:
            return
        target = root / "originals" / f"{job['id']}.mp4"
        if target.exists() and not target.is_symlink():
            try:
                with managed_directories(root):
                    opened = ManagedOutput(target)
                    try:
                        opened.remove()
                    finally:
                        opened.close()
            except (OSError, UnsafePathError):
                pass

    async def _render(
        self,
        job: dict,
        rows: list[dict],
        cancel_event: asyncio.Event,
        token: str,
        started: float,
    ) -> tuple[float, int, int, int]:
        if len(rows) > 40 or any(row["epoch"] != job["epoch"] for row in rows):
            raise RenderError("window_too_large")
        try:
            tools = self.capture.toolchain or Toolchain.discover()
        except Exception:
            raise RenderError("tools_missing") from None
        capture_root = Path(rows[0]["root_directory"])
        root = Path(job["storage_root"])
        if any(Path(row["root_directory"]) != capture_root for row in rows):
            raise RenderError("storage_root_mismatch")
        if not capture_root.is_absolute() or not root.is_absolute():
            raise RenderError("storage_unavailable")
        identifier = job["id"]
        temp = root / "temp" / f"{identifier}.part"
        target = root / "originals" / f"{identifier}.mp4"
        try:
            info = await asyncio.to_thread(
                inspect_destination,
                root,
                expected_serial=job.get("volume_serial"),
                limit=job["storage_limit"],
                minimum_free=job["min_free_bytes"],
            )
            checked_directory(capture_root)
            checked_directory(root)
            with (
                managed_directories(root),
                managed_capture_epoch(capture_root, job["epoch"], create=False),
            ):
                usage = managed_usage(root)
                output_limit = min(
                    self.MAX_OUTPUT_BYTES,
                    job["storage_limit"] - usage,
                    info["free_bytes"] - job["min_free_bytes"],
                )
                if output_limit < MIN_OUTPUT:
                    raise RenderError("insufficient_storage")
                if target.exists() or target.is_symlink() or temp.exists() or temp.is_symlink():
                    raise RenderError("output_exists")
                opened = []
                try:
                    inputs = []
                    for row in rows:
                        if not re.fullmatch(
                            r"[0-9a-f]{32}/segment-[0-9]{6}\.ts", row["relative_path"]
                        ):
                            raise RenderError("invalid_segment")
                        segment = capture_root / "originals" / Path(row["relative_path"])
                        handle = ManagedRead(segment)
                        if os.fstat(handle.file.fileno()).st_size != row["size"]:
                            handle.close()
                            raise RenderError("segment_changed")
                        opened.append(handle)
                        inputs.append(segment)
                    duration = job["end_pts"] - job["start_pts"]
                    offset = max(0.0, job["start_pts"] - rows[0]["video_start"])
                    graph = (
                        f"concat=n={len(rows)}:v=1:a=1[vcat][acat];"
                        f"[vcat]trim=start={offset:.6f}:duration={duration:.6f},"
                        "setpts=PTS-STARTPTS[vout];"
                        f"[acat]atrim=start={offset:.6f}:duration={duration:.6f},"
                        "asetpts=PTS-STARTPTS[aout]"
                    )
                    argv = [
                        str(tools.ffmpeg),
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-xerror",
                        "-nostdin",
                    ]
                    for source in inputs:
                        argv += ["-protocol_whitelist", "file,pipe", "-i", str(source)]
                    argv += [
                        "-filter_complex",
                        graph,
                        "-filter_complex_threads",
                        "1",
                        "-map",
                        "[vout]",
                        "-map",
                        "[aout]",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "ultrafast",
                        "-threads",
                        "2",
                        "-crf",
                        "20",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "128k",
                        "-t",
                        f"{duration:.6f}",
                        "-movflags",
                        "+faststart",
                        "-fs",
                        str(output_limit),
                        "-f",
                        "mp4",
                        "-n",
                        str(temp),
                    ]
                    tree = ProcessTree()
                    try:
                        await self._run_child(
                            tree, argv, cancel_event, token, timeout=self.RENDER_TIMEOUT_SECONDS
                        )
                        if not temp.is_file() or temp.is_symlink():
                            raise RenderError("render_failed")
                        size = temp.stat().st_size
                        if not 64 <= size <= output_limit:
                            raise RenderError("output_size_invalid")
                        metadata = await self._probe(tools, temp, tree, cancel_event, token)
                        try:
                            actual_duration = float(metadata["format"].get("duration"))
                        except (TypeError, ValueError):
                            raise RenderError("output_duration_unavailable")
                        if not math.isfinite(actual_duration):
                            raise RenderError("output_duration_unavailable")
                        if not duration - 0.25 <= actual_duration <= duration + 0.25:
                            raise RenderError("duration_mismatch")
                        videos = [s for s in metadata["streams"] if s.get("codec_type") == "video"]
                        audios = [s for s in metadata["streams"] if s.get("codec_type") == "audio"]
                        if (
                            len(videos) != 1
                            or len(audios) != 1
                            or videos[0].get("codec_name") != "h264"
                            or audios[0].get("codec_name") != "aac"
                        ):
                            raise RenderError("output_streams_invalid")
                        width, height = (
                            int(videos[0].get("width", 0)),
                            int(videos[0].get("height", 0)),
                        )
                        if width <= 0 or height <= 0:
                            raise RenderError("output_streams_invalid")
                        video_start = float(videos[0].get("start_time", 0))
                        audio_start = float(audios[0].get("start_time", 0))
                        video_duration = float(videos[0].get("duration", actual_duration))
                        audio_duration = float(audios[0].get("duration", actual_duration))
                        if (
                            not all(
                                math.isfinite(value)
                                for value in (
                                    video_start,
                                    audio_start,
                                    video_duration,
                                    audio_duration,
                                )
                            )
                            or abs(video_start - audio_start) > 0.25
                            or abs(video_duration - audio_duration) > 1.5
                        ):
                            raise RenderError("audio_video_sync_invalid")
                        opened_output = ManagedRead(temp)
                        try:
                            _validate_mp4_stream(opened_output.file, size)
                        finally:
                            opened_output.close()
                        await self._decode(tools, temp, tree, cancel_event, token)
                        if not await asyncio.to_thread(
                            self.jobs.begin_validation,
                            identifier,
                            duration=actual_duration,
                            size=size,
                            width=width,
                            height=height,
                            render_seconds=time.monotonic() - started,
                        ):
                            raise RenderError("cancelled")
                        publish_output = ManagedOutput(temp)
                        try:
                            publish_output.publish(target)
                        except BaseException:
                            publish_output.remove()
                            raise
                        finally:
                            publish_output.close()
                        return actual_duration, size, width, height
                    finally:
                        await tree.close()
                finally:
                    for handle in opened:
                        handle.close()
        except LocalStorageError as error:
            raise RenderError(str(error)) from None
        except RenderError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise
        except asyncio.CancelledError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise
        except UnsafePathError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise RenderError("managed_media_failed") from None
        except DownloadError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise RenderError("output_structure_invalid") from None
        except OSError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise RenderError("storage_io_failed") from None
        except ValueError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise RenderError("render_metadata_invalid") from None
        except ProcessError:
            if temp.exists() and not temp.is_symlink():
                try:
                    remove_temporary(temp)
                except UnsafePathError:
                    pass
            raise RenderError("process_supervision_failed") from None

    async def _guard(self, cancel_event, token, last_renewal):
        if cancel_event.is_set():
            raise RenderError("cancelled")
        now = time.monotonic()
        if now - last_renewal[0] >= 30:
            if not await asyncio.to_thread(self.capture.store.renew_reservation, token):
                raise RenderError("reservation_lost")
            last_renewal[0] = now

    async def _run_child(self, tree, argv, cancel_event, token, *, timeout):
        try:
            proc = await tree.spawn(
                *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL
            )
        except ProcessError:
            raise RenderError("process_start_failed") from None
        stderr = asyncio.create_task(drain_stderr(proc.stderr))
        start = time.monotonic()
        last_renewal = [start]
        try:
            while proc.returncode is None:
                await self._guard(cancel_event, token, last_renewal)
                if time.monotonic() - start > timeout:
                    raise RenderError("render_timeout")
                try:
                    await asyncio.wait_for(proc.wait(), timeout=0.25)
                except TimeoutError:
                    continue
            if proc.returncode != 0:
                raise RenderError("process_exit_failed")
        except BaseException:
            await tree.stop([proc])
            raise
        finally:
            if not stderr.done():
                stderr.cancel()
            await asyncio.gather(stderr, return_exceptions=True)
            tree.discard(proc)

    async def _probe(self, tools, path, tree, cancel_event, token):
        argv = [
            str(tools.ffprobe),
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ]
        proc = await tree.spawn(*argv, stdin=asyncio.subprocess.DEVNULL)
        stderr = asyncio.create_task(drain_stderr(proc.stderr))
        output = bytearray()
        start, last = time.monotonic(), [time.monotonic()]
        try:
            while True:
                await self._guard(cancel_event, token, last)
                if time.monotonic() - start > 10:
                    raise RenderError("validation_timeout")
                chunk = await asyncio.wait_for(proc.stdout.read(8192), timeout=1)
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > 256 * 1024:
                    raise RenderError("ffprobe_output_too_large")
            await asyncio.wait_for(proc.wait(), timeout=2)
            if proc.returncode != 0:
                raise RenderError("ffprobe_failed")
            value = json.loads(output)
            if not isinstance(value.get("streams"), list) or not isinstance(
                value.get("format"), dict
            ):
                raise RenderError("ffprobe_metadata_invalid")
            return value
        except RenderError:
            await tree.stop([proc])
            raise
        except (TimeoutError, ValueError, TypeError, json.JSONDecodeError):
            await tree.stop([proc])
            raise RenderError("ffprobe_metadata_invalid") from None
        except BaseException:
            await tree.stop([proc])
            raise
        finally:
            if not stderr.done():
                stderr.cancel()
            await asyncio.gather(stderr, return_exceptions=True)
            tree.discard(proc)

    async def _decode(self, tools, path, tree, cancel_event, token):
        argv = [
            str(tools.ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-nostdin",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        ]
        await self._run_child(tree, argv, cancel_event, token, timeout=30)
