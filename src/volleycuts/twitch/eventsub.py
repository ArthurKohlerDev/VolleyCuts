"""Twitch EventSub WebSocket transport. Never log frames, URLs or credentials."""

import asyncio
import json
import logging
from collections import OrderedDict
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

from volleycuts.twitch.client import TwitchError

SOCKET_URL = "wss://eventsub.wss.twitch.tv/ws"


class EventSubError(Exception):
    pass


class SubscriptionRevoked(EventSubError):
    def __init__(self, status: str):
        self.status = (
            status
            if status in {"authorization_revoked", "user_removed", "version_removed"}
            else "unknown"
        )
        super().__init__("subscription revoked")


def validate_socket_url(url: str) -> bool:
    try:
        value = urlsplit(url)
        return (
            value.scheme == "wss"
            and value.hostname == "eventsub.wss.twitch.tv"
            and value.port in (None, 443)
            and value.username is None
            and value.password is None
            and not value.fragment
            and value.path in ("", "/ws")
        )
    except ValueError:
        return False


async def default_connect(url: str):
    # WebSocket debug logs can contain reconnect URLs and received messages.
    logging.getLogger("websockets.client").disabled = True
    logging.getLogger("websockets").disabled = True
    # Disable environment proxies and client-initiated pings; library answers server pings.
    return await connect(
        url, open_timeout=10, close_timeout=2, ping_interval=None, proxy=None, max_size=262144
    )


class EventSub:
    def __init__(self, auth, on_event, *, connector=default_connect):
        self.auth, self.on_event, self.connector = auth, on_event, connector
        self.seen = OrderedDict()

    async def _welcome(self, url):
        if not validate_socket_url(url):
            raise EventSubError("invalid reconnect URL")
        ws = await self.connector(url)
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=10)
            message = json.loads(raw)
            session = message["payload"]["session"]
            if message["metadata"]["message_type"] != "session_welcome":
                raise EventSubError("missing welcome")
            timeout = session["keepalive_timeout_seconds"]
            if (
                session.get("status") != "connected"
                or not isinstance(session["id"], str)
                or not session["id"]
                or not isinstance(timeout, int)
                or not 1 <= timeout <= 600
            ):
                raise EventSubError("invalid welcome")
            return ws, session["id"], timeout
        except BaseException:
            await ws.close()
            raise

    async def _has_subscription(self, kind, channel, session_id):
        cursor = None
        for _ in range(20):
            params = {"after": cursor} if cursor else {}
            page = await self.auth.get_authenticated("/helix/eventsub/subscriptions", params=params)
            rows = page.get("data")
            if not isinstance(rows, list):
                raise EventSubError("invalid subscription listing")
            for row in rows:
                if (
                    row.get("type") == kind
                    and row.get("status") == "enabled"
                    and row.get("condition", {}).get("broadcaster_user_id") == channel
                    and row.get("transport", {}).get("session_id") == session_id
                ):
                    return True
            cursor = page.get("pagination", {}).get("cursor")
            if not cursor:
                return False
        raise EventSubError("subscription listing exceeded limit")

    async def _subscribe(self, kind, channel, session_id):
        try:
            response = await self.auth.create_event_subscription(
                event_type=kind, broadcaster_id=channel, session_id=session_id
            )
            rows = response.get("data")
            if not isinstance(rows, list) or not any(
                isinstance(row, dict)
                and row.get("type") == kind
                and row.get("status") == "enabled"
                and row.get("condition", {}).get("broadcaster_user_id") == channel
                and row.get("transport", {}).get("session_id") == session_id
                for row in rows
            ):
                # A malformed accepted response may still have created the subscription.
                if not await self._has_subscription(kind, channel, session_id):
                    raise EventSubError("subscription outcome unresolved")
        except TwitchError as exc:
            # Conflict or an uncertain POST outcome must be reconciled, never blindly retried.
            if exc.kind not in {
                "conflict",
                "timeout",
                "connection_error",
                "network_error",
                "server_error",
                "unexpected_response",
                "malformed_response",
            }:
                raise
            if not await self._has_subscription(kind, channel, session_id):
                raise EventSubError("subscription outcome unresolved") from None

    async def _dispatch(self, raw, channel):
        message = json.loads(raw)
        metadata, payload = message["metadata"], message["payload"]
        kind = metadata["message_type"]
        if kind in {"notification", "revocation"}:
            message_id = metadata.get("message_id")
            if not isinstance(message_id, str) or not message_id:
                raise EventSubError("invalid message")
            if message_id in self.seen:
                return None
            self.seen[message_id] = None
            if len(self.seen) > 2048:
                self.seen.popitem(last=False)
            subscription = payload["subscription"]
            if subscription.get("condition", {}).get("broadcaster_user_id") != channel:
                return None
            if kind == "revocation":
                await self.on_event("revocation")
                raise SubscriptionRevoked(subscription.get("status", "unknown"))
            if subscription.get("type") in {"stream.online", "stream.offline"}:
                event = payload.get("event", {})
                if event.get("broadcaster_user_id") == channel:
                    # The stream.offline event lacks a reliable current stream identity;
                    # use every notification as a hint and confirm with Helix.
                    await self.on_event("notification")
        if kind == "session_reconnect":
            url = payload["session"]["reconnect_url"]
            if not isinstance(url, str) or not validate_socket_url(url):
                raise EventSubError("invalid reconnect URL")
            return url
        return None

    async def _handoff(self, old, url, channel):
        if not validate_socket_url(url):
            raise EventSubError("invalid reconnect URL")
        new_task = asyncio.create_task(self._welcome(url))
        old_task = asyncio.create_task(old.recv())
        transferred = False
        try:
            async with asyncio.timeout(25):
                while True:
                    done, _ = await asyncio.wait(
                        {new_task, old_task}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if new_task in done:
                        new, session_id, timeout = new_task.result()
                        if (
                            old_task in done
                            and not old_task.cancelled()
                            and old_task.exception() is None
                        ):
                            await self._dispatch(old_task.result(), channel)
                        await old.close()
                        transferred = True
                        return new, session_id, timeout
                    await self._dispatch(old_task.result(), channel)
                    old_task = asyncio.create_task(old.recv())
        finally:
            if not old_task.done():
                old_task.cancel()
            await asyncio.gather(old_task, return_exceptions=True)
            if not new_task.done():
                new_task.cancel()
                await asyncio.gather(new_task, return_exceptions=True)
            elif not transferred and not new_task.cancelled() and new_task.exception() is None:
                await new_task.result()[0].close()

    async def run(self, channel: str):
        ws = None
        try:
            ws, session_id, timeout = await self._welcome(SOCKET_URL)
            await asyncio.wait_for(self._subscribe("stream.online", channel, session_id), timeout=9)
            await self._subscribe("stream.offline", channel, session_id)
            await self.on_event("ready")
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout + 1)
                reconnect = await self._dispatch(raw, channel)
                if reconnect is not None:
                    ws, session_id, timeout = await self._handoff(ws, reconnect, channel)
                    await self.on_event("recovered")
        except (asyncio.CancelledError, SubscriptionRevoked, TwitchError):
            raise
        except Exception:
            raise EventSubError("EventSub unavailable") from None
        finally:
            if ws is not None:
                await ws.close()
