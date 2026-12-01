import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.test_capture_storage import add_segment, make_store
from volleycuts.clips.winfiles import managed_directories
from volleycuts.vision.frames import FrameExtractor
from volleycuts.vision.models import VisionError


@pytest.mark.parametrize("outcome", ["success", "invalid_pts", "process_failure", "cancelled"])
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
        if outcome == "cancelled":
            task = asyncio.create_task(extractor.extract(row, 3))
            await asyncio.wait_for(entered.wait(), 3)
            task.cancel()
            assert isinstance(
                (await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError
            )
        elif outcome == "success":
            result = await extractor.extract(row, 3)
            assert [f.pts for f in result] == [i / 3 for i in range(6)]
            assert all(
                f.context == ("broadcaster-1", "stream-1", "a" * 32, "a" * 32) for f in result
            )
            assert all(f.segment_id == row["id"] and f.sequence == 0 for f in result)
        else:
            with pytest.raises(VisionError):
                await extractor.extract(row, 3)
        assert store.summary()["reserved_segments"] == 0
        assert (root / "originals" / row["relative_path"]).is_file()
        assert extractor.tree is None

    asyncio.run(exercise())
