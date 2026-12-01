"""Read actual segment timestamps using an explicitly selected FFprobe executable."""

import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from volleycuts.clips.winfiles import ManagedRead, UnsafePathError, managed_directories


class ProbeError(Exception):
    """Sanitized failure: subprocess output and paths never escape."""


@dataclass(frozen=True, slots=True)
class MediaProbe:
    video_start: float
    video_end: float
    audio_start: float
    audio_end: float
    video_codec: str
    audio_codec: str
    size: int


def inspect_segment(root: Path, name: str, ffprobe: Path) -> MediaProbe:
    if not re.fullmatch(r"segment-[0-9]{6}\.ts", name) or not ffprobe.is_absolute():
        raise ProbeError("invalid probe request")
    try:
        with managed_directories(root):
            path = root / "originals" / name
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
                        "-show_entries",
                        "stream=codec_type,codec_name,start_time,duration",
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
                if len(response.stdout) > 65536 or size <= 0:
                    raise ValueError
                streams = json.loads(response.stdout)["streams"]
                if not isinstance(streams, list):
                    raise ValueError
                video = [s for s in streams if s.get("codec_type") == "video"]
                audio = [s for s in streams if s.get("codec_type") == "audio"]
                if len(video) != 1 or len(audio) != 1:
                    raise ValueError

                def metadata(entry):
                    start, duration = float(entry["start_time"]), float(entry["duration"])
                    codec = entry["codec_name"]
                    if (
                        not math.isfinite(start)
                        or not math.isfinite(duration)
                        or duration <= 0
                        or not isinstance(codec, str)
                        or not re.fullmatch(r"[a-z0-9_]{1,32}", codec)
                    ):
                        raise ValueError
                    return start, start + duration, codec

                vs, ve, vc = metadata(video[0])
                aus, aue, ac = metadata(audio[0])
                return MediaProbe(vs, ve, aus, aue, vc, ac, size)
            finally:
                opened.close()
    except (OSError, UnsafePathError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise ProbeError("segment inspection failed") from None
