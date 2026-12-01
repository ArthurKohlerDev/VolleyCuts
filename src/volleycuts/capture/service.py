"""Continuous capture lifecycle reconciled against the Twitch monitor."""

import asyncio
import re
import shutil
import time
from pathlib import Path
from uuid import uuid4

from volleycuts.core.events import (
    MonitoringInterrupted,
    MonitoringRecovered,
    MonitoringStarted,
    MonitoringStopped,
    StreamEnded,
    StreamMonitoringActivated,
    StreamStarted,
)
from volleycuts.capture.runner import CaptureFailure, CaptureRunner, Toolchain
from volleycuts.capture.sources import SyntheticSource, TwitchSource
from volleycuts.capture.timeline import Lease, Segment, Timeline, TimelineError
from volleycuts.clips.download import DownloadError, checked_directory
from volleycuts.clips.winfiles import (
    ManagedRead,
    UnsafePathError,
    managed_capture_epoch,
    managed_directories,
    remove_temporary,
)
from volleycuts.storage.capture import CaptureStorageError, CaptureStore


class CaptureServiceError(Exception):
    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


class CaptureService:
    def __init__(
        self,
        store: CaptureStore,
        monitor,
        data_dir: Path,
        *,
        environment: str,
        toolchain: Toolchain | None = None,
    ):
        self.store, self.monitor, self.data_dir = store, monitor, data_dir
        self.environment, self.toolchain = environment, toolchain
        self.state = "DISABLED"
        self.error = None
        self.effective_quality = None
        self.reconnections = 0
        self.current_key = None
        self.started_monotonic = None
        self.runner = None
        self.capture_task = None
        self.reconcile_task = None
        self.manual_stop_key = None
        self.failed_key = None
        self._control = asyncio.Lock()
        self._started = asyncio.Event()
        self._wake = asyncio.Event()
        self._epoch = None
        self._capture_started = None
        self.reconnect_base_seconds = 1.0
        self.reconnect_max_seconds = 30.0
        self.timeline = Timeline()
        self._timeline_leases: dict[str, Lease] = {}
        self._timeline_loaded = False
        self._timeline_guard = asyncio.Lock()
        self._retention_state = "WITHIN_LIMITS"

    async def start(self):
        # Tools are optional: their absence does not prevent application startup.
        cfg = await asyncio.to_thread(self.store.config)
        await asyncio.to_thread(self.store.recover_reservations)
        try:
            root = await asyncio.to_thread(self._root, cfg["directory"])
            await asyncio.to_thread(self._recover_all_roots, root)
        except (CaptureServiceError, OSError, UnsafePathError):
            self.state, self.error = "ERROR", "storage_recovery_failed"
        await asyncio.to_thread(self._load_timeline)
        self._timeline_loaded = True
        self.reconcile_task = asyncio.create_task(self._reconcile_loop())

    def _recover_orphans(self, root: Path):
        registered = self.store.segment_paths(root_path=str(root))
        registered.update(self.store.unresolved_segment_paths())
        with managed_directories(root):
            epochs = tuple((root / "originals").iterdir())
            for epoch_dir in epochs:
                epoch = epoch_dir.name
                if not re.fullmatch(r"[0-9a-f]{32}", epoch):
                    continue
                with managed_capture_epoch(root, epoch, create=False) as directory:
                    for entry in directory.iterdir():
                        relative = f"{epoch}/{entry.name}"
                        generated_segment = re.fullmatch(r"segment-[0-9]{6}\.ts", entry.name)
                        if entry.name == "segments.csv" or (
                            generated_segment and relative not in registered
                        ):
                            remove_temporary(entry)

    def _remove_claimed_segment(self, row: dict):
        root = Path(row["root_directory"])
        relative = row["relative_path"]
        match = re.fullmatch(r"([0-9a-f]{32})/(segment-[0-9]{6}\.ts)", relative)
        if not match:
            raise UnsafePathError("invalid managed segment")
        epoch, filename = match.groups()
        if not root.exists():
            raise UnsafePathError("recorded capture root is unavailable")
        epoch_path = root / "originals" / epoch
        if not epoch_path.exists():
            return
        try:
            with managed_capture_epoch(root, epoch, create=False) as directory:
                path = directory / filename
                if path.exists():
                    remove_temporary(path)
        except FileNotFoundError:
            pass

    def _recover_all_roots(self, current: Path):
        roots = {
            str(Path(row["directory"]).resolve()): Path(row["directory"])
            for row in self.store.roots()
        }
        roots[str(current.resolve())] = current
        for pending in self.store.pending_deletions():
            try:
                self._remove_claimed_segment(pending)
            except (OSError, UnsafePathError):
                self.store.restore_active(pending["id"])
                continue
            self.store.finalize_removal(pending["id"])
        for root in roots.values():
            # A removed drive is unavailable, not evidence that its registered files vanished.
            if not root.exists():
                continue
            self._reconcile_registered_root(root)
            self._recover_orphans(root)

    def _reconcile_registered_root(self, root: Path):
        with managed_directories(root):
            rows = self.store.registered_segments_for_root(str(root))
            for row in rows:
                match = re.fullmatch(r"([0-9a-f]{32})/(segment-[0-9]{6}\.ts)", row["relative_path"])
                if not match:
                    continue
                epoch, filename = match.groups()
                epoch_path = root / "originals" / epoch
                path = epoch_path / filename
                if not epoch_path.exists() or not path.exists():
                    if self.store.claim_for_recovery(row["id"]):
                        self.store.finalize_removal(row["id"])
                    continue
                try:
                    with managed_capture_epoch(root, epoch, create=False) as directory:
                        opened = ManagedRead(directory / filename)
                        try:
                            size = opened.file.seek(0, 2)
                        finally:
                            opened.close()
                except (OSError, UnsafePathError):
                    raise
                if size != row["size"] and self.store.claim_for_recovery(row["id"]):
                    try:
                        self._remove_claimed_segment(row)
                    except (OSError, UnsafePathError):
                        self.store.restore_active(row["id"])
                        raise
                    self.store.finalize_removal(row["id"])

    def _load_timeline(self):
        self.timeline = Timeline()
        for row in self.store.timeline_rows():
            try:
                self.timeline.append(self._timeline_segment(row))
            except TimelineError:
                # Stored group boundaries isolate resets; malformed legacy rows remain indexed
                # in SQLite but are unavailable for reservations.
                continue
        self._timeline_loaded = True

    @staticmethod
    def _timeline_segment(row: dict) -> Segment:
        return Segment(
            stream_id=row["stream_id"],
            broadcaster_id=row["broadcaster_id"],
            epoch=row["epoch"],
            sequence=row["sequence"],
            start_pts=row["video_start"],
            end_pts=row["video_end"],
            relative_path=row["relative_path"],
            size=row["size"],
            codec_signature=f"{row['video_codec']}/{row['audio_codec']}",
            timeline_group=row.get("timeline_group"),
        )

    async def close(self):
        if self.reconcile_task:
            self.reconcile_task.cancel()
            await asyncio.gather(self.reconcile_task, return_exceptions=True)
            self.reconcile_task = None
        await self.stop(manual=False)
        for token in tuple(self._timeline_leases):
            await self.release_window(token)

    def config(self):
        value = self.store.config()
        value.pop("directory", None)
        for key in ("enabled", "consent", "auto_start"):
            value[key] = bool(value[key])
        return value

    def _root(self, raw: str) -> Path:
        candidate = Path(raw) if raw else self.data_dir.absolute() / "capture_buffer"
        try:
            root = checked_directory(candidate)
            if not root.is_absolute() or not root.drive or root.drive.startswith("\\"):
                raise DownloadError("invalid_directory")
            with managed_directories(root):
                pass
            return root
        except (OSError, DownloadError, UnsafePathError):
            raise CaptureServiceError("invalid_directory") from None

    def update_config(self, values: dict):
        if values["enabled"] and not values["consent"]:
            raise CaptureServiceError("consent_required")
        if values["quality"] not in {"720p60", "720p", "480p"}:
            raise CaptureServiceError("invalid_quality")
        if not 15 <= values["buffer_seconds"] <= 1800:
            raise CaptureServiceError("invalid_duration_limit")
        if not 8 * 1024 * 1024 <= values["max_bytes"] <= 8 * 1024**3:
            raise CaptureServiceError("invalid_size_limit")
        if not 0 <= values["min_free_bytes"] <= 64 * 1024**3:
            raise CaptureServiceError("invalid_free_space_limit")
        root = self._root(values["directory"])
        self.store.update(**{**values, "directory": str(root) if values["directory"] else ""})
        if not values["enabled"] or not values["consent"]:
            if not self.capture_task or self.capture_task.done():
                self.state = "DISABLED"
        return self.config()

    def _monitor_snapshot(self):
        status = self.monitor.status()
        config = self.monitor.repo.config()
        stream = self.monitor.stream
        if not config or not stream:
            return status, config, None
        return status, config, stream

    async def _reconcile_loop(self):
        while True:
            try:
                await self._reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.state, self.error = "ERROR", "reconcile_failed"
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1)
                self._wake.clear()
            except TimeoutError:
                pass

    def on_monitor_event(self, event):
        """Wake state reconciliation for lifecycle events, with polling as fallback."""
        if isinstance(
            event,
            (
                StreamStarted,
                StreamMonitoringActivated,
                StreamEnded,
                MonitoringStarted,
                MonitoringStopped,
                MonitoringInterrupted,
                MonitoringRecovered,
            ),
        ):
            self._wake.set()

    async def _reconcile_once(self):
        cfg = await asyncio.to_thread(self.store.config)
        status, config, stream = await asyncio.to_thread(self._monitor_snapshot)
        monitor_state = status.get("state")
        if not cfg["enabled"] or not cfg["consent"]:
            if self.capture_task and not self.capture_task.done():
                await self.stop(manual=False)
            self.state = "DISABLED"
            return
        if monitor_state in {"DISABLED", "AUTH_REQUIRED", "ERROR"}:
            if self.capture_task and not self.capture_task.done():
                await self.stop(manual=False)
            else:
                self.state = "WAITING_STREAM"
            return
        if status.get("live_state") == "OFFLINE":
            await self.stop(manual=False)
            self.manual_stop_key = None
            self.state = "WAITING_STREAM" if cfg["enabled"] else "DISABLED"
            return
        if (
            self.capture_task
            and not self.capture_task.done()
            and self.current_key
            and self.current_key[0] != "synthetic"
            and status.get("live_state") == "LIVE"
        ):
            confirmed_key = (
                (config["broadcaster_id"], stream["id"])
                if config and stream and stream.get("user_id") == config.get("broadcaster_id")
                else None
            )
            if confirmed_key != self.current_key:
                await self.stop(manual=False)
        if (
            cfg["enabled"]
            and cfg["consent"]
            and cfg["auto_start"]
            and status.get("live_state") == "LIVE"
            and config
            and stream
            and config["broadcaster_id"] == stream.get("user_id")
        ):
            key = (config["broadcaster_id"], stream["id"])
            if (
                self.manual_stop_key != key
                and self.failed_key != key
                and (not self.capture_task or self.capture_task.done() or self.current_key != key)
            ):
                await self._start(TwitchSource(key[0], key[1], config["login"]), key)
        elif self.state == "DISABLED":
            self.state = "WAITING_STREAM"

    async def start_manual(self):
        cfg = await asyncio.to_thread(self.store.config)
        if not cfg["enabled"] or not cfg["consent"]:
            raise CaptureServiceError("consent_required")
        status, config, stream = await asyncio.to_thread(self._monitor_snapshot)
        if (
            status.get("state") in {"DISABLED", "AUTH_REQUIRED", "ERROR"}
            or status.get("live_state") != "LIVE"
            or not config
            or not stream
            or config["broadcaster_id"] != stream.get("user_id")
        ):
            raise CaptureServiceError("live_unconfirmed")
        key = (config["broadcaster_id"], stream["id"])
        self.manual_stop_key = None
        self.failed_key = None
        await self._start(TwitchSource(key[0], key[1], config["login"]), key)

    async def start_synthetic(self, *, source: SyntheticSource | None = None):
        if self.environment not in {"test", "development"}:
            raise CaptureServiceError("synthetic_source_disabled")
        cfg = await asyncio.to_thread(self.store.config)
        if not cfg["enabled"] or not cfg["consent"]:
            raise CaptureServiceError("consent_required")
        source = source or SyntheticSource()
        key = ("synthetic", uuid4().hex)
        self.manual_stop_key = None
        self.failed_key = None
        await self._start(source, key)

    async def _start(self, source, key):
        async with self._control:
            if self.capture_task and not self.capture_task.done():
                if self.current_key == key:
                    return
                self.state = "STOPPING"
                if self.runner:
                    self.runner.stopped.set()
                    try:
                        await asyncio.wait_for(asyncio.shield(self.capture_task), timeout=30)
                    except TimeoutError:
                        self.capture_task.cancel()
                        await asyncio.gather(self.capture_task, return_exceptions=True)
                else:
                    self.capture_task.cancel()
                    await asyncio.gather(self.capture_task, return_exceptions=True)
            cfg = await asyncio.to_thread(self.store.config)
            if not cfg["enabled"] or not cfg["consent"]:
                raise CaptureServiceError("consent_required")
            try:
                self.toolchain = self.toolchain or await asyncio.to_thread(Toolchain.discover)
            except CaptureFailure as exc:
                self.state, self.error = "ERROR", exc.category
                raise CaptureServiceError(exc.category) from None
            self.current_key = key
            self._started = asyncio.Event()
            self._capture_started = asyncio.get_running_loop().create_future()
            self.state, self.error = "STARTING", None
            self.failed_key = None
            self.capture_task = asyncio.create_task(self._session(source, key))
        try:
            await asyncio.wait_for(self._started.wait(), timeout=40)
        except TimeoutError:
            await self.stop(manual=False)
            raise CaptureServiceError("startup_timeout") from None
        if self.state != "CAPTURING":
            raise CaptureServiceError(self.error or "startup_failed")

    async def _record_segment(self, **values):
        recorded = await asyncio.to_thread(self.store.record, **values)
        if recorded["inserted"]:
            row = {
                **values,
                "timeline_group": recorded["timeline_group"],
            }
            try:
                self.timeline.append(self._timeline_segment(row))
            except TimelineError:
                # Storage classification is authoritative; rebuild after this item.
                await asyncio.to_thread(self._load_timeline)
        cfg = await asyncio.to_thread(self.store.config)
        try:
            retention = await asyncio.to_thread(
                self.store.retain,
                max_seconds=cfg["buffer_seconds"],
                max_bytes=cfg["max_bytes"],
                remove=self._remove_claimed_segment,
            )
            self._retention_state = "BACKPRESSURE" if retention["blocked"] else "WITHIN_LIMITS"
            for removed in retention["removed"]:
                try:
                    self.timeline.evict(
                        Segment(
                            removed["stream_id"],
                            removed["broadcaster_id"],
                            removed["epoch"],
                            removed["sequence"],
                            removed["video_start"],
                            removed["video_end"],
                            removed["relative_path"],
                            removed["size"],
                            f"{removed['video_codec']}/{removed['audio_codec']}",
                            removed.get("timeline_group"),
                        )
                    )
                except TimelineError:
                    await asyncio.to_thread(self._load_timeline)
        except (OSError, UnsafePathError, CaptureStorageError):
            self._retention_state = "ERROR"
            self.error = "retention_failed"
        self._started.set()
        self._capture_started.set_result(
            True
        ) if self._capture_started and not self._capture_started.done() else None
        if self.state not in {"STOPPING", "ERROR", "DISABLED"}:
            self.state = "CAPTURING"
            if self._retention_state == "BACKPRESSURE":
                self.error = "retention_backpressure"
            elif self._retention_state != "ERROR":
                self.error = None

    async def _pressure(self, pending_bytes: int) -> bool:
        cfg = await asyncio.to_thread(self.store.config)
        try:
            retained = await asyncio.to_thread(
                self.store.retain,
                max_seconds=cfg["buffer_seconds"],
                max_bytes=cfg["max_bytes"],
                remove=self._remove_claimed_segment,
            )
        except (OSError, UnsafePathError, CaptureStorageError):
            self._retention_state = "ERROR"
            self.error = "retention_failed"
            return False
        summary = await asyncio.to_thread(self.store.summary)
        if not retained["blocked"]:
            self._retention_state = "WITHIN_LIMITS"
            if self.error in {"retention_backpressure", "retention_failed"}:
                self.error = None
            return True
        byte_margin = max(4 * 1024**2, min(32 * 1024**2, int(cfg["max_bytes"] * 0.1)))
        second_margin = max(4, int(cfg["buffer_seconds"] * 0.1))
        pending_segments = self.runner.pending_segments if self.runner else 0
        hard_bytes = summary["bytes"] + pending_bytes > cfg["max_bytes"] + byte_margin
        hard_duration = (
            summary["seconds"] + pending_segments * 2 > cfg["buffer_seconds"] + second_margin
        )
        self._retention_state = "BACKPRESSURE"
        self.error = "retention_backpressure"
        return not (hard_bytes or hard_duration)

    async def _session(self, source, key):
        delay = 1
        sequence = 0
        while True:
            epoch = uuid4().hex
            self._epoch = epoch
            cfg = await asyncio.to_thread(self.store.config)
            try:
                root = await asyncio.to_thread(self._root, cfg["directory"])
                await asyncio.to_thread(self._recover_all_roots, root)
            except (CaptureServiceError, OSError, UnsafePathError):
                self.state, self.error = "ERROR", "storage_recovery_failed"
                self.failed_key = key
                self._started.set()
                return
            self.state = "STARTING" if sequence == 0 else "RECONNECTING"
            runner = CaptureRunner(
                root=root,
                tools=self.toolchain,
                source=source,
                quality=cfg["quality"],
                stream_id=key[1],
                broadcaster_id=key[0],
                epoch=epoch,
                sequence=sequence,
                on_segment=self._record_segment,
                max_bytes=cfg["max_bytes"],
                min_free_bytes=cfg["min_free_bytes"],
                max_seconds=cfg["buffer_seconds"],
                on_pressure=self._pressure,
            )
            self.runner = runner
            self.started_monotonic = time.monotonic()
            try:
                await runner.run()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.state, self.error = "ERROR", "capture_failed"
                self.failed_key = key
                self._started.set()
                return
            self.runner = None
            if self.state == "STOPPING" or asyncio.current_task().cancelling():
                return
            if runner.first_segment.is_set():
                delay = self.reconnect_base_seconds
            failure = runner.failure
            if self.state == "STOPPING" or asyncio.current_task().cancelling():
                return
            if failure in {"reservation_backpressure", "disk_reserve"}:
                self.state, self.error = "ERROR", failure
                self.failed_key = key
                self._started.set()
                return
            if isinstance(source, SyntheticSource):
                self.state, self.error = "ERROR", failure or "synthetic_stopped"
                self.failed_key = key
                self._started.set()
                return
            self.state, self.error = "RECONNECTING", failure or "source_interrupted"
            self.reconnections += 1
            while True:
                status, config, stream = await asyncio.to_thread(self._monitor_snapshot)
                monitor_state = status.get("state")
                if (
                    monitor_state in {"DISABLED", "AUTH_REQUIRED", "ERROR"}
                    or status.get("live_state") == "OFFLINE"
                    or not config
                    or config.get("broadcaster_id") != key[0]
                ):
                    self.state = "WAITING_STREAM"
                    self.error = failure
                    self._started.set()
                    return
                if status.get("live_state") == "LIVE":
                    if not stream or stream.get("id") != key[1]:
                        self.state = "WAITING_STREAM"
                        self.error = failure
                        self._started.set()
                        return
                    break
                if monitor_state not in {"RECONNECTING", "DEGRADED"}:
                    self.state = "WAITING_STREAM"
                    self.error = failure
                    self._started.set()
                    return
                await asyncio.sleep(delay)
                delay = min(self.reconnect_max_seconds, delay * 2)
            await asyncio.sleep(delay)
            delay = min(self.reconnect_max_seconds, delay * 2)
            sequence = 0  # New immutable epoch; sequence never wraps over old files.

    async def stop(self, *, manual: bool = True):
        async with self._control:
            task = self.capture_task
            if task and not task.done():
                if manual and self.current_key and self.current_key[0] != "synthetic":
                    self.manual_stop_key = self.current_key
                self.state = "STOPPING"
                if self.runner:
                    self.runner.stopped.set()
                    try:
                        await asyncio.wait_for(asyncio.shield(task), timeout=30)
                    except TimeoutError:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                else:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.runner = None
            self.capture_task = None
            if self.state != "ERROR":
                config = await asyncio.to_thread(self.store.config)
                self.state = "WAITING_STREAM" if config["enabled"] else "DISABLED"

    async def reserve_window(self, *, epoch: str, start: float, end: float) -> dict:
        """Internal lease for future media consumers; tokens never enter the local API."""
        async with self._timeline_guard:
            if not self._timeline_loaded:
                await asyncio.to_thread(self._load_timeline)
        try:
            reservation = await asyncio.to_thread(
                self.store.reserve_window, epoch=epoch, start=start, end=end
            )
            lease = self.timeline.reserve(epoch, start, end)
        except (CaptureStorageError, TimelineError):
            if "reservation" in locals():
                await asyncio.to_thread(self.store.release_reservation, reservation["token"])
            raise CaptureServiceError("window_unavailable") from None
        self._timeline_leases[reservation["token"]] = lease
        return {
            "token": reservation["token"],
            "segments": reservation["segments"],
        }

    async def release_window(self, token: str) -> bool:
        lease = self._timeline_leases.pop(token, None)
        if lease:
            try:
                self.timeline.release(lease)
            except TimelineError:
                pass
        return await asyncio.to_thread(self.store.release_reservation, token)

    def status(self):
        cfg = self.store.config()
        summary = self.store.summary()
        timeline = self.store.timeline_stats()
        root = self._root(cfg["directory"])
        try:
            free = shutil.disk_usage(root).free
        except OSError:
            free = 0
        return {
            "state": self.state,
            "error": self.error,
            "stream_id": self.current_key[1]
            if self.current_key and self.current_key[0] != "synthetic"
            else None,
            "epoch": self._epoch,
            "captured_seconds": summary["seconds"],
            "quality_preferred": cfg["quality"],
            "quality_effective": self.effective_quality,
            "buffer_seconds": summary["seconds"],
            "buffer_bytes": summary["bytes"],
            "segments": summary["segments"],
            "continuous_seconds": timeline["continuous_seconds"],
            "reserved_segments": summary["reserved_segments"],
            "validation_pending": self.runner.validation_pending if self.runner else 0,
            "validation_pending_bytes": self.runner.pending_bytes if self.runner else 0,
            "managed_bytes": summary["bytes"] + (self.runner.pending_bytes if self.runner else 0),
            "buffer_limit_seconds": cfg["buffer_seconds"],
            "buffer_limit_bytes": cfg["max_bytes"],
            "gaps_detected": summary["gaps"],
            "overlaps_detected": summary["overlaps"],
            "pts_resets_detected": summary["pts_resets"],
            "format_changes_detected": summary["format_changes"],
            "retention_state": self._retention_state,
            "removed_segments": summary["removed_segments"],
            "removed_bytes": summary["removed_bytes"],
            "free_bytes": free,
            "reconnections": self.reconnections,
        }

    def segments(self):
        return self.store.segments()
