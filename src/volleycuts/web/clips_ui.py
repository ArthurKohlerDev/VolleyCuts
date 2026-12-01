"""Temporary manual clip controls."""

CLIPS_UI = """<hr><h2>Clipes oficiais</h2>
<p>A criação oficial pode publicar o clipe na Twitch. Ative-a somente se desejar isso.</p>
<button id="clip-permissions">Autorizar permissões de clipes</button><p id="clip-scopes"></p>
<label><input type="checkbox" id="clip-enabled"> Ativar criação oficial</label>
<label><input type="checkbox" id="clip-confirm"> Confirmo que o clipe pode ser publicado na Twitch</label><br>
<label>Duração (5–60 s) <input type="number" id="clip-duration" min="5" max="60" step="0.1" value="30"></label>
<label><input type="checkbox" id="clip-auto" checked> Baixar automaticamente</label><br>
<label>Diretório absoluto (vazio = padrão) <input id="clip-dir" maxlength="1000"></label>
<label>Prazo máximo da solicitação (1–30 s) <input type="number" id="clip-ttl" min="1" max="30" value="30"></label><br>
<label>Limite em bytes <input type="number" id="clip-limit" min="64" value="5368709120"></label>
<button id="clip-save">Salvar configuração</button><br>
<label>Título opcional <input id="clip-title" maxlength="140"></label><button id="clip-create">Gerar corte agora</button>
<p id="clip-status"></p><h3>Biblioteca de clipes</h3><div id="clip-list"></div>
<script>
const clipStatus=document.getElementById('clip-status'),clipList=document.getElementById('clip-list');
let clipConfigLoaded=false;
async function clipCall(url,method,body){const response=await fetch(url,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
const data=await response.json();if(!response.ok){const e=Error(data.detail||'Operação indisponível');e.status=response.status;throw e;}return data;}
async function clipsRefresh(){try{const [cfg,library,auth,monitor]=await Promise.all(['/api/v1/clips/config','/api/v1/clips','/api/v1/twitch/auth/status','/api/v1/monitor/status'].map(x=>fetch(x).then(r=>r.json())));
const c=cfg.config;if(!clipConfigLoaded){document.getElementById('clip-enabled').checked=Boolean(c.enabled);document.getElementById('clip-duration').value=c.duration;
document.getElementById('clip-auto').checked=Boolean(c.auto_download);document.getElementById('clip-ttl').value=c.request_ttl_seconds;document.getElementById('clip-dir').value=c.directory;document.getElementById('clip-limit').value=c.storage_limit;clipConfigLoaded=true;}
const scopes=auth.account?.scopes||[];document.getElementById('clip-scopes').textContent='Permissões: '+(scopes.join(', ')||'nenhuma');
document.getElementById('clip-create').disabled=!(c.enabled&&monitor.live_state==='LIVE'&&scopes.includes('clips:edit')&&scopes.includes('channel:manage:clips'));
function clipMessage(item){if(item.origin==='LOCAL_CAPTURE')return ({REQUESTED:'Solicitação registrada',WAITING_MEDIA:'Aguardando mídia',RESERVED:'Aguardando processamento',RENDERING:'Renderizando corte',VALIDATING:'Validando arquivo',READY:'MP4 local pronto',FAILED:'Falha no corte local',CANCELLED:'Corte cancelado'})[item.state]||'Estado indisponível';if(item.error_category==='request_expired')return 'Solicitação expirada antes da criação';if(item.state==='UNKNOWN_OUTCOME')return 'Resultado de criação desconhecido';if(item.state==='DOWNLOADING')return 'Clipe criado na Twitch — download em andamento';if(item.state==='READY')return 'Clipe criado na Twitch — download concluído';if(item.state==='FAILED'&&item.twitch_id)return item.metadata_ready?'Clipe criado na Twitch — falha no download':'Clipe criado na Twitch — falha ao consultar processamento';if(item.state==='WAITING_TWITCH'&&item.metadata_ready&&!item.download_requested)return 'Clipe criado na Twitch — aguardando download manual';if(item.state==='WAITING_TWITCH'&&item.twitch_id)return 'Clipe criado na Twitch — processando';return item.state;}
clipList.replaceChildren();for(const item of library.clips){const block=document.createElement('section'),text=document.createElement('p');
text.textContent=(item.origin==='LOCAL_CAPTURE'?'Corte local':'Clipe oficial Twitch')+' — '+(item.title||'Sem título')+' — '+(item.actual_duration??item.requested_duration)+' s — '+clipMessage(item)+' — '+item.approval+(item.error_category?' — '+item.error_category:'');block.appendChild(text);
if(item.state==='READY'){const video=document.createElement('video');video.controls=true;video.width=320;video.src='/api/v1/clips/'+item.id+'/media';block.appendChild(video);
const download=document.createElement('a');download.href='/api/v1/clips/'+item.id+'/media?download=true';download.textContent='Baixar MP4';download.download=item.id+'.mp4';block.appendChild(download);
for(const pair of [['approve','Aprovar'],['reject','Rejeitar']]){const b=document.createElement('button');b.textContent=pair[1];b.onclick=async()=>{await clipCall('/api/v1/clips/'+item.id+'/'+pair[0],'POST',{});await clipsRefresh();};block.appendChild(b);}}
if(item.twitch_id && (item.state==='FAILED'||(item.state==='WAITING_TWITCH'&&item.metadata_ready&&!item.download_requested))){const retry=document.createElement('button');retry.textContent='Tentar download novamente';retry.onclick=async()=>{await clipCall('/api/v1/clips/'+item.id+'/retry-download','POST',{});await clipsRefresh();};block.appendChild(retry);}clipList.appendChild(block);}}
catch{clipStatus.textContent='Biblioteca indisponível.';}}
document.getElementById('clip-permissions').onclick=async()=>{try{const d=await clipCall('/api/v1/twitch/auth/clips','POST',{});location.assign(d.authorization_url);}catch(e){clipStatus.textContent=e.message;}};
document.getElementById('clip-save').onclick=async()=>{try{await clipCall('/api/v1/clips/config','PUT',{enabled:document.getElementById('clip-enabled').checked,confirm_publication:document.getElementById('clip-confirm').checked,duration:Number(document.getElementById('clip-duration').value),auto_download:document.getElementById('clip-auto').checked,directory:document.getElementById('clip-dir').value,storage_limit:Number(document.getElementById('clip-limit').value),request_ttl_seconds:Number(document.getElementById('clip-ttl').value)});clipStatus.textContent='Configuração salva.';await clipsRefresh();}catch(e){clipStatus.textContent=e.message;}};
document.getElementById('clip-create').onclick=async()=>{const button=document.getElementById('clip-create');button.disabled=true;let key=sessionStorage.getItem('volleycuts_clip_request');if(!key){key=crypto.randomUUID().replaceAll('-','');sessionStorage.setItem('volleycuts_clip_request',key);}
try{await clipCall('/api/v1/clips/create','POST',{request_key:key,duration:Number(document.getElementById('clip-duration').value),title:document.getElementById('clip-title').value});sessionStorage.removeItem('volleycuts_clip_request');clipStatus.textContent='Clipe enfileirado.';await clipsRefresh();}catch(e){if(e.status>=400&&e.status<500)sessionStorage.removeItem('volleycuts_clip_request');clipStatus.textContent=e.message;button.disabled=false;}};
clipsRefresh();setInterval(clipsRefresh,5000);
</script></html>"""
