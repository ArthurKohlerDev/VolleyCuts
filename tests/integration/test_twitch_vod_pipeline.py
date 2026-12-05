"""Native HLS/PTS/OCR/rendering with a fixture transport, plus the real API boundary."""

import asyncio
from dataclasses import replace
import hashlib
import logging
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
import pytest

from tests.fixtures.highlights import make_source
from volleycuts.capture.runner import Toolchain
from volleycuts.clips.vod import run_tool, validate
from volleycuts.core.config import load_settings
from volleycuts.vod.twitch_access import RequestPolicy, archive_playlist
from volleycuts.web.app import create_app
from volleycuts.vod.twitch_media import inspect_media, normalize, check_timing
from volleycuts.vod.twitch_media import SampledFrames
from tests.integration.test_capture_rendering import _assert_av_marker, _sample_marker
from volleycuts.capture.sources import SyntheticSource
from types import SimpleNamespace
from volleycuts.clips.vod import render

pytestmark = pytest.mark.skipif(
    not (os.getenv("VOLLEYCUTS_TEST_FFMPEG_DIR") and os.getenv("VOLLEYCUTS_TESSDATA_DIR")),
    reason="Native media/OCR tools not configured",
)


@pytest.fixture(scope="module", autouse=True)
def preserve_logging_names():
    # Streamlink configures lowercase global logging names on import. In production
    # it is imported only in the worker; fixture parsing must not leak into other tests.
    previous = {level: logging.getLevelName(level) for level in (10, 20, 30, 40, 50)}
    yield
    for level, name in previous.items():
        logging.addLevelName(level, name)


class FixtureAuth:
    async def start(self):
        pass

    async def close(self):
        pass

    def status(self):
        return {
            "state": "connected",
            "account": {"id": "fixture-owner", "login": "fixture", "display_name": "Fixture"},
        }

    async def get_authenticated(self, path, *, params=None):
        assert path == "/helix/videos" and params == {"id": "1234"}
        return {
            "data": [
                {
                    "id": "1234",
                    "user_id": "fixture-owner",
                    "duration": "2m0s",
                    "title": "Synthetic authorized HLS",
                }
            ]
        }


@pytest.fixture(scope="module")
def hls_fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp("vod-native-hls")
    source = make_source(root / "frames", seconds=120)
    folder = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
    tools = Toolchain("", folder / "ffmpeg.exe", folder / "ffprobe.exe")
    asyncio.run(
        run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(source.manifest),
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:sample_rate=48000",
                "-t",
                "120",
                "-vf",
                "fps=30",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "300",
                "-keyint_min",
                "300",
                "-sc_threshold",
                "0",
                "-c:a",
                "aac",
                "-f",
                "hls",
                "-hls_time",
                "10",
                "-hls_playlist_type",
                "vod",
                "-hls_segment_filename",
                str(root / "segment-%03d.ts"),
                str(root / "index.m3u8"),
            ]
        )
    )
    archive = archive_playlist(
        "1234",
        "https://fixture.cloudfront.net/test/720p/index.m3u8",
        (root / "index.m3u8").read_text(encoding="utf-8"),
        RequestPolicy("1234"),
        "720p",
    )
    return root, tools, archive


@pytest.mark.parametrize("tamper", [False, True], ids=["full-pipeline", "changed-source-rejected"])
def test_native_remote_pipeline_and_source_recovery(tmp_path, hls_fixture, tamper):
    root, tools, archive = hls_fixture
    state = {"fetched": set(), "closed": False, "render_fetches": 0}

    class Worker:
        async def request(self, operation, **fields):
            if operation == "open":
                self.root = Path(fields["root"])
                return dict(
                    vod_id="1234",
                    duration=archive.duration,
                    quality=archive.quality,
                    fingerprint=archive.fingerprint,
                    segment_count=len(archive.segments),
                    groups={"0": [0, archive.duration]},
                )
            if operation == "refresh":
                assert state["fetched"] == set(range(len(archive.segments)))
                assert not app.state.vod.repo.list()
                return {"fingerprint": archive.fingerprint}
            assert operation == "fetch"
            if "index" in fields:
                rows = (archive.segments[fields["index"]],)
                state["fetched"].add(fields["index"])
                target = self.root / "temp" / f"input-{fields['slot']}.ts"
            else:
                rows = archive.window(fields["start"], fields["end"])
                target = self.root / "temp" / "input.ts"
                state["render_fetches"] += 1
            metadata = []
            total = 0
            with target.open("xb") as stream:
                for row in rows:
                    data = (root / Path(urlsplit(row.url).path).name).read_bytes()
                    if tamper and "index" not in fields:
                        altered = bytearray(data)
                        altered[200] ^= 1
                        data = bytes(altered)
                    total += len(data)
                    stream.write(data)
                    metadata.append(
                        dict(
                            index=row.index,
                            start=row.start,
                            end=row.end,
                            group=row.group,
                            sha256=hashlib.sha256(data).hexdigest(),
                        )
                    )
            return {"segments": metadata, "bytes": total, "received_bytes": total}

        async def close(self):
            state["closed"] = True

    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    app = create_app(settings, FixtureAuth())
    app.state.vod.tools = tools
    app.state.vod.remote_worker_factory = Worker
    headers = {"Origin": "http://127.0.0.1:8000"}
    body = {
        "url": "https://www.twitch.tv/videos/1234",
        "profile_id": "synthetic-scoreboard",
        "consent": True,
        "limit": 10,
        "duration": 30,
    }
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/v1/vod/twitch/start", json=body).status_code == 403
        response = client.post("/api/v1/vod/twitch/start", json=body, headers=headers)
        assert response.status_code == 202, response.text
        assert client.post("/api/v1/bot/start", json={}, headers=headers).status_code == 409
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            status = client.get("/api/v1/vod/status").json()
            if not status["active"]:
                break
            time.sleep(0.1)
        else:
            pytest.fail("Native remote pipeline timed out")
        job = status["job"]
        assert state["fetched"] == set(range(len(archive.segments)))
        assert job["analyzed_seconds"] == pytest.approx(120)
        if tamper:
            assert job["state"] == "FAILED" and job["error"] == "vod_segment_changed", job
            assert client.get("/api/v1/clips").json()["clips"] == []
        else:
            assert job["state"] == "SUCCEEDED" and job["generated"] == 2, job
            clips = client.get("/api/v1/clips").json()["clips"]
            assert len(clips) == 2
            for clip in clips:
                assert clip["origin"] == "VOD_TWITCH" and clip["vod"]["vod_id"] == "1234"
                media = client.get(f"/api/v1/clips/{clip['id']}/media")
                assert media.status_code == 200 and len(media.content) == clip["file_size"]
                result = asyncio.run(
                    validate(tools, settings.data_dir / "clips" / clip["relative_path"], 30)
                )
                assert result["full_decode"]
                assert (
                    client.post(
                        f"/api/v1/clips/{clip['id']}/approve", json={}, headers=headers
                    ).status_code
                    == 200
                )
            assert (
                client.post("/api/v1/vod/twitch/start", json=body, headers=headers).json()["job"][
                    "id"
                ]
                == job["id"]
            )
        assert state["closed"] and not (settings.data_dir / "vod_temp" / job["id"]).exists()
        assert client.get("/api/v1/capture/status").json()["state"] == "DISABLED"
        with app.state.vod.repo._connect() as db:
            evidence = "".join(
                row[0] for row in db.execute("SELECT evidence FROM vod_source_segments")
            )
            assert "https://" not in evidence and "token" not in evidence


def test_nonzero_pts_cross_segment_seek_preserves_synchronized_av_marker(tmp_path):
    async def exercise():
        folder = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        tools = Toolchain("", folder / "ffmpeg.exe", folder / "ffprobe.exe")
        source = SyntheticSource(640, 360, 30, marker_change_pts=7.25)
        inputs = [argument for argument in source.ffmpeg_inputs() if argument != "-re"]
        await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                *inputs,
                "-t",
                "20",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "300",
                "-keyint_min",
                "300",
                "-sc_threshold",
                "0",
                "-c:a",
                "aac",
                "-f",
                "hls",
                "-hls_time",
                "10",
                "-hls_playlist_type",
                "vod",
                "-hls_segment_filename",
                str(tmp_path / "marker-%d.ts"),
                str(tmp_path / "marker.m3u8"),
            ]
        )
        archive = archive_playlist(
            "1234",
            "https://fixture.cloudfront.net/test/index.m3u8",
            (tmp_path / "marker.m3u8").read_text(encoding="utf-8"),
            RequestPolicy("1234"),
            "720p",
        )
        rows = archive.window(6.75, 11.75)
        merged = tmp_path / "window.ts"
        merged.write_bytes(
            b"".join((tmp_path / Path(urlsplit(s.url).path).name).read_bytes() for s in rows)
        )
        info, _ = await inspect_media(tools, merged)
        assert info.video_start > 1
        check_timing(info, rows[0].start, rows[-1].end)
        normalized = tmp_path / "normalized.mp4"
        origin, _ = await normalize(tools, merged, normalized, info)
        seek = 6.75 - rows[0].start + origin
        output = tmp_path / "marker-output.mp4"
        await render(tools, normalized, output, SimpleNamespace(start=seek, end=seek + 5))
        _assert_av_marker(tools.ffmpeg, output, 0.5)

    asyncio.run(exercise())


def test_dynamic_resolution_inside_ts_does_not_reset_sampling_clock(tmp_path):
    async def exercise():
        folder = Path(os.environ["VOLLEYCUTS_TEST_FFMPEG_DIR"])
        tools = Toolchain("", folder / "ffmpeg.exe", folder / "ffprobe.exe")
        pieces = []
        for index, (color, size) in enumerate(
            (("red", "640x360"), ("blue", "1280x720"), ("green", "640x360"))
        ):
            piece = tmp_path / f"part-{index}.ts"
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
                    f"color=c={color}:s={size}:r=30:d=4",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=1000:sample_rate=48000",
                    "-t",
                    "4",
                    "-c:v",
                    "libx264",
                    "-threads",
                    "1",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-muxdelay",
                    "0",
                    "-output_ts_offset",
                    str(100 + index * 4),
                    "-f",
                    "mpegts",
                    str(piece),
                ]
            )
            pieces.append(piece)
        concatenated = tmp_path / "concatenated.ts"
        concatenated.write_bytes(b"".join(p.read_bytes() for p in pieces))
        # Independent encodes restart MPEG-TS continuity counters. Remux the fixture
        # to produce valid transport packets while preserving the in-band SPS changes.
        source = tmp_path / "dynamic.ts"
        await run_tool(
            [
                str(tools.ffmpeg),
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-i",
                str(concatenated),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-c",
                "copy",
                "-muxdelay",
                "0",
                "-f",
                "mpegts",
                str(source),
            ]
        )
        colors = []
        async with SampledFrames(tools, source, 640, 360, 12) as decoder:
            async for index, rgb in decoder.frames():
                middle = (180 * 640 + 320) * 3
                colors.append(tuple(rgb[middle : middle + 3]))
        assert len(colors) == 36
        assert colors[0][0] > 200 and colors[13][2] > 200 and colors[25][1] > 100
        info, _ = await inspect_media(tools, source)
        check_timing(info, 0, 12)
        normalized = tmp_path / "dynamic.mp4"
        origin, _ = await normalize(tools, source, normalized, info)
        output = tmp_path / "dynamic-cut.mp4"
        result = await render(
            tools, normalized, output, SimpleNamespace(start=origin + 2, end=origin + 10)
        )
        assert result["duration"] == pytest.approx(8, abs=0.1) and result["full_decode"]
        assert _sample_marker(tools.ffmpeg, output, 1)[0] > 200
        assert _sample_marker(tools.ffmpeg, output, 3)[2] > 200
        assert _sample_marker(tools.ffmpeg, output, 7)[1] > 100

    asyncio.run(exercise())
