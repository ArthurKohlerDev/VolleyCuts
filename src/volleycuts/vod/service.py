"""Full offline scan, global ranking, then bounded serial MP4 publication."""

import asyncio
import hashlib
import importlib.metadata
import json
import math
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

from volleycuts.capture.runner import Toolchain
from volleycuts.clips.download import managed_usage
from volleycuts.clips.local_storage import inspect_destination, volume_serial
from volleycuts.clips.vod import probe, render, run_tool, validate
from volleycuts.clips.winfiles import managed_directories, remove_temporary
from volleycuts.scoring.highlights import VERSION, assess, position
from volleycuts.vision.activity import ActivityAnalyzer
from volleycuts.vision.detectors import VisualDetector
from volleycuts.vision.models import Frame
from volleycuts.vision.processes import OCRProcess
from volleycuts.vod.repository import VodRepository
from volleycuts.vod.source import AnalysisError, open_local

FPS = 3
BLOCK_SECONDS = 4
MAX_DURATION = 12 * 3600
MAX_OUTPUT = 512 * 1024**2
SAFE_ERRORS = {
    "ocr_processing_failed",
    "ocr_unavailable",
    "invalid_media_or_pts_origin",
    "media_tool_failed",
    "media_tool_timeout",
    "insufficient_storage",
    "source_changed",
    "vod_candidate_limit",
    "local_storage_low_space",
    "local_storage_limit_reached",
    "local_storage_unavailable",
    "local_storage_volume_changed",
    "invalid_local_mp4",
    "incomplete_media",
    "output_exists",
    "duration_mismatch",
    "audio_video_timing_invalid",
    "invalid_media_duration",
}


def select_global(candidates, limit):
    """All events compete after EOF; no per-live quotas or early submissions."""
    selected = []
    for candidate in sorted(candidates, key=lambda c: (-c["score"], c["start"], c["id"])):
        if candidate["score"] < 60:
            candidate["selection"] = "BELOW_THRESHOLD"
        elif any(
            min(c["end"], candidate["end"]) > max(c["start"], candidate["start"]) for c in selected
        ):
            candidate["selection"] = "OVERLAP"
        elif len(selected) >= limit:
            candidate["selection"] = "LIMIT"
        else:
            candidate["selection"] = "SELECTED"
            selected.append(candidate)
    return selected


class VodService:
    def __init__(
        self,
        local_clips,
        vision_repo,
        *,
        busy=lambda: False,
        tools=None,
        processor=None,
        learning=None,
    ):
        self.local = local_clips
        self.vision_repo = vision_repo
        self.repo = VodRepository(local_clips.clips.path)
        self.learning = learning
        self.busy = busy
        self.tools = tools
        self.processor_factory = processor or OCRProcess
        self.task = None
        self.lock = asyncio.Lock()
        self.current = None

    @property
    def active(self):
        return self.task is not None and not self.task.done()

    def status(self):
        job = self.current or self.repo.latest()
        if job:
            # Source paths, file identity and storage snapshot stay local/private.
            hidden = {
                "source",
                "source_stat",
                "root",
                "storage_limit",
                "min_free_bytes",
                "volume_serial",
                "profile",
                "highlights",
            }
            job = {k: v for k, v in job.items() if k not in hidden}
        try:
            direct = importlib.metadata.version("streamlink") == "8.6.3"
        except importlib.metadata.PackageNotFoundError:
            direct = False
        return {"active": self.active, "job": job, "direct_access": direct}

    async def start_app(self):
        self.repo.recover_jobs()
        from volleycuts.vod.remote import cleanup_cache

        for previous in self.repo.history_jobs():
            if previous.get("origin") == "VOD_TWITCH":
                cleanup_cache((self.local.data_dir / "vod_temp" / previous["id"]).absolute())
        if self.busy():
            # Published-file validation waits for an idle startup; LIVE has priority.
            return
        # Recover only atomically published, fully validated files. Never replay a source.
        for row in self.repo.interrupted():
            root = Path(row["storage_root"])
            try:
                if volume_serial(root) != row["vod_volume_serial"]:
                    raise AnalysisError("local_storage_volume_changed")
                with managed_directories(root):
                    output = root / row["relative_path"]
                    if output.exists():
                        result = await validate(
                            self.tools or Toolchain.discover(), output, row["requested_duration"]
                        )
                        self.repo.finish_clip(row["id"], result)
                    else:
                        self.repo.transition(
                            row["id"],
                            "FAILED",
                            expected=("RENDERING",),
                            error_category="vod_interrupted",
                        )
                    # Only the exact temporary owned by this persisted clip may be removed.
                    if output.with_suffix(".part").exists():
                        remove_temporary(output.with_suffix(".part"))
            except Exception:
                self.repo.transition(
                    row["id"], "FAILED", expected=("RENDERING",), error_category="vod_interrupted"
                )

    async def start(
        self, *, source, profile_id, limit=10, duration=30, consent=False, repeat=False, vod_id=None
    ):
        async with self.lock:
            if self.active or self.busy():
                raise AnalysisError("live_or_vod_busy")
            if not consent:
                raise AnalysisError("authorization_required")
            if (
                type(limit) is not int
                or not 1 <= limit <= 20
                or not math.isfinite(duration)
                or not 5 <= duration <= 60
            ):
                raise AnalysisError("invalid_vod_config")
            profile = self.vision_repo.profile(profile_id)
            if (
                not profile
                or profile.calibration == "UNCALIBRATED"
                or {"score_a", "score_b"} - {r.role for r in profile.regions}
            ):
                raise AnalysisError("saved_score_profile_required")
            opened = open_local(source)
            try:
                stat = os.fstat(opened.file.fileno())
                source_stat = [stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino]
                async with self.local.destination_lock:
                    root, config = self.local._destination(self.local.storage.config())
                    info = inspect_destination(
                        root,
                        expected_serial=config["volume_serial"],
                        limit=config["storage_limit"],
                        minimum_free=config["min_free_bytes"],
                        write_probe=True,
                    )
                    highlights = self.vision_repo.config().highlights.model_copy(
                        update={"audio_enabled": False}
                    )
                    learning_model = (
                        self.learning.snapshot_model() if self.learning else None
                    )
                    identity = [
                        str(Path(source).resolve()),
                        source_stat,
                        vod_id,
                        profile.model_dump(),
                        highlights.model_dump(),
                        limit,
                        duration,
                        VERSION,
                        learning_model,
                    ]
                    fingerprint = hashlib.sha256(
                        json.dumps(identity, sort_keys=True).encode()
                    ).hexdigest()
                    job, created = self.repo.enqueue_job(
                        fingerprint,
                        {
                            "source": str(Path(source).absolute()),
                            "source_stat": source_stat,
                            "profile": profile.model_dump(),
                            "profile_id": profile.id,
                            "highlights": highlights.model_dump(),
                            "learning_model": learning_model,
                            "vod_id": vod_id,
                            "title": "MP4 local autorizado",
                            "origin": "VOD_LOCAL",
                            "duration": None,
                            "limit": limit,
                            "clip_duration": duration,
                            "root": str(root),
                            "volume_serial": info["volume_serial"],
                            "storage_limit": config["storage_limit"],
                            "min_free_bytes": config["min_free_bytes"],
                            "progress": 0,
                            "analyzed_seconds": 0,
                            "detected": 0,
                            "approved": 0,
                            "selected": 0,
                            "generated": 0,
                            "error": None,
                        },
                        repeat=repeat,
                    )
                self.current = job
                if created:
                    self.task = asyncio.create_task(self._execute(job, opened, profile, highlights))
                    opened = None
                    await asyncio.sleep(0)
                return self.status()
            finally:
                if opened:
                    opened.close()

    async def start_remote(
        self, *, details, profile_id, limit=10, duration=30, consent=False, repeat=False
    ):
        from volleycuts.vod.remote import run_remote
        from volleycuts.vod.source import video_id

        async with self.lock:
            if self.active or self.busy():
                raise AnalysisError("live_or_vod_busy")
            if not consent:
                raise AnalysisError("authorization_required")
            if (
                type(limit) is not int
                or not 1 <= limit <= 20
                or not math.isfinite(duration)
                or not 5 <= duration <= 60
            ):
                raise AnalysisError("invalid_vod_config")
            identifier = video_id(f"https://www.twitch.tv/videos/{details['vod_id']}")
            if (
                not math.isfinite(details["duration"])
                or not 1 <= details["duration"] <= MAX_DURATION
            ):
                raise AnalysisError("invalid_media_duration")
            profile = self.vision_repo.profile(profile_id)
            if (
                not profile
                or profile.calibration == "UNCALIBRATED"
                or {"score_a", "score_b"} - {r.role for r in profile.regions}
            ):
                raise AnalysisError("saved_score_profile_required")
            async with self.local.destination_lock:
                root, config = self.local._destination(self.local.storage.config())
                info = inspect_destination(
                    root,
                    expected_serial=config["volume_serial"],
                    limit=config["storage_limit"],
                    minimum_free=config["min_free_bytes"],
                    write_probe=True,
                )
                highlights = self.vision_repo.config().highlights.model_copy(
                    update={"audio_enabled": False}
                )
                learning_model = (
                    self.learning.snapshot_model() if self.learning else None
                )
                identity = [
                    "twitch-public-1",
                    identifier,
                    profile.model_dump(),
                    highlights.model_dump(),
                    limit,
                    duration,
                    VERSION,
                    learning_model,
                ]
                fingerprint = hashlib.sha256(
                    json.dumps(identity, sort_keys=True).encode()
                ).hexdigest()
                job, created = self.repo.enqueue_job(
                    fingerprint,
                    dict(
                        origin="VOD_TWITCH",
                        vod_id=identifier,
                        broadcaster_id=details.get("broadcaster_id", "authorized"),
                        title=details.get("title", "VOD Twitch"),
                        duration=details["duration"],
                        profile=profile.model_dump(),
                        profile_id=profile.id,
                        highlights=highlights.model_dump(),
                        learning_model=learning_model,
                        limit=limit,
                        clip_duration=duration,
                        root=str(root),
                        volume_serial=info["volume_serial"],
                        storage_limit=config["storage_limit"],
                        min_free_bytes=config["min_free_bytes"],
                        progress=0,
                        analyzed_seconds=0,
                        detected=0,
                        approved=0,
                        selected=0,
                        generated=0,
                        error=None,
                        phase="ACCESS",
                    ),
                    repeat=repeat,
                )
            self.current = job
            if created:
                self.task = asyncio.create_task(
                    run_remote(
                        self,
                        job,
                        profile,
                        highlights,
                        worker_factory=getattr(self, "remote_worker_factory", None),
                    )
                )
                await asyncio.sleep(0)
            return self.status()

    def _source_unchanged(self, job):
        stat = Path(job["source"]).stat()
        if [stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino] != job["source_stat"]:
            raise AnalysisError("source_changed")

    async def _frames(self, tools, source, start, seconds, width, height):
        raw = await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-xerror",
                "-nostdin",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-ss",
                str(start),
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(source),
                "-t",
                str(seconds),
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                f"fps={FPS},scale={width}:{height}",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            timeout=30,
            capture=True,
            maximum=20 * 1024**2,
        )
        size = width * height * 3
        # An EOF tail shorter than one sample may legitimately emit no frame.
        minimum = 0 if seconds < 1 / FPS else max(1, math.floor(seconds * FPS) - 1)
        if len(raw) % size or len(raw) // size < minimum:
            raise AnalysisError("incomplete_media")
        return raw

    def _record_frame(self, job, frame, observations, detector, activity, duration, bounds=None):
        activity.observe(frame)
        for event in detector.observe(frame, observations):
            if event.type != "SCORE_CHANGED":
                continue
            evidence = activity.evidence(event)
            event = event.model_copy(
                update={"evidence": {**event.evidence, "highlights": evidence}}
            )
            assessment = assess(event)
            # Resets/non-unit increments have no reliable point candidate.
            if assessment.score == 0:
                continue
            before, after, truncated = position(
                event.pts, assessment.activity_start, job["clip_duration"]
            )
            group_start, group_end = bounds or (0, duration)
            length = min(group_end - group_start, job["clip_duration"])
            clip_start = max(group_start, min(group_end - length, event.pts - before))
            visual = evidence.get("visual") if isinstance(evidence, dict) else {}
            visual = visual if isinstance(visual, dict) else {}
            candidate = {
                "id": event.id,
                "event_pts": event.pts,
                "start": clip_start,
                "end": clip_start + length,
                "score": assessment.score,
                "original_score": assessment.score,
                "confidence": assessment.confidence,
                "reasons": list(assessment.reasons),
                "signals": evidence,
                "activity_start": assessment.activity_start,
                "activity_duration": visual.get("duration_seconds"),
                "feature_version": 2,
                "profile_id": job.get("profile_id"),
                "assessment_version": VERSION,
                "selection": "PENDING",
                "activity_truncated": truncated,
                "previous": event.evidence["previous"],
                "current": event.evidence["current"],
            }
            self.repo.add_candidate(job["id"], candidate)
            job["detected"] += 1
            job["approved"] += assessment.score >= 60

    def _rank(self, job):
        job["state"] = "RANKING"
        self.repo.update_job(job)
        candidates = self.repo.candidates(job["id"])
        learning_model = job.get("learning_model")
        if isinstance(learning_model, dict) and learning_model.get("params"):
            from volleycuts.learning.model import apply_to_candidate

            for candidate in candidates:
                apply_to_candidate(candidate, learning_model["params"])
        selected = select_global(candidates, job["limit"])
        for candidate in candidates:
            self.repo.candidate_result(job["id"], candidate)
        job.update(
            selected=len(selected),
            state="RENDERING",
            learning_model_version=(learning_model or {}).get("version")
            if isinstance(learning_model, dict)
            else None,
        )
        self.repo.update_job(job)
        return selected

    async def _execute(self, job, opened, profile, highlights):
        processor = None
        clip_id = None
        try:
            processor = self.processor_factory()
            tools = self.tools or Toolchain.discover()
            source = Path(job["source"])
            metadata = await probe(tools, source)
            duration = metadata["duration"]
            if not 1 <= duration <= MAX_DURATION:
                raise AnalysisError("invalid_media_duration")
            job["duration"] = duration
            v = metadata["video"]
            ratio = min(1, 960 / int(v["width"]), 540 / int(v["height"]))
            width, height = (
                max(2, int(int(v[key]) * ratio) // 2 * 2) for key in ("width", "height")
            )
            detector, activity = VisualDetector(profile), ActivityAnalyzer(highlights, profile)
            await processor.ready()
            for block in range(math.ceil(duration / BLOCK_SECONDS)):
                start = block * BLOCK_SECONDS
                self._source_unchanged(job)
                seconds = min(BLOCK_SECONDS, duration - start)
                raw = await self._frames(tools, source, start, seconds, width, height)
                size = width * height * 3
                for index in range(len(raw) // size):
                    pts = start + index / FPS
                    if pts >= duration:
                        break
                    frame = Frame(
                        "local-authorized",
                        job["id"],
                        job["id"],
                        job["id"],
                        block,
                        block,
                        index,
                        pts,
                        width,
                        height,
                        raw[index * size : (index + 1) * size],
                    )
                    observations = await processor.analyze(frame, profile)
                    self._record_frame(job, frame, observations, detector, activity, duration)
                del raw
                job.update(
                    analyzed_seconds=min(duration, start + seconds),
                    progress=min(85, (start + seconds) / duration * 85),
                )
                self.repo.update_job(job)
                await asyncio.sleep(0)  # Cancellation/progress between bounded blocks.
            await processor.close()
            selected = self._rank(job)
            for rank, candidate in enumerate(selected, 1):
                self._source_unchanged(job)
                root = Path(job["root"])
                inspect_destination(
                    root,
                    expected_serial=job["volume_serial"],
                    limit=job["storage_limit"],
                    minimum_free=job["min_free_bytes"],
                )
                with managed_directories(root):
                    allowance = min(
                        MAX_OUTPUT,
                        job["storage_limit"] - managed_usage(root),
                        shutil.disk_usage(root).free - job["min_free_bytes"],
                    )
                    if allowance < 64 * 1024**2:
                        raise AnalysisError("insufficient_storage")
                    clip_id = self.repo.create_clip(job, candidate)
                    candidate["clip_id"] = clip_id
                    self.repo.candidate_result(job["id"], candidate)
                    result = await render(
                        tools,
                        source,
                        root / "originals" / f"{clip_id}.mp4",
                        SimpleNamespace(**candidate),
                        max_bytes=allowance,
                    )
                    # No await between publication and READY: cancellation preserves final MP4s.
                    self.repo.finish_clip(clip_id, result)
                    clip_id = None
                job.update(generated=rank, progress=85 + rank / len(selected) * 15)
                self.repo.update_job(job)
            job.update(
                state="SUCCEEDED",
                progress=100,
                limitation="no_reliable_score_changes"
                if not job["detected"]
                else "no_candidates_above_threshold"
                if not selected
                else None,
            )
        except asyncio.CancelledError:
            job.update(state="CANCELED", error="vod_canceled")
        except Exception as error:
            category = str(error)
            job.update(
                state="FAILED", error=category if category in SAFE_ERRORS else "vod_analysis_failed"
            )
        finally:
            try:
                if processor:
                    await processor.close()
            finally:
                opened.close()
                if clip_id:
                    self.repo.transition(
                        clip_id, "FAILED", expected=("RENDERING",), error_category=job.get("error")
                    )
                self.repo.update_job(job)

    async def cancel(self):
        async with self.lock:
            if self.active:
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
            return self.status()

    async def close(self):
        await self.cancel()
