"""OAuth session orchestration, independent of HTTP presentation and storage."""

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from volleycuts.storage.credentials import CredentialStore, StorageError
from volleycuts.twitch.client import TwitchClient, TwitchError


class AuthError(Exception):
    pass


def _validation_scopes(info: dict) -> list[str]:
    """Only an explicit null means no scopes; missing or invalid values fail closed."""
    if "scopes" not in info:
        raise TwitchError("malformed_response")
    scopes = info["scopes"]
    if scopes is None:
        return []
    if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
        raise TwitchError("malformed_response")
    return scopes


def _log_auth_error(error: TwitchError) -> None:
    # Emit reviewed constants only, never provider data or exception text.
    if error.kind == "malformed_response":
        message = "Twitch authentication response format invalid"
    elif error.kind in {"timeout", "connection_error", "network_error", "server_error"}:
        message = "Twitch authentication communication failure"
    elif error.kind == "identity_mismatch":
        message = "Twitch authentication identity mismatch"
    elif error.kind in {
        "bad_request",
        "unauthorized",
        "invalid_refresh",
        "forbidden",
        "rate_limited",
        "unexpected_response",
    }:
        message = "Twitch authentication request rejected"
    else:
        message = "Twitch authentication unexpected failure"
    logging.getLogger("volleycuts").warning(message)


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
        self.pending_upgrade = None
        self.permission_error = None
        self.credentials = None
        self.account = None
        self.state = "disconnected"
        self.task = None
        self.wake = asyncio.Event()
        self.next_validation = time.monotonic() + 3300
        self.retry_count = 0
        self.rate_limit_until = 0.0

    def status(self) -> dict:
        return {
            "state": self.state,
            "account": self.account if self.state == "connected" else None,
            "permission_error": self.permission_error,
        }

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

    def _schedule(self, delay: float) -> None:
        self.next_validation = time.monotonic() + delay
        self.wake.set()

    def _failure(self, error: TwitchError) -> None:
        _log_auth_error(error)
        self.account = None
        if error.kind in {"forbidden", "bad_request"}:
            self.state = "forbidden" if error.kind == "forbidden" else "request_invalid"
            self._schedule(3300)
            return
        self.state = "rate_limited" if error.kind == "rate_limited" else "unavailable"
        self.retry_count = min(self.retry_count + 1, 5)
        delay = min(30 * 2 ** (self.retry_count - 1), 300)
        if error.kind == "rate_limited":
            delay = max(delay, error.retry_after or 0)
            self.rate_limit_until = max(self.rate_limit_until, time.monotonic() + delay)
        self._schedule(delay)

    async def _periodic(self) -> None:
        while True:
            delay = max(0.0, self.next_validation - time.monotonic())
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=delay)
                self.wake.clear()
                continue
            except TimeoutError:
                pass
            try:
                await self.validate()
            except Exception:
                # Never let a background exception surface credential-bearing text.
                self._failure(TwitchError("unexpected_response"))
            # No credentials or a blocked refresh should not create a busy loop.
            if self.next_validation <= time.monotonic():
                self._schedule(3300)

    async def connect(self, client_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9]{1,128}", client_id):
            raise AuthError("Client ID inválido")
        async with self.lock:
            if self.state == "storage_error":
                raise AuthError("Armazenamento seguro indisponível")
            if self.credentials:
                if self.credentials.get("refresh_uncertain") or self.credentials.get(
                    "refresh_blocked"
                ):
                    await self._discard_locked("disconnected")
                    if self.state == "storage_error":
                        raise AuthError("Armazenamento seguro indisponível")
                else:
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

    async def authorize_clips(self) -> str:
        """Request only the two clip scopes after an explicit local action."""
        async with self.lock:
            if self.state != "connected" or not self.credentials or not self.account:
                raise AuthError("Conecte a conta Twitch primeiro")
            if self.pending:
                raise AuthError("Uma autorização já está em andamento")
            state = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(64)
            client_id = self.credentials["client_id"]
            self.pending = (state, verifier, client_id, time.monotonic() + 600)
            self.pending_upgrade = {
                "user_id": self.account["id"],
                "scopes": ("clips:edit", "channel:manage:clips"),
            }
            self.permission_error = None
            return "https://id.twitch.tv/oauth2/authorize?" + urlencode(
                {
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": self.redirect,
                    "scope": "clips:edit channel:manage:clips",
                    "state": state,
                    "code_challenge": challenge(verifier),
                    "code_challenge_method": "S256",
                    "force_verify": "true",
                }
            )

    async def _upgrade_locked(self, pending, upgrade, code: str) -> None:
        if (
            self.state != "connected"
            or not self.account
            or self.account.get("id") != upgrade["user_id"]
        ):
            raise AuthError("A sessão mudou; inicie novamente a autorização")
        try:
            tokens = await self.client.exchange(pending[2], code, pending[1], self.redirect)
            record = self._record(tokens, pending[2])
            info = await self.client.validate(record["access_token"])
            scopes = _validation_scopes(info)
            if (
                info.get("client_id") != pending[2]
                or info.get("user_id") != upgrade["user_id"]
                or not set(upgrade["scopes"]).issubset(scopes)
            ):
                raise AuthError("Conta ou permissões não correspondem à solicitação")
            user = await self.client.user(pending[2], record["access_token"])
            if user.get("id") != upgrade["user_id"]:
                raise AuthError("Conta não corresponde à sessão atual")
            self.store.save(record)
            self.credentials = record
            await self._validate_locked()
            if self.state != "connected":
                raise AuthError("Não foi possível validar a nova autorização")
        except TwitchError as exc:
            _log_auth_error(exc)
            raise AuthError("Não foi possível atualizar as permissões") from None
        except StorageError:
            raise AuthError("Não foi possível atualizar as permissões") from None

    async def callback(self, state: str, code: str | None, error: str | None) -> None:
        async with self.lock:
            pending = self.pending
            if not pending or not state.isascii() or not hmac.compare_digest(pending[0], state):
                raise AuthError("Autorização inválida ou já utilizada")
            self.pending = None
            upgrade, self.pending_upgrade = self.pending_upgrade, None
            if upgrade:
                if time.monotonic() > pending[3] or error or not code:
                    self.permission_error = "Autorização de clipes negada ou expirada"
                    raise AuthError(self.permission_error)
                try:
                    await self._upgrade_locked(pending, upgrade, code)
                except AuthError:
                    self.permission_error = "Não foi possível atualizar as permissões de clipes"
                    raise
                self.permission_error = None
                return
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
            except TwitchError as exc:
                _log_auth_error(exc)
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
            raise TwitchError("malformed_response")
        token_type = tokens.get("token_type")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise TwitchError("malformed_response")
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
            # Preserve pending OAuth and terminal states when there is no session.
            return
        if self.state == "storage_error":
            return
        if record.get("refresh_uncertain"):
            self.account, self.state = None, "unavailable_reconnect"
            return
        if record.get("refresh_blocked"):
            self.account, self.state = None, record["refresh_blocked"]
            return
        if time.monotonic() < self.rate_limit_until:
            self._schedule(self.rate_limit_until - time.monotonic())
            self.account, self.state = None, "rate_limited"
            return
        try:
            client_id, access = record["client_id"], record["access_token"]
            if not all(
                isinstance(record.get(key), str) and record[key]
                for key in ("client_id", "access_token", "refresh_token")
            ) or not isinstance(record.get("expires_at"), (int, float)):
                raise StorageError("Invalid secure record")
            info = await self.client.validate(access)
            if isinstance(info.get("client_id"), str) and info["client_id"] != client_id:
                raise TwitchError("identity_mismatch")
            if (
                not isinstance(info.get("client_id"), str)
                or not isinstance(info.get("user_id"), str)
                or not info["user_id"]
                or not isinstance(info.get("login"), str)
                or not isinstance(info.get("expires_in"), int)
                or isinstance(info.get("expires_in"), bool)
                or info["expires_in"] <= 0
            ):
                raise TwitchError("malformed_response")
            scopes = _validation_scopes(info)
            user = await self.client.user(client_id, access)
            if not isinstance(user.get("id"), str) or not isinstance(user.get("display_name"), str):
                raise TwitchError("malformed_response")
            if user["id"] != info["user_id"]:
                raise TwitchError("identity_mismatch")
            avatar = user.get("profile_image_url", "")
            if not isinstance(avatar, str) or urlsplit(avatar).scheme != "https":
                avatar = ""
            account = {
                "id": info["user_id"],
                "login": info["login"],
                "display_name": user["display_name"],
                "profile_image_url": avatar,
                "scopes": scopes,
            }
            # Provider data must never reflect the credentials into public responses.
            if any(secret in str(account) for secret in (access, record["refresh_token"])):
                raise TwitchError("identity_mismatch")
            record.update(account=account, expires_at=time.time() + info["expires_in"])
            self.store.save(record)
            self.account, self.state = account, "connected"
            self.retry_count = 0
            self._schedule(3300)
        except TwitchError as exc:
            if exc.kind == "unauthorized" and allow_refresh:
                _log_auth_error(exc)
                await self._refresh_locked(record)
            elif exc.kind in {"unauthorized", "identity_mismatch"}:
                _log_auth_error(exc)
                await self._discard_locked("reauthorization_required")
            else:
                self._failure(exc)
        except (StorageError, KeyError, TypeError, ValueError):
            self.account, self.state = None, "storage_error"

    async def _refresh_locked(self, record: dict) -> None:
        # Persist an intent marker before the request, so a crash cannot cause reuse
        # of a potentially consumed refresh token on the next process start.
        try:
            record["refresh_uncertain"] = True
            self.store.save(record)
            tokens = await self.client.refresh(record["client_id"], record["refresh_token"])
            new = self._record(tokens, record["client_id"])
            self.store.save(new)
            self.credentials = new
        except TwitchError as exc:
            if exc.kind in {"unauthorized", "invalid_refresh"}:
                _log_auth_error(exc)
                await self._discard_locked("reauthorization_required")
            elif exc.kind in {"bad_request", "forbidden", "rate_limited"}:
                # An explicit rejection did not rotate the credentials. 400 is not
                # necessarily an invalid refresh token; do not infer from error text.
                record.pop("refresh_uncertain", None)
                if exc.kind != "rate_limited":
                    record["refresh_blocked"] = (
                        "forbidden" if exc.kind == "forbidden" else "request_invalid"
                    )
                try:
                    self.store.save(record)
                except StorageError:
                    self.account, self.state = None, "storage_error"
                    return
                self._failure(exc)
            else:
                # Timeout, transport error, 5xx or malformed success may have rotated.
                _log_auth_error(exc)
                self.account, self.state = None, "unavailable_reconnect"
            return
        except (StorageError, KeyError, TypeError):
            self.account, self.state = None, "storage_error"
            return
        await self._validate_locked(allow_refresh=False)

    async def get_authenticated(self, path: str, *, params: dict | None = None) -> dict:
        """Issue an official Helix GET; credentials never leave this internal boundary.

        A 401 triggers at most one serialized rotation, revalidation and GET retry.
        Non-idempotent operations are deliberately not provided by this method.
        """
        async with self.lock:
            if time.monotonic() < self.rate_limit_until:
                raise TwitchError("rate_limited", self.rate_limit_until - time.monotonic())
            if self.state != "connected" or not self.credentials:
                raise TwitchError("session_unavailable")
            record = self.credentials
            try:
                return await self.client.authenticated_get(
                    path, record["client_id"], record["access_token"], params=params
                )
            except TwitchError as exc:
                if exc.kind != "unauthorized":
                    if exc.kind not in {"bad_request", "forbidden"}:
                        self._failure(exc)
                    raise
            await self._refresh_locked(record)
            if self.state != "connected" or not self.credentials:
                failure = {
                    "rate_limited": "rate_limited",
                    "forbidden": "forbidden",
                    "request_invalid": "bad_request",
                    "reauthorization_required": "unauthorized",
                    "unavailable_reconnect": "refresh_uncertain",
                }.get(self.state, "session_unavailable")
                delay = (
                    max(0.0, self.rate_limit_until - time.monotonic())
                    if failure == "rate_limited"
                    else None
                )
                raise TwitchError(failure, delay)
            record = self.credentials
            try:
                return await self.client.authenticated_get(
                    path, record["client_id"], record["access_token"], params=params
                )
            except TwitchError as exc:
                if exc.kind == "unauthorized":
                    await self._discard_locked("reauthorization_required")
                elif exc.kind not in {"bad_request", "forbidden"}:
                    self._failure(exc)
                raise

    async def _subscription_request(self, operation, *args, **kwargs):
        """Only called with fixed EventSub operations; retry solely on definite 401."""
        async with self.lock:
            if time.monotonic() < self.rate_limit_until:
                raise TwitchError("rate_limited", self.rate_limit_until - time.monotonic())
            if self.state != "connected" or not self.credentials:
                raise TwitchError("session_unavailable")
            record = self.credentials
            try:
                return await operation(record["client_id"], record["access_token"], *args, **kwargs)
            except TwitchError as exc:
                if exc.kind != "unauthorized":
                    if exc.kind == "rate_limited":
                        self._failure(exc)
                    raise
            await self._refresh_locked(record)
            if self.state != "connected" or not self.credentials:
                raise TwitchError("session_unavailable")
            record = self.credentials
            try:
                return await operation(record["client_id"], record["access_token"], *args, **kwargs)
            except TwitchError as exc:
                if exc.kind == "unauthorized":
                    await self._discard_locked("reauthorization_required")
                elif exc.kind == "rate_limited":
                    self._failure(exc)
                raise

    async def create_clip(
        self,
        *,
        broadcaster_id: str,
        duration: float,
        title: str,
        requested_at: datetime,
        deadline: datetime,
    ) -> dict:
        """A fixed endpoint only; retry solely after a definite unauthorized response."""
        async with self.lock:
            if time.monotonic() < self.rate_limit_until:
                raise TwitchError("rate_limited", self.rate_limit_until - time.monotonic())
            if self.state != "connected" or not self.credentials or not self.account:
                raise TwitchError("session_unavailable")
            if self.account.get("id") != broadcaster_id or "clips:edit" not in self.account.get(
                "scopes", []
            ):
                raise TwitchError("forbidden")
            record = self.credentials
            if not requested_at <= datetime.now(timezone.utc) < deadline:
                raise TwitchError("request_expired")
            try:
                return await self.client.create_clip(
                    record["client_id"],
                    record["access_token"],
                    broadcaster_id=broadcaster_id,
                    duration=duration,
                    title=title,
                )
            except TwitchError as exc:
                if exc.kind != "unauthorized":
                    if exc.kind == "rate_limited":
                        self._failure(exc)
                    raise
            await self._refresh_locked(record)
            if self.state != "connected" or not self.credentials or not self.account:
                raise TwitchError("session_unavailable")
            if self.account.get("id") != broadcaster_id or "clips:edit" not in self.account.get(
                "scopes", []
            ):
                raise TwitchError("forbidden")
            record = self.credentials
            if not requested_at <= datetime.now(timezone.utc) < deadline:
                raise TwitchError("request_expired")
            try:
                return await self.client.create_clip(
                    record["client_id"],
                    record["access_token"],
                    broadcaster_id=broadcaster_id,
                    duration=duration,
                    title=title,
                )
            except TwitchError as exc:
                if exc.kind == "unauthorized":
                    await self._discard_locked("reauthorization_required")
                elif exc.kind == "rate_limited":
                    self._failure(exc)
                raise

    async def create_event_subscription(
        self, *, event_type: str, broadcaster_id: str, session_id: str
    ) -> dict:
        return await self._subscription_request(
            self.client.create_event_subscription,
            event_type=event_type,
            broadcaster_id=broadcaster_id,
            session_id=session_id,
        )

    async def delete_event_subscription(self, subscription_id: str) -> None:
        await self._subscription_request(self.client.delete_event_subscription, subscription_id)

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
            self.pending_upgrade = None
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
