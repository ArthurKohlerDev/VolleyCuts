import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.test_capture_storage import add_segment, make_store
from volleycuts.clips.winfiles import managed_directories
from volleycuts.vision.frames import FrameExtractor
from volleycuts.vision.models import VisionError


@pytest.mark.parametrize(
    "outcome",
    ["success", "invalid_pts", "process_failure", "cancelled", "audio_success", "audio_failure"],
)
def test_frame_extraction_holds_and_releases_the_segment_lease(tmp_path, monkeypatch, outcome):
    async def exercise():
        from volleycuts.vision import frames

        store, _ = make_store(tmp_path)
        root = tmp_path / "capture"
        with managed_directories(root):
            pass
        add_segment(store, root, "a" * 32, 0, 0)
        row = store.analysis_candidates()[0]
        entered = asyncio.Event()

        async def command(tree, args, **kwargs):
            assert store.summary()["reserved_segments"] == 1
            assert store.claim_oldest_eligible() is None
            entered.set()
            if outcome == "cancelled":
                await asyncio.Event().wait()
            if outcome == "process_failure":
                raise VisionError("media_process_failed")
            if "f32le" in args:
                if outcome == "audio_failure":
                    raise TimeoutError()
                import numpy as np

                assert kwargs["maximum"] == 192000 and kwargs["timeout"] == 2
                return np.full(16000, 0.1, dtype="<f4").tobytes()
            if "-show_frames" in args:
                pts = [float("nan")] if outcome == "invalid_pts" else [i / 3 for i in range(6)]
                return json.dumps(
                    {"frames": [{"best_effort_timestamp_time": p} for p in pts]}
                ).encode()
            return bytes(960 * 540 * 3 * 6)

        monkeypatch.setattr(frames, "command", command)
        extractor = FrameExtractor(
            SimpleNamespace(
                store=store, toolchain=SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe")
            )
        )
        extractor.audio_enabled = outcome.startswith("audio_")
        if outcome == "cancelled":
            task = asyncio.create_task(extractor.extract(row, 3))
            await asyncio.wait_for(entered.wait(), 3)
            task.cancel()
            assert isinstance(
                (await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError
            )
        elif outcome in {"success", "audio_success", "audio_failure"}:
            result = await extractor.extract(row, 3)
            assert [f.pts for f in result] == [i / 3 for i in range(6)]
            assert all(
                f.context == ("broadcaster-1", "stream-1", "a" * 32, "a" * 32) for f in result
            )
            assert all(f.segment_id == row["id"] and f.sequence == 0 for f in result)
            if outcome == "audio_success":
                assert result[0].audio and result[0].audio_error is None
            if outcome == "audio_failure":
                assert not result[0].audio and result[0].audio_error == "audio_unavailable"
                await extractor.extract(row, 3)
                await extractor.extract(row, 3)
                assert extractor.audio_disabled
        else:
            with pytest.raises(VisionError):
                await extractor.extract(row, 3)
        assert store.summary()["reserved_segments"] == 0
        assert (root / "originals" / row["relative_path"]).is_file()
        assert extractor.tree is None

    asyncio.run(exercise())


def test_overlapping_pts_reserves_one_segment_instead_of_ambiguous_window(tmp_path, monkeypatch):
    async def exercise():
        from volleycuts.vision import frames

        store, _ = make_store(tmp_path)
        root = tmp_path / "capture"
        with managed_directories(root):
            pass
        add_segment(store, root, "a" * 32, 0, 0)
        add_segment(store, root, "a" * 32, 1, 1.999667)
        row = store.analysis_candidates()[-1]
        previous = store.reserve_window(
            epoch=row["epoch"], start=row["video_start"], end=row["video_end"]
        )
        assert len(previous["segments"]) == 2, "reproduce the old ambiguous reservation"
        store.release_reservation(previous["token"])

        async def command(tree, args, **kwargs):
            assert store.summary()["reserved_segments"] == 1
            if "-show_frames" in args:
                return json.dumps(
                    {
                        "frames": [
                            {"best_effort_timestamp_time": row["video_start"] + i / 3}
                            for i in range(6)
                        ]
                    }
                ).encode()
            return bytes(960 * 540 * 3 * 6)

        monkeypatch.setattr(frames, "command", command)
        extractor = FrameExtractor(
            SimpleNamespace(
                store=store, toolchain=SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe")
            )
        )
        result = await extractor.extract(row, 3)
        assert result and all(f.segment_id == row["id"] for f in result)
        assert store.summary()["reserved_segments"] == 0

    asyncio.run(exercise())


def test_segment_retired_before_reservation_is_an_expected_expiration(tmp_path):
    async def exercise():
        store, _ = make_store(tmp_path)
        root = tmp_path / "capture"
        with managed_directories(root):
            pass
        add_segment(store, root, "a" * 32, 0, 0)
        row = store.analysis_candidates()[0]
        assert store.claim_oldest_eligible()["id"] == row["id"]
        extractor = FrameExtractor(SimpleNamespace(store=store))
        with pytest.raises(VisionError) as caught:
            await extractor.extract(row, 3)
        assert caught.value.category == "segment_expired"
        assert store.summary()["reserved_segments"] == 0

    asyncio.run(exercise())


@pytest.mark.parametrize("phase", ["probe", "decode"])
def test_process_timeouts_keep_the_phase_and_release_the_lease(tmp_path, monkeypatch, phase):
    async def exercise():
        from volleycuts.vision import frames

        store, _ = make_store(tmp_path)
        root = tmp_path / "capture"
        with managed_directories(root):
            pass
        add_segment(store, root, "a" * 32, 0, 0)
        row = store.analysis_candidates()[0]

        async def command(tree, args, **kwargs):
            if "-show_frames" in args and phase == "decode":
                return json.dumps(
                    {"frames": [{"best_effort_timestamp_time": i / 3} for i in range(6)]}
                ).encode()
            raise TimeoutError()

        monkeypatch.setattr(frames, "command", command)
        extractor = FrameExtractor(
            SimpleNamespace(
                store=store, toolchain=SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe")
            )
        )
        with pytest.raises(VisionError) as caught:
            await extractor.extract(row, 3)
        assert caught.value.category == "frame_" + phase + "_timeout"
        assert store.summary()["reserved_segments"] == 0

    asyncio.run(exercise())


def test_ten_thousand_sampled_frames_do_not_wedge_after_expired_segments():
    from volleycuts.vision.service import VisionService

    async def exercise():
        service = VisionService(SimpleNamespace(), SimpleNamespace(watermark=lambda _: (0, -1)))
        service.profile = SimpleNamespace(id="synthetic")
        service.state = "ANALYZING"

        async def extract(row, fps):
            if row["id"] % 1000 == 0:
                raise VisionError("segment_expired")
            return [SimpleNamespace(key=(row["id"], 0))]

        service.extractor.extract = extract
        decoder = asyncio.create_task(service._decode())
        for index in range(1, 10051):
            await service.segment_queue.put({"id": index})
        while service.latest_frame is None or service.latest_frame.key[0] < 10050:
            await asyncio.sleep(0)
        service.halt.set()
        decoder.cancel()
        await asyncio.gather(decoder, return_exceptions=True)
        assert service.expired_segments == 10
        assert service.extraction_failures == 0 and service.state == "ANALYZING"
        assert service.frame_queue.qsize() <= 6 and service.frames_discarded > 10000

    asyncio.run(exercise())
