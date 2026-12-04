"""Authorization, global selection, bounded execution, failure and restart contracts."""

import asyncio
from dataclasses import replace
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from volleycuts.capture.rendering import LocalClipService
from volleycuts.core.config import load_settings
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.local_clips import LocalStorageError
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import VisionError
from volleycuts.vod.repository import VodRepository
from volleycuts.vod.service import VodService, select_global
from volleycuts.vod.source import AnalysisError, metadata, open_local, video_id
from volleycuts.web.app import create_app


def test_vod_dom_actions():
    result = subprocess.run(
        ["node", "tests/unit/ui_vod.cjs"], capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stdout + result.stderr


def service_at(tmp_path, **kwargs):
    db = initialize_database(tmp_path / "data")
    vision = VisionRepository(db)
    vision.initialize()
    clips = LocalClipService(None, ClipRepository(db), db.parent)
    return VodService(clips, vision, tools=SimpleNamespace(ffmpeg=Path("ffmpeg")), **kwargs)


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.twitch.tv/videos/1234567890", "1234567890"),
        ("https://twitch.tv/videos/12/", "12"),
    ],
)
def test_strict_valid_link(url, expected):
    assert video_id(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://twitch.tv/videos/12",
        "https://twitch.tv.evil.test/videos/12",
        "https://127.0.0.1/videos/12",
        "https://www.twitch.tv@evil.test/videos/12",
        "https://twitch.tv:443/videos/12",
        "https://twitch.tv/videos/12?redirect=internal",
        "https://twitch.tv/videos/12#fragment",
        "https://twitch.tv/videos/../12",
        "https://twitch.tv/videos/0",
        "https://twitch.tv/videos/abc",
        "https://twitch.tv/videos/１２",
        "file:///C:/video.mp4",
        "https://twitch.tv/videos/12\n",
    ],
)
def test_invalid_link_never_requests_network(url):
    session = SimpleNamespace(get_authenticated=AsyncMock())
    with pytest.raises(AnalysisError, match="invalid_vod_url"):
        asyncio.run(metadata(session, url, True))
    session.get_authenticated.assert_not_called()


@pytest.mark.parametrize(
    "rows,error",
    [
        ([], "vod_unavailable"),
        ([{"id": "12", "user_id": "other"}], "vod_owner_mismatch"),
        ([{"id": "13", "user_id": "owner"}], "vod_owner_mismatch"),
    ],
)
def test_metadata_denies_unavailable_and_other_channel(rows, error):
    session = SimpleNamespace(
        status=lambda: {"account": {"id": "owner"}},
        get_authenticated=AsyncMock(return_value={"data": rows}),
    )
    with pytest.raises(AnalysisError, match=error):
        asyncio.run(metadata(session, "https://twitch.tv/videos/12", True))


def test_official_metadata_is_not_a_media_capability():
    session = SimpleNamespace(
        status=lambda: {"account": {"id": "owner"}},
        get_authenticated=AsyncMock(
            return_value={
                "data": [
                    {
                        "id": "12",
                        "user_id": "owner",
                        "duration": "1h2m3s",
                        "title": "Title",
                        "url": "https://internal/secret",
                    }
                ]
            }
        ),
    )
    result = asyncio.run(metadata(session, "https://twitch.tv/videos/12", True))
    assert result["duration"] == 3723 and result["direct_access"] is False
    assert "secret" not in json.dumps(result)
    session.get_authenticated.assert_awaited_once_with("/helix/videos", params={"id": "12"})


def test_network_failure_is_bounded_and_redacted():
    session = SimpleNamespace(
        status=lambda: {"account": {"id": "owner"}},
        get_authenticated=AsyncMock(side_effect=TimeoutError("token=secret")),
    )
    with pytest.raises(AnalysisError, match="^vod_metadata_unavailable$"):
        asyncio.run(metadata(session, "https://twitch.tv/videos/12", True))
    assert session.get_authenticated.await_count == 1
    session.get_authenticated.return_value = {"data": []}
    session.get_authenticated.side_effect = None
    with pytest.raises(AnalysisError, match="vod_unavailable"):
        asyncio.run(metadata(session, "https://twitch.tv/videos/12", True))


def test_metadata_requires_explicit_consent_and_connected_identity():
    session = SimpleNamespace(status=lambda: {"account": None}, get_authenticated=AsyncMock())
    for consent, category in ((False, "authorization_required"), (True, "connect_twitch")):
        with pytest.raises(AnalysisError, match=category):
            asyncio.run(metadata(session, "https://twitch.tv/videos/12", consent))
    session.get_authenticated.assert_not_called()


def candidate(i, score, start=None, length=5):
    start = i * 10 if start is None else start
    return {"id": str(i), "score": score, "start": start, "end": start + length}


def test_top_ten_from_thirty_five_prioritizes_late_stronger_events():
    rows = [candidate(i, 60 + i) for i in range(35)]
    selected = select_global(rows, 10)
    assert [c["score"] for c in selected] == list(range(94, 84, -1))
    assert all(int(c["id"]) >= 25 for c in selected)
    assert sum(c["selection"] == "LIMIT" for c in rows) == 25


def test_overlap_duplicates_threshold_and_empty_selection():
    rows = [
        candidate(1, 90, 0, 30),
        candidate(2, 95, 10, 30),
        candidate(3, 80, 40),
        candidate(4, 59, 80),
    ]
    assert [c["id"] for c in select_global(rows, 20)] == ["2", "3"]
    assert rows[0]["selection"] == "OVERLAP" and rows[3]["selection"] == "BELOW_THRESHOLD"
    assert select_global([], 10) == []


def test_jobs_are_idempotent_bounded_and_recoverable(tmp_path):
    service = service_at(tmp_path)
    repo = service.repo
    first, created = repo.enqueue_job("same", {"generated": 0})
    assert created
    with pytest.raises(AnalysisError, match="vod_busy"):
        repo.enqueue_job("other", {})
    repo.recover_jobs()
    assert repo.job(first["id"])["state"] == "INTERRUPTED"
    assert repo.enqueue_job("same", {})[0]["id"] == first["id"]
    second, created = repo.enqueue_job("same", {}, repeat=True)
    assert created and second["id"] != first["id"]
    with pytest.raises(LocalStorageError, match="local_storage_busy"):
        service.local.storage.save(str(tmp_path / "elsewhere"), 2**30, 0, "serial")


def test_reject_live_and_invalid_configuration_before_file_access(tmp_path):
    async def exercise():
        service = service_at(tmp_path, busy=lambda: True)
        with pytest.raises(AnalysisError, match="live_or_vod_busy"):
            await service.start(
                source="missing.mp4", profile_id="synthetic-scoreboard", consent=True
            )
        service.busy = lambda: False
        with pytest.raises(AnalysisError, match="authorization_required"):
            await service.start(source="missing.mp4", profile_id="synthetic-scoreboard")
        for limit, duration in ((0, 30), (21, 30), (10, 4), (10, 61), (10, float("nan"))):
            with pytest.raises(AnalysisError, match="invalid_vod_config"):
                await service.start(
                    source="missing.mp4",
                    profile_id="synthetic-scoreboard",
                    consent=True,
                    limit=limit,
                    duration=duration,
                )
        with pytest.raises(AnalysisError, match="saved_score_profile_required"):
            await service.start(source="missing.mp4", profile_id="just-volleyball", consent=True)

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "raw",
    ["https://evil.test/a.mp4", r"\\server\share\a.mp4", "relative.mp4", r"C:\Windows\win.ini"],
)
def test_local_import_rejects_urls_unc_and_non_mp4(raw):
    with pytest.raises(AnalysisError, match="invalid_local_mp4"):
        open_local(raw)


class FakeOCR:
    async def ready(self):
        pass

    async def analyze(self, frame, profile):
        return []

    async def close(self):
        pass


@pytest.mark.parametrize("duration", [2, 5, 19, 60, 121])
def test_full_scan_durations_without_readable_ocr_has_zero_candidates(
    tmp_path, monkeypatch, duration
):
    async def exercise():
        import volleycuts.vod.service as module

        service = service_at(tmp_path, processor=FakeOCR)
        source = tmp_path / "fixture.mp4"
        source.write_bytes(b"synthetic stub")
        monkeypatch.setattr(
            module,
            "probe",
            AsyncMock(return_value={"duration": duration, "video": {"width": 4, "height": 4}}),
        )
        calls = []

        async def frames(tools, source, start, seconds, width, height):
            calls.append((start, seconds))
            return bytes(width * height * 3 * round(seconds * 3))

        service._frames = frames
        await service.start(source=str(source), profile_id="synthetic-scoreboard", consent=True)
        await service.task
        job = service.status()["job"]
        assert job["state"] == "SUCCEEDED" and job["generated"] == job["detected"] == 0
        assert job["limitation"] == "no_reliable_score_changes"
        assert sum(c[1] for c in calls) == duration and calls[0][0] == 0
        assert service.repo.list() == []
        assert service.repo.job(job["id"])["analyzed_seconds"] == duration
        assert "source" not in job

    asyncio.run(exercise())


def test_cancel_stops_worker_and_persists_no_duplicate_job(tmp_path, monkeypatch):
    async def exercise():
        import volleycuts.vod.service as module

        service = service_at(tmp_path, processor=FakeOCR)
        source = tmp_path / "fixture.mp4"
        source.write_bytes(b"stub")
        monkeypatch.setattr(
            module,
            "probe",
            AsyncMock(return_value={"duration": 60, "video": {"width": 4, "height": 4}}),
        )
        entered = asyncio.Event()

        async def frames(*args):
            entered.set()
            await asyncio.Event().wait()

        service._frames = frames
        await service.start(source=str(source), profile_id="synthetic-scoreboard", consent=True)
        await entered.wait()
        with pytest.raises(AnalysisError, match="live_or_vod_busy"):
            await service.start(source=str(source), profile_id="synthetic-scoreboard", consent=True)
        await service.cancel()
        assert service.status()["job"]["state"] == "CANCELED" and not service.active
        source.write_bytes(b"can write after file handle was closed")

    asyncio.run(exercise())


def test_ocr_failure_fails_closed_and_disk_failure_is_explicit(tmp_path, monkeypatch):
    async def exercise():
        import volleycuts.vod.service as module

        class FailedOCR(FakeOCR):
            async def ready(self):
                raise VisionError("ocr_unavailable")

        service = service_at(tmp_path, processor=FailedOCR)
        source = tmp_path / "fixture.mp4"
        source.write_bytes(b"stub")
        monkeypatch.setattr(
            module,
            "probe",
            AsyncMock(return_value={"duration": 60, "video": {"width": 4, "height": 4}}),
        )
        await service.start(source=str(source), profile_id="synthetic-scoreboard", consent=True)
        await service.task
        assert service.status()["job"]["error"] == "ocr_unavailable"
        monkeypatch.setattr(
            module,
            "inspect_destination",
            lambda *a, **k: (_ for _ in ()).throw(LocalStorageError("local_storage_low_space")),
        )
        with pytest.raises(LocalStorageError, match="local_storage_low_space"):
            await service.start(
                source=str(source), profile_id="synthetic-scoreboard", consent=True, repeat=True
            )
        assert not service.active and service.repo.list() == []

    asyncio.run(exercise())


def test_http_security_interface_and_mutual_exclusion(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings)
    headers = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        html = client.get("/").text
        assert "ANALISAR VOD DA TWITCH" in html and "/static/vod.js" in html
        assert client.get("/static/vod.js").status_code == 200
        assert client.get("/api/v1/vod/status", headers={"Host": "evil.test"}).status_code == 403
        assert client.post("/api/v1/vod/cancel", json={}).status_code == 403
        assert (
            client.post(
                "/api/v1/vod/metadata", json={"url": "http://internal"}, headers=headers
            ).json()["detail"]
            == "invalid_vod_url"
        )
        assert (
            client.post(
                "/api/v1/vod/start",
                json={"source": "x", "profile_id": "x", "duration": 99},
                headers=headers,
            ).status_code
            == 422
        )

        class Running:
            def done(self):
                return False

        app.state.vod.task = Running()
        for endpoint in (
            "/api/v1/bot/start",
            "/api/v1/capture/start",
            "/api/v1/vision/start",
            "/api/v1/score-automation/config",
            "/api/v1/bot/storage",
        ):
            response = client.post(endpoint, json={}, headers=headers)
            assert response.status_code == 409 and response.json()["detail"] == "vod_resource_busy"
        app.state.vod.task = None
        assert client.get("/api/v1/capture/status").json()["state"] == "DISABLED"


def test_migration_preserves_previous_library_records(tmp_path):
    repo = service_at(tmp_path).repo
    with repo._connect() as db:
        db.execute(
            "INSERT INTO clips(id,request_key,broadcaster_id,title,requested_duration,origin,requested_at,state,storage_root,storage_limit) VALUES('old','old','x','Old clip',30,'LOCAL_CAPTURE','2026','READY','old-root',1000)"
        )
        db.execute("PRAGMA user_version=13")
    initialize_database(repo.path.parent)
    assert repo.get("old")["state"] == "READY" and repo.get("old")["storage_root"] == "old-root"
    assert VodRepository(repo.path).latest() is None


def test_cancel_during_render_preserves_finished_mp4_and_repeat_uses_new_ids(tmp_path, monkeypatch):
    async def exercise():
        from volleycuts.vision.models import VisualEvent
        import volleycuts.vod.service as module

        service = service_at(tmp_path, processor=FakeOCR)
        source = tmp_path / "fixture.mp4"
        source.write_bytes(b"unit fixture, not actual media")
        monkeypatch.setattr(
            module,
            "probe",
            AsyncMock(return_value={"duration": 32, "video": {"width": 4, "height": 4}}),
        )

        class Detector:
            def __init__(self, profile):
                self.seen = set()

            def observe(self, frame, observations):
                second = round(frame.pts, 3)
                if second not in {8, 24} or second in self.seen:
                    return []
                self.seen.add(second)
                return [
                    VisualEvent(
                        id=str(second),
                        type="SCORE_CHANGED",
                        broadcaster_id="test",
                        stream_id="test",
                        epoch="test",
                        timeline_group="test",
                        pts=second,
                        confidence=0.9,
                        source="vision.score",
                        detector_version="fixture",
                        evidence={"previous": [0, 0], "current": [1, 0]},
                    )
                ]

        class Activity:
            def __init__(self, *args):
                pass

            def observe(self, *args):
                pass

            def evidence(self, event):
                return {
                    "visual": {
                        "available": True,
                        "duration_seconds": 12,
                        "continuity": 1,
                        "strength": 1,
                    },
                    "audio": {},
                    "score_context": {},
                }

        monkeypatch.setattr(module, "VisualDetector", Detector)
        monkeypatch.setattr(module, "ActivityAnalyzer", Activity)
        service._frames = AsyncMock(return_value=bytes(4 * 4 * 3 * 12))
        entered = asyncio.Event()
        count = 0

        async def fake_render(tools, source, output, candidate, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                part = output.with_suffix(".part")
                part.write_bytes(b"partial")
                try:
                    entered.set()
                    await asyncio.Event().wait()
                finally:
                    part.unlink()
            output.write_bytes(b"finished-test-sentinel")
            return {"duration": 5, "bytes": 22, "width": 4, "height": 4}

        monkeypatch.setattr(module, "render", fake_render)
        await service.start(
            source=str(source), profile_id="synthetic-scoreboard", duration=5, consent=True
        )
        await asyncio.wait_for(entered.wait(), 10)
        await service.cancel()
        ready = [row for row in service.repo.list() if row["state"] == "READY"]
        assert len(ready) == 1 and service.status()["job"]["generated"] == 1
        prior = Path(ready[0]["storage_root"]) / ready[0]["relative_path"]
        before = prior.read_bytes()
        assert not list(prior.parent.glob("*.part"))
        assert any(row["state"] == "FAILED" for row in service.repo.list())
        await service.start(
            source=str(source),
            profile_id="synthetic-scoreboard",
            duration=5,
            consent=True,
            repeat=True,
        )
        await service.task
        assert service.status()["job"]["generated"] == 2
        assert prior.read_bytes() == before
        assert len([r for r in service.repo.list() if r["state"] == "READY"]) == 3

    asyncio.run(exercise())


def test_recovery_defers_native_decode_while_live_owns_resources(tmp_path):
    async def exercise():
        service = service_at(tmp_path, busy=lambda: True)
        service.repo.enqueue_job("crashed", {})
        service.repo.interrupted = lambda: (_ for _ in ()).throw(
            AssertionError("LIVE must take priority")
        )
        await service.start_app()
        assert service.repo.latest()["state"] == "INTERRUPTED"

    asyncio.run(exercise())
