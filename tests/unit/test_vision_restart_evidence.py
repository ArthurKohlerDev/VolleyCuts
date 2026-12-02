"""Evidence for the pre-existing cancellation and checkpoint behavior."""

import asyncio
from types import SimpleNamespace

from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import Frame, VisionConfig, VisualEvent
from volleycuts.vision.service import VisionService


def test_cancelled_analysis_can_restart_before_checkpoint(tmp_path):
    async def exercise():
        repo = VisionRepository(initialize_database(tmp_path))
        repo.initialize()
        repo.save_config(VisionConfig(profile_id="synthetic-scoreboard"))
        capture = SimpleNamespace(store=SimpleNamespace(analysis_candidates=lambda: [{"id": 1}]))
        service = VisionService(capture, repo)
        entered = asyncio.Event()
        completed = asyncio.Event()
        attempts = []
        frame = Frame("b", "s", "e", "g", 1, 1, 0, 1.0, 4, 4, bytes(48))

        class Processor:
            engine = "synthetic-mock"

            async def ready(self):
                pass

            async def close(self):
                pass

            async def analyze(self, current, profile):
                attempts.append(current.key)
                if len(attempts) == 1:
                    entered.set()
                    await asyncio.Event().wait()
                completed.set()
                return []

        async def extract(row, fps):
            return [frame]

        service.processor = Processor()
        service.extractor = SimpleNamespace(extract=extract)
        service.dependencies = lambda: {"synthetic": {"available": True}}
        await service.start_app()
        await service.start()
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            assert repo.watermark("synthetic-scoreboard") == (0, -1)
            await service.stop()
            await service.start()
            async with asyncio.timeout(5):
                await completed.wait()
                while repo.watermark("synthetic-scoreboard") != frame.key:
                    await asyncio.sleep(0.01)
            assert attempts == [frame.key, frame.key]
            assert repo.events() == []
        finally:
            await service.close()

    asyncio.run(exercise())


def test_duplicate_record_frame_does_not_duplicate_persisted_event(tmp_path):
    repo = VisionRepository(initialize_database(tmp_path))
    repo.initialize()
    frame = Frame("b", "s", "e", "g", 1, 1, 0, 1.0, 4, 4, bytes(48))
    event = VisualEvent(
        id="same-id",
        type="VISUAL_MARKER",
        broadcaster_id="b",
        stream_id="s",
        epoch="e",
        timeline_group="g",
        pts=1.0,
        confidence=0.9,
        source="fixture",
        detector_version="test",
        evidence={},
    )
    assert repo.record_frame("synthetic-scoreboard", frame, [event]) == 1
    assert repo.record_frame("synthetic-scoreboard", frame, [event]) == 0
    assert len(repo.events()) == 1
