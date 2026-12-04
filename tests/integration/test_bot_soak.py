"""Real synthetic media soak; no Twitch, credentials, installation or user data."""

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

import pytest

from tests.fixtures.vision import ScoreboardSource
from tests.fixtures.highlights import make_source
from tests.unit.test_bot import Monitor
from volleycuts.capture.runner import Toolchain
from volleycuts.capture.service import CaptureService
from volleycuts.capture.rendering import LocalClipService
from volleycuts.core.bot import BotCoordinator
from volleycuts.scoring.repository import AutomationRepository
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.storage.bot import BotRepository
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import VisionConfig, VisionError
from volleycuts.vision.service import VisionService


pytestmark = pytest.mark.skipif(
    os.environ.get("VOLLEYCUTS_BOT_SOAK") != "1", reason="explicit native bot soak not requested"
)


def test_autonomous_bot_long_synthetic_live_with_recovery_and_rolling_volume(tmp_path):
    async def exercise():
        duration = int(os.environ.get("VOLLEYCUTS_BOT_SOAK_SECONDS", "180"))
        tools_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        assert tools_dir.is_relative_to(Path(__file__).resolve().parents[2] / ".venv")
        database = initialize_database(tmp_path)
        base = make_source(tmp_path / "scoreboard", seconds=60)
        manifest = tmp_path / "repeat.txt"
        lines = []
        for second in range(duration + 60):
            lines.extend((f"file 'scoreboard/score-{second % 60:03}.png'", "duration 1"))
        lines.append("file 'scoreboard/score-059.png'")
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        source = ScoreboardSource(base.width, base.height, base.fps, manifest=manifest)
        monitor = Monitor()
        monitor.live = "LIVE"
        monitor.repo = type(
            "Repository",
            (),
            {"config": lambda _: {"broadcaster_id": "broadcaster", "login": "synthetic"}},
        )()
        type(monitor).stream = property(lambda self: self.status().get("stream"))

        class SyntheticCapture(CaptureService):
            starts = 0

            async def start_manual(self):
                self.starts += 1
                await self.start_synthetic(source=source)

        capture = SyntheticCapture(
            CaptureStore(database),
            monitor,
            tmp_path,
            environment="test",
            toolchain=Toolchain("python", tools_dir / "ffmpeg.exe", tools_dir / "ffprobe.exe"),
        )
        capture.update_config(
            {
                "enabled": False,
                "consent": False,
                "auto_start": False,
                "quality": "720p",
                "buffer_seconds": 60,
                "max_bytes": 512 * 1024**2,
                "min_free_bytes": 0,
                "directory": "",
            }
        )
        vision = VisionService(capture, VisionRepository(database))
        clips = ClipRepository(database)
        local = LocalClipService(capture, clips, tmp_path)
        automation = ScoreAutomationService(capture, vision, local, AutomationRepository(database))
        repo = BotRepository(database)
        repo.recover_startup()
        repo.preferences(300, 1)
        bot = BotCoordinator(monitor, capture, vision, automation, repo, allow_synthetic=True)
        bot.POLL_SECONDS = 0.25
        original_analyze = vision.processor.analyze
        original_extract = vision.extractor.extract
        faults = {"ocr": 0, "decode": 0}
        began = time.monotonic()

        async def analyze(*args, **kwargs):
            if time.monotonic() - began > 80 and faults["ocr"] < 3:
                faults["ocr"] += 1
                raise VisionError("worker_communication_failed")
            return await original_analyze(*args, **kwargs)

        async def extract(row, fps):
            if row["sequence"] >= 25 and not faults["decode"]:
                faults["decode"] += 1
                raise VisionError("frame_probe_timeout")
            return await original_extract(row, fps)

        vision.processor.analyze = analyze
        vision.extractor.extract = extract
        try:
            await capture.start()
            await local.start()
            await vision.start_app()
            await vision.update_config(VisionConfig(profile_id="synthetic-scoreboard"))
            await automation.start()
            await automation.configure(enabled=False, threshold=40, experimental=True)
            await bot.start_app()
            await bot.start(confirm_capture=True)
            first_pts = None
            last_print = 0
            last_frames = 0
            frames_total = 0
            deadline = time.monotonic() + duration + 90
            while time.monotonic() < deadline:
                state = bot.status()
                visual = vision.status()
                processed = visual["frames_processed"]
                frames_total += max(0, processed - last_frames)
                last_frames = processed
                rows = capture.store.analysis_candidates()
                if first_pts is None and rows:
                    first_pts = rows[0]["video_start"]
                elapsed = time.monotonic() - began
                if int(elapsed // 60) > last_print:
                    last_print = int(elapsed // 60)
                    print(
                        json.dumps(
                            {
                                "soak_seconds": round(elapsed),
                                "state": state["state"],
                                "frames": frames_total,
                                "clips": state["totals"]["generated"],
                                "faults": faults,
                            }
                        ),
                        flush=True,
                    )
                assert not bot.blocked, state
                if (
                    first_pts is not None
                    and visual["last_pts"] is not None
                    and visual["last_pts"] - first_pts >= duration
                ):
                    break
                await asyncio.sleep(0.5)
            else:
                pytest.fail(f"synthetic live failed to progress: {bot.status()}")
            assert capture.starts == 1
            assert faults == {"ocr": 3, "decode": 1}
            assert bot.state == "RUNNING"
            totals = bot.status()["totals"]
            assert totals["generated"] >= (2 if duration >= 360 else 1)
            assert capture.status()["removed_segments"] > 0
            library = clips.list()
            ready = [r for r in library if r["state"] == "READY"]
            assert len(ready) == totals["generated"]
            saved = {
                Path(r["storage_root"]) / r["relative_path"]: (
                    r["file_size"],
                    Path(r["storage_root"]) / r["relative_path"],
                )
                for r in ready
            }
            for path, (size, _) in saved.items():
                assert path.is_file() and path.stat().st_size == size
                assert not path.is_relative_to(tmp_path / "capture_buffer")
            await bot.stop()
            assert bot.state == "STOPPED" and not automation.repo.config()["enabled"]
            assert all(p.is_file() and p.stat().st_size == size for p, (size, _) in saved.items())
            print(
                json.dumps(
                    {
                        "native_soak_passed": True,
                        "duration_media_seconds": duration,
                        "wall_seconds": round(time.monotonic() - began, 2),
                        "frames_analyzed": frames_total,
                        "ready_mp4s": len(ready),
                        "capture_starts": capture.starts,
                        "injected_faults": faults,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }
                ),
                flush=True,
            )
        finally:
            await bot.close()
            await automation.close()
            await vision.close()
            await local.close()
            await capture.close()

    asyncio.run(exercise())
