"""Loopback storage controls for local clips, separate from Twitch configuration."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from volleycuts.storage.local_clips import LocalStorageError
from volleycuts.web.folder_picker import FolderPicker

MESSAGES = {
    "local_storage_busy": "Há cortes locais em processamento ou aguardando mídia. Aguarde a fila terminar antes de mudar a pasta ou os limites. Os destinos atuais foram preservados.",
    "local_storage_invalid_directory": "Informe uma pasta local absoluta, como D:\\VolleyCuts\\Clipes. Não use a raiz da unidade, rede, atalhos, links ou nomes reservados.",
    "local_storage_unavailable": "A unidade está indisponível. Reconecte o HD e confira a letra da unidade. Nenhum clipe será redirecionado para outro disco.",
    "local_storage_volume_changed": "A unidade atual não corresponde ao HD escolhido. Reconecte o HD correto ou selecione explicitamente outra pasta quando a fila estiver vazia.",
    "local_storage_not_writable": "Não foi possível gravar nessa pasta. Confira permissões, proteção contra gravação e conexão do HD, ou escolha outra pasta.",
    "local_storage_permission_denied": "Sem permissão de gravação. Escolha uma pasta gravável pelo seu usuário do Windows.",
    "local_storage_low_space": "O HD não tem espaço livre suficiente para a reserva mínima e um novo corte. Libere espaço ou escolha outro destino; clipes existentes foram preservados.",
    "local_storage_limit_reached": "O limite de armazenamento dos clipes locais foi atingido. Aumente-o ou selecione outra pasta quando a fila terminar. Nenhum vídeo foi apagado.",
    "local_storage_buffer_overlap": "Escolha uma pasta separada do buffer circular. Os MP4s finais não podem ficar dentro da área de captura ou conter essa área.",
    "local_storage_changed": "A configuração mudou durante o envio. O corte não foi redirecionado; confira o destino e tente novamente.",
    "local_storage_unsupported": "A seleção de unidade local requer Windows.",
    "folder_picker_busy": "A janela de seleção já está aberta. Conclua ou cancele a escolha no Windows.",
    "folder_picker_unavailable": "Não foi possível concluir a seleção de pasta. Você pode digitar o caminho completo no campo; nenhuma configuração foi alterada.",
}


class StorageInput(BaseModel):
    directory: str = Field(min_length=1, max_length=1000)
    storage_limit: int = Field(default=5368709120, ge=64 * 1024**2, le=1024**4)
    min_free_bytes: int = Field(default=268435456, ge=0, le=64 * 1024**3)


def storage_router(local, picker: FolderPicker | None = None) -> APIRouter:
    router = APIRouter()
    picker = picker or FolderPicker()

    def public(value):
        return {
            **value,
            "message": MESSAGES.get(value.get("error")),
            "last_error_message": MESSAGES.get(value.get("last_error")),
        }

    def failure(error):
        category = str(error)
        return JSONResponse(
            status_code=409,
            content={
                "detail": category,
                "message": MESSAGES.get(
                    category, "Falha no armazenamento local; confira a pasta e o HD."
                ),
            },
        )

    @router.get("/api/v1/bot/storage")
    async def status():
        return public(await asyncio.to_thread(local.storage_status))

    @router.put("/api/v1/bot/storage")
    async def configure(body: StorageInput):
        try:
            return public(await local.configure_storage(**body.model_dump()))
        except LocalStorageError as error:
            return failure(error)

    @router.post("/api/v1/bot/storage/browse")
    async def browse():
        try:
            if await asyncio.to_thread(local.jobs.active):
                raise LocalStorageError("local_storage_busy")
            directory = await picker.pick()
            return {"directory": directory, "cancelled": directory is None}
        except LocalStorageError as error:
            return failure(error)

    return router
