"""Read actual segment timestamps using an explicitly selected FFprobe executable."""

import asyncio
import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from volleycuts.clips.winfiles import ManagedRead, UnsafePathError, managed_capture_epoch
from volleycuts.capture.processes import ProcessTree, drain_stderr

MAX_PROBE_OUTPUT = 256 * 1024


class ProbeError(Exception):
    """Sanitized failure: subprocess output and paths never escape."""


async def _read_bounded(reader, limit: int) -> bytes:
    chunks = []
    size = 0
    while chunk := await reader.read(8192):
        size += len(chunk)
        if size > limit:
            raise ValueError
        chunks.append(chunk)
    return b"".join(chunks)


@dataclass(frozen=True, slots=True)
class MediaProbe:
    video_start: float
    video_end: float
    audio_start: float
    audio_end: float
    video_codec: str
    audio_codec: str
    size: int
    width: int = 0
    height: int = 0
    sample_rate: int = 0
    channels: int = 0


def _parse_probe(output: bytes, size: int) -> MediaProbe:
    result = json.loads(output)
    streams, packets = result["streams"], result["packets"]
    if not isinstance(streams, list) or not isinstance(packets, list):
        raise ValueError
    video = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
    if len(video) != 1 or len(audio) != 1:
        raise ValueError

    def metadata(stream):
        codec = stream["codec_name"]
        if not isinstance(codec, str) or not re.fullmatch(r"[a-z0-9_]{1,32}", codec):
            raise ValueError
        index = stream["index"]
        boundaries = []
        for packet in packets:
            if packet.get("stream_index") != index:
                continue
            pts = float(packet["pts_time"])
            duration = float(packet["duration_time"])
            if not math.isfinite(pts) or not math.isfinite(duration) or duration <= 0:
                raise ValueError
            boundaries.append((pts, pts + duration))
        if not boundaries:
            raise ValueError
        return min(start for start, _ in boundaries), max(end for _, end in boundaries), codec

    video_start, video_end, video_codec = metadata(video[0])
    audio_start, audio_end, audio_codec = metadata(audio[0])
    return MediaProbe(
        video_start,
        video_end,
        audio_start,
        audio_end,
        video_codec,
        audio_codec,
        size,
        int(video[0].get("width", 0)),
        int(video[0].get("height", 0)),
        int(audio[0].get("sample_rate", 0)),
        int(audio[0].get("channels", 0)),
    )


def inspect_segment(root: Path, name: str, ffprobe: Path) -> MediaProbe:
    if not re.fullmatch(r"[0-9a-f]{32}/segment-[0-9]{6}\.ts", name) or not ffprobe.is_absolute():
        raise ProbeError("invalid probe request")
    try:
        epoch, filename = name.split("/", 1)
        with managed_capture_epoch(root, epoch, create=False):
            path = root / "originals" / epoch / filename
            opened = ManagedRead(path)
            try:
                size = os.fstat(opened.file.fileno()).st_size
                response = subprocess.run(
                    [
                        str(ffprobe),
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-show_packets",
                        "-show_entries",
                        "stream=index,codec_type,codec_name,width,height,sample_rate,channels:packet=stream_index,pts_time,duration_time",
                        "-of",
                        "json",
                        str(path),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if len(response.stdout) > MAX_PROBE_OUTPUT or size <= 0:
                    raise ValueError
                return _parse_probe(response.stdout, size)
            finally:
                opened.close()
    except (OSError, UnsafePathError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise ProbeError("segment inspection failed") from None


def decode_segment(root: Path, name: str, ffmpeg: Path) -> None:
    """Decode the complete finalized segment to a null sink; never return tool output."""
    if not re.fullmatch(r"[0-9a-f]{32}/segment-[0-9]{6}\.ts", name) or not ffmpeg.is_absolute():
        raise ProbeError("invalid probe request")
    try:
        epoch, filename = name.split("/", 1)
        with managed_capture_epoch(root, epoch, create=False):
            path = root / "originals" / epoch / filename
            opened = ManagedRead(path)
            try:
                if os.fstat(opened.file.fileno()).st_size <= 188:
                    raise ValueError
                subprocess.run(
                    [
                        str(ffmpeg),
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-xerror",
                        "-nostdin",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-i",
                        str(path),
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a:0",
                        "-f",
                        "null",
                        "-",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                    check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            finally:
                opened.close()
    except (OSError, UnsafePathError, ValueError, subprocess.SubprocessError):
        raise ProbeError("segment decode failed") from None


async def inspect_segment_managed(
    root: Path, name: str, ffprobe: Path, tree: ProcessTree
) -> MediaProbe:
    """Inspect through a child owned by the capture Job Object."""
    if not re.fullmatch(r"[0-9a-f]{32}/segment-[0-9]{6}\.ts", name) or not ffprobe.is_absolute():
        raise ProbeError("invalid probe request")
    proc = None
    stderr_task = None
    try:
        epoch, filename = name.split("/", 1)
        with managed_capture_epoch(root, epoch, create=False):
            path = root / "originals" / epoch / filename
            opened = ManagedRead(path)
            try:
                size = os.fstat(opened.file.fileno()).st_size
                proc = await tree.spawn(
                    str(ffprobe),
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-show_packets",
                    "-show_entries",
                    "stream=index,codec_type,codec_name,width,height,sample_rate,channels:packet=stream_index,pts_time,duration_time",
                    "-of",
                    "json",
                    str(path),
                    stdin=asyncio.subprocess.DEVNULL,
                )
                stderr_task = asyncio.create_task(drain_stderr(proc.stderr))
                output = await asyncio.wait_for(
                    _read_bounded(proc.stdout, MAX_PROBE_OUTPUT), timeout=10
                )
                await asyncio.wait_for(proc.wait(), timeout=2)
                if proc.returncode != 0 or size <= 0:
                    raise ValueError
                return _parse_probe(output, size)
            finally:
                opened.close()
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            await tree._kill_one(proc)
        raise
    except (
        OSError,
        UnsafePathError,
        ValueError,
        KeyError,
        TypeError,
        TimeoutError,
        subprocess.SubprocessError,
    ):
        if proc is not None and proc.returncode is None:
            await tree._kill_one(proc)
        raise ProbeError("segment inspection failed") from None
    finally:
        if stderr_task:
            if not stderr_task.done():
                stderr_task.cancel()
            await asyncio.gather(stderr_task, return_exceptions=True)
        if proc is not None:
            tree.discard(proc)


async def decode_segment_managed(root: Path, name: str, ffmpeg: Path, tree: ProcessTree) -> None:
    """Decode a finalized segment in the same process Job Object as capture."""
    if not re.fullmatch(r"[0-9a-f]{32}/segment-[0-9]{6}\.ts", name) or not ffmpeg.is_absolute():
        raise ProbeError("invalid probe request")
    proc = None
    stderr_task = None
    try:
        epoch, filename = name.split("/", 1)
        with managed_capture_epoch(root, epoch, create=False):
            path = root / "originals" / epoch / filename
            opened = ManagedRead(path)
            try:
                if os.fstat(opened.file.fileno()).st_size <= 188:
                    raise ValueError
                proc = await tree.spawn(
                    str(ffmpeg),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(path),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0",
                    "-f",
                    "null",
                    "-",
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                )
                stderr_task = asyncio.create_task(drain_stderr(proc.stderr))
                await asyncio.wait_for(proc.wait(), timeout=20)
                if proc.returncode != 0:
                    raise ValueError
            finally:
                opened.close()
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            await tree._kill_one(proc)
        raise
    except (OSError, UnsafePathError, ValueError, TimeoutError, subprocess.SubprocessError):
        if proc is not None and proc.returncode is None:
            await tree._kill_one(proc)
        raise ProbeError("segment decode failed") from None
    finally:
        if stderr_task:
            if not stderr_task.done():
                stderr_task.cancel()
            await asyncio.gather(stderr_task, return_exceptions=True)
        if proc is not None:
            tree.discard(proc)
