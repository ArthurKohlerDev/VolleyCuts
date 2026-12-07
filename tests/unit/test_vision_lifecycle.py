"""Queue pressure, optional engines, and restart checkpoints."""

import asyncio
from types import SimpleNamespace

import pytest

from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import Frame, VisionConfig, VisionError
from volleycuts.vision.service import VisionService


def test_slow_detector_drops_frames_with_bounded_queues_and_no_duplicate_processing(tmp_path):
    async def exercise():
        database = initialize_database(tmp_path)
        repo = VisionRepository(database)
        repo.initialize()
        repo.save_config(VisionConfig(profile_id="synthetic-scoreboard", frame_queue_size=2))
        capture = SimpleNamespace(
            store=SimpleNamespace(analysis_candidates=lambda: [{"id": i} for i in range(1, 5)])
        )
        service = VisionService(capture, repo)
        analyzed = []

        class SlowProcessor:
            engine = "synthetic-mock"

            async def ready(self):
                pass

            async def close(self):
                pass

            async def analyze(self, frame, profile):
                analyzed.append(frame.key)
                await asyncio.sleep(0.03)
                return [
                    {"id": "team-a", "value": 10, "accepted": True, "confidence": 0.99},
                    {"id": "team-b", "value": 8, "accepted": True, "confidence": 0.99},
                ]

        async def extract(row, fps):
            return [
                Frame(
                    "b",
                    "s",
                    "a" * 32,
                    "g",
                    row["id"],
                    row["id"],
                    i,
                    row["id"] * 2 + i / 3,
                    4,
                    4,
                    bytes(48),
                )
                for i in range(6)
            ]

        service.processor = SlowProcessor()
        service.extractor = SimpleNamespace(extract=extract)
        service.dependencies = lambda: {"all": {"available": True}}
        await service.start_app()
        await service.start()
        try:
            await asyncio.sleep(0.4)
            assert service.frames_processed > 0 and service.frames_discarded > 0
            assert service.frame_queue.qsize() <= 2 and service.segment_queue.qsize() <= 2
            assert service.segments_discarded > 0
            assert len(set(analyzed)) == len(analyzed)
            assert repo.events() == []
            watermark = repo.watermark("synthetic-scoreboard")
            await service.stop()
            await service.start()
            await asyncio.sleep(0.2)
            assert repo.watermark("synthetic-scoreboard") >= watermark
            assert len(set(analyzed)) == len(analyzed)
        finally:
            await service.close()

    asyncio.run(exercise())


def test_missing_dependencies_preserve_app_start_and_report_unavailable(tmp_path):
    async def exercise():
        path = initialize_database(tmp_path)
        repo = VisionRepository(path)
        repo.initialize()
        repo.save_config(VisionConfig(enabled=True, profile_id="synthetic-scoreboard"))
        service = VisionService(SimpleNamespace(), repo)
        service.dependencies = lambda: {"cv2": {"available": False}}
        await service.start_app()
        assert service.state == "UNAVAILABLE" and service.tasks == []
        with pytest.raises(VisionError, match="vision_dependencies_missing"):
            await service.start()
        await service.close()

    asyncio.run(exercise())


def test_restart_finishes_uncommitted_frames_in_checkpoint_segment(tmp_path):
    async def exercise():
        path = initialize_database(tmp_path)
        repo = VisionRepository(path)
        repo.initialize()
        profile_id = "synthetic-scoreboard"
        repo.save_config(VisionConfig(profile_id=profile_id))
        checkpoint = Frame("b", "s", "e", "g", 3, 2, 1, 6.333, 4, 4, bytes(48))
        repo.record_frame(profile_id, checkpoint, [])
        capture = SimpleNamespace(store=SimpleNamespace(analysis_candidates=lambda: [{"id": 3}]))
        service = VisionService(capture, repo)
        keys = []

        class Processor:
            engine = "synthetic-mock"

            async def ready(self):
                pass

            async def close(self):
                pass

            async def analyze(self, frame, profile):
                keys.append(frame.key)
                return []

        async def extract(row, fps):
            return [
                Frame("b", "s", "e", "g", 3, 2, i, 6 + i / 3, 4, 4, bytes(48)) for i in range(6)
            ]

        service.processor = Processor()
        service.extractor = SimpleNamespace(extract=extract)
        service.dependencies = lambda: {"all": {"available": True}}
        await service.start_app()
        await service.start()
        try:
            async with asyncio.timeout(3):
                while service.frames_processed < 4:
                    await asyncio.sleep(0.01)
            assert keys == [(3, 2), (3, 3), (3, 4), (3, 5)]
        finally:
            await service.close()

    asyncio.run(exercise())
