"""Isolated operator integration run; explicit public-VOD consent, no app credentials."""

import argparse
import asyncio
import json
from pathlib import Path
import time

from volleycuts.capture.rendering import LocalClipService
from volleycuts.capture.runner import Toolchain
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.vision import VisionRepository
from volleycuts.vision.models import Profile
from volleycuts.vod.service import VodService
from volleycuts.vod.source import video_id
from volleycuts.vod.twitch_process import TwitchWorker


async def execute(args):
    if not args.consent:
        raise ValueError("authorization_required")
    root = args.output.absolute()
    if root.exists():
        raise ValueError("new_output_directory_required")
    root.mkdir(parents=True)
    db = initialize_database(root / "data")
    vision = VisionRepository(db)
    vision.initialize()
    profile = Profile.model_validate_json(args.profile.read_text(encoding="utf-8"))
    vision.save_profile(profile)
    local = LocalClipService(None, ClipRepository(db), db.parent)
    tools = Toolchain("", args.tools / "ffmpeg.exe", args.tools / "ffprobe.exe")
    service = VodService(local, vision, tools=tools)
    discovery = TwitchWorker()
    try:
        meta = await discovery.request(
            "open", vod_id=video_id(args.url), root=str(root / "discovery")
        )
    finally:
        await discovery.close()
    details = {
        "vod_id": meta["vod_id"],
        "duration": meta["duration"],
        "title": "VOD autorizada pelo operador",
    }
    started = time.monotonic()
    try:
        await service.start_remote(
            details=details, profile_id=profile.id, limit=10, duration=30, consent=True
        )
        while service.active:
            status = service.status()
            (root / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
            print(json.dumps(status), flush=True)
            await asyncio.wait({service.task}, timeout=30)
        if service.task:
            await service.task
    finally:
        await service.close()
    (root / "status.json").write_text(json.dumps(service.status(), indent=2), encoding="utf-8")
    report = {
        "mission": "09.7.1",
        "authorization": "explicit operator consent for this public VOD; OAuth/Helix not exercised",
        "job": service.status()["job"],
        "elapsed_seconds": time.monotonic() - started,
        "candidates": service.repo.candidates(service.current["id"]),
        "clips": [
            {key: value for key, value in row.items() if key not in ("storage_root", "request_key")}
            for row in service.repo.list()
        ],
    }
    (root / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "state": service.current["state"],
                "generated": service.current["generated"],
                "error": service.current["error"],
            }
        ),
        flush=True,
    )
    return service.current["state"] == "SUCCEEDED"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--consent", action="store_true")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(0 if asyncio.run(execute(args)) else 1)


if __name__ == "__main__":
    main()
