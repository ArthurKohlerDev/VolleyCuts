"""Minimal official Twitch HTTP client. Never log requests or response bodies."""

import logging

import httpx


class TwitchError(Exception):
    def __init__(self, kind: str):
        self.kind = kind
        super().__init__(kind)


class TwitchClient:
    def __init__(self, http: httpx.AsyncClient | None = None):
        # HTTP-library debug traces can include Authorization headers or form bodies.
        logging.getLogger("httpx").disabled = True
        logging.getLogger("httpcore").disabled = True
        self.http = http or httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False)

    async def close(self) -> None:
        await self.http.aclose()

    async def _request(self, method: str, url: str, **kwargs) -> dict:
        try:
            response = await self.http.request(method, url, **kwargs)
        except httpx.HTTPError:
            raise TwitchError("unavailable") from None
        if response.status_code in (400, 401, 403):
            raise TwitchError("invalid")
        if response.status_code != 200:
            raise TwitchError("unavailable")
        if not response.content:
            return {}
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError
            return data
        except ValueError:
            raise TwitchError("unavailable") from None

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
            raise TwitchError("unavailable") from None

    async def revoke(self, client_id: str, access_token: str) -> None:
        await self._request(
            "POST",
            "https://id.twitch.tv/oauth2/revoke",
            data={
                "client_id": client_id,
                "token": access_token,
            },
        )
