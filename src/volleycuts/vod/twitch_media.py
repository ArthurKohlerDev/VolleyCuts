"""Bounded TS inspection and lossless temporal normalization before the existing renderer."""

import json
import asyncio
import hashlib
from collections import OrderedDict
from pathlib import Path

from volleycuts.capture.probe import MediaProbe, _parse_probe
from volleycuts.clips.vod import probe, run_tool
from volleycuts.vod.twitch_access import AccessError
from volleycuts.capture.processes import ProcessTree, drain_stderr
from volleycuts.vision.models import VisionError


class OCRCache:
    """Reuse results only for byte-identical pixels in every configured OCR region."""

    def __init__(self, processor, profile):
        self.processor, self.profile = processor, profile
        self.values = OrderedDict()
        self.hits = self.misses = 0
        self.restarts = 0

    async def analyze(self, frame):
        import numpy as np

        image = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
        digest = hashlib.sha256()
        digest.update(f"{frame.width}:{frame.height}".encode())
        for region in self.profile.regions:
            x, y = int(region.x * frame.width), int(region.y * frame.height)
            end_x, end_y = (
                int((region.x + region.width) * frame.width),
                int((region.y + region.height) * frame.height),
            )
            digest.update(image[y:end_y, x:end_x].tobytes())
        key = digest.digest()
        if key in self.values:
            self.hits += 1
            self.values.move_to_end(key)
            return self.values[key]
        self.misses += 1
        try:
            result = await self.processor.analyze(frame, self.profile)
        except VisionError as error:
            if str(error) != "ocr_processing_failed" or self.restarts >= 2:
                raise
            # The existing worker closes itself on failure. Retry the identical frame
            # once in a fresh process; never skip it or manufacture an observation.
            self.restarts += 1
            await self.processor.close()
            await self.processor.ready()
            result = await self.processor.analyze(frame, self.profile)
        self.values[key] = result
        if len(self.values) > 128:
            self.values.popitem(last=False)
        return result


class SampledFrames:
    """One sequential TS decoder, with at most one RGB frame buffered in Python."""

    def __init__(self, tools, source, width, height, duration):
        self.tools, self.source, self.width, self.height, self.duration = (
            tools,
            source,
            width,
            height,
            duration,
        )
        self.tree = ProcessTree()
        self.process = self.stderr = None

    async def __aenter__(self):
        self.process = await self.tree.spawn(
            str(self.tools.ffmpeg),
            "-v",
            "error",
            "-xerror",
            "-nostdin",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            # Reinitializing fps/setpts on an in-band size change resets its clock.
            "-reinit_filter",
            "0",
            "-max_pixels",
            "8847360",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(self.source),
            "-t",
            str(self.duration),
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            f"setpts=PTS-STARTPTS,fps=3,scale={self.width}:{self.height}",
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
            stdin=asyncio.subprocess.DEVNULL,
        )
        self.stderr = asyncio.create_task(drain_stderr(self.process.stderr))
        return self

    async def frames(self):
        size = self.width * self.height * 3
        count = 0
        while count < 92:
            frame = bytearray()
            async with asyncio.timeout(15):
                while len(frame) < size:
                    data = await self.process.stdout.read(size - len(frame))
                    if not data:
                        break
                    frame.extend(data)
            if not frame:
                break
            if len(frame) != size:
                raise AccessError("vod_frame_incomplete")
            yield count, bytes(frame)
            count += 1
        if count < max(1, int(self.duration * 3) - 1) or count >= 92:
            raise AccessError("vod_frame_count")
        await asyncio.wait_for(self.process.wait(), 5)
        if self.process.returncode:
            raise AccessError("vod_media_decode_failed")

    async def __aexit__(self, *args):
        await self.tree.close()
        if self.stderr:
            self.stderr.cancel()
            await asyncio.gather(self.stderr, return_exceptions=True)


TEMP_LIMIT = 128 * 1024**2


async def inspect_media(tools, source: Path) -> tuple[MediaProbe, float]:
    data = await run_tool(
        [
            str(tools.ffprobe),
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_packets",
            "-show_streams",
            "-show_format",
            "-show_entries",
            "stream=index,codec_type,codec_name,width,height,sample_rate,channels:packet=stream_index,pts_time,duration_time:format=start_time",
            "-of",
            "json",
            str(source),
        ],
        timeout=20,
        capture=True,
        maximum=4 * 1024**2,
    )
    metadata = json.loads(data)
    for stream in metadata["streams"]:
        if stream.get("codec_type") not in ("video", "audio"):
            continue
        packets = sorted(
            (float(p["pts_time"]), float(p["pts_time"]) + float(p["duration_time"]))
            for p in metadata["packets"]
            if p.get("stream_index") == stream["index"]
        )
        end = None
        for start, stop in packets:
            if end is not None and start - end > 0.1:
                raise AccessError("vod_packet_gap")
            end = stop if end is None else max(end, stop)
    return _parse_probe(data, source.stat().st_size), float(metadata["format"]["start_time"])


def check_timing(info: MediaProbe, start: float, end: float):
    if (
        info.video_codec != "h264"
        or info.audio_codec != "aac"
        or abs(info.video_end - info.video_start - (end - start)) > 0.35
        or abs(info.video_start - info.audio_start) > 0.2
        or abs(info.video_end - info.audio_end) > 0.25
        or not 0 < info.width <= 4096
        or not 0 < info.height <= 2160
    ):
        raise AccessError("vod_timeline_invalid")


async def normalize(tools, source: Path, output: Path, original: MediaProbe):
    if output.exists() or output.is_symlink():
        raise AccessError("vod_temporary_exists")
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
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            "-movflags",
            "+faststart",
            "-fs",
            str(TEMP_LIMIT),
            str(output),
        ],
        timeout=40,
    )
    normalized, _ = await inspect_media(tools, output)
    if (
        abs(
            (original.video_start - normalized.video_start)
            - (original.audio_start - normalized.audio_start)
        )
        > 0.025
        or abs(
            (original.video_end - original.video_start)
            - (normalized.video_end - normalized.video_start)
        )
        > 0.04
    ):
        raise AccessError("vod_normalization_timing")
    metadata = await probe(tools, output)
    return float(metadata["video"].get("start_time", 0)), metadata
