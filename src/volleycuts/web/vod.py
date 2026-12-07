"""Loopback VOD controls with explicit consent and truthful remote capability."""

import asyncio
import json
import os
import sys

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import Field

from volleycuts.capture.processes import ProcessTree
from volleycuts.vision.models import InputModel
from volleycuts.vision.processes import command
from volleycuts.vod.source import AnalysisError, metadata
from volleycuts.storage.local_clips import LocalStorageError


class MetadataInput(InputModel):
    url: str = Field(max_length=200)
    consent: bool = False


class StartInput(InputModel):
    source: str = Field(min_length=1, max_length=1000)
    profile_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    limit: int = Field(default=10, ge=1, le=20, strict=True)
    duration: float = Field(default=30, ge=5, le=60)
    consent: bool = False
    repeat: bool = False


class TwitchStartInput(MetadataInput):
    profile_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    limit: int = Field(default=10, ge=1, le=20, strict=True)
    duration: float = Field(default=30, ge=5, le=60)
    repeat: bool = False


def vod_router(service, session):
    router = APIRouter(prefix="/api/v1/vod")
    picker_lock = asyncio.Lock()

    @router.get("/status")
    async def status():
        return service.status()

    @router.get("/candidates")
    async def candidates():
        job = service.status()["job"]
        return {"candidates": service.repo.candidates(job["id"]) if job else []}

    @router.post("/metadata")
    async def get_metadata(body: MetadataInput):
        try:
            return await metadata(session, body.url, body.consent)
        except AnalysisError as error:
            return JSONResponse(status_code=400, content={"detail": str(error)})

    @router.post("/start", status_code=202)
    async def start(body: StartInput):
        try:
            return await service.start(**body.model_dump())
        except AnalysisError as error:
            return JSONResponse(status_code=409, content={"detail": str(error)})
        except LocalStorageError as error:
            from volleycuts.web.local_storage import MESSAGES

            category = str(error)
            return JSONResponse(
                status_code=409,
                content={"detail": category if category in MESSAGES else "vod_start_failed"},
            )
        except Exception:
            return JSONResponse(status_code=400, content={"detail": "vod_start_failed"})

    @router.post("/twitch/start", status_code=202)
    async def start_twitch(body: TwitchStartInput):
        try:
            if service.active or service.busy():
                raise AnalysisError("live_or_vod_busy")
            details = await metadata(session, body.url, body.consent)
            options = body.model_dump(exclude={"url"})
            return await service.start_remote(details=details, **options)
        except (AnalysisError, LocalStorageError) as error:
            return JSONResponse(status_code=409, content={"detail": str(error)})
        except Exception:
            return JSONResponse(status_code=400, content={"detail": "vod_start_failed"})

    @router.post("/cancel")
    async def cancel():
        return await service.cancel()

    @router.post("/pick-file")
    async def pick_file():
        if picker_lock.locked() or os.name != "nt":
            return JSONResponse(status_code=409, content={"detail": "file_picker_unavailable"})
        async with picker_lock:
            tree = ProcessTree()
            try:
                raw = await command(
                    tree,
                    [sys.executable, "-B", "-m", "volleycuts.web.vod_picker"],
                    maximum=8192,
                    timeout=120,
                )
                return {"source": json.loads(raw)["source"]}
            except Exception:
                return JSONResponse(status_code=400, content={"detail": "file_picker_unavailable"})
            finally:
                await tree.close()

    return router
