"""Strict Twitch metadata and explicit local fallback, without remote media fetches."""

import re
import asyncio
import os
from pathlib import Path, PureWindowsPath

from volleycuts.clips.winfiles import ManagedRead


class AnalysisError(Exception):
    pass


def video_id(url: str) -> str:
    match = re.fullmatch(r"https://(?:www\.)?twitch\.tv/videos/([1-9][0-9]{0,19})/?", url)
    if not match:
        raise AnalysisError("invalid_vod_url")
    return match[1]


async def metadata(session, url: str, consent: bool) -> dict:
    identifier = video_id(url)
    if not consent:
        raise AnalysisError("authorization_required")
    account = session.status().get("account")
    if not account:
        raise AnalysisError("connect_twitch")
    try:
        async with asyncio.timeout(20):
            value = await session.get_authenticated("/helix/videos", params={"id": identifier})
    except Exception:
        raise AnalysisError("vod_metadata_unavailable") from None
    rows = value.get("data", [])
    if not rows:
        raise AnalysisError("vod_unavailable")
    row = rows[0]
    if row.get("id") != identifier or row.get("user_id") != account["id"]:
        raise AnalysisError("vod_owner_mismatch")
    duration = row.get("duration", "")
    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", duration)
    if not match or not any(match.groups()):
        raise AnalysisError("vod_metadata_unavailable")
    seconds = sum(int(v or 0) * factor for v, factor in zip(match.groups(), (3600, 60, 1)))
    return {
        "vod_id": identifier,
        "title": str(row.get("title", ""))[:300],
        "duration": seconds,
        "broadcaster_id": row["user_id"],
        "direct_access": True,
        "limitation": "public_vod_only",
    }


def open_local(raw: str):
    # Reject URLs, UNC/network drives, devices, traversal, links and reparse parents.
    from volleycuts.clips.local_storage import local_directory, volume_serial

    source = Path(raw)
    if (
        source.suffix.lower() != ".mp4"
        or not source.is_absolute()
        or any(c in source.name for c in '<>:"|?*')
        or PureWindowsPath(source.name).is_reserved()
    ):
        raise AnalysisError("invalid_local_mp4")
    try:
        local_directory(str(source.parent))
        volume_serial(source)
        opened = ManagedRead(source)
        size = os.fstat(opened.file.fileno()).st_size
        if not 0 < size <= 64 * 1024**3:
            opened.close()
            raise ValueError
        return opened
    except Exception:
        raise AnalysisError("invalid_local_mp4") from None
