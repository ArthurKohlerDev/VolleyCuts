"""Opt-in bridge from persisted SCORE_CHANGED events to local clip jobs."""

import asyncio
import logging
import math

from volleycuts.capture.rendering import RenderError

LOGGER = logging.getLogger("volleycuts")
SAFE_FAILURES = frozenset(
    {
        "local_storage_unavailable",
        "local_storage_permission_denied",
        "local_storage_not_writable",
        "local_storage_low_space",
        "local_storage_limit_reached",
        "local_storage_volume_changed",
        "local_storage_invalid_directory",
        "local_storage_changed",
        "local_storage_buffer_overlap",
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
        self.control_lock = asyncio.Lock()

    async def start(self):
        await asyncio.to_thread(self.repo.initialize)
        await asyncio.to_thread(self.repo.pause_after_restart)
        # A crash may occur after creating a renderer job but before saving its ID.
        for candidate in await asyncio.to_thread(self.repo.submitting):
            job = await asyncio.to_thread(
                self.local_clips.jobs.by_request_key, candidate["request_key"]
            )
            if job:
                await asyncio.to_thread(self.repo.queued, candidate["candidate_id"], job["id"])
            else:
                await asyncio.to_thread(self.repo.recover_unsubmitted, candidate["candidate_id"])
        self.task = asyncio.create_task(self._run())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def configure(
        self,
        *,
        enabled: bool,
        threshold: int,
        experimental: bool,
        duration: float | None = None,
        clip_limit: int | None = None,
    ) -> dict:
        async with self.control_lock:
            return await self._configure(
                enabled=enabled,
                threshold=threshold,
                experimental=experimental,
                duration=duration,
                clip_limit=clip_limit,
            )

    async def _configure(
        self,
        *,
        enabled: bool,
        threshold: int,
        experimental: bool,
        duration: float | None = None,
        clip_limit: int | None = None,
    ) -> dict:
        if not 40 <= threshold <= 100:
            raise ValueError("invalid_threshold")
        if enabled and threshold < 60 and not experimental:
            raise ValueError("experimental_threshold_requires_explicit_enable")
        if duration is not None and (not math.isfinite(duration) or not 5 <= duration <= 60):
            raise ValueError("invalid_duration")
        if clip_limit is not None and (
            not isinstance(clip_limit, int) or not 1 <= clip_limit <= 10
        ):
            raise ValueError("invalid_clip_limit")
        if enabled:
            capture_config = await asyncio.to_thread(self.capture.store.config)
            vision_config = await asyncio.to_thread(self.vision.repo.config)
            profile = await asyncio.to_thread(self.vision.repo.profile, vision_config.profile_id)
            if not capture_config.get("enabled") or not capture_config.get("consent"):
                raise ValueError("capture_consent_required")
            actual_duration = (
                duration
                if duration is not None
                else (await asyncio.to_thread(self.repo.config))["duration"]
            )
            if capture_config.get("buffer_seconds", 0) < max(60, actual_duration + 15):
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
            duration=duration,
            clip_limit=clip_limit,
        )
        if not enabled:
            self.quiet_since.clear()
        self.error = None
        return config

    async def begin_match(self, *, label: str = "", identifier: str | None = None) -> dict:
        async with self.control_lock:
            return await asyncio.to_thread(
                self.repo.begin_match, label=label, identifier=identifier
            )

    async def end_match(self, identifier: str) -> dict:
        async with self.control_lock:
            match = await asyncio.to_thread(self.repo.end_match, identifier)
            self.quiet_since.clear()
            return match

    def status(self) -> dict:
        config = self.repo.config()
        capture = self.capture.status()
        vision = self.vision.status()
        candidates = self.repo.list(50)
        match = self.repo.match()
        recent = self.repo.matches(1)
        displayed_match = match or (recent[0] if recent else None)
        counters = self.repo.summary(displayed_match["id"] if displayed_match else None)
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
            if match and counters["reserved"] >= match["clip_limit"]:
                state = "LIMIT_REACHED"
            if (
                match
                and match["stream_id"]
                and capture.get("stream_id")
                and match["stream_id"] != capture["stream_id"]
            ):
                state = "MATCH_CHANGED"
        return {
            "enabled": config["enabled"],
            "experimental": config["experimental"],
            "threshold": config["threshold"],
            "clip_limit": config["clip_limit"],
            "match": displayed_match,
            "counters": counters,
            "selection_policy": "LIVE_PRIORITY",
            "assessment_model": "highlights-1"
            if displayed_match and displayed_match["scope_kind"] == "LIVE_WINDOW"
            else "ocr-reliability-legacy",
            "duration_seconds": config["duration"],
            "before_seconds": config["before_seconds"],
            "after_seconds": config["after_seconds"],
            "state": state,
            "error": self.error,
            "capture_state": capture.get("state"),
            "vision_state": vision.get("state"),
            "capture_error": capture.get("error"),
            "vision_error": vision.get("error"),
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
                await self._reconcile_jobs()
                if not config["enabled"]:
                    await asyncio.sleep(self.POLL_SECONDS)
                    continue
                persisted_cursor = await asyncio.to_thread(self.repo.cursor)
                if persisted_cursor > cursor:
                    cursor = persisted_cursor
                match = await asyncio.to_thread(self.repo.match)
                before = (
                    match["duration"] - min(5.0, match["duration"] / 6)
                    if match
                    else config["before_seconds"]
                )
                rows = await asyncio.to_thread(self.repo.events_after, cursor)
                for row in rows:
                    candidate_id = await asyncio.to_thread(
                        self.repo.ingest_event,
                        row,
                        min(config["group_window_seconds"], before),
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
        async with self.control_lock:
            # Do not use a snapshot taken before the operator stopped or closed a match.
            current = await asyncio.to_thread(self.repo.config)
            if current["enabled"]:
                await self._submit_locked(current)

    async def _submit_locked(self, config: dict):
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
            if (
                candidate.get("assessment_version") == "highlights-1"
                and not candidate["slot_reserved"]
            ):
                rows = await asyncio.to_thread(self.capture.store.timeline_rows)
                available = [
                    row["video_start"]
                    for row in rows
                    if (
                        row["broadcaster_id"],
                        row["stream_id"],
                        row["epoch"],
                        row["timeline_group"],
                    )
                    == (
                        candidate["broadcaster_id"],
                        candidate["stream_id"],
                        candidate["epoch"],
                        candidate["timeline_group"],
                    )
                ]
                if available:
                    await asyncio.to_thread(
                        self.repo.fit_available_window, candidate["candidate_id"], min(available)
                    )
                    candidate = await asyncio.to_thread(self.repo.get, candidate["candidate_id"])
            if candidate["score"] < config["threshold"] and not candidate["slot_reserved"]:
                await asyncio.to_thread(self.repo.finish, candidate["candidate_id"], "REJECTED")
                continue
            if not await asyncio.to_thread(
                self.repo.claim_for_submission, candidate["candidate_id"]
            ):
                continue
            try:
                job = await self.local_clips.request_event(
                    request_key=candidate["request_key"],
                    broadcaster_id=candidate["broadcaster_id"],
                    stream_id=candidate["stream_id"],
                    epoch=candidate["epoch"],
                    timeline_group=candidate["timeline_group"],
                    event_pts=candidate["event_pts"],
                    before_seconds=candidate["before_seconds"],
                    after_seconds=candidate["after_seconds"],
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
        if self.local_clips is not None and hasattr(self.local_clips, "jobs"):
            for candidate in await asyncio.to_thread(self.repo.submitting):
                job = await asyncio.to_thread(
                    self.local_clips.jobs.by_request_key, candidate["request_key"]
                )
                if job:
                    await asyncio.to_thread(self.repo.queued, candidate["candidate_id"], job["id"])
        for candidate in await asyncio.to_thread(self.repo.in_flight):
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
