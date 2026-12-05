"""No-network proof of destination, identity, resource and archive timing boundaries."""

import asyncio
import logging
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from volleycuts.vod.twitch_access import (
    AccessError,
    BoundedBody,
    RequestPolicy,
    TwitchAccess,
    archive_playlist,
    pinned_adapter,
    public_addresses,
)
from volleycuts.vod.twitch_media import OCRCache
from volleycuts.vision.models import Frame, initial_profiles

BASE = "https://media.example.cloudfront.net/archive/720p/index.m3u8"
PLAYLIST = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:10,\n0.ts\n#EXTINF:10,\n1.ts\n#EXTINF:10,\n2.ts\n#EXT-X-ENDLIST\n"


@pytest.fixture(scope="module", autouse=True)
def preserve_logging_names():
    previous = {level: logging.getLevelName(level) for level in (10, 20, 30, 40, 50)}
    yield
    for level, name in previous.items():
        logging.addLevelName(level, name)


@pytest.mark.parametrize(
    "url",
    [
        "http://gql.twitch.tv/gql",
        "https://gql.twitch.tv.evil.test/gql",
        "https://127.0.0.1/a",
        "https://localhost/a",
        "https://twitch.tv@evil.test/a",
        "https://gql.twitch.tv:80/gql",
        "https://gql.twitch.tv/gql#x",
        "https://usher.ttvnw.net/vod/v2/2.m3u8",
        "https://private.example.cloudfront.net/a.ts",
    ],
)
def test_unapproved_request_rejected_before_network(url):
    policy = RequestPolicy("1")
    with pytest.raises(AccessError):
        policy.check("GET", url)
    assert policy.requests == 0


def test_cdn_requests_must_be_exact_provider_manifest_entries():
    policy = RequestPolicy("1")
    archive = archive_playlist("1", BASE, PLAYLIST, policy, "720p")
    assert policy.check("GET", archive.segments[0].url) == 32 * 1024**2
    with pytest.raises(AccessError):
        policy.check("GET", BASE.replace("index.m3u8", "private.ts"))
    with pytest.raises(AccessError):
        policy.allow_cdn("https://other.cloudfront.net/0.ts", parent=BASE)
    with pytest.raises(AccessError):
        policy.allow_cdn("https://media.example.cloudfront.net/archive/720p/%2e%2e/a", parent=BASE)
    with pytest.raises(AccessError):
        policy.allow_cdn("https://media.example.cloudfront.net/archive/other/0.ts", parent=BASE)


@pytest.mark.parametrize(
    "addresses",
    [["127.0.0.1"], ["192.168.1.1"], ["169.254.169.254"], ["::1"], ["8.8.8.8", "10.0.0.1"]],
)
def test_dns_cannot_reach_internal_addresses(monkeypatch, addresses):
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *a, **k: [(None, None, None, None, (ip, 443)) for ip in addresses],
    )
    with pytest.raises(AccessError, match="vod_destination_denied"):
        public_addresses("gql.twitch.tv")


def test_tls_connects_to_pinned_public_ip_and_verifies_original_hostname(monkeypatch):
    import volleycuts.vod.twitch_access as module

    monkeypatch.setattr(module, "public_addresses", lambda host: ["8.8.8.8"])
    adapter = pinned_adapter(RequestPolicy("1"))
    pool = Mock()
    adapter.poolmanager = pool
    request = requests.Request("POST", "https://gql.twitch.tv/gql").prepare()
    adapter.get_connection_with_tls_context(request, True)
    args = pool.connection_from_host.call_args.kwargs
    assert args["host"] == "8.8.8.8"
    assert (
        args["pool_kwargs"]["server_hostname"]
        == args["pool_kwargs"]["assert_hostname"]
        == "gql.twitch.tv"
    )
    adapter.close()


@pytest.mark.parametrize(
    "headers,proxies,verify",
    [
        ({"Authorization": "secret"}, None, True),
        ({"Cookie": "secret"}, None, True),
        ({}, {"https": "http://proxy"}, True),
        ({}, None, False),
    ],
)
def test_credentials_cookies_proxies_and_disabled_tls_never_sent(headers, proxies, verify):
    adapter = pinned_adapter(RequestPolicy("1"))
    request = requests.Request("POST", "https://gql.twitch.tv/gql", headers=headers).prepare()
    with pytest.raises(AccessError, match="vod_credentials_or_proxy_denied"):
        adapter.send(request, verify=verify, proxies=proxies)
    adapter.close()


def test_redirect_is_rejected_without_following(monkeypatch):
    response = requests.Response()
    response.status_code = 302
    response.raw = Mock()
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", lambda *a, **k: response)
    adapter = pinned_adapter(RequestPolicy("1"))
    with pytest.raises(AccessError, match="vod_response_denied"):
        adapter.send(requests.Request("POST", "https://gql.twitch.tv/gql").prepare())
    response.raw.close.assert_called_once()


def test_response_and_total_transfer_limits_close_streams():
    for maximum, budget in ((5, 100), (100, 5)):
        raw = SimpleNamespace(stream=lambda *a, **k: iter([b"abcd", b"efgh"]), close=Mock())
        body = BoundedBody(raw, RequestPolicy("1", max_bytes=budget), maximum)
        with pytest.raises(AccessError):
            list(body.stream())
        raw.close.assert_called()
    policy = RequestPolicy("1", max_requests=1)
    policy.check("POST", "https://gql.twitch.tv/gql")
    with pytest.raises(AccessError, match="vod_request_limit"):
        policy.check("POST", "https://gql.twitch.tv/gql")


@pytest.mark.parametrize(
    "change,category",
    [
        (lambda p: p.replace("#EXT-X-ENDLIST", ""), "vod_incomplete_archive"),
        (lambda p: p.replace("SEQUENCE:0", "SEQUENCE:7"), "vod_incomplete_archive"),
        (
            lambda p: p.replace(
                "#EXTINF:10,", '#EXT-X-KEY:METHOD=AES-128,URI="https://evil/key"\n#EXTINF:10,', 1
            ),
            "vod_protected_or_unsupported",
        ),
        (
            lambda p: p.replace("#EXTINF:10,", '#EXT-X-MAP:URI="init.mp4"\n#EXTINF:10,', 1),
            "vod_protected_or_unsupported",
        ),
        (lambda p: p.replace("0.ts", "https://evil.test/0.ts"), "vod_destination_denied"),
        (lambda p: p.replace("0.ts", "../0.ts"), "vod_destination_denied"),
        (lambda p: p.replace("#EXTINF:10,", "#EXTINF:NaN,", 1), "vod_timeline_invalid"),
    ],
)
def test_incomplete_protected_or_untrusted_archive_fails_closed(change, category):
    with pytest.raises(AccessError, match=category):
        archive_playlist("1", BASE, change(PLAYLIST), RequestPolicy("1"), "720p")


def test_discontinuities_and_precise_non_aligned_windows():
    archive = archive_playlist("1", BASE, PLAYLIST, RequestPolicy("1"), "720p")
    assert [s.index for s in archive.window(9.75, 14.75)] == [0, 1]
    changed = PLAYLIST.replace("#EXTINF:10,\n1.ts", "#EXT-X-DISCONTINUITY\n#EXTINF:10,\n1.ts")
    split = archive_playlist("1", BASE, changed, RequestPolicy("1"), "720p")
    with pytest.raises(AccessError, match="vod_window_discontinuity"):
        split.window(9.75, 14.75)
    assert split.window(10, 20)[0].group == 1


def test_refresh_identity_ignores_temporary_queries_but_not_media_changes():
    a = archive_playlist(
        "1", BASE, PLAYLIST.replace(".ts", ".ts?token=one"), RequestPolicy("1"), "720p"
    )
    b = archive_playlist(
        "1", BASE, PLAYLIST.replace(".ts", ".ts?token=two"), RequestPolicy("1"), "720p"
    )
    c = archive_playlist(
        "1", BASE, PLAYLIST.replace("0.ts", "changed.ts"), RequestPolicy("1"), "720p"
    )
    assert a.fingerprint == b.fingerprint != c.fingerprint
    assert "token" not in repr(a)


def test_network_retry_is_bounded_and_read_failures_are_redacted(monkeypatch):
    from volleycuts.vod.twitch_access import RemoteSegment

    access = object.__new__(TwitchAccess)
    getter = Mock(side_effect=OSError("https://temporary?token=secret"))
    access.session = SimpleNamespace(http=SimpleNamespace(get=getter))
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    with pytest.raises(AccessError, match="^vod_network_unavailable$"):
        access.fetch(RemoteSegment(0, 0, 10, 0, "https://temporary?token=secret"))
    assert getter.call_count == 3


@pytest.mark.parametrize("category", ["vod_access_denied", "vod_rate_limited", "vod_unavailable"])
def test_restrictions_and_rate_limits_are_not_retried(monkeypatch, category):
    from volleycuts.vod.twitch_access import RemoteSegment

    access = object.__new__(TwitchAccess)
    getter = Mock(side_effect=AccessError(category))
    access.session = SimpleNamespace(http=SimpleNamespace(get=getter))
    with pytest.raises(AccessError, match=category):
        access.fetch(RemoteSegment(0, 0, 10, 0, "https://temporary?token=secret"))
    assert getter.call_count == 1


def test_transient_network_failure_renews_connections_before_retry(monkeypatch):
    from volleycuts.vod.twitch_access import RemoteSegment

    access = object.__new__(TwitchAccess)
    adapter = Mock()
    getter = Mock(
        side_effect=[AccessError("vod_network_unavailable"), AccessError("vod_access_denied")]
    )
    access.session = SimpleNamespace(http=SimpleNamespace(get=getter, adapters={"https": adapter}))
    delays = []
    monkeypatch.setattr("time.sleep", delays.append)
    with pytest.raises(AccessError, match="vod_access_denied"):
        access.fetch(RemoteSegment(0, 0, 10, 0, "https://temporary?token=secret"))
    assert getter.call_count == 2 and adapter.close.call_count == 1 and delays == [0.5]


def test_ocr_cache_uses_exact_roi_pixels_and_remains_bounded():
    async def exercise():
        import numpy as np

        class Processor:
            calls = 0

            async def analyze(self, frame, profile):
                self.calls += 1
                return [{"accepted": True, "value": 1, "confidence": 0.9}]

        processor = Processor()
        profile = initial_profiles()[1]
        cache = OCRCache(processor, profile)
        image = np.zeros((360, 640, 3), dtype=np.uint8)
        frame = Frame("a", "a", "a", "a", 0, 0, 0, 0, 640, 360, image.tobytes())
        await cache.analyze(frame)
        image[300, 300] = 255
        await cache.analyze(replace(frame, rgb=image.tobytes()))
        assert processor.calls == 1
        image[40, 55] = 255
        await cache.analyze(replace(frame, rgb=image.tobytes()))
        assert processor.calls == 2
        for i in range(140):
            image[40, 55] = i
            await cache.analyze(replace(frame, rgb=image.tobytes()))
        assert len(cache.values) <= 128

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "claims",
    [
        {"vod_id": "other"},
        {"vod_id": "1", "authorization": {"forbidden": True}},
        {"vod_id": "1", "chansub": {"restricted_bitrates": ["chunked"]}},
    ],
)
def test_wrong_identity_and_subscriber_restrictions_stop_before_media_fetch(monkeypatch, claims):
    access = object.__new__(TwitchAccess)
    access.policy = RequestPolicy("1")
    access.session = SimpleNamespace(http=SimpleNamespace(get=Mock()))
    monkeypatch.setattr(
        "streamlink.plugins.twitch.TwitchAPI",
        lambda session: SimpleNamespace(
            access_token=lambda *a: ("token", "signature", json.dumps(claims))
        ),
    )
    with pytest.raises(AccessError):
        access.discover()
    access.session.http.get.assert_not_called()


def test_remote_cancel_closes_access_worker_and_removes_only_owned_cache(tmp_path):
    from volleycuts.capture.rendering import LocalClipService
    from volleycuts.storage.clips import ClipRepository
    from volleycuts.storage.database import initialize_database
    from volleycuts.storage.vision import VisionRepository
    from volleycuts.vod.service import VodService

    async def exercise():
        db = initialize_database(tmp_path / "data")
        vision = VisionRepository(db)
        vision.initialize()
        service = VodService(
            LocalClipService(None, ClipRepository(db), db.parent), vision, tools=SimpleNamespace()
        )
        entered = asyncio.Event()
        state = {"closed": False}

        class Worker:
            async def request(self, *a, **k):
                entered.set()
                await asyncio.Event().wait()

            async def close(self):
                state["closed"] = True

        service.remote_worker_factory = Worker
        outside = tmp_path / "previous.mp4"
        outside.write_bytes(b"preserved")
        await service.start_remote(
            details={"vod_id": "1", "duration": 120},
            profile_id="synthetic-scoreboard",
            consent=True,
        )
        await asyncio.wait_for(entered.wait(), 5)
        await service.cancel()
        assert not service.active and service.status()["job"]["state"] == "CANCELED"
        assert state["closed"] and outside.read_bytes() == b"preserved"
        assert not (db.parent / "vod_temp" / service.current["id"]).exists()

    asyncio.run(exercise())


@pytest.mark.parametrize("gap", [False, True], ids=["id3-without-duration", "av-gap-rejected"])
def test_packet_continuity_checks_av_and_ignores_timed_metadata(tmp_path, monkeypatch, gap):
    from volleycuts.vod.twitch_media import inspect_media

    source = tmp_path / "segment.ts"
    source.write_bytes(b"fixture")
    payload = {
        "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "h264"},
            {"index": 1, "codec_type": "audio", "codec_name": "aac"},
            {"index": 2, "codec_type": "data", "codec_name": "timed_id3"},
        ],
        "packets": [
            {"stream_index": index, "pts_time": str(62 + time), "duration_time": "0.02"}
            for index in (0, 1)
            for time in (0, 0.5 if gap else 0.02)
        ]
        + [{"stream_index": 2, "pts_time": "62"}],
        "format": {"start_time": "62"},
    }

    async def probe(*args, **kwargs):
        return json.dumps(payload).encode()

    monkeypatch.setattr("volleycuts.vod.twitch_media.run_tool", probe)
    if gap:
        with pytest.raises(AccessError, match="vod_packet_gap"):
            asyncio.run(inspect_media(SimpleNamespace(ffprobe="fixture"), source))
    else:
        info, origin = asyncio.run(inspect_media(SimpleNamespace(ffprobe="fixture"), source))
        assert origin == 62 and info.video_end == pytest.approx(62.04)


@pytest.mark.parametrize("persistent", [False, True])
def test_remote_ocr_retries_identical_frame_once_without_skipping_or_inventing(persistent):
    from volleycuts.vision.models import VisionError

    async def exercise():
        frame = Frame("a", "a", "a", "a", 0, 0, 0, 0, 640, 360, bytes(640 * 360 * 3))
        observed = []

        class Processor:
            closes = starts = 0

            async def analyze(self, actual, profile):
                observed.append(actual)
                if persistent or len(observed) == 1:
                    raise VisionError("ocr_processing_failed")
                return [{"accepted": True, "value": 7, "confidence": 0.71}]

            async def close(self):
                self.closes += 1

            async def ready(self):
                self.starts += 1

        processor = Processor()
        cache = OCRCache(processor, initial_profiles()[1])
        if persistent:
            with pytest.raises(VisionError, match="ocr_processing_failed"):
                await cache.analyze(frame)
            assert not cache.values
        else:
            assert await cache.analyze(frame) == [
                {"accepted": True, "value": 7, "confidence": 0.71}
            ]
            assert cache.restarts == 1
        assert observed == [frame, frame] and processor.closes == processor.starts == 1

    asyncio.run(exercise())


def test_remote_ocr_restart_budget_is_global_and_cancellation_is_not_retried():
    from volleycuts.vision.models import VisionError

    async def exercise():
        frame = Frame("a", "a", "a", "a", 0, 0, 0, 0, 640, 360, bytes(640 * 360 * 3))

        class Processor:
            calls = 0
            cancel = False

            async def analyze(self, *args):
                self.calls += 1
                if self.cancel:
                    raise asyncio.CancelledError
                raise VisionError("ocr_processing_failed")

        processor = Processor()
        cache = OCRCache(processor, initial_profiles()[1])
        cache.restarts = 2
        with pytest.raises(VisionError, match="ocr_processing_failed"):
            await cache.analyze(frame)
        assert processor.calls == 1
        processor.cancel = True
        with pytest.raises(asyncio.CancelledError):
            await cache.analyze(frame)
        assert processor.calls == 2

    asyncio.run(exercise())


def test_preexisting_cache_is_rejected_without_deleting_earlier_files(tmp_path):
    from volleycuts.vod.remote import run_remote

    async def exercise():
        job = {"id": "a" * 32}
        folder = tmp_path / "vod_temp" / job["id"] / "temp"
        folder.mkdir(parents=True)
        earlier = folder / "input.ts"
        earlier.write_bytes(b"previous file")

        class Closed:
            async def close(self):
                pass

        service = SimpleNamespace(
            local=SimpleNamespace(data_dir=tmp_path),
            processor_factory=Closed,
            tools=SimpleNamespace(),
            repo=SimpleNamespace(update_job=lambda job: None),
        )
        await run_remote(service, job, None, None, worker_factory=Closed)
        assert job["state"] == "FAILED" and job["error"] == "vod_temporary_exists"
        assert earlier.read_bytes() == b"previous file"

    asyncio.run(exercise())
