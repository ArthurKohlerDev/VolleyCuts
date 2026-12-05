"""Public-VOD adapter, isolated from the LIVE capture path.

Uses the pinned Streamlink Twitch API/parser, with a separate, pinned-IP TLS transport.
Never accepts browser cookies, OAuth credentials, arbitrary URLs or encrypted media.
"""

from dataclasses import dataclass, field
import hashlib
import importlib.metadata
import ipaddress
import json
import math
import socket
import time
from urllib.parse import urlsplit

from volleycuts.vod.source import AnalysisError, video_id


class AccessError(AnalysisError):
    """Only fixed categories may escape the isolated access worker."""


def public_addresses(host: str) -> list[str]:
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = list(dict.fromkeys(record[4][0] for record in records))
        if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
            raise ValueError
        return sorted(addresses, key=lambda ip: ":" in ip)
    except (ValueError, OSError):
        raise AccessError("vod_destination_denied") from None


def https_parts(url: str):
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.port not in (443, None)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or any(ord(c) < 33 or ord(c) > 126 for c in url)
        ):
            raise ValueError
        return parsed
    except (TypeError, ValueError):
        raise AccessError("vod_destination_denied") from None


class RequestPolicy:
    def __init__(self, identifier: str, *, max_requests=128, max_bytes=512 * 1024**2):
        if video_id(f"https://www.twitch.tv/videos/{identifier}") != identifier:
            raise AccessError("invalid_vod_url")
        self.identifier = identifier
        self.allowed = {}
        self.max_requests, self.max_bytes = max_requests, max_bytes
        self.requests = self.bytes = 0

    def allow_cdn(self, url: str, *, parent: str | None = None, maximum=32 * 1024**2):
        parsed = https_parts(url)
        host = parsed.hostname
        if not (host.endswith(".cloudfront.net") or host.endswith(".ttvnw.net")):
            raise AccessError("vod_destination_denied")
        if parent:
            base = https_parts(parent)
            directory = base.path.rsplit("/", 1)[0] + "/"
            if parsed.hostname != base.hostname or not parsed.path.startswith(directory):
                raise AccessError("vod_destination_denied")
        if any(part in (".", "..") for part in parsed.path.split("/")) or "%" in parsed.path:
            raise AccessError("vod_destination_denied")
        self.allowed[url] = maximum

    def check(self, method: str, url: str) -> int:
        parsed = https_parts(url)
        if (
            method == "POST"
            and parsed.hostname == "gql.twitch.tv"
            and parsed.path == "/gql"
            and not parsed.query
        ):
            maximum = 1024**2
        elif (
            method == "GET"
            and parsed.hostname == "usher.ttvnw.net"
            and parsed.path == f"/vod/v2/{self.identifier}.m3u8"
        ):
            maximum = 2 * 1024**2
        elif method == "GET" and url in self.allowed:
            maximum = self.allowed[url]
        else:
            raise AccessError("vod_destination_denied")
        if self.requests >= self.max_requests:
            raise AccessError("vod_request_limit")
        self.requests += 1
        return maximum

    def consumed(self, amount: int):
        self.bytes += amount
        if self.bytes > self.max_bytes:
            raise AccessError("vod_transfer_limit")


class BoundedBody:
    def __init__(self, raw, policy, maximum):
        self.raw, self.policy, self.maximum = raw, policy, maximum
        self.total = 0

    def __getattr__(self, name):
        return getattr(self.raw, name)

    def _count(self, data):
        self.total += len(data)
        try:
            self.policy.consumed(len(data))
        except AccessError:
            self.raw.close()
            raise
        if self.total > self.maximum:
            self.raw.close()
            raise AccessError("vod_response_limit")
        return data

    def stream(self, amt=65536, decode_content=True):
        for data in self.raw.stream(min(amt or 65536, 65536), decode_content=decode_content):
            yield self._count(data)

    def read(self, amt=None, decode_content=True, **kwargs):
        if amt is None:
            return b"".join(self.stream(decode_content=decode_content))
        return self._count(self.raw.read(min(amt, 65536), decode_content=decode_content, **kwargs))


def pinned_adapter(policy: RequestPolicy):
    # Imported only in the isolated proof/worker, not during application startup.
    from requests.adapters import HTTPAdapter

    class Adapter(HTTPAdapter):
        def __init__(self):
            super().__init__(max_retries=0, pool_connections=4, pool_maxsize=1)

        def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
            host_params, pool_kwargs = self.build_connection_pool_key_attributes(
                request, True, None
            )
            hostname = https_parts(request.url).hostname
            host_params["host"] = public_addresses(hostname)[0]
            pool_kwargs.update(assert_hostname=hostname, server_hostname=hostname)
            return self.poolmanager.connection_from_host(**host_params, pool_kwargs=pool_kwargs)

        def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
            maximum = policy.check(request.method, request.url)
            if (
                verify is not True
                or proxies
                or cert
                or any(k in request.headers for k in ("Authorization", "Cookie"))
            ):
                raise AccessError("vod_credentials_or_proxy_denied")
            if request.body and len(request.body) > 65536:
                raise AccessError("vod_request_limit")
            request.headers["Host"] = https_parts(request.url).hostname
            request.headers["Accept-Encoding"] = "identity"
            try:
                response = super().send(
                    request, stream=True, timeout=(5, 12), verify=True, cert=None, proxies={}
                )
                if response.status_code in (401, 403):
                    response.close()
                    raise AccessError("vod_access_denied")
                if response.status_code == 404:
                    response.close()
                    raise AccessError("vod_unavailable")
                if response.status_code in (500, 502, 503, 504):
                    response.close()
                    raise AccessError("vod_network_unavailable")
                if response.status_code == 429:
                    response.close()
                    raise AccessError("vod_rate_limited")
                if response.status_code != 200:
                    response.close()
                    raise AccessError("vod_response_denied")
                length = response.headers.get("Content-Length")
                if length and (not length.isdecimal() or int(length) > maximum):
                    response.close()
                    raise AccessError("vod_response_limit")
                response.raw = BoundedBody(response.raw, policy, maximum)
                return response
            except AccessError:
                raise
            except Exception:
                raise AccessError("vod_network_unavailable") from None

    return Adapter()


@dataclass(frozen=True)
class RemoteSegment:
    index: int
    start: float
    end: float
    group: int
    url: str = field(repr=False)


@dataclass(frozen=True)
class RemoteArchive:
    vod_id: str
    duration: float
    quality: str
    fingerprint: str
    segments: tuple[RemoteSegment, ...]
    playlist_url: str = field(repr=False)

    def window(self, start: float, end: float) -> tuple[RemoteSegment, ...]:
        if not 0 <= start < end <= self.duration or end - start > 60:
            raise AccessError("vod_window_invalid")
        rows = tuple(s for s in self.segments if s.start < end and s.end > start)
        if not rows or len(rows) > 64 or len({s.group for s in rows}) != 1:
            raise AccessError("vod_window_discontinuity")
        return rows


def archive_playlist(identifier: str, url: str, text: str, policy: RequestPolicy, quality: str):
    from streamlink.stream.hls.m3u8 import parse_m3u8

    if len(text) > 2 * 1024**2:
        raise AccessError("vod_playlist_limit")
    try:
        playlist = parse_m3u8(text, base_uri=url)
        if (
            playlist.is_master
            or not playlist.is_endlist
            or playlist.iframes_only
            or playlist.media_sequence not in (0, None)
        ):
            raise AccessError("vod_incomplete_archive")
        if not 1 <= len(playlist.segments) <= 22000:
            raise AccessError("vod_playlist_limit")
        rows, elapsed, group = [], 0.0, 0
        for index, segment in enumerate(playlist.segments):
            if segment.key and segment.key.method != "NONE" or segment.map or segment.byterange:
                raise AccessError("vod_protected_or_unsupported")
            duration = float(segment.duration)
            if not math.isfinite(duration) or not 0 < duration <= 30:
                raise AccessError("vod_timeline_invalid")
            if segment.discontinuity and index:
                group += 1
            policy.allow_cdn(segment.uri, parent=url)
            rows.append(RemoteSegment(index, elapsed, elapsed + duration, group, segment.uri))
            elapsed += duration
        if elapsed > 12 * 3600:
            raise AccessError("invalid_media_duration")
        identity = [
            (
                s.index,
                round(s.start, 6),
                round(s.end, 6),
                s.group,
                urlsplit(s.url)._replace(query="").geturl(),
            )
            for s in rows
        ]
        fingerprint = hashlib.sha256(
            json.dumps([identifier, quality, identity]).encode()
        ).hexdigest()
        return RemoteArchive(identifier, elapsed, quality, fingerprint, tuple(rows), url)
    except AccessError:
        raise
    except Exception:
        raise AccessError("vod_playlist_invalid") from None


class TwitchAccess:
    """Public playback only. Every destination comes from the canonical provider manifest."""

    def __init__(self, identifier: str, *, max_requests=128, max_bytes=512 * 1024**2):
        try:
            version = importlib.metadata.version("streamlink")
        except importlib.metadata.PackageNotFoundError:
            raise AccessError("vod_dependencies_missing") from None
        if version != "8.6.3":
            raise AccessError("vod_streamlink_version")
        from streamlink import Streamlink

        self.policy = RequestPolicy(identifier, max_requests=max_requests, max_bytes=max_bytes)
        self.session = Streamlink({"http-timeout": 12}, plugins_builtin=False)
        self.session.http.trust_env = False
        for adapter in self.session.http.adapters.values():
            adapter.close()
        adapter = pinned_adapter(self.policy)
        self.session.http.mount("https://", adapter)
        self.session.http.mount("http://", adapter)

    def discover(self) -> RemoteArchive:
        from streamlink.plugins.twitch import TwitchAPI, UsherService
        from streamlink.stream.hls.m3u8 import parse_m3u8

        identifier = self.policy.identifier
        self.policy.allowed.clear()
        api = TwitchAPI(self.session)
        response, signature, token = api.access_token(False, identifier)
        if response != "token" or not signature or not token:
            raise AccessError("vod_access_denied")
        try:
            claims = json.loads(token)
            if str(claims.get("vod_id")) != identifier:
                raise AccessError("vod_identity_mismatch")
            if claims.get("authorization", {}).get("forbidden") or claims.get("chansub", {}).get(
                "restricted_bitrates"
            ):
                raise AccessError("vod_access_denied")
        except AccessError:
            raise
        except Exception:
            raise AccessError("vod_access_denied") from None
        master_url = UsherService(self.session).video(identifier, nauthsig=signature, nauth=token)
        with self.session.http.get(master_url) as result:
            master = parse_m3u8(result.content.decode("utf-8"), base_uri=master_url)
        choices = [
            p
            for p in master.playlists
            if not p.is_iframe
            and p.stream_info.resolution
            and 0 < p.stream_info.resolution.height <= 720
            and not any(m.type == "AUDIO" and m.uri for m in p.media)
        ]
        if not master.is_master or not choices or len(master.playlists) > 30:
            raise AccessError("vod_quality_unavailable")
        selected = max(
            choices,
            key=lambda p: (p.stream_info.resolution.height, -(p.stream_info.framerate or 30)),
        )
        quality = selected.get_name_pixels() or "video"
        self.policy.allow_cdn(selected.uri, maximum=2 * 1024**2)
        with self.session.http.get(selected.uri) as result:
            return archive_playlist(identifier, selected.uri, result.text, self.policy, quality)

    def fetch(self, segment: RemoteSegment) -> bytes:
        payload = None
        for attempt in range(3):
            try:
                with self.session.http.get(segment.url) as result:
                    payload = result.content
                break
            except AccessError as error:
                if str(error) != "vod_network_unavailable" or attempt == 2:
                    raise
            except Exception:
                if attempt == 2:
                    raise AccessError("vod_network_unavailable") from None
            # Drop stale keep-alive pools before the bounded retry. A new TCP/TLS
            # connection still resolves/pins a public IP and verifies the hostname.
            for adapter in getattr(self.session.http, "adapters", {}).values():
                adapter.close()
            time.sleep((0.5, 2)[attempt])
        if payload is None:
            raise AccessError("vod_network_unavailable")
        if len(payload) < 188 or len(payload) % 188 or payload[0] != 0x47:
            raise AccessError("vod_segment_invalid")
        return payload

    def close(self):
        self.session.http.close()
