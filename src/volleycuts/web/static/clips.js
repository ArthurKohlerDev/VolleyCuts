(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const page = byId('page-biblioteca');
  const itemsNode = byId('clip-items');
  const detail = byId('clip-detail');
  const video = byId('clip-video');
  const playerWrap = byId('clip-player-wrap');
  const playerMessage = byId('clip-player-message');
  const playbackButton = byId('clip-play');
  const listError = byId('clip-alert');
  const actionMessage = byId('clip-action-message');
  const sourceLabels = {VOD_LOCAL:'VOD local autorizada', VOD_TWITCH:'VOD Twitch', LOCAL_CAPTURE:'Corte local', TWITCH_OFFICIAL:'Oficial Twitch'};
  const stateLabels = {
    REQUESTED:'Na fila', WAITING_MEDIA:'Aguardando mídia', RESERVED:'Aguardando processamento',
    RENDERING:'Processando corte local', VALIDATING:'Validando MP4', CREATING:'Solicitando à Twitch',
    UNKNOWN_OUTCOME:'Resultado oficial incerto', WAITING_TWITCH:'Aguardando processamento Twitch',
    DOWNLOADING:'Baixando MP4', READY:'MP4 local disponível', FAILED:'Falha no processamento',
    CANCELLED:'Cancelado'
  };
  const reviewLabels = {PENDING_REVIEW:'Aguardando revisão', APPROVED:'Aprovado', REJECTED:'Rejeitado'};
  const learningCategories = [
    ['BOM_RALLY','Bom rally'],['PONTO_RELEVANTE','Ponto relevante'],['SEM_ACAO','Sem ação'],
    ['PLACAR_ERRADO','Placar lido errado'],['CORTE_RUIM','Corte ruim'],['OUTRO','Outro']
  ];
  const errorLabels = {local_storage_unavailable:'HD indisponível; reconecte a unidade. Nenhum redirecionamento foi feito.',local_storage_volume_changed:'A unidade foi trocada; reconecte o HD correto.',local_storage_low_space:'Espaço livre insuficiente; confira Armazenamento em Meu bot.',local_storage_limit_reached:'Limite local atingido; confira Armazenamento em Meu bot.',local_storage_not_writable:'Sem acesso de gravação; confira a pasta e as permissões.',local_storage_permission_denied:'Permissão de gravação negada; escolha uma pasta gravável.',local_storage_changed:'O destino mudou durante o envio; confira o armazenamento.',
    request_expired:'Solicitação expirou antes da criação',
    uncertain_create:'Resultado da solicitação oficial incerto; não será repetida automaticamente',
    interrupted_download:'Download interrompido', interrupted_render:'Renderização interrompida',
    twitch_timeout:'Tempo limite ao consultar a Twitch', download_failed:'Falha no download',
    storage_limit:'Limite de armazenamento atingido', invalid_media:'Arquivo de mídia inválido'
  };
  const controls = ['clip-search','clip-source','clip-state','clip-review','clip-session','clip-date-from','clip-date-to','clip-duration-min','clip-duration-max','clip-sort'];
  let clips = [], selectedId = null, currentDetailId = null, view = 'grid';
  let loaded = false, loading = false, playbackActive = false, actionBusy = false;
  let lastRenderKey = '', lastDetailKey = '', configLoaded = false, configBusy = false;
  let officialSnapshot = {config:null, scopes:[], liveState:null};

  function setText(id, value) { const node=byId(id); if(node) node.textContent=value==null?'':String(value); }
  function showActionMessage(message) { actionMessage.hidden=!message; actionMessage.textContent=message; }
  function element(tag,className,text) {
    const node=document.createElement(tag);
    if(className)node.className=className;
    if(text!==undefined)node.textContent=text;
    return node;
  }
  function formatDuration(value) {
    if(value===null||value===undefined||!Number.isFinite(Number(value)))return 'Duração indisponível';
    const seconds=Math.max(0,Math.round(Number(value)));
    return String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
  }
  function dateValue(item) { return item.twitch_created_at||item.requested_at||''; }
  function formatDate(value) {
    if(!value)return 'Data não informada';
    const parsed=new Date(value);
    return Number.isNaN(parsed.getTime())?'Data não informada':new Intl.DateTimeFormat('pt-BR',{dateStyle:'short',timeStyle:'short'}).format(parsed);
  }
  function stateLabel(item) {
    if(['LOCAL_CAPTURE','VOD_LOCAL','VOD_TWITCH'].includes(item.origin))return stateLabels[item.state]||'Estado local indisponível';
    if(item.error_category==='request_expired')return errorLabels.request_expired;
    if(item.state==='UNKNOWN_OUTCOME')return errorLabels.uncertain_create;
    if(item.state==='WAITING_TWITCH'&&item.metadata_ready&&!item.download_requested)return 'Clipe oficial pronto na Twitch; download local pendente';
    if(item.state==='FAILED'&&item.twitch_id&&item.metadata_ready)return 'Clipe oficial criado; falha no download local';
    if(item.state==='FAILED'&&item.twitch_id)return 'Clipe oficial criado; falha ao consultar processamento';
    if(item.state==='READY')return 'MP4 oficial baixado e disponível localmente';
    return stateLabels[item.state]||'Estado oficial indisponível';
  }
  function reviewLabel(item) {
    if(item.approval==='PENDING_REVIEW'&&item.state!=='READY')return item.origin==='TWITCH_OFFICIAL'?'Após download':'Após processamento';
    return reviewLabels[item.approval]||'Revisão indisponível';
  }
  function stateTone(item) {
    if(item.state==='READY')return item.approval==='REJECTED'?'rejected':item.approval==='APPROVED'?'approved':'review';
    if(item.state==='FAILED'||item.state==='CANCELLED')return 'failed';
    if(['REQUESTED','WAITING_MEDIA','RESERVED','CREATING','WAITING_TWITCH','DOWNLOADING','RENDERING','VALIDATING'].includes(item.state))return 'working';
    return '';
  }
  function searchable(item) {
    setText('clip-detail-evidence',[confidenceLabel(item),...(item.automation?.reasons||[])].filter(Boolean).join(' · '));
    const error=item.error_category?(errorLabels[item.error_category]||String(item.error_category).replaceAll('_',' ')):'';
    return [item.title,sourceLabels[item.origin],stateLabel(item),reviewLabel(item),error].filter(Boolean).join(' ').toLocaleLowerCase('pt-BR');
  }
  function duration(item) {
    const value=item.actual_duration??item.requested_duration;
    return value===null||value===undefined||!Number.isFinite(Number(value))?null:Number(value);
  }
  function filteredClips() {
    const search=byId('clip-search').value.trim().toLocaleLowerCase('pt-BR');
    const source=byId('clip-source').value,state=byId('clip-state').value,review=byId('clip-review').value;
    const session=byId('clip-session').value,from=byId('clip-date-from').value,to=byId('clip-date-to').value;
    const min=byId('clip-duration-min').value===''?null:Number(byId('clip-duration-min').value);
    const max=byId('clip-duration-max').value===''?null:Number(byId('clip-duration-max').value);
    const result=clips.filter(item=>{
      if(search&&!searchable(item).includes(search))return false;
      if(source&&item.origin!==source)return false;
      if(state&&item.state!==state)return false;
      if(review&&item.approval!==review)return false;
      if(session==='unidentified'&&item.session_id!==null&&item.session_id!==undefined)return false;
      if(session&&session!=='unidentified'&&String(item.session_id??'')!==session)return false;
      const day=dateValue(item).slice(0,10);
      if(from&&(!day||day<from))return false;
      if(to&&(!day||day>to))return false;
      const seconds=duration(item);
      if(min!==null&&(!Number.isFinite(min)||seconds===null||seconds<min))return false;
      if(max!==null&&(!Number.isFinite(max)||seconds===null||seconds>max))return false;
      return true;
    });
    const sort=byId('clip-sort').value;
    result.sort((a,b)=>{
      if(sort==='duration-asc'||sort==='duration-desc'){
        const left=duration(a),right=duration(b);
        if(left===null)return right===null?0:1;
        if(right===null)return -1;
        return (sort==='duration-asc'?1:-1)*(left-right);
      }
      const delta=(Date.parse(dateValue(a))||0)-(Date.parse(dateValue(b))||0);
      return sort==='oldest'?delta:-delta;
    });
    return result;
  }
  function addOption(select,value,label) {
    const option=element('option','',label);option.value=value;select.appendChild(option);
  }
  function refreshDynamicFilters() {
    const stateSelect=byId('clip-state'),sessionSelect=byId('clip-session');
    const stateValue=stateSelect.value,sessionValue=sessionSelect.value;
    const states=[...new Set(clips.map(item=>item.state).filter(Boolean))].sort().map(state=>[state,stateLabels[state]||state.replaceAll('_',' ')]);
    const sessions=[...new Set(clips.map(item=>item.session_id).filter(value=>value!==null&&value!==undefined).map(String))].sort((a,b)=>Number(a)-Number(b)).map(id=>[id,'Sessão '+id]);
    if(clips.some(item=>item.session_id===null||item.session_id===undefined))sessions.push(['unidentified','Sem sessão identificada']);
    if(stateValue&&!states.some(option=>option[0]===stateValue))states.push([stateValue,stateLabels[stateValue]||stateValue.replaceAll('_',' ')]);
    if(sessionValue&&!sessions.some(option=>option[0]===sessionValue))sessions.push([sessionValue,sessionValue==='unidentified'?'Sem sessão identificada':'Sessão '+sessionValue]);
    function sync(select,firstLabel,options,value) {
      const expected=[['',firstLabel],...options];
      const current=[...select.children].map(option=>[option.value,option.textContent]);
      if(JSON.stringify(current)!==JSON.stringify(expected)) {
        select.replaceChildren();
        expected.forEach(option=>addOption(select,option[0],option[1]));
      }
      select.value=value;
    }
    sync(stateSelect,'Processamento: todos',states,stateValue);
    sync(sessionSelect,'Todas',sessions,sessionValue);
  }
  function makeBadge(label,tone) { const badge=element('span','clip-badge',label);if(tone)badge.dataset.tone=tone;return badge; }
  function selectClip(id) { selectedId=id;lastDetailKey='';render(); }
  function appendSelectButton(parent,item,className) {
    const button=element('button',className,item.title||'Corte sem título');
    button.type='button';button.dataset.clipId=item.id;button.dataset.action='select';
    button.setAttribute('aria-label','Abrir detalhes: '+(item.title||'corte sem título'));
    button.addEventListener('click',()=>selectClip(item.id));parent.appendChild(button);return button;
  }
  function cardFor(item) {
    const article=element('article','clip-card');article.dataset.clipId=item.id;article.setAttribute('aria-current',String(item.id===selectedId));
    const select=element('button','clip-card-select');select.type='button';select.dataset.clipId=item.id;select.dataset.action='select';
    select.setAttribute('aria-label','Selecionar '+(item.title||'corte sem título'));
    select.addEventListener('click',()=>selectClip(item.id));
    const thumb=element('div','clip-thumb');thumb.setAttribute('aria-hidden','true');
    thumb.appendChild(element('span','clip-thumb-label','Miniatura indisponível'));
    thumb.appendChild(element('span','clip-thumb-duration',formatDuration(duration(item))));
    select.appendChild(thumb);
    const copy=element('div','clip-card-copy');
    copy.appendChild(element('span','clip-card-title',item.title||'Corte sem título'));
    const meta=element('div','clip-card-meta');meta.appendChild(element('span','',sourceLabels[item.origin]||'Origem indisponível'));meta.appendChild(element('time','',formatDate(dateValue(item))));copy.appendChild(meta);
    const labels=element('div','clip-card-labels');labels.appendChild(makeBadge(stateLabel(item),stateTone(item)));
    labels.appendChild(makeBadge(reviewLabel(item),item.approval==='APPROVED'?'approved':item.approval==='REJECTED'?'rejected':'review'));copy.appendChild(labels);
    if(item.automation){copy.appendChild(element('p','clip-card-meta',(item.automation.match_label||'Automação anterior')+' · '+assessmentLabel(item)));}
    select.appendChild(copy);article.appendChild(select);return article;
  }
  function listFor(rows) {
    const table=element('table','clip-list'),thead=element('thead'),head=element('tr');
    ['Título','Partida / pontuação','Origem','Processamento','Revisão','Duração','Data','Ações'].forEach(label=>head.appendChild(element('th','',label)));
    thead.appendChild(head);table.appendChild(thead);const body=element('tbody');
    for(const item of rows){
      const row=element('tr');row.dataset.clipId=item.id;row.setAttribute('aria-selected',String(item.id===selectedId));
      row.appendChild(element('td','',item.title||'Corte sem título'));
      row.appendChild(element('td','',item.automation?((item.automation.match_label||'Automação anterior')+' · '+(item.automation.score??'—')):'—'));
      row.appendChild(element('td','',sourceLabels[item.origin]||'Origem indisponível'));
      row.appendChild(element('td','',stateLabel(item)));row.appendChild(element('td','',reviewLabel(item)));
      row.appendChild(element('td','',duration(item)===null?'—':duration(item).toFixed(1)+' s'));
      row.appendChild(element('td','',formatDate(dateValue(item))));
      const actions=element('td');appendSelectButton(actions,item,'clip-list-select');actions.children[0].textContent='Ver detalhes';row.appendChild(actions);body.appendChild(row);
    }
    table.appendChild(body);return table;
  }
  function emptyPanel(title,message) {
    const panel=element('div','clip-empty');panel.appendChild(element('strong','',title));panel.appendChild(element('span','',message));return panel;
  }
  function stopPlayback(message='') {
    if(video){video.pause();video.removeAttribute('src');video.load();}
    playbackActive=false;if(playbackButton)playbackButton.textContent='Reproduzir MP4';
    if(playerMessage)playerMessage.textContent=message;
  }
  function mediaReady(item) { return item.state==='READY'&&Number.isInteger(item.file_size)&&item.file_size>0; }
  async function playSelected(item) {
    if(playbackActive){stopPlayback();return;}
    if(!mediaReady(item)){playerMessage.textContent='O MP4 local não está disponível para reprodução.';return;}
    playerMessage.textContent='';video.src='/api/v1/clips/'+encodeURIComponent(item.id)+'/media';
    video.load();playbackActive=true;playbackButton.textContent='Parar reprodução';
    try{await video.play();}catch{playerMessage.textContent='Não foi possível iniciar a reprodução. Use os controles do player ou tente novamente.';}
  }
  function actionButton(label,action,item,primary=false) {
    const button=element('button',primary?'clip-primary':'clip-secondary',label);button.type='button';button.disabled=actionBusy;
    button.addEventListener('click',async()=>{
      if(actionBusy)return;actionBusy=true;button.disabled=true;showActionMessage('');
      try{
        await api('/api/v1/clips/'+encodeURIComponent(item.id)+'/'+action,'POST',{});
        showActionMessage(label==='Aprovar'?'Corte aprovado.':label==='Rejeitar'?'Corte rejeitado.':'Download oficial solicitado.');
        await refreshLibrary();
      }catch(error){showActionMessage(error.message||'Ação indisponível.');}
      finally{actionBusy=false;lastDetailKey='';render();}
    });return button;
  }
  function downloadLink(item) {
    const link=element('a','','Baixar MP4');link.href='/api/v1/clips/'+encodeURIComponent(item.id)+'/media?download=true';
    link.download=item.id+'.mp4';return link;
  }
  function assessmentLabel(item){const a=item.automation;return a?(a.assessment_version==='highlights-1'?'Destaque experimental ':'Confiança técnica anterior ')+(a.score??'—'):'';}
  function confidenceLabel(item){const c=item.automation?.signal_confidence;if(!c)return '';return Object.entries(c).map(([key,value])=>({ocr:'Confiança OCR',visual:'Continuidade visual',audio:'Cobertura de áudio'})[key]+': '+(value===null?'indisponível':Math.round(value*100)+'%')).join(' · ');}
  function reviewForm(item) {
    const wrapper=element('div','clip-review-form');
    wrapper.appendChild(element('p','clip-eyebrow','AVALIAÇÃO DETALHADA · OPCIONAL'));
    wrapper.appendChild(element('p','clip-helper','A decisão de um clique acima já foi salva. Aqui você pode corrigir a nota, marcar categorias ou registrar o horário de uma jogada perdida sem criar outro exemplo.'));
    const memory=item.learning||{};
    wrapper.appendChild(element('p','clip-helper','A decisão de um clique acima já foi salva. Aqui você pode corrigir a decisão, a nota, as categorias ou registrar o horário de uma jogada perdida sem criar outro exemplo.'));
    const decisionRow=element('div','clip-review-decision');decisionRow.appendChild(element('span','clip-helper','Decisão: '));
    const decisionInputs=[];
    for(const [value,label] of [['APPROVED','Aprovado'],['REJECTED','Rejeitado']]){
      const option=element('label','clip-check');
      const input=element('input');input.type='radio';input.name='clip-decision';input.value=value;input.checked=item.approval===value;
      option.appendChild(input);option.appendChild(element('span','',label));decisionRow.appendChild(option);decisionInputs.push(input);
    }
    wrapper.appendChild(decisionRow);
    const ratingRow=element('div','clip-review-rating');ratingRow.appendChild(element('span','clip-helper','Nota: '));
    const ratingInputs=[];
    for(let value=1;value<=5;value++){
      const label=element('label','clip-star');
      const input=element('input');input.type='radio';input.name='clip-rating';input.value=String(value);input.checked=memory.rating===value;
      label.appendChild(input);label.appendChild(element('span','',value+'★'));ratingRow.appendChild(label);ratingInputs.push(input);
    }
    wrapper.appendChild(ratingRow);
    const categoryRow=element('div','clip-review-categories');categoryRow.appendChild(element('span','clip-helper','Categorias: '));
    const categoryInputs=[];
    const selected=Array.isArray(memory.categories)?memory.categories:[];
    for(const [value,label] of learningCategories){
      const option=element('label','clip-check');
      const input=element('input');input.type='checkbox';input.value=value;input.checked=selected.includes(value);
      option.appendChild(input);option.appendChild(element('span','',label));categoryRow.appendChild(option);categoryInputs.push(input);
    }
    wrapper.appendChild(categoryRow);
    const noteLabel=element('label','clip-review-field','Observação opcional');
    const notes=element('input');notes.type='text';notes.maxLength=500;notes.value=memory.notes||'';noteLabel.appendChild(notes);wrapper.appendChild(noteLabel);
    const missedLabel=element('label','clip-review-field','Jogada perdida dentro deste corte (segundos)');
    const missed=element('input');missed.type='number';missed.min='0';missed.step='0.1';missed.value=memory.missed_rally_offset==null?'':String(memory.missed_rally_offset);missedLabel.appendChild(missed);wrapper.appendChild(missedLabel);
    const save=element('button','clip-primary','Salvar avaliação');
    save.type='button';save.disabled=actionBusy;
    save.addEventListener('click',async()=>{
      if(actionBusy)return;actionBusy=true;save.disabled=true;showActionMessage('');
      const chosen=ratingInputs.find(input=>input.checked);
      const chosenDecision=decisionInputs.find(input=>input.checked);
      const body={
        decision:chosenDecision?chosenDecision.value:item.approval,
        rating:chosen?Number(chosen.value):null,
        categories:categoryInputs.filter(input=>input.checked).map(input=>input.value),
        notes:notes.value.trim()||null,
        missed_rally_offset:missed.value===''?null:Number(missed.value),
      };
      try{await api('/api/v1/clips/'+encodeURIComponent(item.id)+'/review','POST',body);showActionMessage('Avaliação detalhada salva.');await refreshLibrary();}
      catch(error){showActionMessage(error.message||'Avaliação indisponível.');}
      finally{actionBusy=false;lastDetailKey='';render();}
    });
    wrapper.appendChild(save);
    return wrapper;
  }
  function renderDetails(item) {
    if(!item){detail.hidden=true;currentDetailId=null;lastDetailKey='';return;}
    detail.hidden=false;
    if(currentDetailId!==item.id){stopPlayback();currentDetailId=item.id;lastDetailKey='';}
    const detailKey=JSON.stringify([item.id,item.title,item.origin,item.state,item.approval,item.session_id,dateValue(item),duration(item),item.error_category,item.file_size,item.metadata_ready,item.download_requested,item.automation,item.learning]);
    if(detailKey===lastDetailKey)return;
    lastDetailKey=detailKey;
    setText('clip-detail-source',(sourceLabels[item.origin]||'Origem indisponível')+(item.vod?' · início '+formatDuration(item.vod.start)+(item.vod.vod_id?' · ID '+item.vod.vod_id:''):''));
    setText('clip-detail-title',item.title||'Corte sem título');
    const session=item.session_id===null||item.session_id===undefined?'Sessão não identificada':'Sessão '+item.session_id;
    setText('clip-detail-meta',[formatDate(dateValue(item)),duration(item)===null?'Duração indisponível':Number(duration(item)).toFixed(1)+' s',session,item.automation?((item.automation.match_label||'Automação anterior')+' · '+assessmentLabel(item)):''].filter(Boolean).join(' · '));
    setText('clip-detail-evidence',[confidenceLabel(item),...(item.automation?.reasons||[])].filter(Boolean).join(' · '));
    const error=item.error_category?(errorLabels[item.error_category]||'Detalhe técnico: '+String(item.error_category).replaceAll('_',' ')):'';
    setText('clip-detail-state',error?stateLabel(item)+' · '+error:stateLabel(item));
    playerWrap.hidden=!mediaReady(item);
    if(!mediaReady(item))stopPlayback('');
    playbackButton.onclick=()=>playSelected(item);
    const actions=byId('clip-detail-actions');actions.replaceChildren();
    if(mediaReady(item))actions.appendChild(downloadLink(item));
    if(item.state==='READY'&&item.approval==='PENDING_REVIEW'){
      actions.appendChild(actionButton('Aprovar','approve',item,true));
      actions.appendChild(actionButton('Rejeitar','reject',item));
    }
    if(item.state==='READY'&&(item.approval==='APPROVED'||item.approval==='REJECTED'))actions.appendChild(reviewForm(item));
    if(item.origin==='TWITCH_OFFICIAL'&&item.twitch_id&&(item.state==='FAILED'||(item.state==='WAITING_TWITCH'&&item.metadata_ready&&!item.download_requested)))actions.appendChild(actionButton('Solicitar download local','retry-download',item));
  }
  function render() {
    if(!loaded&&!clips.length){itemsNode.replaceChildren(element('div','clip-skeleton'));return;}
    const rows=filteredClips();
    setText('clip-count',rows.length+' exibidos de '+clips.length+' registros recentes · limite da API: 200');
    setText('clip-loaded-count',clips.length);
    setText('clip-pending-count',clips.filter(item=>item.state==='READY'&&item.approval==='PENDING_REVIEW').length);
    setText('clip-approved-count',clips.filter(item=>item.state==='READY'&&item.approval==='APPROVED').length);
    setText('clip-rejected-count',clips.filter(item=>item.state==='READY'&&item.approval==='REJECTED').length);
    const renderKey=JSON.stringify([clips.length,view,selectedId,rows.map(item=>[item.id,item.title,item.origin,item.state,item.approval,dateValue(item),duration(item),item.error_category,item.session_id,item.automation])]);
    if(renderKey!==lastRenderKey){
      lastRenderKey=renderKey;itemsNode.className='clip-items '+(view==='grid'?'clip-grid':'clip-list-mode');itemsNode.replaceChildren();
      if(!clips.length&&!rows.length)itemsNode.appendChild(emptyPanel('Ainda não há cortes','Os próximos momentos registrados aparecerão aqui.'));
      else if(!rows.length)itemsNode.appendChild(emptyPanel('Nenhum corte encontrado','Ajuste os filtros ou use “Limpar filtros” para ver a biblioteca.'));
      else if(view==='grid')rows.forEach(item=>itemsNode.appendChild(cardFor(item)));
      else itemsNode.appendChild(listFor(rows));
    }
    const selected=clips.find(item=>item.id===selectedId);
    if(selected)renderDetails(selected);else renderDetails(null);
  }
  async function api(path,method='GET',body) {
    const response=await fetch(path,{method,headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
    let data={};try{data=await response.json();}catch{}
    if(!response.ok){const error=Error(data.detail||'Operação indisponível.');error.status=response.status;throw error;}
    return data;
  }
  function syncAlert(message='') { listError.hidden=!message;listError.textContent=message; }
  async function refreshLibrary(force=false) {
    if(loading||(!force&&page?.hidden))return;loading=true;syncAlert('');
    try{
      const matchId=byId('clip-match').value;
      const data=await api('/api/v1/clips'+(matchId?'?match_id='+encodeURIComponent(matchId):''));clips=Array.isArray(data.clips)?data.clips.slice(0,200):[];loaded=true;
      refreshDynamicFilters();
      if(selectedId&&!clips.some(item=>item.id===selectedId)){selectedId=null;stopPlayback();}
      render();
    }catch{
      loaded=true;syncAlert('A biblioteca está indisponível. Verifique a conexão local e tente novamente.');
      if(!clips.length){itemsNode.replaceChildren(emptyPanel('Falha ao carregar cortes','Tente atualizar novamente em alguns instantes.'));setText('clip-count','Biblioteca indisponível');for(const id of ['clip-loaded-count','clip-pending-count','clip-approved-count','clip-rejected-count'])setText(id,'—');}
    }finally{loading=false;}
  }
  async function refreshOfficialStatus() {
    if(!byId('clip-official').open)return;
    try{
      const [auth,monitor]=await Promise.all([api('/api/v1/twitch/auth/status'),api('/api/v1/monitor/status')]);
      officialSnapshot.scopes=auth.account?.scopes||[];officialSnapshot.liveState=monitor.live_state;
      if(!configLoaded){const result=await api('/api/v1/clips/config');officialSnapshot.config=result.config;fillConfig(result.config);configLoaded=true;}
      setText('clip-scopes','Permissões: '+(officialSnapshot.scopes.join(', ')||'nenhuma'));
      const allowed=Boolean(officialSnapshot.config?.enabled&&officialSnapshot.liveState==='LIVE'&&officialSnapshot.scopes.includes('clips:edit')&&officialSnapshot.scopes.includes('channel:manage:clips'));
      byId('clip-create').disabled=!allowed||actionBusy;
    }catch{setText('clip-scopes','Não foi possível confirmar as permissões e o estado do canal. A criação oficial permanece indisponível.');byId('clip-create').disabled=true;}
  }
  function fillConfig(config) {
    byId('clip-enabled').checked=Boolean(config.enabled);byId('clip-duration').value=config.duration;
    byId('clip-auto').checked=Boolean(config.auto_download);byId('clip-ttl').value=config.request_ttl_seconds;
    byId('clip-dir').value=config.directory||'';byId('clip-limit').value=config.storage_limit;
  }
  function clearFilters() {
    controls.forEach(id=>{byId(id).value=id==='clip-sort'?'newest':'';});
    lastRenderKey='';render();
  }
  byId('clip-filters').addEventListener('submit',event=>event.preventDefault());
  for(const id of controls)byId(id).addEventListener('input',()=>{lastRenderKey='';render();});
  for(const id of ['clip-source','clip-state','clip-review','clip-session','clip-sort'])byId(id).addEventListener('change',()=>{lastRenderKey='';render();});
  byId('clip-clear').addEventListener('click',()=>{clearFilters();byId('clip-match').value='';refreshLibrary(true);});
  byId('clip-view-grid').addEventListener('click',()=>setView('grid'));
  byId('clip-view-list').addEventListener('click',()=>setView('list'));
  function setView(next){view=next;byId('clip-view-grid').setAttribute('aria-pressed',String(view==='grid'));byId('clip-view-list').setAttribute('aria-pressed',String(view==='list'));lastRenderKey='';render();}
  byId('clip-detail-close').addEventListener('click',()=>{stopPlayback();selectedId=null;lastRenderKey='';render();});
  byId('clip-official').addEventListener('toggle',()=>{if(byId('clip-official').open)refreshOfficialStatus();});
  byId('clip-permissions').addEventListener('click',async()=>{try{const result=await api('/api/v1/twitch/auth/clips','POST',{});location.assign(result.authorization_url);}catch(error){setText('clip-status',error.message||'Não foi possível solicitar as permissões.');}});
  byId('clip-save').addEventListener('click',async()=>{
    if(configBusy)return;configBusy=true;byId('clip-save').disabled=true;
    const body={enabled:byId('clip-enabled').checked,confirm_publication:byId('clip-confirm').checked,duration:Number(byId('clip-duration').value),auto_download:byId('clip-auto').checked,directory:byId('clip-dir').value,storage_limit:Number(byId('clip-limit').value),request_ttl_seconds:Number(byId('clip-ttl').value)};
    try{const result=await api('/api/v1/clips/config','PUT',body);officialSnapshot.config=result.config;configLoaded=true;setText('clip-status','Configuração oficial salva.');await refreshOfficialStatus();}
    catch(error){setText('clip-status',error.message||'Não foi possível salvar a configuração.');}
    finally{configBusy=false;byId('clip-save').disabled=false;}
  });
  byId('clip-create').addEventListener('click',async()=>{
    const button=byId('clip-create');button.disabled=true;
    let key=sessionStorage.getItem('volleycuts_clip_request');
    if(!key){key=crypto.randomUUID().replaceAll('-','');sessionStorage.setItem('volleycuts_clip_request',key);}
    try{await api('/api/v1/clips/create','POST',{request_key:key,duration:Number(byId('clip-duration').value),title:byId('clip-title').value});sessionStorage.removeItem('volleycuts_clip_request');setText('clip-status','Solicitação oficial enfileirada.');await refreshLibrary();}
    catch(error){if(error.status>=400&&error.status<500)sessionStorage.removeItem('volleycuts_clip_request');setText('clip-status',error.message||'Não foi possível solicitar o clipe oficial.');button.disabled=false;}
  });
  video.addEventListener('error',()=>{if(playbackActive){playbackActive=false;playbackButton.textContent='Reproduzir MP4';playerMessage.textContent='O MP4 não pôde ser carregado pelo servidor local.';}});
  byId('clip-match').addEventListener('change',()=>{selectedId=null;stopPlayback();refreshLibrary(true);});
  window.addEventListener('volleycuts:open-automation',async event=>{
    const {matchId,clipId}=event.detail;
    clearFilters();
    const select=byId('clip-match');
    if(![...select.options].some(option=>option.value===matchId))addOption(select,matchId,'Partida selecionada');
    select.value=matchId;location.hash='biblioteca';
    while(loading)await new Promise(resolve=>setTimeout(resolve,25));
    await refreshLibrary(true);
    if(clipId)selectClip(clipId);
  });
  async function refreshMatches(){try{const data=await api('/api/v1/score-automation/matches');const select=byId('clip-match'),value=select.value;for(const match of data.matches){let option=[...select.options].find(o=>o.value===match.id);if(!option){addOption(select,match.id,match.label);}else option.textContent=match.label;}select.value=value;}catch{}}
  window.scheduleRefresh(async()=>{if(!page?.hidden)await refreshMatches();},5000);
  render();
  window.scheduleRefresh(async()=>{await refreshLibrary();await refreshOfficialStatus();},5000);
})();
