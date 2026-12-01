"""Temporary calibration UI; no fixed real-game HUD coordinates."""

VISION_UI = """<hr><h2>Reconhecimento visual</h2>
<p>Just Volleyball aguarda calibração com imagens autorizadas. O perfil sintético valida somente testes locais.</p>
<p id="vision-dependencies">Verificando dependências...</p>
<label>Perfil <select id="vision-profile"></select></label>
<label>Frames por segundo <input id="vision-fps" type="number" min="0.5" max="6" step="0.5" value="3"></label>
<button id="vision-config-save">Salvar seleção</button><button id="vision-start">Iniciar análise</button><button id="vision-stop">Parar análise</button>
<p id="vision-status"></p><p id="vision-message"></p>
<button id="vision-preview">Obter frame recente do buffer</button>
<label>Região a selecionar <select id="vision-role"><option value="score_a">Pontuação A</option><option value="score_b">Pontuação B</option><option value="set">Set</option><option value="indicator">Indicador numérico</option></select></label>
<p>Arraste no frame para selecionar a região. Ajuste tipo, limites, máscara de cor e pré-processamento no JSON antes de testar.</p>
<canvas id="vision-canvas" width="640" height="360"></canvas>
<label>Perfil e regiões (JSON) <textarea id="vision-json" rows="12" cols="90"></textarea></label>
<button id="vision-test">Testar regiões e OCR</button><button id="vision-calibrate">Salvar calibração</button>
<div id="vision-regions"></div><h3>Eventos visuais confirmados</h3><ul id="vision-events"></ul>
<script>
const visionProfiles=new Map(),visionCanvas=document.getElementById('vision-canvas'),visionCtx=visionCanvas.getContext('2d');
let visionFrame=null,visionImage=null,visionDrag=null,visionLoaded=false;
async function visionCall(url,method='GET',body){const options={method};if(body!==undefined){options.headers={'Content-Type':'application/json'};options.body=JSON.stringify(body);}const r=await fetch(url,options),d=await r.json();if(!r.ok)throw Error(d.detail||'Visão indisponível');return d;}
function visionMessage(text){document.getElementById('vision-message').textContent=text;}
function visionSelect(){const profile=visionProfiles.get(document.getElementById('vision-profile').value);if(profile)document.getElementById('vision-json').value=JSON.stringify(profile,null,2);}
async function visionRefresh(){try{const [d,c,p,s,e]=await Promise.all(['/api/v1/vision/dependencies','/api/v1/vision/config','/api/v1/vision/profiles','/api/v1/vision/status','/api/v1/vision/events'].map(u=>visionCall(u)));
document.getElementById('vision-dependencies').textContent=Object.entries(d.dependencies).map(([name,v])=>name+': '+(v.available?(v.version||'disponível'):'ausente')).join(' | ');
for(const profile of p.profiles)visionProfiles.set(profile.id,profile);
if(!visionLoaded){const select=document.getElementById('vision-profile');select.replaceChildren();for(const profile of p.profiles){const option=document.createElement('option');option.value=profile.id;option.textContent=profile.name+' ('+profile.calibration+')';select.appendChild(option);}select.value=c.config.profile_id;document.getElementById('vision-fps').value=c.config.fps;visionSelect();visionLoaded=true;}
document.getElementById('vision-status').textContent='Estado: '+s.state+' — calibração: '+s.calibration+' — placar confirmado: '+(s.score?s.score.join(' × '):'indisponível')+' — frames: '+s.frames_processed+' — descartados: '+s.frames_discarded+' — segmentos descartados: '+s.segments_discarded+' — fila: '+s.frame_queue+' — latência de processamento: '+s.last_processing_latency_seconds.toFixed(3)+' s'+(s.error?' — '+s.error:'')+' — OCR: '+JSON.stringify(s.observations);
const list=document.getElementById('vision-events');list.replaceChildren();for(const event of e.events){const item=document.createElement('li');item.textContent=event.type+' — PTS '+event.pts.toFixed(3)+' — confiança '+event.confidence.toFixed(2)+' — '+JSON.stringify(event.evidence);list.appendChild(item);}}
catch{visionMessage('Reconhecimento visual indisponível.');}}
document.getElementById('vision-profile').onchange=visionSelect;
document.getElementById('vision-config-save').onclick=async()=>{try{await visionCall('/api/v1/vision/config','PUT',{enabled:false,profile_id:document.getElementById('vision-profile').value,fps:Number(document.getElementById('vision-fps').value),frame_queue_size:6});visionMessage('Seleção salva. Inicie a análise quando o perfil estiver configurado.');await visionRefresh();}catch(e){visionMessage(e.message);}};
for(const action of ['start','stop'])document.getElementById('vision-'+action).onclick=async()=>{try{await visionCall('/api/v1/vision/'+action,'POST',{});await visionRefresh();}catch(e){visionMessage(e.message);}};
document.getElementById('vision-preview').onclick=async()=>{try{visionFrame=await visionCall('/api/v1/vision/preview');visionImage=new Image();visionImage.onload=()=>{visionCanvas.width=visionFrame.width;visionCanvas.height=visionFrame.height;visionCtx.drawImage(visionImage,0,0);};visionImage.src=visionFrame.image;visionMessage('Frame PTS '+visionFrame.pts.toFixed(3)+'; prévia de calibração válida por 60 segundos.');}catch(e){visionMessage(e.message);}};
function visionPosition(event){const box=visionCanvas.getBoundingClientRect();return {x:Math.max(0,Math.min(visionCanvas.width,event.offsetX*visionCanvas.width/box.width)),y:Math.max(0,Math.min(visionCanvas.height,event.offsetY*visionCanvas.height/box.height))};}
visionCanvas.onmousedown=event=>{if(visionFrame)visionDrag=visionPosition(event);};
visionCanvas.onmouseup=event=>{if(!visionDrag||!visionFrame)return;const end=visionPosition(event),role=document.getElementById('vision-role').value;try{const profile=JSON.parse(document.getElementById('vision-json').value),region={id:role.replaceAll('_','-'),name:role,role,detector:'numeric',x:Math.min(end.x,visionDrag.x)/visionCanvas.width,y:Math.min(end.y,visionDrag.y)/visionCanvas.height,width:Math.abs(end.x-visionDrag.x)/visionCanvas.width,height:Math.abs(end.y-visionDrag.y)/visionCanvas.height,preprocess:{grayscale:true,contrast:1,scale:2,threshold:'otsu',denoise:false,invert:false},minimum:0,maximum:99};if(region.width<=0||region.height<=0)throw Error('Selecione uma área com largura e altura.');profile.regions=profile.regions.filter(r=>r.id!==region.id);profile.regions.push(region);document.getElementById('vision-json').value=JSON.stringify(profile,null,2);visionCtx.drawImage(visionImage,0,0);visionCtx.strokeStyle='red';visionCtx.strokeRect(region.x*visionCanvas.width,region.y*visionCanvas.height,region.width*visionCanvas.width,region.height*visionCanvas.height);}catch(e){visionMessage(e.message);}visionDrag=null;};
async function visionCalibrate(save){try{if(!visionFrame)throw Error('Obtenha primeiro um frame do buffer.');const d=await visionCall('/api/v1/vision/calibrate','POST',{frame_id:visionFrame.frame_id,profile:JSON.parse(document.getElementById('vision-json').value),save});const regions=document.getElementById('vision-regions');regions.replaceChildren();for(const result of d.observations){const row=document.createElement('section'),label=document.createElement('p');label.textContent=result.id+' — valor: '+(result.value??'incerto')+' — confiança: '+result.confidence.toFixed(2)+' — aceito: '+result.accepted;row.appendChild(label);for(const key of ['original','processed']){const image=document.createElement('img');image.src=result[key];image.alt=result.id+' — '+key;image.width=240;row.appendChild(image);}regions.appendChild(row);}visionMessage(save?'Configuração salva; reconhecimento real do jogo ainda requer avaliação.':'Teste do frame concluído.');if(save){visionLoaded=false;await visionRefresh();}}catch(e){visionMessage(e.message);}}
document.getElementById('vision-test').onclick=()=>visionCalibrate(false);document.getElementById('vision-calibrate').onclick=()=>visionCalibrate(true);
visionRefresh();setInterval(visionRefresh,3000);
</script></html>"""
