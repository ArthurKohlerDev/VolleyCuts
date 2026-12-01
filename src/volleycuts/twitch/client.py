"""Minimal official Twitch HTTP client. Never log requests or response bodies."""

import logging
import math
import re
import time
from datetime import timezone
from email.utils import parsedate_to_datetime

import httpx


class TwitchError(Exception):
    """Sanitized category and optional delay; never contains a response or URL."""

    def __init__(self, kind: str, retry_after: float | None = None):
        self.kind = kind
        self.retry_after = retry_after
        super().__init__(kind)


def _retry_after(headers: httpx.Headers) -> float | None:
    delays = []
    raw_reset = headers.get("ratelimit-reset")
    if raw_reset:
        try:
            reset = float(raw_reset)
            if math.isfinite(reset):
                delays.append(max(0.0, reset - time.time()))
        except ValueError:
            pass
    raw_retry = headers.get("retry-after")
    if raw_retry:
        try:
            delay = float(raw_retry)
            if math.isfinite(delay) and delay >= 0:
                delays.append(delay)
        except ValueError:
            try:
                date = parsedate_to_datetime(raw_retry)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                delays.append(max(0.0, date.timestamp() - time.time()))
            except (ValueError, TypeError, OverflowError):
                pass
    return max(delays) if delays else None


class TwitchClient:
    def __init__(self, http: httpx.AsyncClient | None = None):
        # HTTP-library debug traces can include Authorization headers or form bodies.
        logging.getLogger("httpx").disabled = True
        logging.getLogger("httpcore").disabled = True
        self.http = http or httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False)

    async def close(self) -> None:
        await self.http.aclose()

    async def _request(
        self,
        method: str,
        url: str,
        *,
        classify_refresh: bool = False,
        expected: tuple[int, ...] = (200,),
        **kwargs,
    ) -> dict:
        try:
            response = await self.http.request(method, url, **kwargs)
        except httpx.TimeoutException:
            raise TwitchError("timeout") from None
        except httpx.ConnectError:
            raise TwitchError("connection_error") from None
        except httpx.HTTPError:
            raise TwitchError("network_error") from None
        code = response.status_code
        categories = {
            400: "bad_request",
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            409: "conflict",
            429: "rate_limited",
        }
        if code == 400 and classify_refresh:
            # This is the documented example only; unknown messages remain a generic 400.
            try:
                body = response.json()
                if isinstance(body, dict) and body.get("message") == "Invalid refresh token":
                    raise TwitchError("invalid_refresh")
            except ValueError:
                pass
        if code in categories:
            raise TwitchError(
                categories[code], _retry_after(response.headers) if code == 429 else None
            )
        if 500 <= code <= 599:
            raise TwitchError("server_error")
        if code not in expected:
            raise TwitchError("unexpected_response")
        if not response.content:
            if code == 204 or url == "https://id.twitch.tv/oauth2/revoke":
                return {}
            raise TwitchError("malformed_response")
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError
            return data
        except ValueError:
            raise TwitchError("malformed_response") from None

    async def authenticated_get(
        self, path: str, client_id: str, access_token: str, *, params=None
    ) -> dict:
        # Restrict credentials to the official API over HTTPS and safe GET operations.
        if not re.fullmatch(r"/helix/[A-Za-z0-9_/-]+", path) or "//" in path or ".." in path:
            raise TwitchError("bad_request")
        return await self._request(
            "GET",
            "https://api.twitch.tv" + path,
            params=params,
            headers={"Client-Id": client_id, "Authorization": f"Bearer {access_token}"},
        )

    async def create_clip(
        self, client_id: str, token: str, *, broadcaster_id: str, duration: float, title: str
    ) -> dict:
        params = {"broadcaster_id": broadcaster_id, "duration": str(duration)}
        if title:
            params["title"] = title
        return await self._request(
            "POST",
            "https://api.twitch.tv/helix/clips",
            expected=(202,),
            headers={"Client-Id": client_id, "Authorization": f"Bearer {token}"},
            params=params,
        )

    async def create_event_subscription(
        self, client_id: str, token: str, *, event_type: str, broadcaster_id: str, session_id: str
    ) -> dict:
        if event_type not in {"stream.online", "stream.offline"}:
            raise TwitchError("bad_request")
        return await self._request(
            "POST",
            "https://api.twitch.tv/helix/eventsub/subscriptions",
            expected=(202,),
            headers={"Client-Id": client_id, "Authorization": f"Bearer {token}"},
            json={
                "type": event_type,
                "version": "1",
                "condition": {"broadcaster_user_id": broadcaster_id},
                "transport": {"method": "websocket", "session_id": session_id},
            },
        )

    async def delete_event_subscription(
        self, client_id: str, token: str, subscription_id: str
    ) -> None:
        await self._request(
            "DELETE",
            "https://api.twitch.tv/helix/eventsub/subscriptions",
            expected=(204,),
            headers={"Client-Id": client_id, "Authorization": f"Bearer {token}"},
            params={"id": subscription_id},
        )

    async def exchange(self, client_id: str, code: str, verifier: str, redirect: str) -> dict:
        return await self._request(
            "POST",
            "https://id.twitch.tv/oauth2/token",
            data={
                "client_id": client_id,
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "redirect_uri": redirect,
            },
        )

    async def refresh(self, client_id: str, refresh_token: str) -> dict:
        return await self._request(
            "POST",
            "https://id.twitch.tv/oauth2/token",
            classify_refresh=True,
            data={
                "client_id": client_id,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )

    async def validate(self, access_token: str) -> dict:
        return await self._request(
            "GET",
            "https://id.twitch.tv/oauth2/validate",
            headers={
                "Authorization": f"Bearer {access_token}",
            },
        )

    async def user(self, client_id: str, access_token: str) -> dict:
        data = await self._request(
            "GET",
            "https://api.twitch.tv/helix/users",
            headers={
                "Client-Id": client_id,
                "Authorization": f"Bearer {access_token}",
            },
        )
        try:
            user = data["data"][0]
            if not isinstance(user, dict):
                raise ValueError
            return user
        except (KeyError, IndexError, TypeError, ValueError):
            raise TwitchError("malformed_response") from None

    async def revoke(self, client_id: str, access_token: str) -> None:
        await self._request(
            "POST",
            "https://id.twitch.tv/oauth2/revoke",
            data={
                "client_id": client_id,
                "token": access_token,
            },
        )
