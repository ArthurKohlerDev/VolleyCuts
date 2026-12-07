"""Single opt-in coordinator over the existing monitor/capture/vision/clip services."""

import asyncio
import hashlib
import time
from typing import Any, Callable

from volleycuts.storage.bot import BotRepository


class BotError(Exception):
    pass


class BotCoordinator:
    POLL_SECONDS = 1
    MAX_ATTEMPTS = 3
    STALL_SECONDS = 60

    def __init__(
        self,
        monitor: Any,
        capture: Any,
        vision: Any,
        automation: Any,
        repository: BotRepository,
        *,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        allow_synthetic: bool = False,
    ) -> None:
        self.monitor, self.capture, self.vision = monitor, capture, vision
        self.automation, self.repo = automation, repository
        self.clock, self.monotonic = clock, monotonic
        self.allow_synthetic = allow_synthetic
        self.lock = asyncio.Lock()
        self.state = "STOPPED"
        self.task = None
        self.run = None
        self.requested = False
        self.blocked = False
        self.attempts = {"capture": 0, "vision": 0, "monitor": 0}
        self.next_attempt = {key: 0 for key in self.attempts}
        self.last_frames = 0
        self.progress_at = self.monotonic()
        self.stable_since = self.monotonic()
        self.warming_since = None
        self.last_reported_clip_error = None

    async def start_app(self) -> None:
        self.task = asyncio.create_task(self._loop())

    def _failure(self, category: str) -> None:
        self.repo.failure(category)
        self.state = "RECOVERING"

    async def _pause_selection(self) -> None:
        config = await asyncio.to_thread(self.automation.repo.config)
        if config["enabled"]:
            await self.automation.configure(
                enabled=False, threshold=config["threshold"], experimental=config["experimental"]
            )

    async def start(self, *, confirm_capture: bool = False) -> dict:
        async with self.lock:
            if self.requested:
                return self.status()
            flags = await asyncio.to_thread(self.repo.config)
            if any(flags[key] for key in ("owned_capture", "owned_vision", "owned_monitor")):
                raise BotError("stop_incomplete")
            if self.monitor.auth.state != "connected":
                raise BotError("auth_required")
            if not await asyncio.to_thread(self.monitor.repo.config):
                raise BotError("channel_required")
            config = await asyncio.to_thread(self.capture.store.config)
            if not config["consent"] and not confirm_capture:
                raise BotError("capture_consent_required")
            visual = await asyncio.to_thread(self.vision.repo.config)
            profile = await asyncio.to_thread(self.vision.repo.profile, visual.profile_id)
            if (
                not profile
                or profile.calibration == "UNCALIBRATED"
                or (profile.calibration == "SYNTHETIC" and not self.allow_synthetic)
                or not {"score_a", "score_b"} <= {r.role for r in profile.regions}
            ):
                raise BotError("profile_uncalibrated")
            score = await asyncio.to_thread(self.automation.repo.config)
            if score["threshold"] < 60 and not score["experimental"]:
                raise BotError("experimental_consent_required")
            if config["buffer_seconds"] < max(60, score["duration"] + 15):
                raise BotError("buffer_too_short")
            # Permission is explicit; keep all resource/directory/quality preferences.
            if confirm_capture and not config["consent"]:
                values = {key: value for key, value in config.items() if key != "id"}
                values["consent"] = True
                await asyncio.to_thread(self.capture.update_config, values)
            await self._pause_selection()
            self.run = None
            self.attempts = {key: 0 for key in self.attempts}
            self.next_attempt = {key: 0 for key in self.attempts}
            self.blocked = False
            self.warming_since = None
            self.repo.set_flags(requested=True, owned_monitor=self.monitor.worker is None)
            self.requested = True
            self.state = "WAITING_LIVE"
            try:
                await self.monitor.start()
            except Exception:
                self.requested = False
                self.repo.set_flags(requested=False, owned_monitor=False)
                self.state = "STOPPED"
                raise BotError("monitor_unavailable") from None
            return self.status()

    async def stop(self) -> dict:
        async with self.lock:
            flags = self.repo.config()
            if self.requested or any(
                flags[k] for k in ("owned_capture", "owned_vision", "owned_monitor")
            ):
                await self._stop()
        return self.status()

    async def _stop(self, *, ended: bool = False) -> None:
        flags = await asyncio.to_thread(self.repo.config)
        self.requested = False
        self.repo.set_flags(requested=False)
        await self._pause_selection()
        match = await asyncio.to_thread(self.automation.repo.match)
        if match and match["scope_kind"] == "LIVE_WINDOW":
            await self.automation.end_match(match["id"])
        failed = False
        if flags["owned_vision"]:
            try:
                await self.vision.stop()
                self.repo.set_flags(owned_vision=False)
            except Exception:
                failed = True
        if flags["owned_capture"]:
            try:
                await self.capture.stop(manual=True)
                values = {
                    key: value
                    for key, value in (await asyncio.to_thread(self.capture.store.config)).items()
                    if key != "id"
                }
                values.update(enabled=False, auto_start=False)
                await asyncio.to_thread(self.capture.update_config, values)
                self.repo.set_flags(owned_capture=False)
            except Exception:
                failed = True
        if flags["owned_monitor"]:
            try:
                await self.monitor.stop(reason="bot_stopped")
                self.repo.set_flags(owned_monitor=False)
            except Exception:
                failed = True
        if self.run:
            await asyncio.to_thread(
                self.repo.mark_run, self.run["id"], "ENDED" if ended else "PAUSED"
            )
        self.state, self.blocked = "STOPPED", False
        if failed:
            self._failure("stop_incomplete")
            self.blocked = True

    async def close(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        await self.stop()

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._failure("bot_internal_error")
                # Unexpected orchestration errors must not produce an unbounded retry loop.
                self.blocked = True
            await asyncio.sleep(self.POLL_SECONDS)

    def _allow_attempt(self, module: str) -> bool:
        if self.monotonic() < self.next_attempt[module]:
            return False
        if self.attempts[module] >= self.MAX_ATTEMPTS:
            self.blocked = True
            return False
        self.attempts[module] += 1
        self.next_attempt[module] = self.monotonic() + min(30, 2 ** self.attempts[module])
        return True

    async def _window(self) -> None:
        index = await asyncio.to_thread(self.repo.window, self.run, self.clock())
        identifier = hashlib.sha256(f"{self.run['id']}:{index}".encode()).hexdigest()[:32]
        current = await asyncio.to_thread(self.automation.repo.match)
        if current and current["id"] != identifier:
            await self.automation.end_match(current["id"])
        if not current or current["id"] != identifier:
            async with self.automation.control_lock:
                await asyncio.to_thread(
                    self.automation.repo.begin_match,
                    identifier=identifier,
                    label=f"Intervalo {index + 1} · {self.run['window_seconds'] // 60} min",
                    scope_kind="LIVE_WINDOW",
                    bot_run_id=self.run["id"],
                    clip_limit=self.run["window_limit"],
                )

    async def tick(self) -> None:
        async with self.lock:
            if not self.requested:
                return
            if self.blocked:
                await self._pause_selection()
                return
            if self.monitor.auth.state != "connected":
                await self._pause_selection()
                self._failure("auth_required")
                return
            status = self.monitor.status()
            if self.monitor.worker is None:
                await self._pause_selection()
                self._failure("monitor_unavailable")
                if self._allow_attempt("monitor"):
                    await self.monitor.start()
                return
            if status["live_state"] == "OFFLINE":
                if self.run and self.run["state"] == "ACTIVE":
                    await self._stop(ended=True)
                else:
                    self.state = "WAITING_LIVE"
                return
            stream = status.get("stream")
            if status["live_state"] != "LIVE" or not stream:
                await self._pause_selection()
                self.state = "RECOVERING" if self.run else "WAITING_LIVE"
                return
            channel = await asyncio.to_thread(self.monitor.repo.config)
            if not channel or stream.get("user_id") != channel["broadcaster_id"]:
                self._failure("channel_required")
                return
            if not self.run or (self.run["broadcaster_id"], self.run["stream_id"]) != (
                channel["broadcaster_id"],
                stream["id"],
            ):
                if self.run:
                    await self._pause_selection()
                    await asyncio.to_thread(self.repo.mark_run, self.run["id"], "ENDED")
                self.run = await asyncio.to_thread(
                    self.repo.run, channel["broadcaster_id"], stream["id"], self.clock()
                )
                self.state = "STARTING"
                self.progress_at = self.stable_since = self.monotonic()
                self.last_frames = 0
                self.warming_since = None
            capture = self.capture.status()
            if capture["state"] != "CAPTURING":
                await self._pause_selection()
                active = self.capture.capture_task
                if active and not active.done():
                    self.state = "RECOVERING"
                    return
                if not self._allow_attempt("capture"):
                    self._failure("capture_unavailable")
                    return
                self.repo.set_flags(owned_capture=True)
                values = {
                    key: value
                    for key, value in (await asyncio.to_thread(self.capture.store.config)).items()
                    if key != "id"
                }
                if not values["consent"]:
                    self.blocked = True
                    self._failure("capture_consent_required")
                    return
                values.update(enabled=True, auto_start=False)
                try:
                    await asyncio.to_thread(self.capture.update_config, values)
                    await self.capture.start_manual()
                    self.stable_since = self.monotonic()
                except Exception:
                    self._failure("capture_unavailable")
                return
            if capture.get("stream_id") and capture["stream_id"] != stream["id"]:
                await self._pause_selection()
                if self.repo.config()["owned_capture"]:
                    await self.capture.stop(manual=False)
                    self.state = "STARTING"
                    return
                self._failure("capture_in_use")
                self.blocked = True
                return
            visual = self.vision.status()
            if visual["frames_processed"] != self.last_frames:
                self.last_frames = visual["frames_processed"]
                self.progress_at = self.monotonic()
            if (
                visual["state"] == "DEGRADED"
                and self.monotonic() - self.progress_at < self.STALL_SECONDS
            ):
                await self._pause_selection()
                self.state = "RECOVERING"
                return
            healthy = (
                visual["state"] in {"ANALYZING", "WAITING_MEDIA"}
                and self.monotonic() - self.progress_at < self.STALL_SECONDS
            )
            if not healthy:
                await self._pause_selection()
                if visual["state"] in {"DISABLED", "STOPPED"}:
                    self.state = "STARTING"
                else:
                    self._failure("detector_unavailable")
                if self._allow_attempt("vision"):
                    if not self.vision.tasks:
                        self.repo.set_flags(owned_vision=True)
                    try:
                        await self.vision.start()
                        self.progress_at = self.stable_since = self.monotonic()
                        self.last_frames = 0
                    except Exception:
                        self._failure("detector_unavailable")
                return
            config = await asyncio.to_thread(self.automation.repo.config)
            before = config["duration"] - min(5.0, config["duration"] / 6)
            if capture.get("continuous_seconds", 0) < before:
                await self._pause_selection()
                if self.warming_since is None:
                    self.warming_since = self.monotonic()
                self.state = "STARTING"
                if self.monotonic() - self.warming_since > max(90, before * 3):
                    self._failure("buffer_unavailable")
                    self.blocked = True
                return
            self.warming_since = None
            await self._window()
            config = await asyncio.to_thread(self.automation.repo.config)
            if not config["enabled"]:
                try:
                    await self.automation.configure(
                        enabled=True,
                        threshold=config["threshold"],
                        experimental=config["experimental"],
                    )
                except ValueError:
                    self._failure("selection_unavailable")
                    self.blocked = True
                    return
            self.state = "RUNNING"
            failed = await asyncio.to_thread(self.repo.latest_clip_error, self.run["id"])
            if failed and failed != self.last_reported_clip_error:
                await asyncio.to_thread(self.repo.failure, "clip_processing_failed")
                self.last_reported_clip_error = failed
            if self.monotonic() - self.stable_since >= 60 and self.last_frames >= 30:
                self.attempts = {key: 0 for key in self.attempts}
                self.stable_since = self.monotonic()

    def status(self) -> dict:
        config = self.repo.config()
        run = self.run if self.requested else self.run or self.repo.latest_run()
        latest_error = self.repo.latest_clip_error(run["id"] if run else None)
        last_failure, failure_at = config["last_failure"], config["failure_at"]
        if latest_error and (not failure_at or latest_error["updated_at"] > failure_at):
            last_failure, failure_at = "clip_processing_failed", latest_error["updated_at"]
        capture = self.capture.store.config()
        return {
            "state": self.state,
            "requested": self.requested,
            "blocked": self.blocked,
            "live_state": self.monitor.status()["live_state"],
            "analysis": self.vision.status().get("highlights", {}),
            "run_id": run["id"] if run else None,
            "totals": self.repo.totals(run["id"] if run else None),
            "last_failure": last_failure,
            "failure_at": failure_at,
            "capture_consent": bool(capture["consent"]),
            "window_seconds": run["window_seconds"] if run else config["window_seconds"],
            "window_limit": run["window_limit"] if run else config["window_limit"],
            "policy": "TIME_WINDOW_PROVISIONAL",
            "match_detection_validated": False,
            "preferences": {
                "window_minutes": config["window_seconds"] // 60,
                "window_limit": config["window_limit"],
            },
            "attempts": dict(self.attempts),
            "retry_in_seconds": max(
                0,
                min(
                    (v for v in self.next_attempt.values() if v > self.monotonic()),
                    default=self.monotonic(),
                )
                - self.monotonic(),
            ),
        }
