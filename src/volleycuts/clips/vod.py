"""Bounded offline VOD renderer using the existing process supervisor and MP4 validator."""

import asyncio
import json
import math
import os
import shutil
from pathlib import Path

from volleycuts.capture.processes import ProcessTree, drain_stderr
from volleycuts.capture.runner import Toolchain
from volleycuts.clips.download import _validate_mp4_stream
from volleycuts.scoring.engine import Candidate


class VodError(Exception):
    """Only fixed categories are exposed; child diagnostics may contain private paths."""


async def run_tool(
    argv: list[str], *, timeout: float = 180, capture: bool = False, maximum: int = 1024 * 1024
) -> bytes:
    tree = ProcessTree()
    try:
        proc = await tree.spawn(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        )
        stderr = asyncio.create_task(drain_stderr(proc.stderr))

        async def finish():
            output = bytearray()
            if capture:
                while chunk := await proc.stdout.read(8192):
                    output.extend(chunk)
                    if len(output) > maximum:
                        raise VodError("tool_output_limit")
            await proc.wait()
            await stderr
            if proc.returncode:
                raise VodError("media_tool_failed")
            return bytes(output)

        try:
            return await asyncio.wait_for(finish(), timeout)
        except TimeoutError:
            raise VodError("media_tool_timeout") from None
        finally:
            await tree.close()
            if not stderr.done():
                stderr.cancel()
            await asyncio.gather(stderr, return_exceptions=True)
    finally:
        await tree.close()


async def probe(tools: Toolchain, path: Path) -> dict:
    output = await run_tool(
        [
            str(tools.ffprobe),
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        timeout=20,
        capture=True,
    )
    try:
        metadata = json.loads(output)
        video = next(s for s in metadata["streams"] if s["codec_type"] == "video")
        audio = next(s for s in metadata["streams"] if s["codec_type"] == "audio")
        duration = float(metadata["format"]["duration"])
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError
        if abs(float(metadata["format"].get("start_time", 0))) > 0.1:
            raise ValueError
        if int(video["width"]) <= 0 or int(video["height"]) <= 0:
            raise ValueError
        return {"duration": duration, "video": video, "audio": audio}
    except (ValueError, KeyError, StopIteration, TypeError):
        raise VodError("invalid_media_or_pts_origin") from None


async def validate(tools: Toolchain, path: Path, duration: float) -> dict:
    metadata = await probe(tools, path)
    v, a = metadata["video"], metadata["audio"]
    if v["codec_name"] != "h264" or a["codec_name"] != "aac":
        raise VodError("output_codecs_invalid")
    if abs(metadata["duration"] - duration) > 0.25:
        raise VodError("duration_mismatch")
    try:
        values = [float(s[k]) for s in (v, a) for k in ("start_time", "duration")]
        if not all(math.isfinite(x) for x in values):
            raise ValueError
        if abs(values[0] - values[2]) > 0.1 or abs(values[1] - values[3]) > 0.25:
            raise ValueError
        if any(abs(x - duration) > 0.25 for x in (values[1], values[3])):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise VodError("audio_video_timing_invalid") from None
    with path.open("rb") as stream:
        _validate_mp4_stream(stream, path.stat().st_size)
    await run_tool(
        [
            str(tools.ffmpeg),
            "-v",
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
        timeout=60,
    )
    return {
        "duration": metadata["duration"],
        "width": int(v["width"]),
        "height": int(v["height"]),
        "video_codec": v["codec_name"],
        "audio_codec": a["codec_name"],
        "full_decode": True,
        "bytes": path.stat().st_size,
    }


async def render(
    tools: Toolchain,
    source: Path,
    output: Path,
    candidate: Candidate,
    *,
    max_bytes: int = 512 * 1024**2,
) -> dict:
    temp = output.with_suffix(".part")
    if output.exists() or temp.exists() or output.is_symlink() or temp.is_symlink():
        raise VodError("output_exists")
    if shutil.disk_usage(output.parent).free < 600 * 1024**2:
        raise VodError("insufficient_storage")
    snapshot = source.stat()
    try:
        await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-xerror",
                "-nostdin",
                "-n",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-ss",
                f"{candidate.start:.6f}",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(source),
                "-t",
                f"{candidate.end - candidate.start:.6f}",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-threads",
                "2",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                "-fs",
                str(min(max_bytes, 512 * 1024**2)),
                "-f",
                "mp4",
                str(temp),
            ]
        )
        result = await validate(tools, temp, candidate.end - candidate.start)
        if (source.stat().st_size, source.stat().st_mtime_ns) != (
            snapshot.st_size,
            snapshot.st_mtime_ns,
        ):
            raise VodError("source_changed")
        # Atomic publication without replacing any existing file (same volume).
        os.link(temp, output)
        return result
    finally:
        if temp.exists():
            temp.unlink()
