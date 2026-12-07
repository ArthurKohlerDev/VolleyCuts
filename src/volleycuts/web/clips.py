"""Local clip controls; media is served only from known managed records."""

import math
import os
import re
import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from volleycuts.clips.manager import ClipError
from volleycuts.clips.winfiles import ManagedRead, UnsafePathError, managed_directories
from volleycuts.clips.local_storage import volume_serial
from volleycuts.learning.repository import LearningError
from volleycuts.storage.local_clips import LocalStorageError
from volleycuts.storage.render_jobs import RenderJobRepository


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


class ReviewInput(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    rating: int | None = Field(default=None, ge=1, le=5, strict=True)
    categories: list[str] | None = Field(default=None, max_length=8)
    notes: str | None = Field(default=None, max_length=500)
    missed_rally_offset: float | None = Field(default=None, ge=0, le=86400)


def public(row: dict | None) -> dict | None:
    if row is None:
        return None
    hidden = {"storage_root", "storage_limit", "request_key", "vod_volume_serial"}
    return {key: value for key, value in row.items() if key not in hidden}


def router_for_clips(manager, learning=None):
    router = APIRouter()

    def with_automation(rows):
        from volleycuts.scoring.repository import AutomationRepository

        result = [public(row) for row in rows]
        if result:
            metadata = AutomationRepository(manager.repo.path).clip_metadata(
                [row["id"] for row in result]
            )
            memory = (
                learning.examples_for([row["id"] for row in result]) if learning else {}
            )
            for row in result:
                row["automation"] = metadata.get(row["id"])
                if row["automation"]:
                    value = row["automation"]
                    value["signal_confidence"] = json.loads(value.pop("confidence_json") or "null")
                    value["reasons"] = json.loads(value.pop("reasons_json"))
                if row.get("vod_metadata"):
                    value = json.loads(row.pop("vod_metadata"))
                    row["vod"] = value
                    row["automation"] = {
                        **value,
                        "match_label": "VOD Twitch"
                        if row["origin"] == "VOD_TWITCH"
                        else "VOD local autorizada",
                    }
                row["learning"] = memory.get(row["id"])
        return result

    def record(clip_id, decision, **options):
        if learning is None:
            return
        try:
            learning.record_review(clip_id, decision, **options)
        except LearningError:
            # Review memory must never turn a successful approval into a failed request.
            return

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
    async def list_clips(match_id: str | None = None):
        if match_id is not None:
            if not re.fullmatch(r"[0-9a-f]{32}", match_id):
                return JSONResponse(status_code=422, content={"detail": "Partida inválida"})
            from volleycuts.scoring.repository import AutomationRepository

            identifiers = AutomationRepository(manager.repo.path).match_clip_ids(match_id)
            rows = [row for identifier in identifiers if (row := manager.repo.get(identifier))]
        else:
            rows = manager.repo.list()
        return {"clips": with_automation(rows)}

    @router.get("/api/v1/clips/{clip_id}")
    async def get_clip(clip_id: str):
        row = manager.repo.get(clip_id) if re.fullmatch(r"[0-9a-f]{32}", clip_id) else None
        if not row:
            return JSONResponse(status_code=404, content={"detail": "Clipe não encontrado"})
        return {"clip": with_automation([row])[0]}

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
        record(clip_id, "APPROVED")
        return {"clip": with_automation([manager.repo.get(clip_id)])[0]}

    @router.post("/api/v1/clips/{clip_id}/reject")
    async def reject(clip_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id) or not manager.repo.approval(
            clip_id, "REJECTED"
        ):
            return JSONResponse(status_code=409, content={"detail": "Clipe indisponível"})
        record(clip_id, "REJECTED")
        return {"clip": with_automation([manager.repo.get(clip_id)])[0]}

    @router.post("/api/v1/clips/{clip_id}/review")
    async def review(clip_id: str, body: ReviewInput):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id):
            return JSONResponse(status_code=404, content={"detail": "Clipe indisponível"})
        if learning is None:
            return JSONResponse(
                status_code=409, content={"detail": "Memória do bot indisponível"}
            )
        if not manager.repo.approval(clip_id, body.decision):
            return JSONResponse(status_code=409, content={"detail": "Clipe indisponível"})
        try:
            learning.record_review(
                clip_id,
                body.decision,
                rating=body.rating,
                categories=body.categories,
                notes=body.notes,
                missed_rally_offset=body.missed_rally_offset,
            )
        except LearningError as error:
            return JSONResponse(
                status_code=422,
                content={"detail": error.message or "Avaliação inválida"},
            )
        return {"clip": with_automation([manager.repo.get(clip_id)])[0]}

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
        if row.get("vod_volume_serial"):
            try:
                if volume_serial(root) != row["vod_volume_serial"]:
                    raise LocalStorageError("local_storage_volume_changed")
            except LocalStorageError:
                return JSONResponse(
                    status_code=503,
                    content={"detail": "O HD deste clipe está indisponível ou foi trocado."},
                )
        if row["origin"] == "LOCAL_CAPTURE":
            job = RenderJobRepository(manager.repo.path, root).get(clip_id)
            if job and job.get("volume_serial"):
                try:
                    if volume_serial(root) != job["volume_serial"]:
                        raise LocalStorageError("local_storage_volume_changed")
                except LocalStorageError:
                    return JSONResponse(
                        status_code=503,
                        content={
                            "detail": "O HD deste clipe está indisponível ou foi trocado. Reconecte a unidade original; o vídeo e seu caminho foram preservados."
                        },
                    )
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
