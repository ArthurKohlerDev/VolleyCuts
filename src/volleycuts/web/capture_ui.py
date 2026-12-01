"""Provisional controls for local, consent-based capture."""

CAPTURE_UI = """<hr><h2>Captura local</h2>
<p id="capture-tools">Verificando ferramentas...</p>
<label><input type="checkbox" id="capture-enabled"> Habilitar captura</label>
<label><input type="checkbox" id="capture-consent"> Confirmo que tenho autorização para capturar esta transmissão</label>
<label><input type="checkbox" id="capture-auto"> Iniciar automaticamente ao confirmar uma live</label>
<label>Qualidade preferida <select id="capture-quality"><option>720p60</option><option>720p</option><option>480p</option></select></label>
<label>Buffer máximo (segundos) <input id="capture-seconds" type="number" min="15" max="1800" value="180"></label>
<label>Limite de armazenamento (bytes) <input id="capture-bytes" type="number" min="8388608" max="8589934592" value="536870912"></label>
<label>Reserva de espaço livre (bytes) <input id="capture-reserve" type="number" min="0" max="68719476736" value="1073741824"></label>
<button id="capture-save">Salvar configuração</button>
<button id="capture-start">Iniciar captura da live</button><button id="capture-stop">Parar captura</button>
<p id="capture-status">Aguardando...</p><p id="capture-buffer">Buffer circular aguardando dados...</p><h3>Segmentos locais</h3><ul id="capture-segments"></ul>
<script>
const captureStatus=document.getElementById('capture-status');
async function captureRequest(url,method='GET',body){const options={method,headers:{}};if(body){options.headers['Content-Type']='application/json';options.body=JSON.stringify(body);}
const response=await fetch(url,options);const data=await response.json();if(!response.ok)throw Error(data.detail||'Operação falhou');return data;}
async function captureRefresh(){try{const [d,c,s,b,g]=await Promise.all(['/api/v1/capture/dependencies','/api/v1/capture/config','/api/v1/capture/status','/api/v1/capture/buffer','/api/v1/capture/segments'].map(url=>captureRequest(url)));
document.getElementById('capture-tools').textContent=['streamlink','ffmpeg','ffprobe'].map(name=>name+': '+(d.dependencies[name].available?d.dependencies[name].version:'não encontrado')).join(' | ');
if(!window.captureConfigLoaded){const v=c.config;document.getElementById('capture-enabled').checked=Boolean(v.enabled);document.getElementById('capture-consent').checked=Boolean(v.consent);document.getElementById('capture-auto').checked=Boolean(v.auto_start);document.getElementById('capture-quality').value=v.quality;document.getElementById('capture-seconds').value=v.buffer_seconds;document.getElementById('capture-bytes').value=v.max_bytes;document.getElementById('capture-reserve').value=v.min_free_bytes;window.captureConfigLoaded=true;}
captureStatus.textContent='Estado: '+s.state+(s.error?' — '+s.error:'')+' — qualidade: '+(s.quality_effective||'aguardando fonte')+' — espaço livre: '+s.free_bytes+' bytes — reconexões: '+s.reconnections;
document.getElementById('capture-buffer').textContent='Janela armazenada: '+b.duration_seconds.toFixed(1)+' s; janela contínua: '+b.continuous_seconds.toFixed(1)+' s; '+b.segments+' segmentos ('+b.reserved_segments+' reservados); mídia gerenciada: '+b.managed_bytes+' / '+b.limit_bytes+' bytes (validados: '+b.bytes+', aguardando: '+b.validation_pending_bytes+'); validação pendente: '+b.validation_pending+'; retenção: '+b.retention_state+'; removidos: '+b.removed_segments+' ('+b.removed_bytes+' bytes); lacunas: '+b.gaps_detected+', sobreposições: '+b.overlaps_detected+', resets PTS: '+b.pts_resets_detected+', mudanças de formato: '+b.format_changes_detected+'.';
const list=document.getElementById('capture-segments');list.replaceChildren();for(const segment of g.segments){const item=document.createElement('li');item.textContent=segment.observed_at+' — '+segment.duration.toFixed(2)+' s — '+segment.video_codec+'/'+segment.audio_codec+' — '+segment.size+' bytes';list.appendChild(item);}}
catch{captureStatus.textContent='Captura indisponível.';}}
document.getElementById('capture-save').onclick=async()=>{try{const body={enabled:document.getElementById('capture-enabled').checked,consent:document.getElementById('capture-consent').checked,auto_start:document.getElementById('capture-auto').checked,quality:document.getElementById('capture-quality').value,buffer_seconds:Number(document.getElementById('capture-seconds').value),max_bytes:Number(document.getElementById('capture-bytes').value),min_free_bytes:Number(document.getElementById('capture-reserve').value),directory:''};await captureRequest('/api/v1/capture/config','PUT',body);window.captureConfigLoaded=false;await captureRefresh();}catch(e){captureStatus.textContent=e.message;}};
document.getElementById('capture-start').onclick=async()=>{try{await captureRequest('/api/v1/capture/start','POST',{});await captureRefresh();}catch(e){captureStatus.textContent=e.message;}};
document.getElementById('capture-stop').onclick=async()=>{try{await captureRequest('/api/v1/capture/stop','POST',{});await captureRefresh();}catch(e){captureStatus.textContent=e.message;}};
captureRefresh();setInterval(captureRefresh,3000);
</script></html>"""
