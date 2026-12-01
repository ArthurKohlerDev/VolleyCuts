"""Restrictive streaming downloader for documented Twitch clip CDN URLs."""

import asyncio
import ipaddress
import os
import re
import socket
import ssl
import stat
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from volleycuts.clips.winfiles import ManagedTemporary, UnsafePathError, managed_directories


class DownloadError(Exception):
    pass


# Current official example; unknown hosts fail closed pending confirmation.
ALLOWED_HOSTS = frozenset({"production.assets.clips.twitchcdn.net"})


def checked_url(url: str) -> tuple[str, str]:
    try:
        value = urlsplit(url)
        if (
            value.scheme != "https"
            or value.hostname not in ALLOWED_HOSTS
            or value.port not in (None, 443)
            or value.username is not None
            or value.password is not None
            or value.fragment
            or not value.path.startswith("/")
        ):
            raise ValueError
        target = value.path + ("?" + value.query if value.query else "")
        if any(ord(char) < 33 or ord(char) > 126 for char in target):
            raise ValueError
        return value.hostname, target
    except (TypeError, ValueError):
        raise DownloadError("invalid_destination") from None


def checked_directory(path: Path) -> Path:
    if not path.is_absolute() or any(part in {"..", "."} for part in path.parts):
        raise DownloadError("invalid_directory")
    # Refuse symlinks and Windows junction/reparse points along existing components.
    candidate = Path(path.anchor)
    for part in path.parts[1:]:
        candidate /= part
        if candidate.exists() or candidate.is_symlink():
            info = candidate.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise DownloadError("unsafe_directory")
            if not stat.S_ISDIR(info.st_mode):
                raise DownloadError("invalid_directory")
    return path


def managed_usage(root: Path) -> int:
    checked_directory(root)
    total = 0
    for directory in (root / "originals", root / "temp"):
        checked_directory(directory)
        if not directory.exists():
            continue
        with os.scandir(directory) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if (
                    entry.is_symlink()
                    or getattr(info, "st_file_attributes", 0) & 0x400
                    or not stat.S_ISREG(info.st_mode)
                ):
                    raise DownloadError("unsafe_directory")
                total += info.st_size
    return total


def _validate_mp4_stream(video, size: int) -> None:
    if size < 64:
        raise DownloadError("invalid_media")
    names = set()
    offset = 0
    video.seek(0)
    while offset < size:
        header = video.read(8)
        if len(header) != 8:
            raise DownloadError("invalid_media")
        box_size = int.from_bytes(header[:4], "big")
        name = header[4:8]
        header_size = 8
        if box_size == 1:
            ext = video.read(8)
            if len(ext) != 8:
                raise DownloadError("invalid_media")
            box_size = int.from_bytes(ext, "big")
            header_size = 16
        elif box_size == 0:
            box_size = size - offset
        if box_size < header_size or offset + box_size > size:
            raise DownloadError("invalid_media")
        names.add(name)
        offset += box_size
        video.seek(offset)
    if not {b"ftyp", b"moov", b"mdat"} <= names:
        raise DownloadError("invalid_media")


def validate_mp4(path: Path) -> None:
    with path.open("rb") as video:
        _validate_mp4_stream(video, path.stat().st_size)


async def _resolve_public(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        records = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = list(dict.fromkeys(item[4][0] for item in records))
        if not addresses or any(
            not ipaddress.ip_address(address).is_global for address in addresses
        ):
            raise DownloadError("invalid_destination")
        return addresses
    except (OSError, ValueError):
        raise DownloadError("invalid_destination") from None


async def _head(reader: asyncio.StreamReader) -> tuple[int, dict[str, str]]:
    try:
        status = await reader.readline()
        if len(status) > 8192 or not re.match(rb"HTTP/1\.[01] [0-9]{3}(?: |\r)", status):
            raise DownloadError("invalid_response")
        code = int(status.split()[1])
        headers = {}
        total = len(status)
        while True:
            line = await reader.readline()
            total += len(line)
            if total > 32768 or not line:
                raise DownloadError("invalid_response")
            if line == b"\r\n":
                break
            if b":" not in line:
                raise DownloadError("invalid_response")
            name, value = line.split(b":", 1)
            key = name.decode("ascii").lower()
            if key in headers:
                raise DownloadError("invalid_response")
            headers[key] = value.decode("latin-1").strip()
        return code, headers
    except (ValueError, UnicodeError, asyncio.LimitOverrunError):
        raise DownloadError("invalid_response") from None


async def download_mp4(
    url: str, *, root: Path, clip_id: str, max_bytes: int, max_seconds: float = 120
) -> tuple[str, int]:
    if not re.fullmatch(r"[0-9a-f]{32}", clip_id) or max_bytes < 64:
        raise DownloadError("invalid_request")
    try:
        root = checked_directory(root)
        # Handles prevent ancestor reparse-point or rename substitution while in use.
        with managed_directories(root):
            return await _download_locked(
                url, root=root, clip_id=clip_id, max_bytes=max_bytes, max_seconds=max_seconds
            )
    except UnsafePathError:
        raise DownloadError("unsafe_directory") from None


async def _download_locked(
    url: str, *, root: Path, clip_id: str, max_bytes: int, max_seconds: float
) -> tuple[str, int]:
    original, temp = root / "originals", root / "temp"
    temporary = temp / (clip_id + ".part")
    final = original / (clip_id + ".mp4")
    if final.exists() or final.is_symlink() or temporary.exists() or temporary.is_symlink():
        raise DownloadError("file_exists")
    opened = None
    try:
        async with asyncio.timeout(max_seconds):
            current = url
            for redirects in range(4):
                host, target = checked_url(current)
                addresses = await _resolve_public(host)
                reader, writer = await asyncio.open_connection(
                    addresses[0], 443, ssl=ssl.create_default_context(), server_hostname=host
                )
                try:
                    writer.write(
                        (
                            f"GET {target} HTTP/1.1\r\nHost: {host}\r\nAccept: video/mp4\r\nConnection: close\r\n\r\n"
                        ).encode("ascii")
                    )
                    await writer.drain()
                    status, headers = await _head(reader)
                    if status in {301, 302, 303, 307, 308}:
                        if redirects == 3 or not headers.get("location"):
                            raise DownloadError("invalid_redirect")
                        current = urljoin(current, headers["location"])
                        checked_url(current)
                        continue
                    if status in {401, 403, 404}:
                        raise DownloadError("url_expired")
                    if (
                        status != 200
                        or headers.get("content-type", "").split(";")[0].lower() != "video/mp4"
                    ):
                        raise DownloadError("invalid_media")
                    if (
                        "transfer-encoding" in headers
                        or not headers.get("content-length", "").isdigit()
                    ):
                        raise DownloadError("invalid_response")
                    length = int(headers["content-length"])
                    if length < 64 or length > max_bytes:
                        raise DownloadError("size_limit")
                    opened = ManagedTemporary(temporary)
                    output = opened.file
                    remaining = length
                    while remaining:
                        chunk = await reader.read(min(65536, remaining))
                        if not chunk:
                            raise DownloadError("interrupted")
                        output.write(chunk)
                        remaining -= len(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                    _validate_mp4_stream(output, length)
                    # Handle-based rename does not follow a replaced path or overwrite.
                    opened.publish(final)
                    return f"originals/{clip_id}.mp4", length
                finally:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
            raise DownloadError("invalid_redirect")
    except DownloadError:
        raise
    except UnsafePathError:
        raise DownloadError("unsafe_directory") from None
    except (OSError, TimeoutError, asyncio.IncompleteReadError):
        raise DownloadError("download_failed") from None
    finally:
        if opened is not None:
            opened.close()
