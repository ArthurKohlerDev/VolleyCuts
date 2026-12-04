(() => {
  'use strict';
  const get=id=>document.getElementById(id),page=get('page-bot');if(!page)return;
  let busy=false,loaded=false,dirty=false,consentEdited=false;
  const labels={STOPPED:'Desligado',WAITING_LIVE:'Aguardando a live',STARTING:'Preparando o bot',RUNNING:'Processando a live',RECOVERING:'Recuperando'};
  const text=(id,value)=>{get(id).textContent=String(value);};
  async function api(path,method='GET',body){const response=await fetch('/api/v1/bot/'+path,{method,headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});let data={};try{data=await response.json();}catch{}if(!response.ok)throw Error(data.message||'Não foi possível concluir. Confira os campos e o aplicativo local.');return data;}
  function controls(){get('bot-start').disabled=busy||!loaded;get('bot-stop').disabled=busy;}
  function render(status){loaded=true;text('bot-state',status.blocked?'Com erro · ação necessária':labels[status.state]||'Estado indisponível');get('bot-state').dataset.tone=status.blocked?'error':status.state==='RUNNING'?'ok':'idle';get('bot-start').disabled=busy||status.requested;get('bot-stop').disabled=busy;
    text('bot-live',({LIVE:'Online',OFFLINE:'Offline',UNKNOWN:'Aguardando'})[status.live_state]||'Indisponível');text('bot-generated',status.totals.generated);text('bot-pending',status.totals.pending);
    text('bot-failure','Última falha: '+(status.failure_message||'nenhuma.'));text('bot-count-scope',status.requested?'nesta live':'última live registrada');
    text('bot-policy','Até '+status.window_limit+' envios a cada '+status.window_seconds/60+' minutos · política provisória por tempo, não por partida.');
    text('bot-guidance',status.blocked?'Tentativas automáticas esgotadas. Confira o diagnóstico avançado; depois pare e inicie o bot. A captura não é encerrada por falha do OCR.':status.state==='WAITING_LIVE'?'Pode jogar: o bot aguarda a transmissão ficar online.':status.state==='RUNNING'?'Bot ligado. Os próximos candidatos serão processados dentro dos limites configurados.':status.state==='RECOVERING'?'Recuperação supervisionada com backoff. Os MP4s existentes estão preservados.':status.state==='STARTING'?'Preparando captura e reconhecimento com o perfil salvo.':'Clique em INICIAR BOT para acompanhar a live.');
    if(!consentEdited)get('bot-consent').checked=status.capture_consent;
    if(!dirty){const prefs=status.preferences||{window_minutes:status.window_seconds/60,window_limit:status.window_limit};get('bot-window').value=prefs.window_minutes;get('bot-limit').value=prefs.window_limit;}
  }
  async function refresh(){if(page.hidden)return;try{render(await api('status'));}catch{loaded=false;text('bot-state','Sem conexão · estado não confirmado');get('bot-start').disabled=true;get('bot-stop').disabled=busy;}}
  async function act(callback,success){if(busy)return;busy=true;controls();text('bot-feedback','');try{const result=await callback();if(result.state)render(result);text('bot-feedback',result.blocked?(result.failure_message||'Ação incompleta; confira a última falha e tente PARAR BOT novamente.'):success);}catch(error){text('bot-feedback',error.message);}finally{busy=false;await refresh();}}
  get('bot-start').onclick=()=>act(()=>api('start','POST',{confirm_capture:get('bot-consent').checked}),'Bot ligado. Não é necessário iniciar módulos separadamente.');
  get('bot-stop').onclick=()=>act(()=>api('stop','POST',{}),'Bot desligado. Os clipes existentes foram preservados.');
  get('bot-consent').addEventListener('change',()=>{consentEdited=true;});
  get('bot-preferences').addEventListener('input',()=>{dirty=true;});
  get('bot-preferences').addEventListener('submit',event=>{event.preventDefault();if(!get('bot-preferences').reportValidity())return;act(async()=>{const result=await api('preferences','PUT',{window_minutes:Number(get('bot-window').value),window_limit:Number(get('bot-limit').value)});dirty=false;render(result.status);return result.status;},'Preferências salvas para a próxima live. A transmissão atual mantém sua cota.');});
  window.addEventListener('hashchange',refresh);controls();window.scheduleRefresh(refresh,2000);
})();
