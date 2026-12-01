"""OAuth session orchestration, independent of HTTP presentation and storage."""

import asyncio
import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

from volleycuts.storage.credentials import CredentialStore, StorageError
from volleycuts.twitch.client import TwitchClient, TwitchError


class AuthError(Exception):
    pass


def challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode()
    )


class AuthSession:
    def __init__(self, store: CredentialStore, client: TwitchClient, redirect: str):
        self.store, self.client, self.redirect = store, client, redirect
        self.lock = asyncio.Lock()
        self.pending = None
        self.credentials = None
        self.account = None
        self.state = "disconnected"
        self.task = None

    def status(self) -> dict:
        return {"state": self.state, "account": self.account if self.state == "connected" else None}

    async def start(self) -> None:
        async with self.lock:
            try:
                acquire = getattr(self.store, "acquire", None)
                if acquire is not None:
                    acquire()
                self.credentials = self.store.load()
                if self.credentials:
                    await self._validate_locked()
            except StorageError:
                self.credentials = None
                self.state = "storage_error"
        self.task = asyncio.create_task(self._periodic())

    async def close(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        try:
            await self.client.close()
        finally:
            release = getattr(self.store, "release", None)
            if release is not None:
                release()

    async def _periodic(self) -> None:
        while True:
            await asyncio.sleep(3300)
            try:
                await self.validate()
            except Exception:
                # Never let a background exception surface credential-bearing text.
                self.account, self.state = None, "unavailable"

    async def connect(self, client_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9]{1,128}", client_id):
            raise AuthError("Client ID inválido")
        async with self.lock:
            if self.state == "storage_error":
                raise AuthError("Armazenamento seguro indisponível")
            if self.credentials:
                raise AuthError("Desconecte a conta atual primeiro")
            state = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(64)
            self.pending = (state, verifier, client_id, time.monotonic() + 600)
            self.state = "authorizing"
            return "https://id.twitch.tv/oauth2/authorize?" + urlencode(
                {
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": self.redirect,
                    "scope": "",
                    "state": state,
                    "code_challenge": challenge(verifier),
                    "code_challenge_method": "S256",
                }
            )

    async def callback(self, state: str, code: str | None, error: str | None) -> None:
        async with self.lock:
            pending = self.pending
            if not pending or not state.isascii() or not hmac.compare_digest(pending[0], state):
                raise AuthError("Autorização inválida ou já utilizada")
            self.pending = None
            if time.monotonic() > pending[3]:
                self.state = "disconnected"
                raise AuthError("Autorização expirada")
            if error or not code:
                self.state = "authorization_denied"
                raise AuthError("Autorização cancelada ou negada")
            try:
                tokens = await self.client.exchange(pending[2], code, pending[1], self.redirect)
                record = self._record(tokens, pending[2])
                self.store.save(record)
                self.credentials = record
                await self._validate_locked()
            except StorageError:
                self.credentials = None
                self.state = "storage_error"
                raise AuthError("Armazenamento seguro indisponível") from None
            except TwitchError:
                self.state = "unavailable"
                raise AuthError("Não foi possível concluir a autorização") from None

    def _record(self, tokens: dict, client_id: str) -> dict:
        access, refresh, expires = (
            tokens.get("access_token"),
            tokens.get("refresh_token"),
            tokens.get("expires_in"),
        )
        if (
            not isinstance(access, str)
            or not access
            or not isinstance(refresh, str)
            or not refresh
            or not isinstance(expires, int)
            or isinstance(expires, bool)
            or expires < 0
        ):
            raise TwitchError("unavailable")
        token_type = tokens.get("token_type")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise TwitchError("unavailable")
        return {
            "client_id": client_id,
            "access_token": access,
            "refresh_token": refresh,
            "expires_at": time.time() + expires,
        }

    async def validate(self) -> None:
        async with self.lock:
            await self._validate_locked()

    async def _validate_locked(self, *, allow_refresh: bool = True) -> None:
        record = self.credentials
        if not record:
            if self.state != "storage_error":
                self.state = "disconnected"
            return
        try:
            client_id, access = record["client_id"], record["access_token"]
            if not all(
                isinstance(record.get(key), str) and record[key]
                for key in ("client_id", "access_token", "refresh_token")
            ) or not isinstance(record.get("expires_at"), (int, float)):
                raise StorageError("Invalid secure record")
            info = await self.client.validate(access)
            if (
                info.get("client_id") != client_id
                or not isinstance(info.get("user_id"), str)
                or not info["user_id"]
                or not isinstance(info.get("login"), str)
                or not isinstance(info.get("scopes"), list)
                or not all(isinstance(x, str) for x in info["scopes"])
                or not isinstance(info.get("expires_in"), int)
                or isinstance(info.get("expires_in"), bool)
                or info["expires_in"] <= 0
            ):
                raise TwitchError("invalid")
            user = await self.client.user(client_id, access)
            if user.get("id") != info["user_id"] or not isinstance(user.get("display_name"), str):
                raise TwitchError("invalid")
            avatar = user.get("profile_image_url", "")
            if not isinstance(avatar, str) or urlsplit(avatar).scheme != "https":
                avatar = ""
            account = {
                "id": info["user_id"],
                "login": info["login"],
                "display_name": user["display_name"],
                "profile_image_url": avatar,
                "scopes": info["scopes"],
            }
            # Provider data must never reflect the credentials into public responses.
            if any(secret in str(account) for secret in (access, record["refresh_token"])):
                raise TwitchError("invalid")
            record.update(account=account, expires_at=time.time() + info["expires_in"])
            self.store.save(record)
            self.account, self.state = account, "connected"
        except TwitchError as exc:
            if (
                exc.kind == "invalid"
                and allow_refresh
                and record.get("expires_at", 0) <= time.time()
            ):
                await self._refresh_locked(record)
            elif exc.kind == "invalid":
                await self._discard_locked("reauthorization_required")
            else:
                self.account, self.state = None, "unavailable"
        except (StorageError, KeyError, TypeError, ValueError):
            self.account, self.state = None, "storage_error"

    async def _refresh_locked(self, record: dict) -> None:
        try:
            tokens = await self.client.refresh(record["client_id"], record["refresh_token"])
            new = self._record(tokens, record["client_id"])
            # Persist rotation before making any further network request.
            self.store.save(new)
            self.credentials = new
        except TwitchError as exc:
            # A failed request may have consumed the refresh token; never retry blindly.
            await self._discard_locked(
                "reauthorization_required" if exc.kind == "invalid" else "unavailable_reconnect"
            )
            return
        except (StorageError, KeyError, TypeError):
            # A rotated token that could not be saved must not be silently reused.
            await self._discard_locked("storage_error")
            return
        await self._validate_locked(allow_refresh=False)

    async def _discard_locked(self, state: str) -> None:
        self.credentials = self.account = None
        try:
            self.store.clear()
            self.state = state
        except StorageError:
            self.state = "storage_error"

    async def disconnect(self) -> bool:
        async with self.lock:
            self.pending = None
            record = self.credentials
            # Clear local session first, even if Twitch is unreachable.
            await self._discard_locked("disconnected")
            if self.state == "storage_error":
                raise AuthError("Não foi possível remover as credenciais locais")
            if record:
                try:
                    await self.client.revoke(record["client_id"], record["access_token"])
                except (TwitchError, KeyError, TypeError):
                    return False
            return True
