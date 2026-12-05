"""Accessible synthetic MP4 -> native OCR/activity -> global rank -> Library MP4s."""

import asyncio
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import time

from fastapi.testclient import TestClient
import pytest

from tests.fixtures.highlights import make_source
from volleycuts.capture.runner import Toolchain
from volleycuts.clips.vod import run_tool, validate
from volleycuts.core.config import load_settings
from volleycuts.web.app import create_app
from volleycuts.vod.service import VodService

pytestmark = pytest.mark.skipif(
    not (os.getenv("VOLLEYCUTS_TEST_FFMPEG_DIR") and os.getenv("VOLLEYCUTS_TESSDATA_DIR")),
    reason="Native FFmpeg/OCR tools not configured",
)


def test_short_terminal_block_is_not_false_media_corruption(tmp_path):
    async def exercise():
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        tools = Toolchain("", tools_dir / "ffmpeg.exe", tools_dir / "ffprobe.exe")
        source = tmp_path / "fractional-tail.mp4"
        await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=64x64:r=30",
                "-t",
                "2.1",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                str(source),
            ]
        )
        raw = await VodService._frames(None, tools, source, 2, 0.1, 64, 64)
        assert len(raw) in (0, 64 * 64 * 3)

    asyncio.run(exercise())


def test_native_vod_full_pipeline_library_restart_and_prior_integrity(tmp_path):
    tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
    tools = Toolchain("", tools_dir / "ffmpeg.exe", tools_dir / "ffprobe.exe")
    source = make_source(tmp_path / "frames", seconds=120)
    media = tmp_path / "authorized-synthetic.mp4"
    asyncio.run(
        run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(source.manifest),
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:sample_rate=48000",
                "-t",
                "120",
                "-vf",
                "fps=30",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(media),
            ]
        )
    )
    original_hash = hashlib.sha256(media.read_bytes()).hexdigest()
    destination = tmp_path / "configured-hd"
    settings = replace(load_settings({}), data_dir=tmp_path / "app-data", log_dir=tmp_path / "logs")
    app = create_app(settings)
    app.state.vod.tools = tools
    headers = {"Origin": "http://127.0.0.1:8000"}
    body = {
        "source": str(media),
        "profile_id": "synthetic-scoreboard",
        "limit": 10,
        "duration": 30,
        "consent": True,
    }
    started = time.monotonic()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert (
            client.put(
                "/api/v1/bot/storage", json={"directory": str(destination)}, headers=headers
            ).status_code
            == 200
        )
        assert client.post("/api/v1/vod/start", json=body, headers=headers).status_code == 202
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            status = client.get("/api/v1/vod/status").json()
            if not status["active"]:
                break
            time.sleep(0.1)
        else:
            pytest.fail(f"VOD timeout: {status}")
        job = status["job"]
        assert job["state"] == "SUCCEEDED", job
        assert job["analyzed_seconds"] == 120 and job["progress"] == 100
        candidates = client.get("/api/v1/vod/candidates").json()["candidates"]
        selected = [c for c in candidates if c["selection"] == "SELECTED"]
        assert job["detected"] >= 8 and len(selected) == job["generated"] == 2
        assert any(c["score"] < 60 for c in candidates)
        assert all(c["score"] >= 60 for c in selected)
        assert sorted(c["event_pts"] for c in selected) == pytest.approx([50, 110], abs=0.4)
        clips = client.get("/api/v1/clips").json()["clips"]
        assert len(clips) == 2 and all(
            c["origin"] == "VOD_LOCAL" and c["state"] == "READY" for c in clips
        )
        hashes = {}
        for clip in clips:
            assert clip["vod"]["signal_confidence"]["ocr"] >= 0.7
            assert clip["automation"]["assessment_version"] == "highlights-1"
            path = destination / clip["relative_path"]
            result = asyncio.run(validate(tools, path, 30))
            assert result["full_decode"] and result["bytes"] > 1000
            hashes[clip["id"]] = hashlib.sha256(path.read_bytes()).hexdigest()
            response = client.get(f"/api/v1/clips/{clip['id']}/media?download=true")
            assert (
                response.status_code == 200
                and hashlib.sha256(response.content).hexdigest() == hashes[clip["id"]]
            )
            partial = client.get(
                f"/api/v1/clips/{clip['id']}/media", headers={"Range": "bytes=0-127"}
            )
            assert partial.status_code == 206 and len(partial.content) == 128
            assert (
                client.post(
                    f"/api/v1/clips/{clip['id']}/approve", json={}, headers=headers
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/clips/{clip['id']}/reject", json={}, headers=headers
                ).status_code
                == 200
            )
        assert (
            client.post("/api/v1/vod/start", json=body, headers=headers).json()["job"]["id"]
            == job["id"]
        )
        assert len(client.get("/api/v1/clips").json()["clips"]) == 2
        assert client.get("/api/v1/capture/status").json()["state"] == "DISABLED"
        assert not list(destination.rglob("*.part"))
        # Simulate a crash after atomic publication but before recording READY.
        with app.state.vod.repo._connect() as db:
            db.execute("UPDATE clips SET state='RENDERING' WHERE id=?", (clips[0]["id"],))
        report = {
            "mission": "09.7",
            "source": "synthetic authorized fixture, 120 seconds",
            "job": job,
            "candidates": candidates,
            "clips": [
                {
                    "id": c["id"],
                    "sha256": hashes[c["id"]],
                    "bytes": c["file_size"],
                    "duration": c["actual_duration"],
                }
                for c in clips
            ],
            "seconds": time.monotonic() - started,
            "direct_twitch_access": False,
        }
    # A fresh app recovers the already published MP4 and does not re-analyze the source.
    restarted = create_app(settings)
    restarted.state.vod.tools = tools
    with TestClient(restarted, base_url="http://127.0.0.1:8000") as client:
        assert not client.get("/api/v1/vod/status").json()["active"]
        assert all(c["state"] == "READY" for c in client.get("/api/v1/clips").json()["clips"])
        for identifier, digest in hashes.items():
            assert (
                hashlib.sha256(
                    (destination / "originals" / f"{identifier}.mp4").read_bytes()
                ).hexdigest()
                == digest
            )
        assert client.get("/api/v1/capture/status").json()["state"] == "DISABLED"
    assert hashlib.sha256(media.read_bytes()).hexdigest() == original_hash
    evidence = os.environ.get("VOLLEYCUTS_VOD_EVIDENCE")
    if evidence:
        import shutil

        target = Path(evidence)
        target.mkdir(parents=True, exist_ok=True)
        (target / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        for identifier in hashes:
            shutil.copyfile(
                destination / "originals" / f"{identifier}.mp4", target / f"{identifier}.mp4"
            )
    print(
        f"VOD native: {len(candidates)} candidates, {len(selected)} MP4s, {time.monotonic() - started:.2f}s",
        flush=True,
    )
