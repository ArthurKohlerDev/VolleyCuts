"""Offline executable smoke test; it does not test a complete capture service."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from volleycuts.capture.probe import decode_segment, inspect_segment
from volleycuts.clips.winfiles import managed_capture_epoch, managed_directories


@pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR"), reason="FFmpeg test tools not configured"
)
def test_synthetic_media_segments_have_video_and_audio(tmp_path):
    tools = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
    ffmpeg, ffprobe = tools / "ffmpeg.exe", tools / "ffprobe.exe"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    root = tmp_path / "managed"
    with managed_directories(root):
        pass
    epoch = "a" * 32
    with managed_capture_epoch(root, epoch):
        pass
    subprocess.run(
        [
            str(ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:sample_rate=48000",
            "-t",
            "5",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "60",
            "-c:a",
            "aac",
            "-f",
            "segment",
            "-segment_time",
            "2",
            str(root / "originals" / epoch / "segment-%06d.ts"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
        creationflags=flags,
    )
    segments = sorted((root / "originals" / epoch).glob("segment-*.ts"))
    assert len(segments) >= 2
    result = subprocess.run(
        [
            str(ffprobe),
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,start_time,duration",
            "-of",
            "json",
            str(segments[0]),
        ],
        check=True,
        capture_output=True,
        timeout=10,
        creationflags=flags,
    )
    streams = json.loads(result.stdout)["streams"]
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    audio = next(stream for stream in streams if stream["codec_type"] == "audio")
    assert video["codec_name"] == "h264" and audio["codec_name"] == "aac"
    assert abs(float(video["start_time"]) - float(audio["start_time"])) < 0.1
    relative = f"{epoch}/{segments[0].name}"
    probe = inspect_segment(root, relative, ffprobe)
    assert probe.video_codec == "h264" and probe.audio_codec == "aac"
    assert abs(probe.video_start - float(video["start_time"])) < 0.001
    assert probe.video_end > probe.video_start and probe.size == segments[0].stat().st_size
    decode_segment(root, relative, ffmpeg)
    subprocess.run(
        [
            str(ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-i",
            str(segments[0]),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=15,
        creationflags=flags,
    )
