"""Real synthetic capture -> OCR event -> score -> reserved local MP4."""

import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.fixtures.highlights import make_source
from tests.fixtures.local_drive import mapped_local_drive
from tests.integration.test_capture_rendering import OfflineMonitor, _sample_render_processes
from types import SimpleNamespace
import time
from volleycuts.scoring.engine import ScoreSignal, score_signal
from volleycuts.vision.models import VisualEvent
from volleycuts.capture.rendering import LocalClipService
from volleycuts.capture.runner import Toolchain
from volleycuts.capture.service import CaptureService
from volleycuts.scoring.repository import AutomationRepository
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import VisionConfig, HighlightConfig
from volleycuts.vision.service import VisionService

pytestmark = pytest.mark.skipif(
    not (
        os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR") and os.environ.get("VOLLEYCUTS_TESSDATA_DIR")
    ),
    reason="synthetic FFmpeg/OCR tools not configured",
)


@pytest.fixture(params=["default", "mapped-drive"], ids=["default-storage", "another-drive-letter"])
def clip_destination(request, tmp_path):
    if request.param == "default":
        yield None
    else:
        with mapped_local_drive(tmp_path / "isolated-drive-backing") as root:
            yield root / "VolleyCuts" / "Clipes"


def test_highlights_export_reviewable_mp4_during_capture_and_measure_resources(
    tmp_path, clip_destination
):
    async def exercise():
        database = initialize_database(tmp_path)
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"]).resolve()
        tools = Toolchain("python", tools_dir / "ffmpeg.exe", tools_dir / "ffprobe.exe")
        capture = CaptureService(
            CaptureStore(database),
            OfflineMonitor(),
            tmp_path,
            environment="test",
            toolchain=tools,
        )
        capture.update_config(
            {
                "enabled": True,
                "consent": True,
                "auto_start": False,
                "quality": "720p",
                "buffer_seconds": 60,
                "max_bytes": 512 * 1024**2,
                "min_free_bytes": 0,
                "directory": "",
            }
        )
        clips = ClipRepository(database)
        local = LocalClipService(capture, clips, tmp_path)
        if clip_destination is not None:
            await local.configure_storage(
                directory=str(clip_destination), storage_limit=1024**3, min_free_bytes=0
            )
        vision_repo = VisionRepository(database)
        vision = VisionService(capture, vision_repo)
        automation_repo = AutomationRepository(database)
        automation = ScoreAutomationService(capture, vision, local, automation_repo)
        source = make_source(tmp_path / "synthetic-scoreboard", seconds=80)
        resources = {"cpu_seconds": 0.0, "peak_working_set_bytes": 0, "last_cpu": {}}
        main = SimpleNamespace(processes=[SimpleNamespace(pid=os.getpid())])
        _sample_render_processes([main], resources)
        resources["cpu_seconds"] = 0.0
        sampling = True

        async def sample():
            while sampling:
                trees = [main]
                if capture.runner:
                    trees.append(capture.runner.tree)
                if vision.processor.tree:
                    trees.append(vision.processor.tree)
                if vision.extractor.tree:
                    trees.append(vision.extractor.tree)
                _sample_render_processes(trees, resources)
                await asyncio.sleep(0.05)

        sampler = asyncio.create_task(sample())
        started_at = time.monotonic()
        started_segments = 0
        automation_started = False
        try:
            print("automation_e2e: initializing OCR", flush=True)
            await vision.start_app()
            await vision.update_config(
                VisionConfig(
                    profile_id="synthetic-scoreboard",
                    highlights=HighlightConfig(audio_enabled=True),
                )
            )
            print("automation_e2e: starting render and detector", flush=True)
            await local.start()
            await vision.start()
            await automation.start()
            automation_started = True
            print("automation_e2e: starting synthetic capture", flush=True)
            await capture.start_synthetic(source=source)
            print("automation_e2e: waiting for score event", flush=True)

            first_pts = None
            deadline = asyncio.get_running_loop().time() + 35
            while asyncio.get_running_loop().time() < deadline:
                rows = await asyncio.to_thread(capture.store.timeline_rows)
                if rows:
                    first_pts = rows[0]["video_start"]
                changes = [e for e in vision_repo.events(100) if e["type"] == "SCORE_CHANGED"]
                if first_pts is not None and any(e["pts"] >= first_pts + 17 for e in changes):
                    break
                await asyncio.sleep(0.1)
            else:
                pytest.fail(f"synthetic detector did not emit a reference event: {vision.status()}")

            deadline = asyncio.get_running_loop().time() + 10
            while (
                capture.status()["continuous_seconds"] < 25
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.1)
            assert capture.status()["continuous_seconds"] >= 25
            print("automation_e2e: enabling after old-event checkpoint", flush=True)
            preactivation_event_ids = {event["id"] for event in changes}
            automation_repo.begin_match(label="Intervalo sintético", scope_kind="LIVE_WINDOW")
            await automation.configure(enabled=True, threshold=60, experimental=False)
            started_segments = capture.status()["segments"]
            assert automation_repo.cursor()[1] == max(changes, key=lambda e: e["pts"])["id"]

            deadline = asyncio.get_running_loop().time() + 55
            candidates = []
            while asyncio.get_running_loop().time() < deadline:
                candidates = await asyncio.to_thread(automation_repo.list, 50)
                finished = [c for c in candidates if c["state"] in {"SUCCEEDED", "FAILED"}]
                if finished:
                    selected = max(finished, key=lambda c: c["event_pts"])
                    if selected["event_pts"] >= first_pts + 30:
                        break
                await asyncio.sleep(0.15)
            else:
                pytest.fail(f"automation did not finish its synthetic candidate: {candidates}")

            candidate = selected
            print("automation_e2e: validating rendered media", flush=True)
            assert candidate["state"] == "SUCCEEDED", candidate
            assert 60 <= candidate["score"] <= 100
            assert candidate["assessment_version"] == "highlights-1"
            assert candidate["signal_confidence"]["ocr"] >= 0.7
            assert any(c["state"] == "REJECTED" for c in candidates)
            assert candidate["classification"] in {"bom", "excelente", "destaque"}
            assert candidate["reasons"]
            assert all(event["type"] == "SCORE_CHANGED" for event in candidate["events"])
            assert not any(
                preactivation_event_ids.intersection(event["id"] for event in item["events"])
                for item in candidates
            )
            assert candidate["first_pts"] <= candidate["event_pts"] <= candidate["last_pts"]
            job = await local.get(candidate["job_id"])
            clip = clips.get(candidate["job_id"])
            assert job["state"] == clip["state"] == "READY"
            assert job["mode"] == "EVENT"
            assert job["start_pts"] <= candidate["first_pts"]
            assert job["end_pts"] >= candidate["last_pts"]
            assert job["end_pts"] - job["start_pts"] == pytest.approx(30, abs=1e-6)
            assert clip["origin"] == "LOCAL_CAPTURE"
            if clip_destination is not None:
                assert Path(clip["storage_root"]) == clip_destination
                assert clip_destination.drive != tmp_path.drive
                assert not (local.root / "originals" / (clip["id"] + ".mp4")).exists()
            assert clip["approval"] == "PENDING_REVIEW"
            assert clip["actual_duration"] == pytest.approx(30, abs=0.25)
            media = Path(clip["storage_root"]) / clip["relative_path"]
            probe = subprocess.run(
                [
                    str(tools.ffprobe),
                    "-v",
                    "error",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(media),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=20,
                check=True,
            )
            metadata = json.loads(probe.stdout)
            types = [stream["codec_type"] for stream in metadata["streams"]]
            assert types.count("video") == 1 and types.count("audio") == 1
            assert (
                next(s for s in metadata["streams"] if s["codec_type"] == "video")["codec_name"]
                == "h264"
            )
            assert (
                next(s for s in metadata["streams"] if s["codec_type"] == "audio")["codec_name"]
                == "aac"
            )
            decoded = subprocess.run(
                [
                    str(tools.ffmpeg),
                    "-v",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-i",
                    str(media),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0",
                    "-f",
                    "null",
                    "-",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=60,
                check=True,
            )
            assert decoded.returncode == 0
            status = automation.status()
            assert status["enabled"] and not status["experimental"]
            assert status["threshold"] == 60
            assert capture.state == "CAPTURING"
            assert capture.status()["segments"] > started_segments
            if clip_destination is not None:
                import hashlib
                import httpx
                from fastapi import FastAPI
                from volleycuts.web.clips import router_for_clips

                previous_hash = hashlib.sha256(media.read_bytes()).hexdigest()
                second_root = tmp_path / "next-transmission-clips"
                await local.configure_storage(
                    directory=str(second_root), storage_limit=1024**3, min_free_bytes=0
                )
                second = await local.request_last("second-destination", 5)
                async with asyncio.timeout(15):
                    while (await local.get(second["id"]))["state"] != "READY":
                        await asyncio.sleep(0.1)
                second_clip = clips.get(second["id"])
                assert Path(second_clip["storage_root"]) == second_root
                assert Path(clips.get(clip["id"])["storage_root"]) == clip_destination
                assert hashlib.sha256(media.read_bytes()).hexdigest() == previous_hash
                app = FastAPI()
                app.include_router(router_for_clips(SimpleNamespace(repo=clips)))
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
                ) as client:
                    for item in (clip, second_clip):
                        response = await client.get("/api/v1/clips/" + item["id"] + "/media")
                        assert (
                            response.status_code == 200
                            and len(response.content) == item["file_size"]
                        )
                    assert (await client.post("/api/v1/clips/" + clip["id"] + "/approve")).json()[
                        "clip"
                    ]["approval"] == "APPROVED"
                    assert len((await client.get("/api/v1/clips")).json()["clips"]) == 2
                assert capture.state == "CAPTURING"
                print(
                    "STORAGE_NATIVE=two MP4s, old/new roots, library download/review preserved; first on mapped test drive",
                    flush=True,
                )
            comparison = []
            for c in candidates:
                for raw in c["events"]:
                    value = VisualEvent.model_validate(raw)
                    comparison.append(
                        {
                            "pts": value.pts,
                            "previous_score": score_signal(ScoreSignal.from_event(value))[0],
                            "highlight_score": c["score"],
                        }
                    )
            analysis = vision.status()["highlights"]
            assert not analysis["disabled"] and not analysis["audio_disabled"]
            assert analysis["history_samples"] <= 512 and analysis["audio_samples"] <= 900
            assert analysis["maximum_seconds"] < 0.1
            evidence = {
                "wall_seconds": time.monotonic() - started_at,
                "sampled_cpu_seconds": resources["cpu_seconds"],
                "peak_individual_working_set_bytes": resources["peak_working_set_bytes"],
                "analysis": analysis,
                "comparison": comparison,
                "mp4_duration": clip["actual_duration"],
                "capture_running": capture.state == "CAPTURING",
                "destination_drive": Path(clip["storage_root"]).drive,
            }
            print("HIGHLIGHTS_NATIVE=" + json.dumps(evidence), flush=True)
            print(
                "Synthetic score automation: "
                f"event_pts={candidate['event_pts']:.3f}, score={candidate['score']}, "
                f"group_events={len(candidate['events'])}, job={job['state']}, "
                f"duration={clip['actual_duration']:.3f}s, bytes={clip['file_size']}, "
                f"capture_segments={capture.status()['segments']}"
            )
        finally:
            sampling = False
            try:
                await sampler
            finally:
                print("automation_e2e: shutting down", flush=True)
                if automation_started:
                    await automation.configure(enabled=False, threshold=40, experimental=True)
                await automation.close()
                await vision.close()
                await local.close()
                await capture.stop(manual=False)
                await capture.close()

    asyncio.run(exercise())
