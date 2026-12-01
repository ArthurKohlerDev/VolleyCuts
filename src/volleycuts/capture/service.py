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
from volleycuts.clips.download import DownloadError, checked_directory
from volleycuts.clips.winfiles import (
    UnsafePathError,
    managed_capture_epoch,
    managed_directories,
    remove_temporary,
)
from volleycuts.storage.capture import CaptureStore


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

    async def start(self):
        # Tools are optional: their absence does not prevent application startup.
        cfg = await asyncio.to_thread(self.store.config)
        if cfg["enabled"]:
            try:
                root = await asyncio.to_thread(self._root, cfg["directory"])
                await asyncio.to_thread(self._recover_orphans, root)
            except (CaptureServiceError, OSError, UnsafePathError):
                self.state, self.error = "ERROR", "storage_recovery_failed"
        self.reconcile_task = asyncio.create_task(self._reconcile_loop())

    def _recover_orphans(self, root: Path):
        registered = self.store.segment_paths()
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

    async def close(self):
        if self.reconcile_task:
            self.reconcile_task.cancel()
            await asyncio.gather(self.reconcile_task, return_exceptions=True)
            self.reconcile_task = None
        await self.stop(manual=False)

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
        await asyncio.to_thread(self.store.record, **values)
        self._started.set()
        self._capture_started.set_result(
            True
        ) if self._capture_started and not self._capture_started.done() else None
        self.state = "CAPTURING"
        self.error = None

    async def _session(self, source, key):
        delay = 1
        sequence = 0
        while True:
            epoch = uuid4().hex
            self._epoch = epoch
            cfg = await asyncio.to_thread(self.store.config)
            summary = await asyncio.to_thread(self.store.summary)
            remaining_bytes = cfg["max_bytes"] - summary["bytes"]
            remaining_seconds = cfg["buffer_seconds"] - summary["seconds"]
            if remaining_bytes <= 0 or remaining_seconds <= 0:
                failure = (
                    "provisional_size_limit"
                    if remaining_bytes <= 0
                    else "provisional_duration_limit"
                )
                self.state, self.error = "ERROR", failure
                self.failed_key = key
                self._started.set()
                return
            try:
                root = await asyncio.to_thread(self._root, cfg["directory"])
                await asyncio.to_thread(self._recover_orphans, root)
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
                max_bytes=remaining_bytes,
                min_free_bytes=cfg["min_free_bytes"],
                max_seconds=remaining_seconds,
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
            if failure == "provisional_duration_limit":
                self.state, self.error = "ERROR", failure
                self.failed_key = key
                self._started.set()
                return
            if failure == "provisional_size_limit" or failure == "disk_reserve":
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
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self.runner = None
            self.capture_task = None
            if self.state != "ERROR":
                config = await asyncio.to_thread(self.store.config)
                self.state = "WAITING_STREAM" if config["enabled"] else "DISABLED"

    def status(self):
        cfg = self.store.config()
        summary = self.store.summary()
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
            "free_bytes": free,
            "reconnections": self.reconnections,
        }

    def segments(self):
        return self.store.segments()
