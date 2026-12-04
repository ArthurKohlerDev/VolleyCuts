"""Read real media PTS and selected frames from one leased capture segment."""

import asyncio
import json
import math
import os
from pathlib import Path
import re
import time

from volleycuts.capture.processes import ProcessTree
from volleycuts.capture.runner import Toolchain
from volleycuts.clips.winfiles import ManagedRead, managed_capture_epoch
from volleycuts.vision.models import Frame, VisionError
from volleycuts.vision.processes import command
from volleycuts.storage.capture import CaptureStorageError


class FrameExtractor:
    def __init__(self, capture):
        self.capture = capture
        self.lock = asyncio.Lock()
        self.tree = None
        self.audio_enabled = False
        self.audio_disabled = False
        self.audio_failures = self.audio_slow = 0
        self.audio_seconds = 0.0
        self.audio_error = None

    async def extract(self, row, fps):
        async with self.lock:
            lease = None
            tree = None
            phase = "reservation"
            try:
                if not 0.5 <= fps <= 6 or row["duration"] > 6:
                    raise VisionError("segment_too_large")
                lease = await asyncio.to_thread(
                    self.capture.store.reserve_segment,
                    row["id"],
                )
                if len(lease["segments"]) != 1 or lease["segments"][0]["id"] != row["id"]:
                    raise VisionError("ambiguous_segment")
                row = lease["segments"][0]
                if not re.fullmatch(r"[0-9a-f]{32}/segment-[0-9]{6}\.ts", row["relative_path"]):
                    raise VisionError("invalid_segment")
                root = Path(row["root_directory"])
                tools = self.capture.toolchain or Toolchain.discover()
                with managed_capture_epoch(root, row["epoch"], create=False):
                    opened = ManagedRead(root / "originals" / row["relative_path"])
                    try:
                        if os.fstat(opened.file.fileno()).st_size != row["size"]:
                            raise VisionError("segment_size_changed")
                        source = str(root / "originals" / row["relative_path"])
                        tree = self.tree = ProcessTree()
                        phase = "probe"
                        probe = await command(
                            tree,
                            [
                                str(tools.ffprobe),
                                "-v",
                                "error",
                                "-select_streams",
                                "v:0",
                                "-show_frames",
                                "-show_entries",
                                "frame=best_effort_timestamp_time",
                                "-of",
                                "json",
                                source,
                            ],
                            maximum=1024 * 1024,
                            timeout=10,
                        )
                        timestamps = [
                            float(f["best_effort_timestamp_time"])
                            for f in json.loads(probe)["frames"]
                        ]
                        selected = []
                        target = row["video_start"]
                        previous = None
                        for index, pts in enumerate(timestamps):
                            if (
                                not math.isfinite(pts)
                                or pts < row["video_start"] - 0.1
                                or pts > row["video_end"] + 0.1
                                or (previous is not None and pts <= previous)
                            ):
                                raise VisionError("frame_timeline_invalid")
                            previous = pts
                            if pts + 1e-6 >= target and pts < row["video_end"]:
                                selected.append((index, pts))
                                target = pts + 1 / fps
                        if not selected or len(selected) > 36:
                            raise VisionError("frame_count_invalid")
                        if not await asyncio.to_thread(
                            self.capture.store.renew_reservation, lease["token"]
                        ):
                            raise VisionError("reservation_lost")
                        ratio = min(1, 960 / row["width"], 540 / row["height"])
                        width = max(4, int(row["width"] * ratio) // 2 * 2)
                        height = max(4, int(row["height"] * ratio) // 2 * 2)
                        expression = "+".join(f"eq(n\\,{i})" for i, _ in selected)
                        frame_size = width * height * 3
                        phase = "decode"
                        raw = await command(
                            tree,
                            [
                                str(tools.ffmpeg),
                                "-v",
                                "error",
                                "-xerror",
                                "-nostdin",
                                "-threads",
                                "1",
                                "-protocol_whitelist",
                                "file,pipe",
                                "-i",
                                source,
                                "-vf",
                                f"select={expression},scale={width}:{height}",
                                "-fps_mode",
                                "passthrough",
                                "-an",
                                "-sn",
                                "-pix_fmt",
                                "rgb24",
                                "-f",
                                "rawvideo",
                                "pipe:1",
                            ],
                            maximum=frame_size * len(selected),
                            timeout=15,
                        )
                        if len(raw) != frame_size * len(selected):
                            raise VisionError("frame_output_invalid")
                        audio = ()
                        if self.audio_enabled and not self.audio_disabled:
                            began = time.perf_counter()
                            try:
                                from volleycuts.vision.activity import pcm_energy

                                payload = await command(
                                    tree,
                                    [
                                        str(tools.ffmpeg),
                                        "-v",
                                        "error",
                                        "-nostdin",
                                        "-threads",
                                        "1",
                                        "-protocol_whitelist",
                                        "file,pipe",
                                        "-i",
                                        source,
                                        "-map",
                                        "0:a:0",
                                        "-vn",
                                        "-sn",
                                        "-dn",
                                        "-t",
                                        "6",
                                        "-ac",
                                        "1",
                                        "-ar",
                                        "8000",
                                        "-f",
                                        "f32le",
                                        "pipe:1",
                                    ],
                                    maximum=192000,
                                    timeout=2,
                                )
                                audio = await asyncio.to_thread(
                                    pcm_energy, payload, row["audio_start"]
                                )
                                self.audio_error = None
                                self.audio_failures = 0
                            except asyncio.CancelledError:
                                raise
                            except Exception:
                                self.audio_failures += 1
                                self.audio_error = "audio_unavailable"
                                if self.audio_failures >= 3:
                                    self.audio_disabled = True
                            elapsed = time.perf_counter() - began
                            self.audio_seconds += elapsed
                            self.audio_slow = self.audio_slow + 1 if elapsed > 0.5 else 0
                            if self.audio_slow >= 3:
                                self.audio_disabled = True
                                self.audio_error = "audio_overloaded"
                        return [
                            Frame(
                                row["broadcaster_id"],
                                row["stream_id"],
                                row["epoch"],
                                row["timeline_group"],
                                row["id"],
                                row["sequence"],
                                index,
                                pts,
                                width,
                                height,
                                raw[i * frame_size : (i + 1) * frame_size],
                                audio=audio,
                                audio_error=self.audio_error,
                            )
                            for i, (index, pts) in enumerate(selected)
                        ]
                    finally:
                        opened.close()
            except asyncio.CancelledError:
                raise
            except CaptureStorageError as error:
                category = (
                    str(error)
                    if str(error) in {"segment_expired", "reservation_capacity", "segment_invalid"}
                    else "segment_reservation_failed"
                )
                raise VisionError(category) from None
            except TimeoutError:
                raise VisionError("frame_" + phase + "_timeout") from None
            except FileNotFoundError:
                raise VisionError("segment_missing") from None
            except VisionError as error:
                if error.category == "media_process_failed":
                    raise VisionError("frame_" + phase + "_failed") from None
                raise
            except (KeyError, ValueError, TypeError):
                raise VisionError("frame_metadata_invalid") from None
            except Exception:
                raise VisionError("frame_extraction_failed") from None
            finally:
                if tree:
                    await tree.close()
                self.tree = None
                if lease:
                    await asyncio.to_thread(self.capture.store.release_reservation, lease["token"])
