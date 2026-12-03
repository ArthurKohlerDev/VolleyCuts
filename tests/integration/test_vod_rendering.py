"""Actual FFmpeg exports of synthetic A/V; no Twitch or private media in fixtures."""

import asyncio
import os
from pathlib import Path

import pytest

from volleycuts.capture.runner import Toolchain
from volleycuts.clips.vod import VodError, probe, render, run_tool
from volleycuts.scoring.engine import ScoreSignal, build_candidates

pytestmark = pytest.mark.skipif(
    not os.environ.get("VOLLEYCUTS_TEST_FFMPEG_DIR"), reason="FFmpeg test tools not configured"
)


@pytest.mark.parametrize("event_pts", [2, 35, 69])
def test_precise_mp4_with_audio_and_complete_decode(tmp_path, event_pts):
    async def exercise():
        tool_dir = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        tools = Toolchain("", tool_dir / "ffmpeg.exe", tool_dir / "ffprobe.exe")
        source, output = tmp_path / "synthetic.mp4", tmp_path / "clip.mp4"
        await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=96x64:r=10:d=72",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=72",
                "-vf",
                f"drawbox=x=0:y=0:w=iw:h=ih:color=red:t=fill:enable='between(t,{event_pts},{event_pts + 1})'",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(source),
            ]
        )
        snapshot = source.read_bytes()
        s = ScoreSignal("test", ("synthetic",), event_pts, (3, 0), (3, 1), True)
        candidates, _ = build_candidates([s], 72)
        c = candidates[0]
        result = await render(tools, source, output, c)
        assert result["full_decode"] is True
        assert result["duration"] == pytest.approx(30, abs=0.25)
        assert (result["video_codec"], result["audio_codec"]) == ("h264", "aac")
        assert c.start <= event_pts <= c.end
        # The visual marker at the event must survive the source seek at the expected offset.
        frame = await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-ss",
                str(event_pts - c.start + 0.2),
                "-i",
                str(output),
                "-frames:v",
                "1",
                "-an",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ],
            capture=True,
        )
        assert frame[0] > 200 and frame[2] < 30
        pcm = await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(output),
                "-t",
                "0.1",
                "-vn",
                "-f",
                "s16le",
                "pipe:1",
            ],
            capture=True,
        )
        assert len(pcm) > 100 and any(pcm)
        assert source.read_bytes() == snapshot
        old = output.read_bytes()
        with pytest.raises(VodError, match="output_exists"):
            await render(tools, source, output, c)
        assert output.read_bytes() == old
        assert not output.with_suffix(".part").exists()
        # Video-only input must not pass validation as a usable clip source.
        silent = tmp_path / "no-audio.mp4"
        await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-i",
                str(source),
                "-t",
                "1",
                "-an",
                "-c:v",
                "copy",
                str(silent),
            ]
        )
        with pytest.raises(VodError, match="invalid_media"):
            await probe(tools, silent)

    asyncio.run(exercise())
