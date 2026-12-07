"""Real local Tesseract over generated images, never a real game's HUD."""

import asyncio
import os

import pytest

from tests.fixtures.vision import scoreboard
from volleycuts.vision.models import Frame, initial_profiles
from volleycuts.vision.processes import OCRProcess


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TESSDATA_DIR"), reason="OCR model not configured"
)
@pytest.mark.parametrize(
    "size,contrast", [((640, 360), 255), ((1280, 720), 255), ((960, 540), 160)]
)
def test_real_ocr_respects_normalized_regions_and_contrast(size, contrast):
    async def exercise():
        # Frame extraction is bounded to 960×540 before reaching the worker.
        import cv2

        image = scoreboard(10, 8, width=size[0], height=size[1], contrast=contrast)
        if image.shape[1] > 960:
            image = cv2.resize(image, (960, 540))
        frame = Frame(
            "synthetic",
            "synthetic",
            "a" * 32,
            "group",
            1,
            0,
            0,
            1.4,
            image.shape[1],
            image.shape[0],
            image.tobytes(),
        )
        worker = OCRProcess()
        try:
            result = await worker.analyze(frame, initial_profiles()[1], preview=True)
            assert [value["value"] for value in result[:2]] == [10, 8]
            assert all(value["accepted"] and value["confidence"] >= 0.7 for value in result[:2])
            assert result[0]["original"].startswith("data:image/png;base64,")
            assert result[0]["processed"].startswith("data:image/png;base64,")
        finally:
            tree = worker.tree
            await worker.close()
            assert tree is None or not tree.processes

    asyncio.run(exercise())


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TESSDATA_DIR"), reason="OCR model not configured"
)
def test_real_ocr_menu_and_partially_obscured_score_are_not_confirmed_changes():
    async def exercise():
        from volleycuts.vision.detectors import VisualDetector

        profile = initial_profiles()[1]
        detector = VisualDetector(profile)
        worker = OCRProcess()
        events = []
        try:
            for index in range(12):
                image = scoreboard(10, 8, occluded=3 <= index < 6, menu=6 <= index < 9)
                frame = Frame(
                    "s", "s", "a" * 32, "g", 1, 0, index, index / 3, 640, 360, image.tobytes()
                )
                observations = await worker.analyze(frame, profile)
                events.extend(detector.observe(frame, observations))
            assert events == []
        finally:
            await worker.close()

    asyncio.run(exercise())


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TESSDATA_DIR"), reason="OCR model not configured"
)
def test_real_ocr_zero_reset_and_increment_digits():
    async def exercise():
        worker = OCRProcess()
        try:
            for a, b in ((0, 0), (1, 0), (2, 0), (10, 8)):
                image = scoreboard(a, b)
                f = Frame("synthetic", "s", "a" * 32, "g", 1, 0, 0, 1.4, 640, 360, image.tobytes())
                result = await worker.analyze(f, initial_profiles()[1])
                assert [(r["value"], r["accepted"]) for r in result[:2]] == [(a, True), (b, True)]
        finally:
            await worker.close()

    asyncio.run(exercise())
