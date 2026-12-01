"""Real capture, OCR, circular retention, manual rendering, and reconnection."""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
import httpx
from fastapi import FastAPI

from tests.fixtures.vision import make_source
from tests.integration.test_capture_rendering import OfflineMonitor, _sample_render_processes
from volleycuts.capture.runner import Toolchain
from volleycuts.capture.service import CaptureService
from volleycuts.capture.rendering import LocalClipService
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import VisionConfig
from volleycuts.vision.service import VisionService
from volleycuts.web.vision import vision_router


@pytest.mark.skipif(
    not (
        os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR") and os.environ.get("VOLLEYCUTS_TESSDATA_DIR")
    ),
    reason="media/OCR test tools not configured",
)
def test_integrated_synthetic_vision_preserves_capture_and_manual_clips(tmp_path, monkeypatch):
    async def exercise():
        from volleycuts.capture import rendering

        render_trees = []
        original_tree = rendering.ProcessTree

        class TrackingTree(original_tree):
            def __init__(self):
                super().__init__()
                render_trees.append(self)

        monkeypatch.setattr(rendering, "ProcessTree", TrackingTree)
        database = initialize_database(tmp_path)
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"]).resolve()
        tools = Toolchain("python", tools_dir / "ffmpeg.exe", tools_dir / "ffprobe.exe")
        capture = CaptureService(
            CaptureStore(database), OfflineMonitor(), tmp_path, environment="test", toolchain=tools
        )
        capture.update_config(
            {
                "enabled": True,
                "consent": True,
                "auto_start": False,
                "quality": "720p",
                "buffer_seconds": 15,
                "max_bytes": 64 * 1024**2,
                "min_free_bytes": 0,
                "directory": "",
            }
        )
        clips = ClipRepository(database)
        local = LocalClipService(capture, clips, tmp_path)
        repo = VisionRepository(database)
        vision = VisionService(capture, repo)
        source = make_source(tmp_path / "synthetic-input", seconds=64)
        resources = {"cpu_seconds": 0.0, "peak_working_set_bytes": 0, "last_cpu": {}}
        main_tree = SimpleNamespace(processes=[SimpleNamespace(pid=os.getpid())])
        _sample_render_processes([main_tree], resources)
        resources["cpu_seconds"] = 0.0
        deliveries = {}
        first_pts = None
        manual = None
        started = time.monotonic()
        all_trees = []
        try:
            await vision.start_app()
            await vision.update_config(VisionConfig(profile_id="synthetic-scoreboard"))
            await local.start()
            await vision.start()
            if vision.processor.tree:
                all_trees.append(vision.processor.tree)
            capture_requested = time.monotonic()
            await capture.start_synthetic(source=source)
            all_trees.append(capture.runner.tree)
            deadline = time.monotonic() + 70
            while time.monotonic() < deadline:
                current = [main_tree, *render_trees]
                if capture.runner:
                    current.append(capture.runner.tree)
                if vision.processor.tree:
                    current.append(vision.processor.tree)
                if vision.extractor.tree:
                    current.append(vision.extractor.tree)
                    all_trees.append(vision.extractor.tree)
                _sample_render_processes(current, resources)
                rows = capture.store.analysis_candidates()
                if first_pts is None and rows:
                    first_pts = rows[0]["video_start"]
                events = repo.events(100)
                for event in events:
                    deliveries.setdefault(event["id"], time.monotonic() - capture_requested)
                changes = [e for e in events if e["type"] == "SCORE_CHANGED"]
                if changes and manual is None and capture.status()["continuous_seconds"] >= 5:
                    manual = await local.request_last("vision-manual-clip", 5)
                if (
                    len(changes) >= 4
                    and any(e["type"] == "VISUAL_MARKER" for e in events)
                    and vision.latest_frame
                    and vision.latest_frame.pts >= first_pts + 36
                    and manual
                    and (await local.get(manual["id"]))["state"] == "READY"
                ):
                    break
                assert capture.state == "CAPTURING", capture.status()
                assert vision.state != "ERROR", vision.status()
                await asyncio.sleep(0.05)
            else:
                pytest.fail(f"synthetic vision timeout: {vision.status()}, events={repo.events()}")
            events = repo.events(100)
            changes = sorted(
                [e for e in events if e["type"] == "SCORE_CHANGED"], key=lambda e: e["pts"]
            )
            expected = [
                (6, [11, 8], "INCREMENT"),
                (12, [0, 0], "RESET"),
                (18, [1, 0], "INCREMENT"),
                (34, [2, 0], "INCREMENT"),
            ]
            assert len(changes) == len(expected), [(e["pts"], e["evidence"]) for e in changes]
            for event, (pts, score, kind) in zip(changes, expected):
                assert abs(event["pts"] - (first_pts + pts)) <= 0.4
                assert event["evidence"]["current"] == score
                assert event["evidence"]["change_kind"] == kind
            markers = [e for e in events if e["type"] == "VISUAL_MARKER"]
            assert len(markers) == 1 and abs(markers[0]["pts"] - (first_pts + 8)) <= 0.4
            assert len({e["id"] for e in events}) == len(events)
            clip = clips.get(manual["id"])
            assert clip["state"] == "READY" and clip["origin"] == "LOCAL_CAPTURE"
            assert abs(clip["actual_duration"] - 5) < 0.25
            assert (Path(clip["storage_root"]) / clip["relative_path"]).is_file()
            assert len(clips.list()) == 1  # Events never create automatic clips.
            assert capture.store.summary()["removed_segments"] > 0
            before = vision.status()
            assert before["frames_processed"] >= 60
            assert before["frame_queue"] <= 6 and before["segment_queue"] <= 2
            assert before["ocr_failures"] == 0 and before["extraction_failures"] == 0
            calibration_app = FastAPI()
            calibration_app.include_router(vision_router(vision))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=calibration_app), base_url="http://127.0.0.1:8000"
            ) as client:
                preview = (await client.get("/api/v1/vision/preview")).json()
                assert preview["image"].startswith("data:image/jpeg;base64,")
                user_profile = vision.profile.model_copy(
                    update={"id": "fixture-user", "name": "Synthetic calibration fixture"}
                )
                result = await client.post(
                    "/api/v1/vision/calibrate",
                    json={
                        "frame_id": preview["frame_id"],
                        "profile": user_profile.model_dump(),
                        "save": True,
                    },
                )
                assert result.status_code == 200
                value = result.json()
                assert value["saved"] and value["profile"]["calibration"] == "USER_CONFIGURED"
                assert value["observations"][0]["processed"].startswith("data:image/png;base64,")
                assert repo.profile("fixture-user").calibration == "USER_CONFIGURED"
                assert "data:image" not in str(vision.status())
            latency = [deliveries[e["id"]] - (e["pts"] - first_pts) for e in changes]
            original_epoch = vision.latest_frame.epoch
            await capture.stop(manual=False)
            await capture.start_synthetic(source=source)
            async with asyncio.timeout(20):
                while not (
                    vision.latest_frame
                    and vision.latest_frame.epoch != original_epoch
                    and vision.detector.baseline == (10, 8)
                ):
                    await asyncio.sleep(0.05)
            new_epoch = vision.latest_frame.epoch
            new_rows = [r for r in capture.store.analysis_candidates() if r["epoch"] == new_epoch]
            new_start = new_rows[0]["video_start"]
            assert not [
                e
                for e in repo.events()
                if e["epoch"] == new_epoch
                and e["type"] == "SCORE_CHANGED"
                and e["pts"] < new_start + 5.5
            ]
            print(
                "Synthetic visual service: "
                + str(
                    {
                        "expected_score_changes": 4,
                        "detected_score_changes": len(changes),
                        "expected_markers": 1,
                        "detected_markers": len(markers),
                        "false_positives": 0,
                        "false_negatives": 0,
                        "pts_tolerance_seconds": 0.4,
                        "source_start_detection_latency_seconds": [round(x, 3) for x in latency],
                        "frames_processed": before["frames_processed"],
                        "frames_discarded": before["frames_discarded"],
                        "segments_discarded": before["segments_discarded"],
                        "maximum_processing_latency_seconds": round(
                            before["maximum_processing_latency_seconds"], 3
                        ),
                        "sampled_process_cpu_seconds": round(resources["cpu_seconds"], 3),
                        "largest_process_peak_working_set_bytes": resources[
                            "peak_working_set_bytes"
                        ],
                        "retained_bytes": capture.store.summary()["bytes"],
                        "manual_clip_bytes": clip["file_size"],
                        "elapsed_seconds": round(time.monotonic() - started, 2),
                    }
                ),
                flush=True,
            )
        finally:
            if vision.processor.tree:
                all_trees.append(vision.processor.tree)
            await vision.close()
            await local.close()
            await capture.close()
            assert capture.store.summary()["reserved_segments"] == 0
            assert all(
                p.returncode is not None
                for tree in all_trees + render_trees
                for p in tree.processes
            )

    asyncio.run(exercise())
