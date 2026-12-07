"""Explicit loopback controls and review metadata for experimental score automation."""

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


class ScoreAutomationInput(BaseModel):
    enabled: bool = False
    threshold: int = Field(default=60, ge=40, le=100)
    experimental: bool = False
    duration: float | None = Field(default=None, ge=5, le=60, allow_inf_nan=False)
    clip_limit: int | None = Field(default=None, ge=1, le=10)


class MatchInput(BaseModel):
    label: str = Field(default="", max_length=80)
    identifier: str = Field(pattern=r"^[0-9a-f]{32}$")


ERROR_MESSAGES = {
    "invalid_threshold": "Escolha uma pontuação mínima entre 40 e 100.",
    "experimental_threshold_requires_explicit_enable": "Para pontuação abaixo de 60, confirme o modo experimental.",
    "capture_consent_required": "Habilite a captura com consentimento no Monitoramento antes de iniciar os cortes.",
    "buffer_must_be_at_least_60_seconds": "Aumente o buffer no Monitoramento: mínimo de 60 s ou duração do clipe mais 15 s.",
    "calibrated_score_detector_required": "Configure os dois lados do placar e habilite o detector em Reconhecimento visual.",
    "match_required": "Inicie uma partida pelo painel antes de ativar os cortes automáticos.",
    "match_already_open": "Encerre a partida atual antes de iniciar outra.",
    "match_not_found": "Partida não encontrada. Atualize o painel e tente novamente.",
    "match_settings_locked": "Duração e limite pertencem à partida atual. Encerre-a para mudar esses valores.",
    "invalid_duration": "Escolha uma duração entre 5 e 60 segundos.",
    "invalid_clip_limit": "Escolha um limite entre 1 e 10 clipes por partida.",
}


def error_response(error):
    category = str(error)
    if category not in ERROR_MESSAGES:
        category = "automation_unavailable"
    return JSONResponse(
        status_code=409,
        content={
            "detail": category,
            "message": ERROR_MESSAGES.get(
                category, "Automação indisponível. Atualize o painel e confira os serviços locais."
            ),
        },
    )


def score_automation_router(service, bot_active=lambda: False):
    router = APIRouter()

    @router.get("/api/v1/score-automation/status")
    async def status():
        return {**service.status(), "managed_by_bot": bool(bot_active())}

    @router.get("/api/v1/score-automation/config")
    async def config():
        return {"config": service.repo.config()}

    @router.get("/api/v1/score-automation/matches")
    async def matches():
        return {"matches": service.repo.matches()}

    @router.post("/api/v1/score-automation/matches")
    async def begin_match(body: MatchInput):
        try:
            return {
                "match": await service.begin_match(**body.model_dump()),
                "status": service.status(),
            }
        except ValueError as error:
            return error_response(error)

    @router.post("/api/v1/score-automation/matches/{identifier}/end")
    async def end_match(identifier: str):
        try:
            return {"match": await service.end_match(identifier), "status": service.status()}
        except ValueError as error:
            return error_response(error)

    @router.get("/api/v1/score-automation/candidates")
    async def candidates(limit: int = Query(default=100, ge=1, le=500)):
        return {"candidates": service.repo.list(limit)}

    @router.put("/api/v1/score-automation/config")
    async def configure(body: ScoreAutomationInput):
        try:
            config = await service.configure(**body.model_dump())
            return {
                "config": config,
                "status": service.status(),
            }
        except ValueError as error:
            return error_response(error)

    return router
