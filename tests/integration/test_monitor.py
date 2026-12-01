import asyncio
import json
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.core.events import StreamEnded, StreamMonitoringActivated, StreamStarted
from volleycuts.storage.database import initialize_database
from volleycuts.storage.monitor import MonitorRepository
from volleycuts.twitch.client import TwitchError
from volleycuts.twitch.eventsub import (
    EventSub,
    EventSubError,
    SubscriptionRevoked,
    validate_socket_url,
)
from volleycuts.twitch.monitor import MonitorError, MonitorSupervisor, channel_login
from volleycuts.web.app import create_app


class FakeAuth:
    def __init__(self):
        self.state = "connected"
        self.live = None
        self.fail = False
        self.subscriptions = []
        self.listing = []
        self.conflict = False

    async def start(self):
        pass

    async def close(self):
        pass

    async def disconnect(self):
        self.state = "disconnected"
        return True

    def status(self):
        return {"state": self.state, "account": {"login": "player"}}

    async def get_authenticated(self, path, *, params=None):
        if self.fail:
            raise TwitchError("server_error")
        if path == "/helix/users":
            login = params["login"]
            if login == "missing":
                return {"data": []}
            return {
                "data": [
                    {
                        "id": "22" if login == "second" else "11",
                        "login": login,
                        "display_name": login.title(),
                        "profile_image_url": "https://example.invalid/avatar",
                    }
                ]
            }
        if path == "/helix/streams":
            return {"data": [self.live] if self.live else []}
        if path == "/helix/eventsub/subscriptions":
            return {"data": self.listing, "pagination": {}}
        raise AssertionError(path)

    async def create_event_subscription(self, *, event_type, broadcaster_id, session_id):
        self.subscriptions.append(event_type)
        if self.conflict:
            raise TwitchError("conflict")
        return {
            "data": [
                {
                    "type": event_type,
                    "status": "enabled",
                    "condition": {"broadcaster_user_id": broadcaster_id},
                    "transport": {"session_id": session_id},
                }
            ]
        }


class FakeEventSub:
    def __init__(self, auth, on_event):
        self.on_event = on_event

    async def run(self, channel):
        await self.on_event("ready")
        await asyncio.Event().wait()


def stream(stream_id="stream1", channel="11"):
    return {
        "id": stream_id,
        "user_id": channel,
        "title": "Live",
        "game_name": "Just Volleyball",
        "started_at": "2026-12-01T10:00:00Z",
        "viewer_count": 5,
        "thumbnail_url": "https://example.invalid/thumb",
    }


def make_monitor(tmp_path):
    db = initialize_database(tmp_path)
    repo = MonitorRepository(db)
    auth = FakeAuth()
    events = []
    monitor = MonitorSupervisor(
        repo,
        auth,
        eventsub_factory=FakeEventSub,
        normal_interval=100,
        degraded_interval=100,
        event_sink=events.append,
    )
    return monitor, auth, repo, events


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Player_1", "player_1"),
        ("https://www.twitch.tv/Player_1", "player_1"),
        ("https://twitch.tv/player/", "player"),
    ],
)
def test_channel_input(value, expected):
    assert channel_login(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://evil.invalid/player",
        "http://twitch.tv/player",
        "https://twitch.tv.evil.invalid/player",
        "https://twitch.tv/player/videos",
        "https://twitch.tv/player?x=1",
        "https://user@twitch.tv/player",
        "https://twitch.tv//player",
        "invalid name",
    ],
)
def test_invalid_channel_input(value):
    with pytest.raises(MonitorError):
        channel_login(value)


def test_migration_is_idempotent_and_configuration_persists(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        config = await monitor.configure("https://www.twitch.tv/player", "just_volleyball", False)
        assert config["broadcaster_id"] == "11"
        await monitor.close()

    asyncio.run(run())
    initialize_database(tmp_path)
    assert MonitorRepository(tmp_path / "volleycuts.sqlite3").config()["login"] == "player"


def test_channel_missing_preserves_configuration(tmp_path):
    monitor, _, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        with pytest.raises(MonitorError):
            await monitor.configure("missing", "just_volleyball", False)
        assert repo.config()["broadcaster_id"] == "11"

    asyncio.run(run())


def test_reconciliation_no_false_end_and_new_stream(tmp_path):
    monitor, auth, repo, events = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        await monitor.reconcile("11")
        assert monitor.live_state == "OFFLINE"
        auth.live = stream()
        await monitor.reconcile("11")
        await monitor.reconcile("11")
        assert monitor.live_state == "LIVE" and len(repo.sessions()) == 1
        assert sum(isinstance(e, StreamStarted) for e in events) == 1
        auth.fail = True
        await monitor.reconcile("11")
        assert monitor.live_state == "UNKNOWN" and repo.active("11") is not None
        auth.fail = False
        auth.live = None
        await monitor.reconcile("11")
        assert repo.active("11") is not None
        monitor.offline_since = time.monotonic() - 3
        await monitor.reconcile("11")
        assert repo.active("11") is None
        assert sum(isinstance(e, StreamEnded) for e in events) == 1
        auth.live = stream("stream2")
        await monitor.reconcile("11")
        assert repo.active("11")["stream_id"] == "stream2"
        # An old offline notification is only a hint; the latest Helix response stays live.
        await monitor._socket_event("notification")
        await monitor.reconcile("11")
        assert repo.active("11")["stream_id"] == "stream2"

    asyncio.run(run())


def test_start_stop_and_restart_do_not_end_stream(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        for _ in range(50):
            if repo.active("11"):
                break
            await asyncio.sleep(0.01)
        assert repo.active("11") is not None
        await monitor.stop()
        assert repo.active("11")["interruption_reason"] == "user_stopped"
        await monitor.start()
        await asyncio.sleep(0.05)
        await monitor.stop()
        assert len(repo.sessions()) == 1 and repo.active("11") is not None
        assert monitor.worker is None and monitor.eventsub_task is None

    asyncio.run(run())


def test_channel_change_keeps_prior_unconfirmed_session(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.05)
        auth.live = None
        await monitor.configure("second", "just_volleyball", False)
        assert repo.config()["broadcaster_id"] == "22"
        assert repo.active("11")["interruption_reason"] == "channel_changed"

    asyncio.run(run())


class Socket:
    def __init__(self, messages=()):
        self.queue = asyncio.Queue()
        for m in messages:
            self.queue.put_nowait(json.dumps(m))
        self.closed = False

    async def recv(self):
        return await self.queue.get()

    async def close(self):
        self.closed = True


def welcome(session="socket1"):
    return {
        "metadata": {"message_type": "session_welcome"},
        "payload": {
            "session": {"id": session, "status": "connected", "keepalive_timeout_seconds": 1}
        },
    }


def message(kind, mid="1", channel="11", status="enabled"):
    return {
        "metadata": {"message_type": kind, "message_id": mid},
        "payload": {
            "subscription": {
                "type": "stream.offline",
                "status": status,
                "condition": {"broadcaster_user_id": channel},
            },
            "event": {"broadcaster_user_id": channel},
        },
    }


def test_eventsub_dedup_and_revocation():
    async def run():
        calls = []

        async def received(kind):
            calls.append(kind)

        eventsub = EventSub(FakeAuth(), received)
        payload = json.dumps(message("notification"))
        await eventsub._dispatch(payload, "11")
        await eventsub._dispatch(payload, "11")
        assert calls == ["notification"]
        with pytest.raises(SubscriptionRevoked):
            await eventsub._dispatch(
                json.dumps(message("revocation", mid="2", status="authorization_revoked")), "11"
            )

    asyncio.run(run())


def test_eventsub_handoff_preserves_old_until_welcome():
    async def run():
        old = Socket()
        new = Socket()

        async def connector(url):
            assert not old.closed
            return new

        received = []

        async def callback(kind):
            received.append(kind)

        eventsub = EventSub(FakeAuth(), callback, connector=connector)
        task = asyncio.create_task(
            eventsub._handoff(old, "wss://eventsub.wss.twitch.tv/ws?session=fake", "11")
        )
        old.queue.put_nowait(json.dumps(message("notification")))
        await asyncio.sleep(0.02)
        assert not old.closed and received == ["notification"]
        new.queue.put_nowait(json.dumps(welcome("socket2")))
        selected, _, _ = await task
        assert selected is new and old.closed

    asyncio.run(run())


def test_subscription_conflict_and_uncertain_are_reconciled():
    async def run():
        auth = FakeAuth()
        auth.conflict = True

        async def noop(kind):
            pass

        e = EventSub(auth, noop)
        auth.listing = [
            {
                "type": "stream.online",
                "status": "enabled",
                "condition": {"broadcaster_user_id": "11"},
                "transport": {"session_id": "socket1"},
            }
        ]
        await e._subscribe("stream.online", "11", "socket1")
        assert len(auth.subscriptions) == 1
        with pytest.raises(EventSubError):
            await e._subscribe("stream.offline", "11", "socket1")

    asyncio.run(run())


def test_socket_url_validation():
    assert validate_socket_url("wss://eventsub.wss.twitch.tv/ws?token=opaque")
    for value in [
        "wss://evil.invalid/ws",
        "ws://eventsub.wss.twitch.tv/ws",
        "wss://eventsub.wss.twitch.tv.evil.invalid/ws",
        "wss://user@eventsub.wss.twitch.tv/ws",
        "wss://eventsub.wss.twitch.tv:444/ws",
    ]:
        assert not validate_socket_url(value)


def test_monitor_api_protection_and_manual_control(tmp_path):
    auth = FakeAuth()
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings, auth)
    app.state.monitor.eventsub_factory = FakeEventSub
    origin = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert (
            client.get("/api/v1/monitor/config", headers={"Host": "evil.invalid"}).status_code
            == 403
        )
        assert client.put("/api/v1/monitor/config", json={"channel": "player"}).status_code == 403
        response = client.put(
            "/api/v1/monitor/config",
            json={"channel": "player", "auto_monitor": False},
            headers=origin,
        )
        assert response.status_code == 200 and response.json()["config"]["broadcaster_id"] == "11"
        assert client.post("/api/v1/monitor/start", json={}, headers=origin).status_code == 200
        assert (
            client.post("/api/v1/monitor/stop", json={}, headers=origin).json()["state"]
            == "DISABLED"
        )
        assert client.get("/api/v1/twitch/channel").json()["channel"]["login"] == "player"


def test_eventsub_welcome_reconnect_and_no_resubscribe():
    async def run():
        old, new = Socket([welcome("first")]), Socket([welcome("second")])
        connections = []

        async def connector(url):
            connections.append(url)
            return old if len(connections) == 1 else new

        received = []

        async def callback(kind):
            received.append(kind)

        auth = FakeAuth()
        service = EventSub(auth, callback, connector=connector)
        task = asyncio.create_task(service.run("11"))
        for _ in range(100):
            if "ready" in received:
                break
            await asyncio.sleep(0.01)
        assert auth.subscriptions == ["stream.online", "stream.offline"]
        old.queue.put_nowait(
            json.dumps(
                {
                    "metadata": {"message_type": "session_reconnect"},
                    "payload": {
                        "session": {"reconnect_url": "wss://eventsub.wss.twitch.tv/ws?opaque=1"}
                    },
                }
            )
        )
        for _ in range(100):
            if "recovered" in received:
                break
            await asyncio.sleep(0.01)
        assert old.closed and not new.closed
        assert len(auth.subscriptions) == 2 and connections[-1].endswith("?opaque=1")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert new.closed

    asyncio.run(run())


def test_eventsub_missing_keepalive_closes_socket():
    async def run():
        sock = Socket([welcome()])

        async def connector(url):
            return sock

        async def callback(kind):
            pass

        service = EventSub(FakeAuth(), callback, connector=connector)
        with pytest.raises(EventSubError):
            await asyncio.wait_for(service.run("11"), timeout=3.5)
        assert sock.closed

    asyncio.run(run())


def test_unexpected_websocket_loss_is_sanitized_and_closed():
    class LostSocket(Socket):
        async def recv(self):
            if self.queue.empty():
                raise ConnectionError("fake-secret")
            return await super().recv()

    async def run():
        sock = LostSocket([welcome()])

        async def connector(url):
            return sock

        async def callback(kind):
            pass

        with pytest.raises(EventSubError) as error:
            await EventSub(FakeAuth(), callback, connector=connector).run("11")
        assert "fake-secret" not in str(error.value) and sock.closed

    asyncio.run(run())


def test_uncertain_subscription_outcome_checks_listing_once():
    class Uncertain(FakeAuth):
        async def create_event_subscription(self, **kwargs):
            self.subscriptions.append(kwargs["event_type"])
            raise TwitchError("timeout")

    async def run():
        auth = Uncertain()
        auth.listing = [
            {
                "type": "stream.online",
                "status": "enabled",
                "condition": {"broadcaster_user_id": "11"},
                "transport": {"session_id": "socket1"},
            }
        ]

        async def callback(kind):
            pass

        eventsub = EventSub(auth, callback)
        await eventsub._subscribe("stream.online", "11", "socket1")
        assert auth.subscriptions == ["stream.online"]

    asyncio.run(run())


def test_subscription_revocation_preserves_helix_monitoring(tmp_path):
    class Revoked:
        def __init__(self, auth, on_event):
            self.on_event = on_event

        async def run(self, channel):
            await self.on_event("ready")
            await asyncio.sleep(0.05)
            raise SubscriptionRevoked("authorization_revoked")

    monitor, auth, repo, _ = make_monitor(tmp_path)
    monitor.eventsub_factory = Revoked

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.15)
        assert monitor.state == "DEGRADED" and repo.active("11") is not None
        assert monitor.status()["eventsub_state"] == "BLOCKED"
        assert monitor.worker is not None
        await monitor.stop()

    asyncio.run(run())


def test_automatic_monitor_recovers_after_restart(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        auth.live = stream()
        await monitor.configure("player", "just_volleyball", True)
        await asyncio.sleep(0.05)
        assert repo.active("11") is not None
        await monitor.close()
        restarted = MonitorSupervisor(
            repo, auth, eventsub_factory=FakeEventSub, normal_interval=100, degraded_interval=100
        )
        await restarted.start_app()
        await asyncio.sleep(0.1)
        assert restarted.worker is not None and restarted.live_state == "LIVE"
        await restarted.close()
        assert len(repo.sessions()) == 1 and repo.active("11") is not None

    asyncio.run(run())


def test_migration_version_and_no_future_tables(tmp_path):
    import sqlite3

    path = initialize_database(tmp_path)
    initialize_database(tmp_path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {
            "monitor_config",
            "stream_sessions",
            "clip_config",
            "clips",
            "capture_config",
            "capture_segments",
            "capture_roots",
            "capture_reservations",
            "capture_reservation_segments",
            "capture_epochs",
        }


def test_stale_old_stream_never_ends_newer_stream(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream("old")
        await monitor.reconcile("11")
        auth.live = stream("new")
        await monitor.reconcile("11")
        assert repo.active("11")["stream_id"] == "new"
        auth.live = stream("old")
        await monitor.reconcile("11")
        assert repo.active("11")["stream_id"] == "new"
        assert monitor.live_state == "UNKNOWN"

    asyncio.run(run())


def test_duplicate_offline_observations_do_not_end_immediately(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.reconcile("11")
        auth.live = None
        await monitor.reconcile("11")
        await monitor.reconcile("11")
        assert repo.active("11") is not None

    asyncio.run(run())


def test_rate_limit_does_not_close_active_session(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.reconcile("11")

        async def limited(path, *, params=None):
            raise TwitchError("rate_limited", 120)

        auth.get_authenticated = limited
        await monitor.reconcile("11")
        assert monitor.live_state == "UNKNOWN" and repo.active("11") is not None

    asyncio.run(run())


def test_auth_disconnect_stops_monitor_without_ending_live(tmp_path):
    auth = FakeAuth()
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings, auth)
    app.state.monitor.eventsub_factory = FakeEventSub
    origin = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        client.put("/api/v1/monitor/config", json={"channel": "player"}, headers=origin)
        auth.live = stream()
        client.post("/api/v1/monitor/start", json={}, headers=origin)
        for _ in range(100):
            if app.state.monitor.repo.active("11"):
                break
            time.sleep(0.01)
        assert app.state.monitor.repo.active("11") is not None
        assert (
            client.post("/api/v1/twitch/auth/disconnect", json={}, headers=origin).status_code
            == 200
        )
        assert app.state.monitor.worker is None
        assert app.state.monitor.repo.active("11")["interruption_reason"] == "account_disconnected"


def test_subscription_forbidden_blocks_retries_but_keeps_monitoring(tmp_path):
    class ForbiddenSocket:
        def __init__(self, auth, on_event):
            pass

        async def run(self, channel):
            raise TwitchError("forbidden")

    monitor, auth, repo, _ = make_monitor(tmp_path)
    monitor.eventsub_factory = ForbiddenSocket

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.reconcile("11")
        await monitor.start()
        await asyncio.sleep(0.1)
        assert monitor.state == "DEGRADED" and monitor.worker is not None
        assert repo.active("11") is not None
        assert monitor.status()["eventsub_error"] == "subscription_rejected"
        await monitor.stop()

    asyncio.run(run())


def test_configure_and_stop_are_serialized(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.gather(monitor.stop(), monitor.configure("second", "just_volleyball", False))
        assert monitor.worker is None and repo.config()["broadcaster_id"] == "22"
        assert monitor.state == "DISABLED"

    asyncio.run(run())


def test_migration_preserves_existing_unrelated_data(tmp_path):
    import sqlite3

    path = tmp_path / "volleycuts.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE existing(value TEXT)")
        db.execute("INSERT INTO existing VALUES ('preserved')")
    initialize_database(tmp_path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT value FROM existing").fetchone() == ("preserved",)
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6


def test_restart_reactivates_existing_stream_without_new_history(tmp_path):
    monitor, auth, repo, _ = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.05)
        await monitor.stop()
        events = []
        restarted = MonitorSupervisor(
            repo,
            auth,
            eventsub_factory=FakeEventSub,
            normal_interval=100,
            degraded_interval=100,
            event_sink=events.append,
        )
        await restarted.start()
        await asyncio.sleep(0.05)
        await restarted.reconcile("11")
        activated = [e for e in events if isinstance(e, StreamMonitoringActivated)]
        assert len(activated) == 1 and activated[0].stream_id == "stream1"
        assert not any(isinstance(e, StreamStarted) for e in events)
        assert len(repo.sessions()) == 1
        await restarted.stop()

    asyncio.run(run())


def test_manual_resume_uses_new_activation_for_same_stream(tmp_path):
    monitor, auth, repo, events = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.05)
        await monitor.stop()
        await monitor.start()
        await asyncio.sleep(0.05)
        await monitor.reconcile("11")
        activated = [e for e in events if isinstance(e, StreamMonitoringActivated)]
        assert len(activated) == 2
        assert all((e.broadcaster_id, e.stream_id) == ("11", "stream1") for e in activated)
        assert activated[0].activation_id != activated[1].activation_id
        assert sum(isinstance(e, StreamStarted) for e in events) == 1
        assert not any(isinstance(e, StreamEnded) for e in events) and len(repo.sessions()) == 1
        await monitor.stop()

    asyncio.run(run())


def test_helix_recovers_and_reactivates_same_live(tmp_path):
    monitor, auth, repo, events = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.reconcile("11")
        auth.fail = True
        await monitor.reconcile("11")
        assert monitor.live_state == "UNKNOWN" and repo.active("11")
        auth.fail = False
        await monitor.reconcile("11")
        await monitor.reconcile("11")
        activations = [e for e in events if isinstance(e, StreamMonitoringActivated)]
        assert (
            len(activations) == 2 and activations[0].activation_id != activations[1].activation_id
        )
        assert sum(isinstance(e, StreamStarted) for e in events) == 1
        assert not any(isinstance(e, StreamEnded) for e in events) and len(repo.sessions()) == 1

    asyncio.run(run())


def test_new_live_ends_old_and_activates_new_once(tmp_path):
    monitor, auth, repo, events = make_monitor(tmp_path)

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream("old")
        await monitor.reconcile("11")
        auth.live = stream("new")
        await monitor.reconcile("11")
        await monitor.reconcile("11")
        activations = [e.stream_id for e in events if isinstance(e, StreamMonitoringActivated)]
        assert activations == ["old", "new"]
        assert sum(isinstance(e, StreamStarted) for e in events) == 2
        assert sum(isinstance(e, StreamEnded) for e in events) == 1
        assert len(repo.sessions()) == 2 and repo.active("11")["stream_id"] == "new"

    asyncio.run(run())


def test_websocket_failure_leaves_helix_active_in_degraded_mode(tmp_path):
    class DownSocket:
        def __init__(self, auth, on_event):
            pass

        async def run(self, channel):
            raise EventSubError("offline")

    monitor, auth, repo, events = make_monitor(tmp_path)
    monitor.eventsub_factory = DownSocket
    monitor.degraded_interval = 0.03

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.15)
        assert monitor.state == "DEGRADED" and monitor.live_state == "LIVE"
        assert monitor.status()["eventsub_state"] == "RETRYING"
        assert monitor.worker and repo.active("11") and len(repo.sessions()) == 1
        assert not any(isinstance(e, StreamEnded) for e in events)
        await monitor.stop()

    asyncio.run(run())


def test_rejected_subscription_helix_fallback_and_explicit_retry(tmp_path):
    class RecoverableSocket:
        attempts = 0
        allowed = False

        def __init__(self, auth, on_event):
            self.on_event = on_event

        async def run(self, channel):
            self.__class__.attempts += 1
            if not self.__class__.allowed:
                raise TwitchError("forbidden")
            await self.on_event("ready")
            await asyncio.Event().wait()

    monitor, auth, repo, events = make_monitor(tmp_path)
    monitor.eventsub_factory = RecoverableSocket
    monitor.degraded_interval = 0.03
    polls = []
    original_get = auth.get_authenticated

    async def counted_get(path, *, params=None):
        if path == "/helix/streams":
            polls.append(path)
        return await original_get(path, params=params)

    auth.get_authenticated = counted_get

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.15)
        assert monitor.state == "DEGRADED" and monitor.live_state == "LIVE"
        assert monitor.status()["eventsub_state"] == "BLOCKED" and RecoverableSocket.attempts == 1
        assert repo.active("11") and len(repo.sessions()) == 1
        assert len(polls) >= 2
        await monitor.start()
        await asyncio.sleep(0.1)
        assert RecoverableSocket.attempts == 2 and monitor.status()["eventsub_state"] == "BLOCKED"
        RecoverableSocket.allowed = True
        await monitor.start()
        await asyncio.sleep(0.1)
        assert RecoverableSocket.attempts == 3 and monitor.state == "MONITORING"
        assert monitor.status()["eventsub_state"] == "CONNECTED"
        assert not any(isinstance(e, StreamEnded) for e in events)
        assert len([e for e in events if isinstance(e, StreamMonitoringActivated)]) == 2
        assert len(repo.sessions()) == 1
        await monitor.stop()

    asyncio.run(run())


def test_lost_authorization_stops_helix_without_falsely_ending(tmp_path):
    class RevokedSocket:
        def __init__(self, auth, on_event):
            pass

        async def run(self, channel):
            await asyncio.sleep(0.05)
            raise SubscriptionRevoked("authorization_revoked")

    monitor, auth, repo, events = make_monitor(tmp_path)
    monitor.eventsub_factory = RevokedSocket

    async def validate():
        await asyncio.sleep(0.01)
        auth.state = "reauthorization_required"

    auth.validate = validate

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.2)
        assert monitor.state == "AUTH_REQUIRED" and monitor.worker is None
        assert (
            repo.active("11")
            and repo.active("11")["interruption_reason"] == "authentication_unavailable"
        )
        assert not any(isinstance(e, StreamEnded) for e in events)

    asyncio.run(run())


def test_websocket_recovers_same_stream_with_new_activation(tmp_path, monkeypatch):
    class FlakySocket:
        calls = 0
        drop = None

        def __init__(self, auth, on_event):
            self.on_event = on_event

        async def run(self, channel):
            self.__class__.calls += 1
            await self.on_event("ready")
            if self.__class__.calls == 1:
                await self.__class__.drop.wait()
                raise EventSubError("simulated disconnect")
            await asyncio.Event().wait()

    monkeypatch.setattr("volleycuts.twitch.monitor.random.uniform", lambda a, b: 0.01)
    monitor, auth, repo, events = make_monitor(tmp_path)
    monitor.eventsub_factory = FlakySocket
    monitor.normal_interval = 0.03
    monitor.degraded_interval = 0.03

    async def run():
        FlakySocket.drop = asyncio.Event()
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.1)
        assert monitor.state == "MONITORING"
        FlakySocket.drop.set()
        for _ in range(100):
            if (
                FlakySocket.calls >= 2
                and len([e for e in events if isinstance(e, StreamMonitoringActivated)]) >= 2
            ):
                break
            await asyncio.sleep(0.01)
        activations = [e for e in events if isinstance(e, StreamMonitoringActivated)]
        assert FlakySocket.calls == 2 and monitor.state == "MONITORING"
        assert (
            len(activations) == 2 and activations[0].activation_id != activations[1].activation_id
        )
        assert sum(isinstance(e, StreamStarted) for e in events) == 1
        assert not any(isinstance(e, StreamEnded) for e in events) and len(repo.sessions()) == 1
        await monitor.stop()

    asyncio.run(run())


def test_stopping_blocked_monitor_clears_eventsub_status(tmp_path):
    class ForbiddenSocket:
        def __init__(self, auth, on_event):
            pass

        async def run(self, channel):
            raise TwitchError("forbidden")

    monitor, auth, _, _ = make_monitor(tmp_path)
    monitor.eventsub_factory = ForbiddenSocket

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        await monitor.start()
        await asyncio.sleep(0.05)
        assert monitor.status()["eventsub_state"] == "BLOCKED"
        await monitor.stop()
        assert monitor.status()["eventsub_state"] == "DISABLED"

    asyncio.run(run())


def test_degraded_helix_confirms_end_without_eventsub(tmp_path):
    class ForbiddenSocket:
        def __init__(self, auth, on_event):
            pass

        async def run(self, channel):
            raise TwitchError("forbidden")

    monitor, auth, repo, events = make_monitor(tmp_path)
    monitor.eventsub_factory = ForbiddenSocket

    async def run():
        await monitor.configure("player", "just_volleyball", False)
        auth.live = stream()
        await monitor.start()
        await asyncio.sleep(0.1)
        assert monitor.state == "DEGRADED" and repo.active("11")
        auth.live = None
        await monitor.reconcile("11")
        assert repo.active("11") is not None
        monitor.offline_since = time.monotonic() - 3
        await monitor.reconcile("11")
        assert monitor.state == "DEGRADED" and monitor.live_state == "OFFLINE"
        assert repo.active("11") is None
        assert sum(isinstance(e, StreamEnded) for e in events) == 1
        assert monitor.worker is not None
        await monitor.stop()

    asyncio.run(run())
