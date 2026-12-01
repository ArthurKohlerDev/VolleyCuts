"""Persistent manual clip creation pipeline, with no automatic uncertain POST replay."""

import asyncio
import math
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from volleycuts.clips.download import (
    DownloadError,
    _validate_mp4_stream,
    checked_directory,
    download_mp4,
    managed_usage,
)
from volleycuts.clips.winfiles import (
    ManagedRead,
    UnsafePathError,
    managed_directories,
    remove_temporary,
)
from volleycuts.storage.clips import ClipRepository, ClipStoreError, utc_now
from volleycuts.twitch.client import TwitchError


class ClipError(Exception):
    pass


class ClipManager:
    def __init__(
        self, repo: ClipRepository, auth, monitor, data_dir: Path, *, downloader=download_mp4
    ):
        self.repo, self.auth, self.monitor, self.data_dir = repo, auth, monitor, data_dir
        self.downloader = downloader
        self.worker = None
        self.wake = asyncio.Event()
        self.lock = asyncio.Lock()

    def root(self, configured: str) -> Path:
        path = Path(configured) if configured else self.data_dir.absolute() / "clips"
        try:
            return checked_directory(path)
        except (DownloadError, OSError):
            raise ClipError("Diretório de armazenamento inválido") from None

    async def start(self):
        # The DPAPI ownership lock prevents multiple instances sharing this queue.
        self.worker = asyncio.create_task(self._run())

    def _recover(self):
        for item in self.repo.inflight_downloads():
            identifier = item["id"]
            if not re.fullmatch(r"[0-9a-f]{32}", identifier):
                continue
            try:
                root = self.root(item["storage_root"])
                with managed_directories(root):
                    final = root / "originals" / (identifier + ".mp4")
                    temporary = root / "temp" / (identifier + ".part")
                    if final.exists() or final.is_symlink():
                        opened = ManagedRead(final)
                        try:
                            size = os.fstat(opened.file.fileno()).st_size
                            if size > item["storage_limit"]:
                                raise DownloadError("size_limit")
                            _validate_mp4_stream(opened.file, size)
                        finally:
                            opened.close()
                        if temporary.exists() or temporary.is_symlink():
                            remove_temporary(temporary)
                        self.repo.transition(
                            identifier,
                            "READY",
                            expected=("DOWNLOADING",),
                            relative_path=f"originals/{identifier}.mp4",
                            file_size=size,
                            error_category=None,
                        )
                    elif temporary.exists() or temporary.is_symlink():
                        remove_temporary(temporary)
            except (ClipError, DownloadError, UnsafePathError, OSError):
                self.repo.transition(
                    identifier,
                    "FAILED",
                    expected=("DOWNLOADING",),
                    error_category="interrupted_download",
                )
        self.repo.recover()

    async def close(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None

    def _authorization(self, channel: str):
        account = self.auth.status().get("account")
        if not account or account.get("id") != channel:
            raise ClipError("A conta autenticada deve ser proprietária do canal")
        if not {"clips:edit", "channel:manage:clips"} <= set(account.get("scopes", [])):
            raise ClipError("Autorize as permissões de clipes primeiro")

    async def request(self, request_key: str, duration: float | None, title: str) -> dict:
        received_at = utc_now()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_key):
            raise ClipError("Identificador de solicitação inválido")
        if not isinstance(title, str) or len(title) > 140 or any(ord(c) < 32 for c in title):
            raise ClipError("Título inválido")
        async with self.lock:
            config = self.repo.config()
            existing = self.repo.by_request_key(request_key)
            if existing:
                if existing["requested_title"] != title or (
                    duration is not None and existing["requested_duration"] != duration
                ):
                    raise ClipError("Identificador já utilizado em outra solicitação")
                return existing
            if not config["enabled"]:
                raise ClipError("A criação oficial está desativada")
            chosen = config["duration"] if duration is None else duration
            if (
                isinstance(chosen, bool)
                or not isinstance(chosen, (float, int))
                or not math.isfinite(chosen)
                or not 5 <= chosen <= 60
                or abs(chosen * 10 - round(chosen * 10)) > 1e-7
            ):
                raise ClipError("Duração deve estar entre 5 e 60 segundos, com precisão de 0,1")
            monitor_config = self.monitor.repo.config()
            stream = self.monitor.stream
            if (
                not monitor_config
                or self.monitor.live_state != "LIVE"
                or not stream
                or stream.get("user_id") != monitor_config["broadcaster_id"]
            ):
                raise ClipError("Não há transmissão confirmada")
            channel = monitor_config["broadcaster_id"]
            self._authorization(channel)
            active = self.monitor.repo.active(channel)
            if not active or active["stream_id"] != stream.get("id"):
                raise ClipError("Sessão de transmissão indisponível")
            root = self.root(config["directory"])
            try:
                if managed_usage(root) >= config["storage_limit"] - 64:
                    raise ClipError("Limite de armazenamento atingido")
                row = self.repo.enqueue(
                    request_key=request_key,
                    broadcaster_id=channel,
                    stream_id=stream["id"],
                    session_id=active["id"],
                    title=title,
                    duration=float(chosen),
                    storage_root=str(root),
                    storage_limit=config["storage_limit"],
                    auto_download=bool(config["auto_download"]),
                    request_ttl_seconds=config["request_ttl_seconds"],
                    requested_at=received_at,
                )
            except (ClipStoreError, DownloadError, OSError):
                raise ClipError("Não foi possível enfileirar o clipe") from None
            self.wake.set()
            return row

    async def _run(self):
        recovered = False
        while True:
            if not recovered:
                if self.auth.state == "storage_error":
                    await asyncio.sleep(1)
                    continue
                self._recover()
                recovered = True
            item = self.repo.pending()
            if not item:
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=5)
                except TimeoutError:
                    pass
                continue
            try:
                await self._process(item)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Never include provider data or signed URLs in errors.
                self.repo.transition(
                    item["id"],
                    "FAILED",
                    expected=("REQUESTED", "WAITING_TWITCH", "DOWNLOADING"),
                    error_category="internal_error",
                )
                self.repo.transition(
                    item["id"],
                    "UNKNOWN_OUTCOME",
                    expected=("CREATING",),
                    error_category="uncertain_create",
                )

    async def _process(self, item: dict):
        identifier = item["id"]
        if item["state"] == "REQUESTED":
            try:
                requested_at = datetime.fromisoformat(item["requested_at"])
                ttl = item["request_ttl_seconds"]
                now = datetime.now(timezone.utc)
                if requested_at.tzinfo is None or not 1 <= ttl <= 30:
                    raise ValueError
                deadline = requested_at + timedelta(seconds=ttl)
                if now < requested_at or now >= deadline:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                self.repo.transition(
                    identifier, "FAILED", expected=("REQUESTED",), error_category="request_expired"
                )
                return
            config = self.repo.config()
            current = self.monitor.repo.config()
            if (
                not config["enabled"]
                or not current
                or current["broadcaster_id"] != item["broadcaster_id"]
                or self.monitor.live_state != "LIVE"
                or not self.monitor.stream
                or self.monitor.stream.get("id") != item["stream_id"]
            ):
                self.repo.transition(
                    identifier, "FAILED", expected=("REQUESTED",), error_category="live_unavailable"
                )
                return
            try:
                self._authorization(item["broadcaster_id"])
            except ClipError:
                self.repo.transition(
                    identifier, "FAILED", expected=("REQUESTED",), error_category="permission"
                )
                return
            if not self.repo.transition(
                identifier, "CREATING", expected=("REQUESTED",), last_attempt_at=utc_now()
            ):
                return
            try:
                data = await self.auth.create_clip(
                    broadcaster_id=item["broadcaster_id"],
                    duration=item["requested_duration"],
                    title=item["requested_title"],
                    requested_at=requested_at,
                    deadline=deadline,
                )
                clip_id = data["data"][0]["id"]
                if not isinstance(clip_id, str) or not re.fullmatch(
                    r"[A-Za-z0-9_-]{1,128}", clip_id
                ):
                    raise ValueError
                self.repo.transition(
                    identifier, "WAITING_TWITCH", expected=("CREATING",), twitch_id=clip_id
                )
            except TwitchError as exc:
                uncertain = exc.kind not in {
                    "bad_request",
                    "forbidden",
                    "not_found",
                    "unauthorized",
                    "rate_limited",
                    "request_expired",
                }
                self.repo.transition(
                    identifier,
                    "UNKNOWN_OUTCOME" if uncertain else "FAILED",
                    expected=("CREATING",),
                    error_category="uncertain_create" if uncertain else exc.kind,
                )
                return
            except (KeyError, TypeError, ValueError, IndexError):
                self.repo.transition(
                    identifier,
                    "UNKNOWN_OUTCOME",
                    expected=("CREATING",),
                    error_category="uncertain_create",
                )
                return
            item = self.repo.get(identifier)
        if item["state"] != "WAITING_TWITCH":
            return
        try:
            self._authorization(item["broadcaster_id"])
        except ClipError:
            self.repo.transition(
                identifier, "FAILED", expected=("WAITING_TWITCH",), error_category="permission"
            )
            return
        if not item["metadata_ready"]:
            if not item["last_attempt_at"]:
                started = datetime.now(timezone.utc)
                self.repo.transition(
                    identifier,
                    "WAITING_TWITCH",
                    expected=("WAITING_TWITCH",),
                    last_attempt_at=started.isoformat(),
                )
            else:
                started = datetime.fromisoformat(item["last_attempt_at"])
            while True:
                try:
                    data = await self.auth.get_authenticated(
                        "/helix/clips", params={"id": item["twitch_id"]}
                    )
                    entries = data.get("data")
                    if not isinstance(entries, list):
                        raise ValueError
                    if entries:
                        clip = entries[0]
                        if (
                            not isinstance(clip, dict)
                            or clip.get("id") != item["twitch_id"]
                            or clip.get("broadcaster_id") != item["broadcaster_id"]
                            or not isinstance(clip.get("duration"), (int, float))
                            or isinstance(clip.get("duration"), bool)
                            or not 0 < clip["duration"] <= 60
                            or not isinstance(clip.get("created_at"), str)
                            or not isinstance(clip.get("title"), str)
                        ):
                            raise ValueError
                        self.repo.transition(
                            identifier,
                            "WAITING_TWITCH",
                            expected=("WAITING_TWITCH",),
                            metadata_ready=1,
                            actual_duration=clip["duration"],
                            twitch_created_at=clip["created_at"],
                            title=clip["title"],
                        )
                        break
                except TwitchError as exc:
                    if exc.kind in {"forbidden", "bad_request", "unauthorized", "not_found"}:
                        self.repo.transition(
                            identifier,
                            "FAILED",
                            expected=("WAITING_TWITCH",),
                            error_category=exc.kind,
                        )
                        return
                except (ValueError, TypeError):
                    self.repo.transition(
                        identifier,
                        "FAILED",
                        expected=("WAITING_TWITCH",),
                        error_category="invalid_response",
                    )
                    return
                elapsed = (datetime.now(timezone.utc) - started).total_seconds()
                if elapsed >= 60:
                    self.repo.transition(
                        identifier,
                        "FAILED",
                        expected=("WAITING_TWITCH",),
                        error_category="twitch_timeout",
                    )
                    return
                delay = max(
                    2,
                    min(
                        10,
                        getattr(self.auth, "rate_limit_until", 0)
                        - asyncio.get_running_loop().time(),
                    ),
                )
                await asyncio.sleep(min(delay, max(0.1, 60 - elapsed)))
            item = self.repo.get(identifier)
        if not item["download_requested"]:
            return
        try:
            response = await self.auth.get_authenticated(
                "/helix/clips/downloads",
                params={
                    "broadcaster_id": item["broadcaster_id"],
                    "editor_id": item["broadcaster_id"],
                    "clip_id": item["twitch_id"],
                },
            )
            data = response["data"]
            if (
                not isinstance(data, list)
                or len(data) != 1
                or data[0].get("clip_id") != item["twitch_id"]
            ):
                raise ValueError
            url = data[0].get("landscape_download_url")
            if not isinstance(url, str):
                raise ValueError
            if not self.repo.transition(identifier, "DOWNLOADING", expected=("WAITING_TWITCH",)):
                return
            root = self.root(item["storage_root"])
            remaining = item["storage_limit"] - managed_usage(root)
            relative, size = await self.downloader(
                url, root=root, clip_id=identifier, max_bytes=remaining
            )
            self.repo.transition(
                identifier,
                "READY",
                expected=("DOWNLOADING",),
                relative_path=relative,
                file_size=size,
                error_category=None,
            )
        except (TwitchError, DownloadError) as exc:
            category = exc.kind if isinstance(exc, TwitchError) else str(exc)
            allowed = {
                "bad_request",
                "unauthorized",
                "forbidden",
                "not_found",
                "rate_limited",
                "server_error",
                "timeout",
                "connection_error",
                "session_unavailable",
                "invalid_destination",
                "invalid_directory",
                "unsafe_directory",
                "invalid_media",
                "invalid_response",
                "invalid_redirect",
                "url_expired",
                "size_limit",
                "interrupted",
                "file_exists",
                "download_failed",
            }
            self.repo.transition(
                identifier,
                "FAILED",
                expected=("WAITING_TWITCH", "DOWNLOADING"),
                error_category=category if category in allowed else "download_failed",
            )
        except (KeyError, ValueError, TypeError, IndexError, ClipError, OSError):
            self.repo.transition(
                identifier,
                "FAILED",
                expected=("WAITING_TWITCH", "DOWNLOADING"),
                error_category="download_failed",
            )
