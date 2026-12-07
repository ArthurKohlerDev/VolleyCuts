"""Loopback-only authentication routes and minimal local UI."""

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pathlib import Path
from pydantic import BaseModel, Field

from volleycuts.twitch.session import AuthError, AuthSession

PAGE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>VolleyCuts — Twitch</title>
<h1>Conectar Twitch</h1><p>Informe o Client ID de um aplicativo Twitch público.</p>
<label>Client ID <input id="client" maxlength="128" autocomplete="off"></label>
<button id="connect">Conectar com a Twitch</button><button id="disconnect">Desconectar</button>
<p id="status">Consultando...</p><img id="avatar" alt="Foto da conta" width="96" hidden>
<script>
const status=document.getElementById('status'), avatar=document.getElementById('avatar');
async function refresh(){const r=await fetch('/api/v1/twitch/auth/status'); const d=await r.json();
const labels={disconnected:'Desconectado.',authorizing:'Aguardando autorização na Twitch.',authorization_denied:'Autorização negada ou cancelada.',reauthorization_required:'Sessão inválida. Conecte novamente.',unavailable:'Twitch indisponível. Tente mais tarde.',unavailable_reconnect:'Não foi possível renovar com segurança. Conecte novamente.',storage_error:'Armazenamento seguro indisponível.',rate_limited:'Limite de requisições atingido. Tentaremos novamente.',forbidden:'Autorização insuficiente.',request_invalid:'A Twitch rejeitou a requisição. Desconecte e revise a configuração.'};
status.textContent=d.account ? `Conectado: ${d.account.display_name} (@${d.account.login})` : (labels[d.state] || 'Estado indisponível.');
avatar.hidden=true;}
document.getElementById('connect').onclick=async()=>{try{const r=await fetch('/api/v1/twitch/auth/connect',
{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({client_id:document.getElementById('client').value})});
const d=await r.json(); if(!r.ok){status.textContent=d.detail;return;} location.assign(d.authorization_url);}catch{status.textContent='Não foi possível iniciar a autorização.';}};
document.getElementById('disconnect').onclick=async()=>{try{const r=await fetch('/api/v1/twitch/auth/disconnect',
{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});const d=await r.json();
if(!r.ok){status.textContent=d.detail;return;} await refresh(); if(!d.revoked) status.textContent='Desconectado localmente; revogação remota não confirmada.';
}catch{status.textContent='Não foi possível desconectar.';}}; refresh();</script></html>"""


class ConnectInput(BaseModel):
    client_id: str = Field(min_length=1, max_length=128)


def router_for(session: AuthSession, port: int, on_disconnect=None) -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def page():
        from volleycuts.web.monitor import MONITOR_UI
        from volleycuts.web.clips_ui import CLIPS_UI
        from volleycuts.web.capture_ui import CAPTURE_UI
        from volleycuts.web.vision_ui import VISION_UI

        from volleycuts.web.layout import render_layout

        return HTMLResponse(
            render_layout(PAGE, MONITOR_UI, CLIPS_UI, CAPTURE_UI, VISION_UI),
            headers={
                "Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self'; connect-src 'self'; img-src 'self' data:; media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            },
        )

    @router.get("/static/{asset}", include_in_schema=False)
    async def static_asset(asset: str):
        assets = {
            "ui.css",
            "ui.js",
            "volleycuts-icon.png",
            "operations.css",
            "operations.js",
            "coordinator.js",
            "clips.css",
            "automation.css",
            "automation.js",
            "bot.css",
            "bot.js",
            "storage.js",
            "vod.js",
            "clips.js",
            "learning.css",
            "learning.js",
        }
        if asset not in assets:
            from fastapi import HTTPException

            raise HTTPException(status_code=404)
        return FileResponse(Path(__file__).parent / "static" / asset)

    @router.get("/api/v1/twitch/auth/status")
    async def status():
        return session.status()

    @router.get("/api/v1/twitch/account")
    async def account():
        return session.status()

    @router.post("/api/v1/twitch/auth/connect")
    async def connect(body: ConnectInput):
        try:
            return {"authorization_url": await session.connect(body.client_id)}
        except AuthError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @router.post("/api/v1/twitch/auth/clips")
    async def authorize_clips():
        try:
            return {"authorization_url": await session.authorize_clips()}
        except AuthError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @router.get("/api/v1/twitch/auth/callback", include_in_schema=False)
    async def callback(request: Request):
        # Do not reflect provider-controlled query strings or error descriptions.
        params = request.query_params
        try:
            if (
                any(len(params.getlist(key)) != 1 for key in ("state",))
                or len(params.getlist("code")) > 1
                or len(params.getlist("error")) > 1
            ):
                raise AuthError("Autorização inválida")
            await session.callback(params.get("state", ""), params.get("code"), params.get("error"))
        except AuthError:
            pass
        return RedirectResponse(
            url=f"http://127.0.0.1:{port}/",
            status_code=303,
            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"},
        )

    @router.post("/api/v1/twitch/auth/disconnect")
    async def disconnect():
        try:
            if on_disconnect is not None:
                await on_disconnect()
            return {"revoked": await session.disconnect()}
        except AuthError as exc:
            return JSONResponse(status_code=503, content={"detail": str(exc)})

    return router
