"""Bounded visual analysis independent of capture, UI, and future clip scoring."""

import asyncio
import base64
import time
from uuid import uuid4

from volleycuts.vision.dependencies import diagnostics
from volleycuts.vision.detectors import VisualDetector
from volleycuts.vision.frames import FrameExtractor
from volleycuts.vision.models import Profile, VisionConfig, VisionError
from volleycuts.vision.processes import OCRProcess
from volleycuts.vision.activity import ActivityAnalyzer


class VisionService:
    def __init__(self, capture, repository):
        self.capture, self.repo = capture, repository
        self.extractor = FrameExtractor(capture)
        self.processor = OCRProcess()
        self.control = asyncio.Lock()
        self.halt = asyncio.Event()
        self.tasks = []
        self.state = "DISABLED"
        self.error = None
        self.config = VisionConfig()
        self.profile = None
        self.detector = None
        self.activity = None
        self.latest_frame = None
        self.preview_frame = None
        self.preview_token = None
        self.preview_expires = 0
        self.segment_queue = asyncio.Queue(maxsize=2)
        self.frame_queue = asyncio.Queue(maxsize=6)
        self._reset_metrics()

    def _reset_metrics(self):
        self.frames_processed = self.frames_discarded = self.segments_discarded = 0
        self.extraction_failures = self.ocr_failures = 0
        self.expired_segments = 0
        self.last_extraction_error = None
        self.events_detected = 0
        self.last_latency = self.maximum_latency = 0.0
        self.observations = []

    async def start_app(self):
        await asyncio.to_thread(self.repo.initialize)
        self.config = await asyncio.to_thread(self.repo.config)
        self.profile = await asyncio.to_thread(self.repo.profile, self.config.profile_id)
        if self.config.enabled:
            try:
                await self._start(self.config)
            except VisionError as exc:
                self.state, self.error = "UNAVAILABLE", exc.category

    async def _start(self, config):
        dependencies = await asyncio.to_thread(self.dependencies)
        if not all(value["available"] for value in dependencies.values()):
            self.state, self.error = "UNAVAILABLE", "vision_dependencies_missing"
            raise VisionError("vision_dependencies_missing")
        profile = await asyncio.to_thread(self.repo.profile, config.profile_id)
        if profile is None or not profile.regions or profile.calibration == "UNCALIBRATED":
            self.state, self.error = "UNCALIBRATED", "profile_uncalibrated"
            raise VisionError("profile_uncalibrated")
        try:
            await self.processor.ready()
        except VisionError:
            self.state, self.error = "UNAVAILABLE", "ocr_unavailable"
            raise
        self.config, self.profile = config, profile
        self.detector = VisualDetector(profile)
        self.activity = ActivityAnalyzer(config.highlights, profile)
        self.extractor.audio_enabled = config.highlights.audio_enabled
        self.extractor.audio_disabled = False
        self.extractor.audio_failures = self.extractor.audio_slow = 0
        self.extractor.audio_seconds = 0.0
        self.extractor.audio_error = None
        self.halt = asyncio.Event()
        self.segment_queue = asyncio.Queue(maxsize=2)
        self.frame_queue = asyncio.Queue(maxsize=config.frame_queue_size)
        self._reset_metrics()
        self.state, self.error = "WAITING_MEDIA", None
        self.tasks = [
            asyncio.create_task(self._produce()),
            asyncio.create_task(self._decode()),
            asyncio.create_task(self._analyze()),
        ]

    async def start(self):
        async with self.control:
            await self._stop()
            config = (await asyncio.to_thread(self.repo.config)).model_copy(
                update={"enabled": True}
            )
            await self._start(config)
            await asyncio.to_thread(self.repo.save_config, config)

    async def _stop(self):
        self.halt.set()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks = []
        await self.processor.close()
        self.latest_frame = self.preview_frame = None
        self.preview_token = None
        self.preview_expires = 0
        self.detector = None
        self.frames_discarded += self.frame_queue.qsize()
        self.segments_discarded += self.segment_queue.qsize()
        while not self.frame_queue.empty():
            self.frame_queue.get_nowait()
        while not self.segment_queue.empty():
            self.segment_queue.get_nowait()

    async def stop(self, *, persist=True):
        async with self.control:
            await self._stop()
            self.state, self.error = "STOPPED", None
            if persist:
                self.config = (await asyncio.to_thread(self.repo.config)).model_copy(
                    update={"enabled": False}
                )
                await asyncio.to_thread(self.repo.save_config, self.config)

    async def close(self):
        await self.stop(persist=False)

    async def update_config(self, config: VisionConfig):
        async with self.control:
            await self._stop()
            self.config = config
            self.profile = await asyncio.to_thread(self.repo.profile, config.profile_id)
            await asyncio.to_thread(self.repo.save_config, config)
            self.state, self.error = "DISABLED", None
            if config.enabled:
                await self._start(config)

    async def update_highlights(self, config):
        """Change optional analysis without stopping capture, OCR or clip workers."""
        async with self.control:
            current = await asyncio.to_thread(self.repo.config)
            self.config = current.model_copy(update={"highlights": config})
            await asyncio.to_thread(self.repo.save_config, self.config)
            if self.profile:
                self.activity = ActivityAnalyzer(config, self.profile)
            self.extractor.audio_enabled = config.audio_enabled
            self.extractor.audio_disabled = False
            self.extractor.audio_failures = self.extractor.audio_slow = 0
            self.extractor.audio_error = None

    async def _produce(self):
        # Revisit the checkpoint segment; skip only committed frames in _decode.
        cursor = (await asyncio.to_thread(self.repo.watermark, self.profile.id))[0] - 1
        while not self.halt.is_set():
            try:
                rows = await asyncio.to_thread(self.capture.store.analysis_candidates)
                for row in rows:
                    if row["id"] <= cursor:
                        continue
                    cursor = row["id"]
                    if self.segment_queue.full():
                        self.segment_queue.get_nowait()
                        self.segments_discarded += 1
                    self.segment_queue.put_nowait(row)
                await asyncio.sleep(0.2)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.error = "vision_storage_unavailable"
                self.state = "DEGRADED"
                await asyncio.sleep(1)

    async def _decode(self):
        consecutive_errors = 0
        while not self.halt.is_set():
            try:
                row = await asyncio.wait_for(self.segment_queue.get(), timeout=0.5)
            except TimeoutError:
                continue
            try:
                frames = await self.extractor.extract(row, self.config.fps)
                watermark = await asyncio.to_thread(self.repo.watermark, self.profile.id)
                consecutive_errors = 0
                for frame in frames:
                    if frame.key <= watermark:
                        continue
                    self.latest_frame = frame
                    if self.frame_queue.full():
                        self.frame_queue.get_nowait()
                        self.frames_discarded += 1
                    self.frame_queue.put_nowait(frame)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                category = (
                    exc.category if isinstance(exc, VisionError) else "frame_extraction_failed"
                )
                self.last_extraction_error = category
                self.segments_discarded += 1
                if category == "segment_expired":
                    self.expired_segments += 1
                    continue
                self.extraction_failures += 1
                consecutive_errors += 1
                self.state, self.error = "DEGRADED", category
                if consecutive_errors >= 3:
                    self.state = "ERROR"
                    self.halt.set()
                    return
                await asyncio.sleep(0.5 * 2 ** (consecutive_errors - 1))

    async def _analyze(self):
        consecutive_errors = 0
        watermark = await asyncio.to_thread(self.repo.watermark, self.profile.id)
        while not self.halt.is_set():
            try:
                frame = await asyncio.wait_for(self.frame_queue.get(), timeout=0.5)
            except TimeoutError:
                continue
            if frame.key <= watermark:
                continue
            try:
                if self.activity:
                    await asyncio.to_thread(self.activity.observe, frame)
                observations = await self.processor.analyze(frame, self.profile)
                events = self.detector.observe(frame, observations)
                if self.activity:
                    events = [
                        event.model_copy(
                            update={
                                "evidence": {
                                    **event.evidence,
                                    "highlights": self.activity.evidence(event),
                                }
                            }
                        )
                        if event.type == "SCORE_CHANGED"
                        else event
                        for event in events
                    ]
                self.events_detected += await asyncio.to_thread(
                    self.repo.record_frame, self.profile.id, frame, events
                )
                watermark = frame.key
                self.frames_processed += 1
                self.last_latency = time.monotonic() - frame.queued_at
                self.maximum_latency = max(self.maximum_latency, self.last_latency)
                self.observations = observations
                self.state, self.error = "ANALYZING", None
                consecutive_errors = 0
            except asyncio.CancelledError:
                raise
            except Exception:
                self.ocr_failures += 1
                self.frames_discarded += 1
                consecutive_errors += 1
                self.state, self.error = "DEGRADED", "ocr_processing_failed"
                if consecutive_errors >= 3:
                    self.state = "ERROR"
                    self.halt.set()
                    return
                await asyncio.sleep(2 ** (consecutive_errors - 1))

    def dependencies(self):
        return diagnostics(getattr(self.capture, "toolchain", None))

    def status(self):
        frame = self.latest_frame
        return {
            "capture_state": getattr(self.capture, "state", "UNKNOWN"),
            "frame_age_seconds": time.monotonic() - frame.queued_at if frame else None,
            "state": self.state,
            "highlights": {
                **(self.activity.status() if self.activity else {"error": None, "frames": 0}),
                "audio_error": self.extractor.audio_error,
                "audio_disabled": self.extractor.audio_disabled,
                "audio_seconds": self.extractor.audio_seconds,
            },
            "error": self.error,
            "profile_id": self.config.profile_id,
            "calibration": self.profile.calibration if self.profile else "UNCALIBRATED",
            "frames_processed": self.frames_processed,
            "frames_discarded": self.frames_discarded,
            "segments_discarded": self.segments_discarded,
            "extraction_failures": self.extraction_failures,
            "expired_segments": self.expired_segments,
            "last_extraction_error": self.last_extraction_error,
            "ocr_failures": self.ocr_failures,
            "frame_queue": self.frame_queue.qsize(),
            "segment_queue": self.segment_queue.qsize(),
            "events_detected": self.events_detected,
            "last_processing_latency_seconds": self.last_latency,
            "maximum_processing_latency_seconds": self.maximum_latency,
            "score": list(self.detector.baseline)
            if self.detector and self.detector.baseline
            else None,
            "observations": self.observations,
            "engine": self.processor.engine,
            "last_pts": frame.pts if frame else None,
        }

    async def preview(self):
        try:
            import cv2
            import numpy as np

            frame = self.latest_frame
            if frame is None or time.monotonic() - frame.queued_at > 15:
                rows = await asyncio.to_thread(self.capture.store.analysis_candidates, 1)
                if not rows:
                    raise VisionError("preview_media_unavailable")
                frame = (await self.extractor.extract(rows[-1], self.config.fps))[-1]
            image = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
            ok, jpeg = cv2.imencode(
                ".jpg", cv2.cvtColor(image, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85]
            )
            if not ok or len(jpeg) > 500000:
                raise VisionError("preview_too_large")
            self.preview_frame = frame
            self.preview_token = uuid4().hex
            self.preview_expires = time.monotonic() + 60
            return {
                "frame_id": self.preview_token,
                "image": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
                "width": frame.width,
                "height": frame.height,
                "pts": frame.pts,
                "stream_id": frame.stream_id,
                "epoch": frame.epoch,
                "timeline_group": frame.timeline_group,
                "sequence": frame.sequence,
            }
        except VisionError:
            raise
        except Exception:
            raise VisionError("preview_unavailable") from None

    async def calibrate(self, frame_id: str, profile: Profile, save: bool):
        if (
            frame_id != self.preview_token
            or time.monotonic() > self.preview_expires
            or self.preview_frame is None
        ):
            raise VisionError("preview_expired")
        if not profile.regions:
            raise VisionError("profile_regions_missing")
        frame = self.preview_frame
        # User calibration is configuration, not validation of a real game's HUD.
        profile = profile.model_copy(
            update={
                "calibration": "SYNTHETIC"
                if profile.id == "synthetic-scoreboard"
                else "USER_CONFIGURED"
            }
        )
        observations = await self.processor.analyze(frame, profile, preview=True)
        if save:
            try:
                await asyncio.to_thread(self.repo.save_profile, profile)
            except ValueError:
                raise VisionError("profile_limit") from None
            if self.tasks and self.config.profile_id == profile.id:
                await self.start()
        return {
            "profile": profile.model_dump(),
            "observations": observations,
            "saved": save,
            "pts": frame.pts,
        }
