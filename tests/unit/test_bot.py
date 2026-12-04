import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from volleycuts.core.bot import BotCoordinator, BotError
from volleycuts.scoring.repository import AutomationRepository
from volleycuts.scoring.service import ScoreAutomationService
from volleycuts.storage.bot import BotRepository
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import VisionConfig
from tests.unit.test_score_automation_repository import event, insert_event
from datetime import datetime, timezone


class Clock:
    def __init__(self):
        self.value = 1800000000.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class Monitor:
    def __init__(self):
        self.auth = SimpleNamespace(state="connected")
        self.repo = SimpleNamespace(config=lambda: {"broadcaster_id": "broadcaster"})
        self.worker = None
        self.live = "OFFLINE"
        self.starts = self.stops = 0

    def status(self):
        return {
            "state": "MONITORING",
            "live_state": self.live,
            "stream": {"id": "stream-a", "user_id": "broadcaster"} if self.live == "LIVE" else None,
        }

    async def start(self):
        self.starts += 1
        self.worker = True

    async def stop(self, **kwargs):
        self.stops += 1
        self.worker = None


class Capture:
    def __init__(self, database):
        self.store = CaptureStore(database)
        self.state = "WAITING_STREAM"
        self.capture_task = None
        self.starts = self.stops = 0
        self.fail = False
        self.continuous = 60

    def status(self):
        return {
            "state": self.state,
            "stream_id": "stream-a" if self.state == "CAPTURING" else None,
            "error": None,
            "continuous_seconds": self.continuous,
        }

    def update_config(self, values):
        self.store.update(**values)

    async def start_manual(self):
        self.starts += 1
        if self.fail:
            raise RuntimeError("synthetic failure")
        self.state = "CAPTURING"
        self.capture_task = SimpleNamespace(done=lambda: False)

    async def stop(self, **kwargs):
        self.stops += 1
        self.state = "STOPPED"
        self.capture_task = None


class Vision:
    def __init__(self, database):
        self.repo = VisionRepository(database)
        self.repo.initialize()
        self.repo.save_config(VisionConfig(profile_id="synthetic-scoreboard"))
        self.state = "DISABLED"
        self.frames = 0
        self.tasks = []
        self.starts = self.stops = 0
        self.fail = False

    def status(self):
        return {"state": self.state, "frames_processed": self.frames, "error": None}

    async def start(self):
        self.starts += 1
        if self.fail:
            raise RuntimeError("synthetic OCR failure")
        self.state = "WAITING_MEDIA"
        self.tasks = [True]
        self.frames = 0
        self.repo.save_config(VisionConfig(enabled=True, profile_id="synthetic-scoreboard"))

    async def stop(self):
        self.stops += 1
        self.state = "STOPPED"
        self.tasks = []
        self.repo.save_config(VisionConfig(profile_id="synthetic-scoreboard"))


class Local:
    def __init__(self, root):
        self.entries = {}
        self.root = root
        self.root.mkdir(exist_ok=True)
        self.jobs = SimpleNamespace(by_request_key=lambda key: self.entries.get(key))

    async def request_event(self, **kwargs):
        key = kwargs["request_key"]
        if key not in self.entries:
            identifier = uuid4().hex
            self.entries[key] = {"id": identifier, "state": "READY"}
            (self.root / (identifier + ".mp4")).write_bytes(
                b"synthetic sentinel; native media is tested separately"
            )
        return self.entries[key]

    async def get(self, identifier):
        return next((e for e in self.entries.values() if e["id"] == identifier), None)


class Harness:
    def __init__(self, root, *, recover=True):
        self.database = initialize_database(root)
        self.repo = BotRepository(self.database)
        if recover:
            self.repo.recover_startup()
        self.monitor = Monitor()
        self.capture = Capture(self.database)
        self.vision = Vision(self.database)
        self.auto_repo = AutomationRepository(self.database)
        self.auto_repo.initialize()
        self.auto_repo.configure(enabled=False, threshold=40, experimental=True)
        self.local = Local(root / "clips")
        self.auto = ScoreAutomationService(self.capture, self.vision, self.local, self.auto_repo)
        self.clock = Clock()
        self.bot = BotCoordinator(
            self.monitor,
            self.capture,
            self.vision,
            self.auto,
            self.repo,
            clock=self.clock,
            monotonic=self.clock,
            allow_synthetic=True,
        )

    async def running(self):
        self.monitor.live = "LIVE"
        await self.bot.start(confirm_capture=True)
        for _ in range(4):
            await self.bot.tick()
        assert self.bot.state == "RUNNING"

    async def emit(self, pts):
        value = event(identifier=uuid4().hex, pts=pts)
        value = value.model_copy(
            update={
                "evidence": {
                    **value.evidence,
                    "highlights": {
                        "visual": {
                            "available": True,
                            "duration_seconds": 12,
                            "continuity": 1.0,
                            "strength": 1.0,
                            "start_pts": pts - 12,
                        },
                        "audio": {"available": False},
                        "score_context": {},
                    },
                }
            }
        )
        row = insert_event(self.database, value, datetime.now(timezone.utc).isoformat())
        identifier = self.auto_repo.ingest_event(row, 0)
        self.auto_repo.evaluate(identifier, threshold=40, duration=30)
        await self.auto._submit(self.auto_repo.config())
        await self.auto._reconcile_jobs()
        return identifier


def test_start_before_live_waits_then_starts_every_module_once(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.bot.start(confirm_capture=True)
        for _ in range(4):
            await h.bot.tick()
        assert h.bot.state == "WAITING_LIVE" and h.capture.starts == 0
        h.monitor.live = "LIVE"
        for _ in range(6):
            await h.bot.tick()
        assert h.bot.state == "RUNNING"
        assert (h.monitor.starts, h.capture.starts, h.vision.starts) == (1, 1, 1)
        assert h.auto_repo.config()["enabled"]

    asyncio.run(exercise())


def test_buffer_is_warmed_before_selection_and_failure_is_visible(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.capture.continuous = 0
        h.monitor.live = "LIVE"
        await h.bot.start(confirm_capture=True)
        for _ in range(4):
            await h.bot.tick()
        assert h.bot.state == "STARTING" and not h.auto_repo.config()["enabled"]
        h.capture.continuous = 25
        await h.bot.tick()
        assert h.bot.state == "RUNNING" and h.auto_repo.config()["enabled"]
        h.capture.continuous = 0
        await h.bot.tick()
        h.clock.advance(100)
        h.vision.frames += 1
        await h.bot.tick()
        assert h.bot.blocked and h.bot.status()["last_failure"] == "buffer_unavailable"
        assert h.capture.stops == 0

    asyncio.run(exercise())


def test_synthetic_fixture_profile_cannot_enable_the_normal_bot(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.bot.allow_synthetic = False
        with pytest.raises(BotError, match="profile_uncalibrated"):
            await h.bot.start(confirm_capture=True)
        assert h.capture.starts == 0

    asyncio.run(exercise())


def test_queue_backpressure_storage_failure_and_final_mp4_preservation(tmp_path):
    from volleycuts.capture.rendering import RenderError

    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        await h.emit(100)
        saved = {p: p.read_bytes() for p in h.local.root.glob("*.mp4")}

        async def full(**kwargs):
            raise RenderError("queue_full")

        h.local.request_event = full
        for i in range(30):
            await h.emit(200 + i * 40)
        assert len(h.auto_repo.queueable()) <= 25

        async def storage(**kwargs):
            raise RenderError("insufficient_storage")

        h.local.request_event = storage
        h.clock.advance(1801)
        h.vision.frames += 1
        await h.bot.tick()
        await h.emit(2000)
        await h.bot.tick()
        assert (
            h.bot.state == "RUNNING" and h.bot.status()["last_failure"] == "clip_processing_failed"
        )
        assert all(p.read_bytes() == data for p, data in saved.items())
        assert h.capture.stops == 0

    asyncio.run(exercise())


def test_live_already_active_is_idempotent_and_stop_preserves_mp4(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        await h.bot.start(confirm_capture=True)
        await h.emit(100)
        files = {p: p.read_bytes() for p in h.local.root.glob("*.mp4")}
        await h.bot.stop()
        await h.bot.stop()
        assert h.bot.state == "STOPPED"
        assert (h.capture.stops, h.vision.stops, h.monitor.stops) == (1, 1, 1)
        assert all(p.read_bytes() == value for p, value in files.items())
        assert not h.auto_repo.config()["enabled"]

    asyncio.run(exercise())


def test_volume_rolls_over_without_manual_matches_or_global_quota(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.repo.preferences(300, 1)
        await h.running()
        first = await h.emit(100)
        second = await h.emit(140)
        assert h.auto_repo.get(first)["state"] == "SUCCEEDED"
        assert h.auto_repo.get(second)["error_category"] == "match_limit_reached"
        run = h.bot.run["id"]
        scope = h.auto_repo.match()["id"]
        h.clock.advance(301)
        h.vision.frames += 30
        await h.bot.tick()
        assert h.auto_repo.match()["id"] != scope
        assert h.bot.run["id"] == run
        assert h.auto_repo.match()["scope_kind"] == "LIVE_WINDOW"
        await h.emit(180)
        assert h.bot.status()["totals"]["generated"] == 2
        assert h.bot.status()["match_detection_validated"] is False

    asyncio.run(exercise())


def test_reset_signals_do_not_open_partidas_and_reconnection_keeps_live_identity(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        scope = h.auto_repo.match()["id"]
        run = h.bot.run["id"]
        reset = event(identifier=uuid4().hex, pts=100).model_copy(
            update={"evidence": {"previous": [25, 24], "current": [0, 0], "change_kind": "RESET"}}
        )
        row = insert_event(h.database, reset, datetime.now(timezone.utc).isoformat())
        h.auto_repo.ingest_event(row, 0)
        h.monitor.live = "UNKNOWN"
        await h.bot.tick()
        assert h.bot.state == "RECOVERING"
        h.monitor.live = "LIVE"
        h.capture.state = "RECONNECTING"
        await h.bot.tick()
        h.capture.state = "CAPTURING"
        h.vision.frames += 1
        await h.bot.tick()
        assert h.bot.run["id"] == run and h.auto_repo.match()["id"] == scope
        assert h.capture.starts == 1

    asyncio.run(exercise())


def test_ocr_recovery_is_bounded_and_never_stops_capture(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        h.clock.advance(61)
        h.vision.frames = 40
        await h.bot.tick()
        before = h.vision.starts
        h.vision.state = "DEGRADED"
        await h.bot.tick()
        assert h.vision.starts == before, "a transient decode failure must recover in place"
        h.vision.state = "ERROR"
        h.vision.fail = True
        for _ in range(20):
            h.clock.advance(40)
            await h.bot.tick()
        assert h.vision.starts - before == 3
        assert h.bot.blocked and h.bot.state == "RECOVERING"
        assert h.capture.state == "CAPTURING" and h.capture.stops == 0
        assert not h.auto_repo.config()["enabled"]

    asyncio.run(exercise())


def test_ocr_returns_to_running_after_recovery(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        h.vision.state = "ERROR"
        h.clock.advance(10)
        await h.bot.tick()
        h.vision.frames += 1
        await h.bot.tick()
        assert h.bot.state == "RUNNING" and not h.bot.blocked
        assert h.capture.starts == 1 and h.capture.stops == 0

    asyncio.run(exercise())


def test_failed_ocr_shutdown_still_stops_owned_capture_and_allows_retry(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        original = h.vision.stop

        async def failed():
            raise RuntimeError("synthetic stop failure")

        h.vision.stop = failed
        await h.bot.stop()
        assert not h.bot.requested and not h.auto_repo.config()["enabled"]
        assert h.capture.stops == 1 and h.monitor.stops == 1
        assert h.bot.status()["last_failure"] == "stop_incomplete"
        with pytest.raises(BotError, match="stop_incomplete"):
            await h.bot.start()
        assert h.repo.config()["owned_vision"]
        h.vision.stop = original
        await h.bot.stop()
        assert h.bot.state == "STOPPED" and h.capture.stops == 1

    asyncio.run(exercise())


def test_render_failure_finishing_after_stop_remains_visible(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        value = event(identifier=uuid4().hex, pts=100)
        row = insert_event(h.database, value, datetime.now(timezone.utc).isoformat())
        candidate = h.auto_repo.ingest_event(row, 0)
        # This test targets a delayed renderer failure, so explicitly supply
        # synthetic activity instead of a now-low-priority plain score change.
        with h.auto_repo._connect() as db:
            db.execute(
                "UPDATE score_automation_candidates SET state='PENDING_QUEUE',score=65 WHERE candidate_id=?",
                (candidate,),
            )
        assert h.auto_repo.claim_for_submission(candidate)
        h.auto_repo.queued(candidate, "late-job")
        await h.bot.stop()
        h.auto_repo.finish(candidate, "FAILED", error="post_event_timeout")
        assert h.bot.status()["last_failure"] == "clip_processing_failed"
        h.monitor.live = "OFFLINE"
        await h.bot.start(confirm_capture=True)
        assert h.bot.status()["totals"]["errors"] == 0, (
            "a waiting new live must not display previous live totals"
        )

    asyncio.run(exercise())


def test_restart_requires_one_start_but_preserves_same_live_and_quota(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.repo.preferences(300, 1)
        await h.running()
        await h.emit(100)
        original_run = h.bot.run["id"]
        original_scope = h.auto_repo.match()["id"]
        # New module instances simulate process loss; no runtime or credentials are reused.
        other = Harness(tmp_path)
        assert not other.bot.requested
        await other.running()
        assert (
            other.bot.run["id"] == original_run and other.auto_repo.match()["id"] == original_scope
        )
        later = await other.emit(150)
        assert other.auto_repo.get(later)["error_category"] == "match_limit_reached"
        assert other.bot.status()["totals"]["generated"] == 1

    asyncio.run(exercise())


def test_stop_does_not_stop_preexisting_capture_or_monitor(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.monitor.worker = True
        h.monitor.live = "LIVE"
        h.capture.state = "CAPTURING"
        h.capture.capture_task = SimpleNamespace(done=lambda: False)
        await h.bot.start(confirm_capture=True)
        for _ in range(3):
            await h.bot.tick()
        await h.bot.stop()
        assert h.capture.stops == 0 and h.monitor.stops == 0

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "missing,category",
    [
        ("auth", "auth_required"),
        ("consent", "capture_consent_required"),
        ("profile", "profile_uncalibrated"),
    ],
)
def test_prerequisites_are_not_bypassed(tmp_path, missing, category):
    async def exercise():
        h = Harness(tmp_path)
        if missing == "auth":
            h.monitor.auth.state = "disconnected"
        if missing == "profile":
            h.vision.repo.save_config(VisionConfig())
        with pytest.raises(BotError, match=category):
            await h.bot.start(confirm_capture=missing != "consent")
        assert h.capture.starts == 0 and not h.bot.requested

    asyncio.run(exercise())


def test_confirmed_offline_ends_bot_and_transient_unknown_does_not(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        await h.running()
        h.monitor.live = "UNKNOWN"
        await h.bot.tick()
        assert h.bot.requested
        h.monitor.live = "LIVE"
        await h.bot.tick()
        assert h.bot.state == "RUNNING"
        h.monitor.live = "OFFLINE"
        await h.bot.tick()
        assert h.bot.state == "STOPPED" and not h.bot.requested

    asyncio.run(exercise())


def test_clock_rollback_and_new_preferences_do_not_reset_window_quota(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.repo.preferences(300, 1)
        await h.running()
        h.clock.advance(301)
        h.vision.frames += 1
        await h.bot.tick()
        await h.emit(100)
        scope = h.auto_repo.match()["id"]
        h.repo.preferences(600, 10)
        h.clock.advance(-200)
        h.vision.frames += 1
        await h.bot.tick()
        assert h.auto_repo.match()["id"] == scope and h.bot.status()["window_limit"] == 1

    asyncio.run(exercise())


def test_eight_logical_hours_allow_volume_through_entire_live(tmp_path):
    async def exercise():
        h = Harness(tmp_path)
        h.repo.preferences(300, 2)
        await h.running()
        for window in range(96):
            if window:
                h.clock.advance(301)
                h.vision.frames += 100
                await h.bot.tick()
            for n in range(3):
                await h.emit(100 + window * 200 + n * 40)
        assert h.bot.state == "RUNNING"
        assert h.bot.status()["totals"]["generated"] == 192
        assert h.capture.starts == 1 and len(h.local.entries) == 192

    asyncio.run(exercise())
