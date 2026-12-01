"""Local clip controls; media is served only from known managed records."""

import math
import os
import re
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from volleycuts.clips.manager import ClipError
from volleycuts.clips.winfiles import ManagedRead, UnsafePathError, managed_directories


class ConfigInput(BaseModel):
    enabled: bool = False
    confirm_publication: bool = False
    duration: float = 30
    auto_download: bool = True
    directory: str = Field(default="", max_length=1000)
    storage_limit: int = Field(default=5368709120, ge=64, le=1099511627776)
    request_ttl_seconds: int = Field(default=30, ge=1, le=30)


class CreateInput(BaseModel):
    request_key: str = Field(min_length=1, max_length=128)
    duration: float | None = None
    title: str = Field(default="", max_length=140)


def public(row: dict | None) -> dict | None:
    if row is None:
        return None
    hidden = {"storage_root", "storage_limit", "request_key"}
    return {key: value for key, value in row.items() if key not in hidden}


def router_for_clips(manager):
    router = APIRouter()

    @router.get("/api/v1/clips/config")
    async def config():
        return {"config": manager.repo.config()}

    @router.put("/api/v1/clips/config")
    async def update(body: ConfigInput):
        if body.enabled and not body.confirm_publication:
            return JSONResponse(
                status_code=400,
                content={"detail": "Confirme que clipes oficiais podem ser publicados na Twitch"},
            )
        if (
            not math.isfinite(body.duration)
            or not 5 <= body.duration <= 60
            or abs(body.duration * 10 - round(body.duration * 10)) > 1e-7
        ):
            return JSONResponse(status_code=400, content={"detail": "Duração inválida"})
        try:
            root = manager.root(body.directory)
            with managed_directories(root):
                pass
            manager.repo.update_config(
                enabled=body.enabled,
                duration=body.duration,
                auto_download=body.auto_download,
                directory=body.directory,
                storage_limit=body.storage_limit,
                request_ttl_seconds=body.request_ttl_seconds,
            )
            return {"config": manager.repo.config()}
        except (ClipError, UnsafePathError, OSError):
            return JSONResponse(
                status_code=400, content={"detail": "Diretório de armazenamento inválido"}
            )

    @router.post("/api/v1/clips/create", status_code=202)
    async def create(body: CreateInput):
        try:
            return {
                "clip": public(await manager.request(body.request_key, body.duration, body.title))
            }
        except ClipError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @router.get("/api/v1/clips")
    async def list_clips():
        return {"clips": [public(row) for row in manager.repo.list()]}

    @router.get("/api/v1/clips/{clip_id}")
    async def get_clip(clip_id: str):
        row = manager.repo.get(clip_id) if re.fullmatch(r"[0-9a-f]{32}", clip_id) else None
        if not row:
            return JSONResponse(status_code=404, content={"detail": "Clipe não encontrado"})
        return {"clip": public(row)}

    @router.post("/api/v1/clips/{clip_id}/retry-download")
    async def retry(clip_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id) or not manager.repo.request_download(clip_id):
            return JSONResponse(
                status_code=409, content={"detail": "Download não pode ser solicitado"}
            )
        manager.wake.set()
        return {"clip": public(manager.repo.get(clip_id))}

    @router.post("/api/v1/clips/{clip_id}/approve")
    async def approve(clip_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id) or not manager.repo.approval(
            clip_id, "APPROVED"
        ):
            return JSONResponse(status_code=409, content={"detail": "Clipe indisponível"})
        return {"clip": public(manager.repo.get(clip_id))}

    @router.post("/api/v1/clips/{clip_id}/reject")
    async def reject(clip_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id) or not manager.repo.approval(
            clip_id, "REJECTED"
        ):
            return JSONResponse(status_code=409, content={"detail": "Clipe indisponível"})
        return {"clip": public(manager.repo.get(clip_id))}

    @router.get("/api/v1/clips/{clip_id}/media")
    async def media(clip_id: str, request: Request, download: bool = False):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id):
            return JSONResponse(status_code=404, content={"detail": "Clipe indisponível"})
        row = manager.repo.get(clip_id)
        if (
            not row
            or row["state"] != "READY"
            or row["relative_path"] != f"originals/{clip_id}.mp4"
            or not isinstance(row["file_size"], int)
        ):
            return JSONResponse(status_code=404, content={"detail": "Clipe indisponível"})
        root = Path(row["storage_root"])
        # Enter before responding so failures never expose paths or result in partial headers.
        lock = managed_directories(root)
        opened = None
        locked = False
        try:
            lock.__enter__()
            locked = True
            opened = ManagedRead(root / "originals" / (clip_id + ".mp4"))
            size = os.fstat(opened.file.fileno()).st_size
            if size != row["file_size"] or size <= 0:
                raise UnsafePathError("size mismatch")
            start, end = 0, size - 1
            raw = request.headers.get("range")
            if raw:
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", raw)
                if not match:
                    raise ValueError
                start = int(match.group(1))
                end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
                if start > end or start >= size:
                    raise ValueError
            opened.file.seek(start)
        except (UnsafePathError, OSError, ValueError):
            if opened:
                opened.close()
            if locked:
                lock.__exit__(None, None, None)
            return JSONResponse(
                status_code=416 if request.headers.get("range") else 404,
                content={"detail": "Clipe indisponível"},
            )

        async def contents():
            try:
                remaining = end - start + 1
                while remaining:
                    chunk = opened.file.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
            finally:
                opened.close()
                lock.__exit__(None, None, None)

        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
            "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{clip_id}.mp4"',
        }
        if request.headers.get("range"):
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(
            contents(),
            status_code=206 if request.headers.get("range") else 200,
            media_type="video/mp4",
            headers=headers,
        )

    return router
