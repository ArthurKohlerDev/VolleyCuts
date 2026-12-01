import asyncio
from types import SimpleNamespace

import pytest

from volleycuts.capture.service import CaptureService
from volleycuts.clips.winfiles import managed_capture_epoch
from volleycuts.core.events import StreamEnded, StreamMonitoringActivated
from volleycuts.storage.capture import CaptureStore
from volleycuts.storage.database import initialize_database


class MonitorSnapshot:
    def __init__(self, state="DEGRADED", live_state="LIVE"):
        self.state = state
        self.live_state = live_state
        self.stream = {"id": "456", "user_id": "123"}
        self.repo = SimpleNamespace(config=lambda: {"broadcaster_id": "123", "login": "channel_1"})

    def status(self):
        return {"state": self.state, "live_state": self.live_state, "stream": self.stream}


def make_service(tmp_path, monitor=None):
    path = initialize_database(tmp_path)
    service = CaptureService(
        CaptureStore(path), monitor or MonitorSnapshot(), tmp_path, environment="test"
    )
    service.update_config(
        {
            "enabled": True,
            "consent": True,
            "auto_start": True,
            "quality": "720p60",
            "buffer_seconds": 180,
            "max_bytes": 8 * 1024 * 1024,
            "min_free_bytes": 0,
            "directory": "",
        }
    )
    return service


def test_segment_callback_does_not_resurrect_stopping_capture(tmp_path):
    service = make_service(tmp_path)
    service.state = "STOPPING"

    async def exercise():
        await service._record_segment(
            stream_id="456",
            broadcaster_id="123",
            epoch="a" * 32,
            sequence=0,
            relative_path=f"{'a' * 32}/segment-000000.ts",
            size=100,
            video_codec="h264",
            audio_codec="aac",
            video_start=0,
            video_end=2,
            audio_start=0,
            audio_end=2,
            duration=2,
            integrity="decoded",
            utc_start=None,
            monotonic_start=None,
            root_path=str(tmp_path),
            width=1280,
            height=720,
            sample_rate=48000,
            channels=2,
        )
        assert service.state == "STOPPING"

    asyncio.run(exercise())


def test_eventsub_degradation_keeps_auto_capture_idempotent_and_switches_stream(tmp_path):
    async def exercise():
        monitor = MonitorSnapshot()
        service = make_service(tmp_path, monitor)
        starts = []

        async def fake_start(source, key):
            starts.append((source, key))
            if service.capture_task and not service.capture_task.done():
                service.capture_task.cancel()
                await asyncio.gather(service.capture_task, return_exceptions=True)
            service.current_key = key
            service.capture_task = asyncio.create_task(asyncio.sleep(60))

        service._start = fake_start
        await service._reconcile_once()
        first_task = service.capture_task
        await service._reconcile_once()  # Same live and degraded EventSub: no duplicate.
        assert service.capture_task is first_task
        assert len(starts) == 1

        monitor.stream = {"id": "789", "user_id": "123"}
        await service._reconcile_once()  # New official stream id changes the capture key.
        assert len(starts) == 2
        assert starts[-1][1] == ("123", "789")
        await service.stop(manual=False)

    asyncio.run(exercise())


def test_offline_or_lost_authorization_stops_capture(tmp_path):
    async def exercise():
        monitor = MonitorSnapshot()
        service = make_service(tmp_path, monitor)
        service.capture_task = asyncio.create_task(asyncio.sleep(60))
        monitor.live_state = "OFFLINE"
        await service._reconcile_once()
        assert service.capture_task is None
        assert service.state == "WAITING_STREAM"

        monitor.state = "AUTH_REQUIRED"
        monitor.live_state = "LIVE"
        service.capture_task = asyncio.create_task(asyncio.sleep(60))
        await service._reconcile_once()
        assert service.capture_task is None
        assert service.state == "WAITING_STREAM"

    asyncio.run(exercise())


def test_revoking_capture_consent_stops_an_active_task(tmp_path):
    async def exercise():
        service = make_service(tmp_path)
        service.capture_task = asyncio.create_task(asyncio.sleep(60))
        service.store.update(
            enabled=False,
            consent=False,
            auto_start=False,
            quality="720p60",
            buffer_seconds=180,
            max_bytes=8 * 1024 * 1024,
            min_free_bytes=0,
            directory="",
        )
        await service._reconcile_once()
        assert service.capture_task is None
        assert service.state == "DISABLED"

    asyncio.run(exercise())


def test_legacy_segments_without_root_are_never_deleted_or_reassigned(tmp_path):
    service = make_service(tmp_path)
    service.store.record(
        stream_id="456",
        broadcaster_id="123",
        epoch="a" * 32,
        sequence=0,
        relative_path=f"{'a' * 32}/segment-000000.ts",
        size=8 * 1024 * 1024,
        video_codec="h264",
        audio_codec="aac",
        video_start=100,
        video_end=102,
        audio_start=100,
        audio_end=102,
        duration=2,
        integrity="decoded",
        utc_start=None,
        monotonic_start=None,
    )
    result = service.store.retain(
        max_seconds=180,
        max_bytes=8 * 1024 * 1024,
        remove=lambda _row: pytest.fail("unresolved legacy row was considered removable"),
    )
    assert result["blocked"] is False
    assert service.store.summary()["seconds"] == 2


def test_capture_session_reconnects_into_a_new_epoch_after_transient_source_exit(
    tmp_path, monkeypatch
):
    import volleycuts.capture.service as capture_service_module

    async def exercise():
        service = make_service(tmp_path)
        service.reconnect_base_seconds = 0.01
        service.reconnect_max_seconds = 0.05
        service.store.update(
            enabled=True,
            consent=True,
            auto_start=False,
            quality="720p60",
            buffer_seconds=180,
            max_bytes=8 * 1024 * 1024,
            min_free_bytes=0,
            directory="",
        )
        epochs = []

        class OneRecoveryRunner:
            def __init__(self, **values):
                epochs.append(values["epoch"])
                self.failure = None
                self.stopped = asyncio.Event()
                self.first_segment = asyncio.Event()

            async def run(self):
                if len(epochs) == 1:
                    service.monitor.state = "RECONNECTING"
                    service.monitor.live_state = "UNKNOWN"
                    service.monitor.stream = None

                    async def restore_monitor():
                        await asyncio.sleep(0.02)
                        service.monitor.state = "DEGRADED"
                        service.monitor.live_state = "LIVE"
                        service.monitor.stream = {"id": "456", "user_id": "123"}

                    asyncio.create_task(restore_monitor())
                    self.failure = "source_exited"
                else:
                    self.failure = "reservation_backpressure"

        monkeypatch.setattr(capture_service_module, "CaptureRunner", OneRecoveryRunner)
        service.toolchain = object()
        task = asyncio.create_task(service._session(object(), ("123", "456")))
        await asyncio.wait_for(task, timeout=4)
        assert len(epochs) == 2
        assert epochs[0] != epochs[1]
        assert service.reconnections == 1
        assert service.state == "ERROR"
        assert service.error == "reservation_backpressure"

    asyncio.run(exercise())


def test_restart_recovery_removes_only_generated_unregistered_files(tmp_path):
    service = make_service(tmp_path)
    root = service._root("")
    epoch = "d" * 32
    registered = f"{epoch}/segment-000001.ts"
    with managed_capture_epoch(root, epoch):
        directory = root / "originals" / epoch
        (directory / "segment-000000.ts").write_bytes(b"incomplete")
        (directory / "segment-000001.ts").write_bytes(b"registered")
        (directory / "segments.csv").write_text("temporary index", encoding="utf-8")
        (directory / "operator-note.txt").write_text("keep", encoding="utf-8")
    service.store.record(
        stream_id="456",
        broadcaster_id="123",
        epoch=epoch,
        sequence=1,
        relative_path=registered,
        size=len(b"registered"),
        video_codec="h264",
        audio_codec="aac",
        video_start=0,
        video_end=2,
        audio_start=0,
        audio_end=2,
        duration=2,
        integrity="decoded",
        utc_start=None,
        monotonic_start=None,
    )

    service._recover_orphans(root)
    directory = root / "originals" / epoch
    assert not (directory / "segment-000000.ts").exists()
    assert (directory / "segment-000001.ts").exists()
    assert not (directory / "segments.csv").exists()
    assert (directory / "operator-note.txt").read_text(encoding="utf-8") == "keep"


def test_monitor_lifecycle_events_wake_state_reconciliation(tmp_path):
    service = make_service(tmp_path)
    service.on_monitor_event(StreamMonitoringActivated("456", "123", "activation-1"))
    assert service._wake.is_set()
    service._wake.clear()
    service.on_monitor_event(StreamEnded("456", "123"))
    assert service._wake.is_set()
