"""One-channel monitoring supervisor; Helix is authoritative for observed state."""

import asyncio
import random
import re
import time
import uuid
from urllib.parse import urlsplit

from volleycuts.core.events import (
    MonitoringInterrupted,
    MonitoringRecovered,
    MonitoringStarted,
    MonitoringStopped,
    StreamEnded,
    StreamMonitoringActivated,
    StreamStarted,
)
from volleycuts.storage.monitor import MonitorRepository
from volleycuts.twitch.client import TwitchError
from volleycuts.twitch.eventsub import EventSub, EventSubError, SubscriptionRevoked


class MonitorError(Exception):
    pass


def channel_login(value: str) -> str:
    value = value.strip()
    if "://" in value:
        try:
            parsed = urlsplit(value)
            if (
                parsed.scheme != "https"
                or parsed.hostname not in {"www.twitch.tv", "twitch.tv"}
                or parsed.port is not None
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError
            if not re.fullmatch(r"/[A-Za-z0-9_]{1,25}/?", parsed.path):
                raise ValueError
            value = parsed.path.strip("/")
        except ValueError:
            raise MonitorError("URL de canal inválida") from None
    if not re.fullmatch(r"[A-Za-z0-9_]{1,25}", value):
        raise MonitorError("Nome de canal inválido")
    return value.lower()


class MonitorSupervisor:
    def __init__(
        self,
        repo: MonitorRepository,
        auth,
        *,
        eventsub_factory=EventSub,
        normal_interval=60,
        degraded_interval=30,
        event_sink=None,
    ):
        self.repo, self.auth, self.eventsub_factory = repo, auth, eventsub_factory
        self.normal_interval, self.degraded_interval = normal_interval, degraded_interval
        self.event_sink = event_sink or (lambda event: None)
        self.state, self.live_state, self.stream = "DISABLED", "UNKNOWN", None
        self.error = None
        self.lock = asyncio.Lock()
        self.control_lock = asyncio.Lock()
        self.worker = None
        self.auto_task = None
        self.eventsub_task = None
        self.wake = asyncio.Event()
        self.socket_ready = False
        self.manual_suspended = False
        self.offline_observations = 0
        self.offline_since = None
        self.changing = False
        self.stopping = False
        self.eventsub_interrupted = False
        self.eventsub_blocked = None
        self.eventsub_retry = asyncio.Event()
        self.active_stream = None
        self.activation_pending = False

    def status(self):
        return {
            "state": self.state,
            "live_state": self.live_state,
            "stream": self.stream,
            "error": self.error,
            "eventsub_state": (
                "CONNECTED"
                if self.socket_ready
                else "BLOCKED"
                if self.eventsub_blocked
                else "RETRYING"
                if self.worker is not None
                else "DISABLED"
            ),
            "eventsub_error": self.eventsub_blocked,
        }

    async def start_app(self):
        self.auto_task = asyncio.create_task(self._auto())

    async def close(self):
        if self.auto_task:
            self.auto_task.cancel()
            await asyncio.gather(self.auto_task, return_exceptions=True)
        await self.stop(reason="application_shutdown", manual=False)

    async def _auto(self):
        while True:
            config = self.repo.config()
            if (
                config
                and config["auto_monitor"]
                and not self.manual_suspended
                and self.worker is None
                and not self.changing
                and not self.stopping
                and self.auth.state == "connected"
            ):
                await self.start(manual=False)
            await asyncio.sleep(1)

    async def configure(self, value: str, game_profile: str, auto_monitor: bool):
        async with self.control_lock:
            return await self._configure(value, game_profile, auto_monitor)

    async def _configure(self, value: str, game_profile: str, auto_monitor: bool):
        login = channel_login(value)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", game_profile):
            raise MonitorError("Perfil de jogo inválido")
        try:
            data = await self.auth.get_authenticated("/helix/users", params={"login": login})
            rows = data.get("data")
            if not isinstance(rows, list):
                raise MonitorError("Resposta da Twitch inválida")
            if not rows:
                raise MonitorError("Canal não encontrado")
            user = rows[0]
            if not isinstance(user, dict):
                raise MonitorError("Resposta da Twitch inválida")
            if not all(
                isinstance(user.get(k), str) and user[k] for k in ("id", "login", "display_name")
            ):
                raise MonitorError("Resposta da Twitch inválida")
            actual_login = channel_login(user["login"])
            avatar = user.get("profile_image_url", "")
            if not isinstance(avatar, str) or not avatar.startswith("https://"):
                avatar = ""
            config = {
                "broadcaster_id": user["id"],
                "login": actual_login,
                "display_name": user["display_name"],
                "profile_image_url": avatar,
                "canonical_url": f"https://www.twitch.tv/{actual_login}",
                "game_profile": game_profile,
                "auto_monitor": int(auto_monitor),
            }
        except TwitchError:
            raise MonitorError("Não foi possível consultar o canal") from None
        self.changing = True
        try:
            await self._stop(reason="channel_changed", manual=False)
            self.repo.save_config(config)
            self.manual_suspended = False
            self.live_state, self.stream = "UNKNOWN", None
            if auto_monitor and self.auth.state == "connected":
                await self._start(manual=False)
            return self.repo.config()
        finally:
            self.changing = False

    async def start(self, *, manual=True):
        async with self.control_lock:
            await self._start(manual=manual)

    async def _start(self, *, manual=True):
        if self.worker is not None:
            if self.eventsub_blocked and self.auth.state == "connected":
                # Explicit user action permits one new attempt after a refusal.
                self.eventsub_retry.set()
            return
        config = self.repo.config()
        if not config:
            if not manual:
                return
            raise MonitorError("Configure um canal primeiro")
        if not manual and (self.manual_suspended or not config["auto_monitor"]):
            return
        if self.auth.state != "connected":
            self.state = "AUTH_REQUIRED"
            if not manual:
                return
            raise MonitorError("Conecte a conta Twitch")
        if manual:
            self.manual_suspended = False
        self.eventsub_blocked = None
        self.eventsub_retry.clear()
        self.eventsub_interrupted = False
        self.active_stream = None
        self.activation_pending = False
        self.state, self.error = "CONNECTING", None
        self.worker = asyncio.create_task(self._run(config["broadcaster_id"]))
        self.event_sink(MonitoringStarted(config["broadcaster_id"]))

    async def stop(self, *, reason="user_stopped", manual=True):
        async with self.control_lock:
            await self._stop(reason=reason, manual=manual)

    async def _stop(self, *, reason="user_stopped", manual=True):
        if manual:
            self.manual_suspended = True
        self.stopping = True
        try:
            task = self.worker
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                config = self.repo.config()
                if config:
                    self.repo.interrupt(config["broadcaster_id"], reason)
                    self.event_sink(MonitoringStopped(config["broadcaster_id"]))
            self.state, self.live_state, self.stream = "DISABLED", "UNKNOWN", None
            self.error = None
            self.offline_observations, self.offline_since = 0, None
            self.active_stream, self.activation_pending = None, False
            self.socket_ready = False
            self.eventsub_blocked = None
            self.eventsub_retry.clear()
            self.eventsub_interrupted = False
        finally:
            self.stopping = False

    async def _socket_event(self, kind):
        if kind in {"ready", "recovered"}:
            was_degraded = not self.socket_ready
            self.socket_ready = True
            config = self.repo.config()
            if was_degraded and self.eventsub_interrupted and config:
                self.event_sink(MonitoringRecovered(config["broadcaster_id"]))
                if self.active_stream:
                    self.activation_pending = True
            self.eventsub_blocked = None
            self.eventsub_interrupted = False
        elif kind == "revocation":
            self.socket_ready = False
            self.error = "Assinatura EventSub revogada"
        self.wake.set()

    async def _socket_loop(self, channel):
        failures = 0
        eventsub = self.eventsub_factory(self.auth, self._socket_event)
        while True:
            try:
                deadline = getattr(self.auth, "rate_limit_until", 0)
                if deadline > time.monotonic():
                    await asyncio.sleep(deadline - time.monotonic())
                await eventsub.run(channel)
                raise EventSubError("socket ended")
            except asyncio.CancelledError:
                raise
            except SubscriptionRevoked as exc:
                self.socket_ready = False
                self.eventsub_interrupted = True
                self.eventsub_blocked = "subscription_revoked"
                self.wake.set()
                if exc.status == "authorization_revoked":
                    # Revocation of this subscription does not by itself prove that
                    # the authenticated user's Helix token is invalid.
                    try:
                        await self.auth.validate()
                    except Exception:
                        pass
                    finally:
                        # Auth validation may complete after the first wakeup.
                        self.wake.set()
                # No automatic re-subscription after a refusal or revocation.
                await self.eventsub_retry.wait()
                self.eventsub_retry.clear()
                self.eventsub_blocked = None
            except TwitchError as exc:
                if exc.kind in {"forbidden", "bad_request"}:
                    self.socket_ready = False
                    self.eventsub_interrupted = True
                    self.eventsub_blocked = "subscription_rejected"
                    self.wake.set()
                    await self.eventsub_retry.wait()
                    self.eventsub_retry.clear()
                    self.eventsub_blocked = None
                    continue
                self.socket_ready = False
                self.eventsub_interrupted = True
                self.wake.set()
                failures = min(failures + 1, 6)
                delay = max(min(2**failures, 60) * random.uniform(0.8, 1.2), exc.retry_after or 0)
                await asyncio.sleep(delay)
            except Exception:
                self.socket_ready = False
                self.eventsub_interrupted = True
                self.wake.set()
                failures = min(failures + 1, 6)
                await asyncio.sleep(min(2**failures, 60) * random.uniform(0.8, 1.2))

    async def _run(self, channel):
        socket = asyncio.create_task(self._socket_loop(channel))
        self.eventsub_task = socket
        try:
            while True:
                if self.auth.state in {
                    "disconnected",
                    "reauthorization_required",
                    "unavailable_reconnect",
                    "storage_error",
                }:
                    self.state, self.live_state, self.stream = "AUTH_REQUIRED", "UNKNOWN", None
                    self.repo.interrupt(channel, "authentication_unavailable")
                    self.event_sink(MonitoringInterrupted(channel, "authentication_unavailable"))
                    return
                if self.auth.state == "connected":
                    await self.reconcile(channel)
                else:
                    if self.active_stream:
                        self.activation_pending = True
                    self.state, self.live_state, self.stream = "RECONNECTING", "UNKNOWN", None
                try:
                    await asyncio.wait_for(
                        self.wake.wait(),
                        timeout=self.normal_interval
                        if self.socket_ready
                        else self.degraded_interval,
                    )
                    self.wake.clear()
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception:
            self.state, self.live_state, self.stream = "ERROR", "UNKNOWN", None
            self.error = "Não foi possível continuar o monitoramento"
            self.manual_suspended = True
        finally:
            socket.cancel()
            await asyncio.gather(socket, return_exceptions=True)
            self.eventsub_task = None
            self.worker = None

    async def reconcile(self, channel):
        async with self.lock:
            config = self.repo.config()
            if not config or config["broadcaster_id"] != channel:
                return
            try:
                result = await self.auth.get_authenticated(
                    "/helix/streams", params={"user_id": channel}
                )
                rows = result.get("data")
                if not isinstance(rows, list) or len(rows) > 1:
                    raise MonitorError("Resposta da Twitch inválida")
                active = self.repo.active(channel)
                if rows:
                    stream = rows[0]
                    required = (
                        "id",
                        "user_id",
                        "title",
                        "game_name",
                        "started_at",
                        "thumbnail_url",
                    )
                    if (
                        not isinstance(stream, dict)
                        or any(not isinstance(stream.get(key), str) for key in required)
                        or stream["user_id"] != channel
                        or not stream["id"]
                        or not isinstance(stream.get("viewer_count"), int)
                    ):
                        raise MonitorError("Resposta da Twitch inválida")
                    known = self.repo.by_stream(channel, stream["id"])
                    if known and known["confirmed_offline_at"] is not None:
                        # An older stream must never terminate a more recent session.
                        self.live_state, self.stream = "UNKNOWN", None
                        return
                    if active and active["stream_id"] != stream["id"]:
                        self.repo.confirmed_offline(active["id"])
                        self.event_sink(StreamEnded(active["stream_id"], channel))
                        self.active_stream, self.activation_pending = None, False
                    if self.repo.observe(stream):
                        self.event_sink(StreamStarted(stream["id"], channel))
                    # Never resurrect a session already confirmed offline from a stale response.
                    observed = self.repo.active(channel)
                    if not observed or observed["stream_id"] != stream["id"]:
                        self.live_state, self.stream = "UNKNOWN", None
                    else:
                        self.stream = {key: stream[key] for key in required + ("viewer_count",)}
                        self.live_state = "LIVE"
                        key = (channel, stream["id"])
                        if self.active_stream != key or self.activation_pending:
                            self.event_sink(
                                StreamMonitoringActivated(
                                    stream_id=stream["id"],
                                    broadcaster_id=channel,
                                    activation_id=uuid.uuid4().hex,
                                )
                            )
                            self.active_stream, self.activation_pending = key, False
                    self.offline_observations, self.offline_since = 0, None
                else:
                    self.offline_observations += 1
                    # Two successful observations at least two seconds apart guard against
                    # duplicate hints and short-lived inconsistencies in the upstream API.
                    now = time.monotonic()
                    if active and self.offline_since is None:
                        self.offline_since = now
                    if active and now - self.offline_since < 2:
                        self.live_state, self.stream = "UNKNOWN", None
                    else:
                        if active:
                            self.repo.confirmed_offline(active["id"])
                            self.event_sink(StreamEnded(active["stream_id"], channel))
                        self.active_stream, self.activation_pending = None, False
                        self.stream, self.live_state = None, "OFFLINE"
                self.state = "MONITORING" if self.socket_ready else "DEGRADED"
                if self.live_state == "OFFLINE":
                    self.state = "WAITING" if self.socket_ready else "DEGRADED"
                self.error = None
            except (TwitchError, MonitorError, KeyError, TypeError, ValueError):
                if self.active_stream:
                    self.activation_pending = True
                self.offline_observations, self.offline_since = 0, None
                self.live_state, self.stream = "UNKNOWN", None
                self.error = "Não foi possível consultar a transmissão"
                self.state = "AUTH_REQUIRED" if self.auth.state != "connected" else "RECONNECTING"
