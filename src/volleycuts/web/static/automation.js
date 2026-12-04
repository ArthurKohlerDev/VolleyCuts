(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const page = el('page-automaticos');
  if (!page) return;
  const states = {MATCH_CHANGED:'Nova transmissão · encerre a partida',DISABLED:'Desativada',ACTIVE:'Cortes em andamento',WAITING_FOR_CAPTURE:'Aguardando captura',WAITING_FOR_DETECTOR:'Aguardando reconhecimento',LIMIT_REACHED:'Limite da partida atingido'};
  const candidates = {GROUPING:'Agrupando',PENDING_QUEUE:'Na fila',SUBMITTING:'Enviando',QUEUED:'Processando',SUCCEEDED:'MP4 gerado',REJECTED:'Rejeitado',FAILED:'Erro',CANCELLED:'Cancelado'};
  const reasons = {duplicate_window:'Janela sobreposta a outro corte',match_limit_reached:'Limite da partida atingido',window_unavailable:'Trecho fora do buffer; confira retenção e duração',frame_extraction_failed:'Falha ao extrair frames; confira Reconhecimento visual',queue_full:'Fila ocupada; aguarde os trabalhos atuais',buffer_too_short:'Aumente o buffer no Monitoramento',render_failed:'Falha na renderização; confira a captura',render_job_missing:'Trabalho não encontrado após recuperação',post_event_timeout:'Faltou mídia posterior ao evento',insufficient_storage:'Libere espaço no diretório de cortes',window_crosses_discontinuity:'Janela atravessa uma interrupção da captura',automation_processing_failed:'Falha na automação; confira captura e reconhecimento'};
  let snapshot = null, busy = false, loading = false, dirty = false, fresh = false, matchKey = null, connectionFailed = false;
  const form = el('auto-settings');
  const text = (id,value) => { el(id).textContent = String(value); };
  function message(value='',error=false) { const node=el(error?'auto-alert':'auto-message');node.textContent=value;node.hidden=!value; }
  async function api(path,method='GET',body) {
    const response=await fetch('/api/v1/score-automation/'+path,{method,headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
    let data={};try{data=await response.json();}catch{}
    if(!response.ok)throw Error(data.message||'Não foi possível concluir. Confira os campos e a conexão com o aplicativo.');
    return data;
  }
  function body(enabled) { return {enabled,threshold:Number(el('auto-threshold').value),experimental:el('auto-experimental').checked,duration:Number(el('auto-duration').value),clip_limit:Number(el('auto-limit').value)}; }
  function warning() { el('auto-experimental-warning').hidden=!(Number(el('auto-threshold').value)<60||el('auto-experimental').checked); }
  function controls() {
    const open=snapshot?.match?.state==='OPEN';
    const managed=Boolean(snapshot?.managed_by_bot);
    el('auto-begin').disabled=busy||!fresh||open||managed;
    el('auto-end').disabled=busy||!fresh||!open||managed;
    el('auto-start').disabled=busy||!fresh||!open||Boolean(snapshot?.enabled)||managed;
    el('auto-stop').disabled=busy||managed;
    el('auto-save').disabled=busy||!fresh||managed;
    el('auto-duration').disabled=busy||open;
    el('auto-limit').disabled=busy||open;
    el('auto-library').disabled=!snapshot?.match;
  }
  function library(matchId,clipId=null) { window.dispatchEvent(new CustomEvent('volleycuts:open-automation',{detail:{matchId,clipId}})); }
  function render(status) {
    snapshot=status;fresh=true;
    const match=status.match,open=match?.state==='OPEN',count=status.counters;
    text('auto-scope-kind',match?.scope_kind==='LIVE_WINDOW'?'INTERVALO PROVISÓRIO POR TEMPO':'PARTIDA MANUAL');
    el('auto-library').textContent=match?.scope_kind==='LIVE_WINDOW'?'Ver intervalo na Biblioteca':'Ver partida na Biblioteca';
    if(matchKey&&match?.id===matchKey)matchKey=null;
    const timed=match?.scope_kind==='LIVE_WINDOW';text('auto-quota-copy',timed?'Cota deste intervalo provisório; renova durante a live.':'O limite acompanha a partida, mesmo após reiniciar.');
    const badge=el('auto-state');badge.textContent=timed&&status.state==='LIMIT_REACHED'?'Limite do intervalo atingido':states[status.state]||'Estado indisponível';badge.dataset.tone=status.error?'error':status.state==='ACTIVE'?'ok':'idle';
    if(!dirty&&!busy){el('auto-threshold').value=status.threshold;el('auto-experimental').checked=status.experimental;el('auto-duration').value=status.duration_seconds;el('auto-limit').value=status.clip_limit;warning();}
    text('auto-match-title',match?(match.label+(open?' · em andamento':' · encerrada')):'Nenhuma partida iniciada');
    text('auto-match-copy',timed?'Intervalo provisório de volume do bot, sem detecção automática de partidas.':open?'Encerre a partida ao terminar o jogo. Parar os cortes não cria outra partida.':'Inicie uma nova partida quando estiver pronto para jogar.');
    text('auto-quota',count.reserved+' / '+(match?.clip_limit||status.clip_limit)+' envios');
    el('auto-progress').max=match?.clip_limit||status.clip_limit;el('auto-progress').value=count.reserved;
    for(const key of ['candidates','generated','rejected','errors'])text('auto-count-'+key,count[key]);
    text('auto-capture','Captura: '+(({CAPTURING:'capturando',DISABLED:'desativada',STOPPED:'parada',ERROR:'com erro'})[status.capture_state]||'aguardando'));
    text('auto-vision','Reconhecimento: '+(({ANALYZING:'analisando',WAITING_MEDIA:'aguardando mídia',DISABLED:'desativado',DEGRADED:'degradado',ERROR:'com erro'})[status.vision_state]||'aguardando'));
    text('auto-guidance',status.state==='MATCH_CHANGED'?'A transmissão mudou. Encerre esta partida e inicie outra para continuar.':status.state==='LIMIT_REACHED'?'Limite atingido. Os cortes já enviados continuam; encerre a partida ao terminar o jogo.':status.state==='WAITING_FOR_DETECTOR'?'Confira a calibração e os erros em Reconhecimento visual. A captura continua independente.':status.enabled?'Acompanhe os candidatos e revise os MP4s na Biblioteca.':open?'Pronto para ativar: confirme captura, consentimento e detector configurado.':'Inicie uma partida para habilitar os cortes.');
    if(status.vision_error)message(reasons[status.vision_error]||'Falha no reconhecimento. Confira a calibração e os erros em Reconhecimento visual.',true);
    if(status.error)message(reasons[status.error]||'Falha na automação. Confira os serviços no Monitoramento.',true);
    if(status.managed_by_bot){text('auto-match-copy','O bot controla este intervalo; ele não representa uma partida detectada.');text('auto-guidance','Use INICIAR/PARAR BOT na tela principal. Os controles avançados ficam somente para diagnóstico enquanto ele está ligado.');}
    const tbody=el('auto-candidates');tbody.replaceChildren();
    const rows=status.candidates.filter(c=>c.match_id===match?.id).slice(0,20);
    for(const row of rows){const tr=document.createElement('tr');for(const value of [(row.assessment_version==='highlights-1'?'Destaque ':'Técnica ')+(row.score??'—'),candidates[row.state]||'Aguardando',reasons[row.error_category]||(row.error_category?'Falha no processamento; confira Monitoramento':row.state==='REJECTED'?(row.reasons?.join(' ')||'Abaixo da pontuação mínima'):'—')]){const td=document.createElement('td');td.textContent=value;tr.appendChild(td);}const td=document.createElement('td');if(row.job_id){const button=document.createElement('button');button.type='button';button.className='auto-secondary';button.textContent='Ver na Biblioteca';button.onclick=()=>library(row.match_id,row.job_id);td.appendChild(button);}else td.textContent='—';tr.appendChild(td);tbody.appendChild(tr);}
    if(!rows.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=4;td.textContent=timed?'Nenhum candidato neste intervalo.':'Nenhum candidato nesta partida.';tr.appendChild(td);tbody.appendChild(tr);}
    controls();
  }
  async function refresh(force=false) {
    if(loading||(!force&&page.hidden))return;loading=true;
    try{const [status,history]=await Promise.all([api('status'),api('matches')]);if(connectionFailed){message('',true);connectionFailed=false;}render(status);const list=el('auto-matches');list.replaceChildren();for(const match of history.matches){const li=document.createElement('li'),span=document.createElement('span'),button=document.createElement('button');span.textContent=match.label+' · '+(match.state==='OPEN'?'em andamento':'encerrada');button.type='button';button.className='auto-secondary';button.textContent='Abrir Biblioteca';button.onclick=()=>library(match.id);li.append(span,button);list.appendChild(li);}}
    catch{fresh=false;connectionFailed=true;text('auto-state','Sem conexão · estado não confirmado');message('Não foi possível atualizar. Confira se o VolleyCuts está aberto. Nenhuma ação foi repetida automaticamente.',true);controls();}
    finally{loading=false;}
  }
  async function action(callback,success){if(busy)return;busy=true;controls();message();message('',true);try{await callback();dirty=false;message(success);}catch(error){message(error.message,true);}finally{busy=false;await refresh(true);controls();}}
  form.addEventListener('input',()=>{dirty=true;warning();});
  form.addEventListener('submit',event=>{event.preventDefault();if(form.reportValidity())action(()=>api('config','PUT',body(Boolean(snapshot?.enabled))),'Preferências salvas.');});
  el('auto-begin').onclick=()=>{if(!form.reportValidity())return;matchKey=matchKey||crypto.randomUUID().replaceAll('-','');action(async()=>{await api('config','PUT',body(false));await api('matches','POST',{identifier:matchKey,label:el('auto-label').value});matchKey=null;el('auto-label').value='';},'Partida iniciada. Ative os cortes quando estiver pronto.');};
  el('auto-end').onclick=()=>action(()=>api('matches/'+encodeURIComponent(snapshot.match.id)+'/end','POST',{}),'Partida encerrada. Os cortes já enviados continuam disponíveis.');
  el('auto-start').onclick=()=>{if(form.reportValidity())action(()=>api('config','PUT',body(true)),'Cortes automáticos ativados explicitamente.');};
  el('auto-stop').onclick=()=>action(()=>api('config','PUT',{enabled:false,threshold:snapshot?.threshold??60,experimental:snapshot?.experimental??false}),'Novas seleções interrompidas. Os trabalhos já enviados continuam.');
  el('auto-library').onclick=()=>library(snapshot.match.id);
  window.addEventListener('hashchange',()=>{if(!page.hidden)refresh(true);});
  controls();window.scheduleRefresh(refresh,2000);
})();
