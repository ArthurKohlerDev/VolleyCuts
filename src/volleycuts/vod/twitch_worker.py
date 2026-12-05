"""Persistent, credential-free Streamlink worker; no signed URLs cross this boundary."""

import hashlib
import json
import logging
from pathlib import Path
import sys

from volleycuts.clips.winfiles import managed_directories, ManagedTemporary
from volleycuts.vod.twitch_access import AccessError, TwitchAccess


def serve():
    logging.disable(logging.CRITICAL)
    access = archive = root = None
    try:
        for raw in sys.stdin.buffer:
            if len(raw) > 65536:
                break
            try:
                request = json.loads(raw)
                operation = request["operation"]
                if operation == "open" and access is None:
                    root = Path(request["root"])
                    access = TwitchAccess(
                        request["vod_id"], max_requests=50000, max_bytes=64 * 1024**3
                    )
                    archive = access.discover()
                    groups = {}
                    for row in archive.segments:
                        bounds = groups.setdefault(row.group, [row.start, row.end])
                        bounds[1] = row.end
                    if len(groups) > 256:
                        raise AccessError("vod_discontinuity_limit")
                    result = dict(
                        vod_id=archive.vod_id,
                        duration=archive.duration,
                        quality=archive.quality,
                        fingerprint=archive.fingerprint,
                        segment_count=len(archive.segments),
                        groups=groups,
                    )
                elif operation == "refresh" and archive:
                    fresh = access.discover()
                    if fresh.fingerprint != archive.fingerprint:
                        raise AccessError("vod_identity_changed")
                    archive = fresh
                    result = {"fingerprint": archive.fingerprint}
                elif operation == "fetch" and archive:
                    if "index" in request:
                        index = request["index"]
                        if type(index) is not int or not 0 <= index < len(archive.segments):
                            raise AccessError("vod_window_invalid")
                        rows = (archive.segments[index],)
                    else:
                        rows = archive.window(request["start"], request["end"])
                    total = 0
                    metadata = []
                    with managed_directories(root):
                        slot = request.get("slot")
                        if slot is not None and (type(slot) is not int or slot not in (0, 1)):
                            raise AccessError("vod_worker_request")
                        target = (
                            root / "temp" / ("input.ts" if slot is None else f"input-{slot}.ts")
                        )
                        if target.exists() or target.is_symlink():
                            raise AccessError("vod_temporary_exists")
                        output = ManagedTemporary(root / "temp" / "fetch.part")
                        try:
                            for row in rows:
                                payload = access.fetch(row)
                                total += len(payload)
                                if total > 128 * 1024**2:
                                    raise AccessError("vod_temporary_limit")
                                output.file.write(payload)
                                metadata.append(
                                    dict(
                                        index=row.index,
                                        start=row.start,
                                        end=row.end,
                                        group=row.group,
                                        sha256=hashlib.sha256(payload).hexdigest(),
                                    )
                                )
                            output.file.flush()
                            output.publish(target)
                        finally:
                            output.close()
                    result = dict(
                        segments=metadata,
                        bytes=total,
                        requests=access.policy.requests,
                        received_bytes=access.policy.bytes,
                    )
                else:
                    raise AccessError("vod_worker_request")
                response = {"ok": True, "data": result}
            except AccessError as error:
                response = {"ok": False, "error": str(error)}
            except Exception:
                response = {"ok": False, "error": "vod_access_failed"}
            print(json.dumps(response, separators=(",", ":"), allow_nan=False), flush=True)
    finally:
        if access:
            access.close()


if __name__ == "__main__":
    serve()
