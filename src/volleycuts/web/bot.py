from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from volleycuts.core.bot import BotCoordinator, BotError
from volleycuts.vision.models import HighlightConfig


MESSAGES = {
    "stop_incomplete": "A seleção foi desligada, mas um módulo não encerrou normalmente. Confira o diagnóstico e clique em PARAR BOT novamente. Os clipes foram preservados.",
    "clip_processing_failed": "Um corte falhou. Confira o motivo na Biblioteca e os limites de armazenamento na área avançada. O bot continua recebendo a live.",
    "buffer_unavailable": "O buffer não acumulou mídia contínua suficiente. Confira lacunas, limite de bytes e duração dos clipes na área avançada; a captura foi preservada.",
    "auth_required": "Conecte sua conta Twitch em Configurações para iniciar o bot.",
    "channel_required": "Escolha o canal da sua live em Monitoramento, na área avançada.",
    "capture_consent_required": "Confirme a autorização de captura local antes de iniciar o bot.",
    "profile_uncalibrated": "Calibre e salve os dois lados do placar em Reconhecimento visual antes do primeiro uso.",
    "experimental_consent_required": "Pontuação abaixo de 60 exige confirmar o modo experimental em Clipes automáticos.",
    "buffer_too_short": "Aumente o buffer: pelo menos 60 segundos ou duração do clipe mais 15 segundos.",
    "monitor_unavailable": "O monitoramento está indisponível. Confira Twitch e conexão na área avançada.",
    "capture_unavailable": "Não foi possível receber a live. Confira ferramentas, espaço livre e erros no Monitoramento.",
    "capture_in_use": "A captura atual pertence a outra transmissão. Confira o canal na área avançada; ela foi preservada.",
    "detector_unavailable": "Falha na análise visual. A captura foi preservada; se as tentativas se esgotarem, confira Reconhecimento visual e pare/inicie o bot.",
    "selection_unavailable": "Não foi possível ativar os cortes. Confira buffer, perfil salvo e modo experimental na área avançada.",
    "bot_internal_error": "O bot pausou novas seleções após uma falha. Confira os diagnósticos avançados e pare/inicie o bot.",
}


class StartInput(BaseModel):
    confirm_capture: bool = False


class PreferencesInput(BaseModel):
    window_minutes: int = Field(default=30, ge=5, le=120)
    window_limit: int = Field(default=10, ge=1, le=10)


def bot_router(service: BotCoordinator) -> APIRouter:
    router = APIRouter()

    def status():
        value = service.status()
        value["failure_message"] = MESSAGES.get(
            value["last_failure"],
            "Falha operacional. Confira a área avançada." if value["last_failure"] else None,
        )
        return value

    @router.get("/api/v1/bot/status")
    async def read_status():
        return status()

    @router.get("/api/v1/bot/analysis")
    async def analysis():
        return {"config": service.vision.repo.config().highlights.model_dump()}

    @router.put("/api/v1/bot/analysis")
    async def configure_analysis(body: HighlightConfig):
        await service.vision.update_highlights(body)
        return {"config": body.model_dump()}

    @router.post("/api/v1/bot/start")
    async def start(body: StartInput):
        try:
            await service.start(**body.model_dump())
            return status()
        except BotError as error:
            category = str(error)
            return JSONResponse(
                status_code=409,
                content={
                    "detail": category if category in MESSAGES else "bot_internal_error",
                    "message": MESSAGES.get(category, MESSAGES["bot_internal_error"]),
                },
            )

    @router.post("/api/v1/bot/stop")
    async def stop():
        await service.stop()
        return status()

    @router.put("/api/v1/bot/preferences")
    async def preferences(body: PreferencesInput):
        service.repo.preferences(body.window_minutes * 60, body.window_limit)
        return {
            "config": {"window_minutes": body.window_minutes, "window_limit": body.window_limit},
            "status": status(),
        }

    return router
