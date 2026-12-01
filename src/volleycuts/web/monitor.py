"""Loopback monitor API and minimal dashboard fragment."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from volleycuts.twitch.monitor import MonitorError

MONITOR_UI = """<hr><h2>Monitoramento</h2>
<label>Canal ou URL <input id="channel" maxlength="256"></label><button id="own">Usar minha conta</button><br>
<label>Perfil <input id="profile" value="just_volleyball" maxlength="64"></label>
<label><input type="checkbox" id="auto"> Monitorar automaticamente</label><button id="save">Salvar</button>
<p id="channel-info"></p><img id="channel-avatar" width="72" alt="Foto do canal" hidden>
<button id="start">Iniciar monitoramento</button><button id="stop">Parar monitoramento</button>
<p id="monitor-status"></p><p id="live"></p><h3>Histórico</h3><ul id="sessions"></ul>
<script>
const ci=document.getElementById('channel-info'),ms=document.getElementById('monitor-status'),live=document.getElementById('live');
let monitorFormLoaded=false;
async function monitorRefresh(){try{const [c,s,h]=await Promise.all(['/api/v1/monitor/config','/api/v1/monitor/status','/api/v1/monitor/sessions'].map(x=>fetch(x).then(r=>r.json())));
if(c.config && !monitorFormLoaded){document.getElementById('channel').value=c.config.login;document.getElementById('profile').value=c.config.game_profile;document.getElementById('auto').checked=Boolean(c.config.auto_monitor);monitorFormLoaded=true;}
ci.textContent=c.config ? c.config.display_name+' (@'+c.config.login+')' : 'Nenhum canal configurado.';
const av=document.getElementById('channel-avatar');av.hidden=!c.config || !c.config.profile_image_url;if(!av.hidden)av.src=c.config.profile_image_url;
ms.textContent='Monitor: '+s.state+' — EventSub: '+s.eventsub_state+(s.eventsub_error?' (indisponível; selecione Iniciar para tentar novamente)':'')+(s.error?' — '+s.error:'');
if(s.stream){const seconds=Math.max(0,Math.floor((Date.now()-Date.parse(s.stream.started_at))/1000));
live.textContent='AO VIVO: '+s.stream.title+' — '+s.stream.game_name+' — '+s.stream.viewer_count+' espectadores — '+Math.floor(seconds/60)+' min';}
else live.textContent='Transmissão: '+s.live_state;
const ul=document.getElementById('sessions');ul.replaceChildren();for(const item of h.sessions){const li=document.createElement('li');
li.textContent=item.title+' — '+item.twitch_started_at+(item.confirmed_offline_at?' — encerramento observado '+item.confirmed_offline_at:' — sem encerramento confirmado');ul.appendChild(li);}}
catch{ms.textContent='Monitor indisponível.';}}
async function action(url,method,body){const r=await fetch(url,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
const data=await r.json();if(!r.ok)throw Error(data.detail||'Operação falhou');return data;}
document.getElementById('own').onclick=async()=>{const a=await fetch('/api/v1/twitch/account').then(r=>r.json());
if(a.account)document.getElementById('channel').value=a.account.login;else ms.textContent='Conecte sua conta primeiro.';};
document.getElementById('save').onclick=async()=>{try{await action('/api/v1/monitor/config','PUT',{channel:document.getElementById('channel').value,game_profile:document.getElementById('profile').value,auto_monitor:document.getElementById('auto').checked});await monitorRefresh();}catch(e){ms.textContent=e.message;}};
document.getElementById('start').onclick=async()=>{try{await action('/api/v1/monitor/start','POST',{});await monitorRefresh();}catch(e){ms.textContent=e.message;}};
document.getElementById('stop').onclick=async()=>{try{await action('/api/v1/monitor/stop','POST',{});await monitorRefresh();}catch(e){ms.textContent=e.message;}};
monitorRefresh();setInterval(monitorRefresh,5000);
</script></html>"""


class MonitorConfigInput(BaseModel):
    channel: str = Field(min_length=1, max_length=256)
    game_profile: str = Field(default="just_volleyball", min_length=1, max_length=64)
    auto_monitor: bool = False


def monitor_router(supervisor):
    router = APIRouter()

    @router.get("/api/v1/monitor/config")
    async def config():
        return {"config": supervisor.repo.config()}

    @router.put("/api/v1/monitor/config")
    async def configure(body: MonitorConfigInput):
        try:
            return {
                "config": await supervisor.configure(
                    body.channel, body.game_profile, body.auto_monitor
                )
            }
        except MonitorError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @router.get("/api/v1/monitor/status")
    async def status():
        return supervisor.status()

    @router.post("/api/v1/monitor/start")
    async def start():
        try:
            await supervisor.start()
            return supervisor.status()
        except MonitorError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @router.post("/api/v1/monitor/stop")
    async def stop():
        await supervisor.stop()
        return supervisor.status()

    @router.get("/api/v1/monitor/sessions")
    async def sessions():
        return {"sessions": supervisor.repo.sessions()}

    @router.get("/api/v1/twitch/channel")
    async def channel():
        return {"channel": supervisor.repo.config()}

    return router
