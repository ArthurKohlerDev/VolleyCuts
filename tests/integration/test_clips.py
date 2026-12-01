import asyncio
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from volleycuts.clips.download import DownloadError, checked_url, download_mp4, validate_mp4
from volleycuts.clips.manager import ClipError, ClipManager
from volleycuts.core.config import load_settings
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.monitor import MonitorRepository
from volleycuts.twitch.client import TwitchError
from volleycuts.web.app import create_app


class Auth:
    state = "connected"
    rate_limit_until = 0

    def __init__(self):
        self.calls = 0
        self.scopes = ["clips:edit", "channel:manage:clips"]
        self.create_error = None

    async def start(self):
        pass

    async def close(self):
        pass

    def status(self):
        return {"state": self.state, "account": {"id": "11", "scopes": self.scopes}}

    async def create_clip(self, **kwargs):
        self.calls += 1
        if self.create_error:
            raise TwitchError(self.create_error)
        return {"data": [{"id": "testclip", "edit_url": "https://fake.invalid/private"}]}

    async def get_authenticated(self, path, *, params=None):
        if path == "/helix/clips":
            return {
                "data": [
                    {
                        "id": "testclip",
                        "broadcaster_id": "11",
                        "title": "title",
                        "duration": 30,
                        "created_at": "2026-12-01T00:00:00Z",
                    }
                ]
            }
        if path == "/helix/clips/downloads":
            return {
                "data": [
                    {
                        "clip_id": "testclip",
                        "landscape_download_url": "https://production.assets.clips.twitchcdn.net/fake",
                    }
                ]
            }
        raise AssertionError(path)


class Monitor:
    live_state = "LIVE"

    def __init__(self, repo):
        self.repo = repo
        self.stream = {"id": "stream1", "user_id": "11"}


async def fake_download(url, *, root, clip_id, max_bytes):
    path = root / "originals" / (clip_id + ".mp4")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic-video")
    return "originals/" + clip_id + ".mp4", path.stat().st_size


def setup(tmp_path):
    path = initialize_database(tmp_path)
    monitor_repo = MonitorRepository(path)
    monitor_repo.save_config(
        {
            "broadcaster_id": "11",
            "login": "player",
            "display_name": "Player",
            "profile_image_url": "",
            "canonical_url": "https://www.twitch.tv/player",
            "game_profile": "just_volleyball",
            "auto_monitor": 0,
        }
    )
    monitor_repo.observe(
        {
            "id": "stream1",
            "user_id": "11",
            "title": "live",
            "game_name": "game",
            "started_at": "2026-12-01T00:00:00Z",
        }
    )
    repo = ClipRepository(path)
    auth = Auth()
    monitor = Monitor(monitor_repo)
    manager = ClipManager(repo, auth, monitor, tmp_path, downloader=fake_download)
    return manager, repo, auth, monitor


def configure(repo, enabled=True, auto=True):
    repo.update_config(
        enabled=enabled, duration=30, auto_download=auto, directory="", storage_limit=100000
    )


def test_migration_defaults_and_no_consent(tmp_path):
    manager, repo, auth, monitor = setup(tmp_path)
    assert repo.config()["enabled"] == 0
    with pytest.raises(ClipError):
        asyncio.run(manager.request("one", 30, "title"))
    assert auth.calls == 0


def test_permissions_duration_and_live_gates(tmp_path):
    manager, repo, auth, monitor = setup(tmp_path)
    configure(repo)

    async def run():
        auth.scopes = []
        with pytest.raises(ClipError):
            await manager.request("one", 30, "title")
        auth.scopes = ["clips:edit", "channel:manage:clips"]
        for invalid in [4, 61, 5.25, float("nan")]:
            with pytest.raises(ClipError):
                await manager.request("one", invalid, "title")
        monitor.live_state = "OFFLINE"
        with pytest.raises(ClipError):
            await manager.request("one", 30, "title")

    asyncio.run(run())
    assert auth.calls == 0


def test_create_process_download_and_local_idempotence(tmp_path):
    manager, repo, auth, _ = setup(tmp_path)
    configure(repo)

    async def run():
        row = await manager.request("request1", 30, "title")
        duplicate = await manager.request("request1", 30, "title")
        assert row["id"] == duplicate["id"]
        await manager._process(row)
        item = repo.get(row["id"])
        assert item["state"] == "READY" and item["twitch_id"] == "testclip"
        assert item["approval"] == "PENDING_REVIEW" and auth.calls == 1
        assert repo.approval(row["id"], "APPROVED")
        assert repo.approval(row["id"], "REJECTED")
        assert "fake.invalid" not in json.dumps(item)

    asyncio.run(run())


def test_uncertain_create_is_never_replayed(tmp_path):
    manager, repo, auth, _ = setup(tmp_path)
    configure(repo)
    auth.create_error = "timeout"

    async def run():
        row = await manager.request("request1", 30, "title")
        await manager._process(row)
        assert repo.get(row["id"])["state"] == "UNKNOWN_OUTCOME"
        repo.recover()
        assert repo.pending() is None and auth.calls == 1

    asyncio.run(run())


def test_recovery_preserves_id_and_never_replays_create(tmp_path):
    manager, repo, auth, _ = setup(tmp_path)
    configure(repo)

    async def run():
        row = await manager.request("request1", 30, "title")
        repo.transition(row["id"], "CREATING", expected=("REQUESTED",))
        repo.recover()
        assert repo.get(row["id"])["state"] == "UNKNOWN_OUTCOME"
        assert auth.calls == 0

    asyncio.run(run())


def test_destination_policy_blocks_untrusted_urls():
    host, _ = checked_url("https://production.assets.clips.twitchcdn.net/a?x=y")
    assert host == "production.assets.clips.twitchcdn.net"
    for value in [
        "http://production.assets.clips.twitchcdn.net/a",
        "https://127.0.0.1/a",
        "https://production.assets.clips.twitchcdn.net.evil.invalid/a",
        "https://evil.invalid/a",
        "https://u@production.assets.clips.twitchcdn.net/a",
    ]:
        with pytest.raises(DownloadError):
            checked_url(value)


def test_mp4_structural_check(tmp_path):
    def box(name, payload):
        return (len(payload) + 8).to_bytes(4, "big") + name + payload

    path = tmp_path / "synthetic.mp4"
    path.write_bytes(box(b"ftyp", b"0" * 16) + box(b"mdat", b"1" * 20) + box(b"moov", b"2" * 8))
    validate_mp4(path)
    path.write_bytes(b"not video" * 20)
    with pytest.raises(DownloadError):
        validate_mp4(path)


@pytest.mark.parametrize(
    "case", ["valid", "interrupted", "expired", "redirect", "oversized", "invalid"]
)
def test_streaming_download_with_simulated_https(tmp_path, monkeypatch, case):
    def box(name, payload):
        return (len(payload) + 8).to_bytes(4, "big") + name + payload

    video = box(b"ftyp", b"0" * 16) + box(b"mdat", b"1" * 20) + box(b"moov", b"2" * 8)
    if case == "invalid":
        video = b"x" * len(video)
    if case == "expired":
        response = b"HTTP/1.1 403 Forbidden\r\n\r\n"
    elif case == "redirect":
        response = b"HTTP/1.1 302 Found\r\nLocation: https://127.0.0.1/private\r\n\r\n"
    else:
        length = len(video) + (10 if case == "interrupted" else 0)
        response = (
            f"HTTP/1.1 200 OK\r\nContent-Type: video/mp4\r\nContent-Length: {length}\r\n\r\n"
        ).encode() + video
    writes = []

    class Writer:
        def write(self, data):
            writes.append(data)

        async def drain(self):
            pass

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def connect(*args, **kwargs):
        reader = asyncio.StreamReader()
        reader.feed_data(response)
        reader.feed_eof()
        return reader, Writer()

    async def resolve(host):
        return ["8.8.8.8"]

    monkeypatch.setattr("volleycuts.clips.download._resolve_public", resolve)
    monkeypatch.setattr("asyncio.open_connection", connect)
    identifier = "a" * 32

    async def run():
        return await download_mp4(
            "https://production.assets.clips.twitchcdn.net/example?signature=fake",
            root=tmp_path / "managed",
            clip_id=identifier,
            max_bytes=64 if case == "oversized" else 1000,
        )

    if case == "valid":
        relative, size = asyncio.run(run())
        assert size == len(video)
        assert (tmp_path / "managed" / relative).read_bytes() == video
    else:
        with pytest.raises(DownloadError):
            asyncio.run(run())
        assert not (tmp_path / "managed" / "originals" / (identifier + ".mp4")).exists()
    assert not (tmp_path / "managed" / "temp" / (identifier + ".part")).exists()
    assert all(b"Authorization" not in request for request in writes)


def test_local_media_and_api_security(tmp_path):
    manager, repo, auth, _ = setup(tmp_path)
    configure(repo)
    row = asyncio.run(manager.request("media", 30, "title"))
    asyncio.run(manager._process(row))
    settings = replace(load_settings({}), data_dir=tmp_path, log_dir=tmp_path / "logs")
    app = create_app(settings, auth_session=auth)
    headers = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/v1/clips", headers={"Host": "evil.invalid"}).status_code == 403
        assert client.post(f"/api/v1/clips/{row['id']}/approve", json={}).status_code == 403
        response = client.get(f"/api/v1/clips/{row['id']}/media", headers={"Range": "bytes=0-3"})
        assert response.status_code == 206 and response.content == b"synt"
        assert (
            client.post(f"/api/v1/clips/{row['id']}/approve", headers=headers, json={}).status_code
            == 200
        )
        assert (
            client.post(f"/api/v1/clips/{row['id']}/reject", headers=headers, json={}).status_code
            == 200
        )
        assert client.get("/api/v1/clips/../../secret/media").status_code == 404
        assert "fake.invalid" not in client.get("/api/v1/clips").text
