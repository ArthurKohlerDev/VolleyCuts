"""Opt-in bridge from persisted SCORE_CHANGED events to local clip jobs."""

import asyncio
import logging

from volleycuts.capture.rendering import RenderError

LOGGER = logging.getLogger("volleycuts")
SAFE_FAILURES = frozenset(
    {
        "queue_full",
        "window_unavailable",
        "window_crosses_discontinuity",
        "window_media_invalid",
        "timeline_unavailable",
        "timeline_identity_mismatch",
        "post_event_timeout",
        "insufficient_storage",
        "tools_missing",
        "reservation_capacity",
        "reservation_lost",
    }
)


class ScoreAutomationService:
    POLL_SECONDS = 0.25

    def __init__(self, capture, vision, local_clips, repository):
        self.capture, self.vision = capture, vision
        self.local_clips, self.repo = local_clips, repository
        self.task: asyncio.Task | None = None
        self.quiet_since: dict[str, float] = {}
        self.error: str | None = None

    async def start(self):
        await asyncio.to_thread(self.repo.initialize)
        self.task = asyncio.create_task(self._run())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def configure(self, *, enabled: bool, threshold: int, experimental: bool) -> dict:
        if not 40 <= threshold <= 100:
            raise ValueError("invalid_threshold")
        if enabled and threshold < 60 and not experimental:
            raise ValueError("experimental_threshold_requires_explicit_enable")
        if enabled:
            capture_config = await asyncio.to_thread(self.capture.store.config)
            vision_config = await asyncio.to_thread(self.vision.repo.config)
            profile = await asyncio.to_thread(self.vision.repo.profile, vision_config.profile_id)
            if not capture_config.get("enabled") or not capture_config.get("consent"):
                raise ValueError("capture_consent_required")
            if capture_config.get("buffer_seconds", 0) < 60:
                raise ValueError("buffer_must_be_at_least_60_seconds")
            if (
                not vision_config.enabled
                or not profile
                or profile.calibration == "UNCALIBRATED"
                or not {"score_a", "score_b"} <= {r.role for r in profile.regions}
            ):
                raise ValueError("calibrated_score_detector_required")
        config = await asyncio.to_thread(
            self.repo.configure,
            enabled=enabled,
            threshold=threshold,
            experimental=experimental,
        )
        if not enabled:
            self.quiet_since.clear()
        self.error = None
        return config

    def status(self) -> dict:
        config = self.repo.config()
        capture = self.capture.status()
        vision = self.vision.status()
        candidates = self.repo.list(50)
        counts = {}
        for candidate in candidates:
            counts[candidate["state"]] = counts.get(candidate["state"], 0) + 1
        state = "DISABLED"
        if config["enabled"]:
            if capture.get("error") or capture.get("state") != "CAPTURING":
                state = "WAITING_FOR_CAPTURE"
            elif vision.get("state") not in {"ANALYZING", "WAITING_MEDIA"}:
                state = "WAITING_FOR_DETECTOR"
            else:
                state = "ACTIVE"
        return {
            "enabled": config["enabled"],
            "experimental": config["experimental"],
            "threshold": config["threshold"],
            "duration_seconds": config["duration"],
            "before_seconds": config["before_seconds"],
            "after_seconds": config["after_seconds"],
            "state": state,
            "error": self.error,
            "capture_state": capture.get("state"),
            "vision_state": vision.get("state"),
            "queue": counts,
            "candidates": candidates,
        }

    async def _run(self):
        cursor = await asyncio.to_thread(self.repo.cursor)
        loop = asyncio.get_running_loop()
        for candidate in await asyncio.to_thread(self.repo.grouping):
            self.quiet_since[candidate["candidate_id"]] = loop.time()
        while True:
            try:
                config = await asyncio.to_thread(self.repo.config)
                if not config["enabled"]:
                    await asyncio.sleep(self.POLL_SECONDS)
                    continue
                persisted_cursor = await asyncio.to_thread(self.repo.cursor)
                if persisted_cursor > cursor:
                    cursor = persisted_cursor
                rows = await asyncio.to_thread(self.repo.events_after, cursor)
                for row in rows:
                    candidate_id = await asyncio.to_thread(
                        self.repo.ingest_event, row, config["group_window_seconds"]
                    )
                    cursor = (row["created_at"], row["event_id"])
                    if candidate_id:
                        self.quiet_since[candidate_id] = loop.time()
                for candidate in await asyncio.to_thread(self.repo.grouping):
                    candidate_id = candidate["candidate_id"]
                    quiet = self.quiet_since.setdefault(candidate_id, loop.time())
                    if loop.time() - quiet < config["group_quiet_seconds"]:
                        continue
                    await asyncio.to_thread(
                        self.repo.evaluate,
                        candidate_id,
                        threshold=config["threshold"],
                        duration=config["duration"],
                    )
                    self.quiet_since.pop(candidate_id, None)
                await self._submit(config)
                await self._reconcile_jobs()
                self.error = None
            except asyncio.CancelledError:
                raise
            except Exception:
                self.error = "automation_processing_failed"
                LOGGER.warning("Score automation processing failed")
            await asyncio.sleep(self.POLL_SECONDS)

    async def _submit(self, config: dict):
        capture_config = await asyncio.to_thread(self.capture.store.config)
        if capture_config.get("buffer_seconds", 0) < 60:
            for candidate in await asyncio.to_thread(self.repo.queueable):
                await asyncio.to_thread(
                    self.repo.finish,
                    candidate["candidate_id"],
                    "FAILED",
                    error="buffer_too_short",
                )
            return
        for candidate in await asyncio.to_thread(self.repo.queueable):
            if candidate["score"] < config["threshold"]:
                await asyncio.to_thread(self.repo.finish, candidate["candidate_id"], "REJECTED")
                continue
            try:
                job = await self.local_clips.request_event(
                    request_key=candidate["request_key"],
                    broadcaster_id=candidate["broadcaster_id"],
                    stream_id=candidate["stream_id"],
                    epoch=candidate["epoch"],
                    timeline_group=candidate["timeline_group"],
                    event_pts=candidate["event_pts"],
                    before_seconds=config["before_seconds"],
                    after_seconds=config["after_seconds"],
                )
            except RenderError as error:
                if error.category == "queue_full":
                    await asyncio.to_thread(self.repo.defer_candidate, candidate["candidate_id"])
                    continue
                category = (
                    error.category if error.category in SAFE_FAILURES else "render_request_failed"
                )
                await asyncio.to_thread(
                    self.repo.finish,
                    candidate["candidate_id"],
                    "FAILED",
                    error=category,
                )
                continue
            await asyncio.to_thread(self.repo.queued, candidate["candidate_id"], job["id"])

    async def _reconcile_jobs(self):
        for candidate in await asyncio.to_thread(self.repo.list, 500):
            if candidate["state"] != "QUEUED" or not candidate["job_id"]:
                continue
            job = await self.local_clips.get(candidate["job_id"])
            if not job:
                await asyncio.to_thread(
                    self.repo.finish,
                    candidate["candidate_id"],
                    "FAILED",
                    error="render_job_missing",
                )
            elif job["state"] == "READY":
                await asyncio.to_thread(self.repo.finish, candidate["candidate_id"], "SUCCEEDED")
            elif job["state"] == "FAILED":
                category = job.get("error_category")
                if category not in SAFE_FAILURES:
                    category = "render_failed"
                await asyncio.to_thread(
                    self.repo.finish,
                    candidate["candidate_id"],
                    "FAILED",
                    error=category,
                )
            elif job["state"] == "CANCELLED":
                await asyncio.to_thread(self.repo.finish, candidate["candidate_id"], "CANCELLED")
