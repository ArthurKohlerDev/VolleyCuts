(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const messages = {
    invalid_vod_url:'Informe um link https://www.twitch.tv/videos/ID válido.',
    authorization_required:'Confirme sua autorização para analisar a mídia.',
    connect_twitch:'Conecte sua conta Twitch em Configurações.',
    vod_unavailable:'VOD excluída, expirada, indisponível ou sem permissão.',
    vod_owner_mismatch:'A VOD não pertence à conta Twitch conectada. Use um MP4 autorizado.',
    vod_metadata_unavailable:'Não foi possível consultar os metadados. Verifique a autorização e a rede e tente novamente.',
    vod_segment_changed:'O conteúdo recuperado mudou em relação à análise. O trecho não foi publicado.',
    vod_incomplete_archive:'A gravação está incompleta ou ainda em andamento. Aguarde a finalização.',
    vod_protected_or_unsupported:'A mídia possui proteção ou um formato não suportado. Use o MP4 local autorizado.',
    vod_quality_unavailable:'Não há qualidade pública compatível disponível nesta gravação.',
    vod_temporary_limit:'O trecho excedeu o limite de armazenamento temporário.',
    vod_packet_gap:'Foi detectada uma lacuna nos tempos da mídia. O trecho não foi publicado.',
    vod_frame_count:'A leitura da gravação ficou incompleta. A análise foi encerrada para evitar cortes fora de tempo.',
    vod_media_decode_failed:'Não foi possível decodificar a gravação integralmente. Nenhum trecho incompleto foi publicado.',
    vod_timeline_invalid:'A gravação não passou na validação de tempos e sincronização de áudio e vídeo.',
    vod_format_changed:'O formato da gravação mudou de maneira incompatível durante a análise.',
    vod_identity_mismatch:'A fonte recuperada não corresponde à VOD solicitada.',
    vod_rate_limited:'A Twitch limitou as requisições. Aguarde antes de iniciar outra análise.',
    vod_access_denied:'A Twitch recusou o acesso público. Vídeos restritos não são acessados.',
    vod_network_unavailable:'Falha de rede após tentativas limitadas. A tarefa foi encerrada; clipes finalizados foram preservados.',
    vod_timeline_drift:'Os tempos da mídia não correspondem ao manifesto. Análise interrompida para evitar cortes incorretos.',
    vod_identity_changed:'A gravação mudou durante o processamento. Nenhum trecho divergente foi publicado.',
    vod_dependencies_missing:'Instale as ferramentas de captura já previstas no projeto para analisar Twitch.',
    direct_vod_unavailable:'Metadados consultados. A análise direta do link ainda está indisponível; importe um MP4 autorizado.',
    live_or_vod_busy:'Pare o modo LIVE e aguarde a fila de cortes antes de iniciar a análise.',
    vod_resource_busy:'Uma análise VOD está em execução. Cancele ou aguarde para usar o modo LIVE ou alterar o armazenamento.',
    saved_score_profile_required:'Salve um perfil OCR com as duas regiões do placar em Reconhecimento visual.',
    invalid_local_mp4:'Escolha um MP4 local acessível, sem links ou unidade de rede.',
    no_reliable_score_changes:'O OCR não identificou mudanças confiáveis de placar. Nenhum candidato foi fabricado.',
    no_candidates_above_threshold:'Os momentos detectados ficaram abaixo do limiar 60 do modelo atual.',
    vod_interrupted:'Tarefa interrompida ao reiniciar. MP4s finalizados foram preservados. Uma nova análise exige a opção de repetição.',
    vod_canceled:'Análise cancelada; MP4s finalizados preservados.',
    local_storage_low_space:'Espaço livre insuficiente no destino. Confira Armazenamento em Meu bot.',
    local_storage_limit_reached:'Limite de armazenamento atingido.',
    insufficient_storage:'Espaço insuficiente para gerar o próximo MP4.',
    local_storage_volume_changed:'O HD de destino mudou. Reconecte o HD original.',
    ocr_processing_failed:'O OCR falhou. Confira o perfil e a instalação do modelo.',
    ocr_unavailable:'O motor OCR está indisponível.',
    media_tool_failed:'Não foi possível decodificar a mídia. Verifique se o MP4 está completo.',
    media_tool_timeout:'A leitura da mídia excedeu o prazo. A tarefa foi encerrada.',
    file_picker_unavailable:'Seletor indisponível. Informe o caminho do MP4 no campo.',
    vod_history_limit:'Limite de 100 análises atingido. Consulte o relatório técnico.',
  };
  const states = {ANALYZING:'Analisando toda a gravação',RANKING:'Classificando os candidatos',RENDERING:'Gerando MP4s',SUCCEEDED:'Análise finalizada',FAILED:'Falha na análise',CANCELED:'Análise cancelada',INTERRUPTED:'Análise interrompida'};
  async function api(path, body) {
    const response = await fetch('/api/v1/vod/'+path, body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data=await response.json();if(!response.ok)throw new Error(messages[data.detail]||'Não foi possível concluir a operação. Verifique mídia, perfil e armazenamento.');return data;
  }
  async function action(fn) {el('vod-feedback').textContent='';try {await fn();}catch(error){el('vod-feedback').textContent=error.message;}}
  async function refresh() {
    try {
      const data=await api('status'),j=data.job;
      el('vod-start').disabled=data.active;el('vod-analyze').disabled=data.active;el('vod-cancel').disabled=!data.active;
      if(j){if(j.origin==='VOD_TWITCH')el('vod-metadata').textContent=j.title+' · VOD '+j.vod_id+(j.duration?' · '+Math.round(j.duration)+' s':'');el('vod-state').textContent=(states[j.state]||j.state)+(j.duration?' · '+Math.round(j.duration)+' s':'');el('vod-progress').value=j.progress;el('vod-counts').textContent=`${j.detected} momentos · ${j.approved} aprovados · ${j.selected} selecionados · ${j.generated} MP4s`;el('vod-job-feedback').textContent=messages[j.error||j.limitation]||(j.error?'Falha na análise. Confira o arquivo, perfil e armazenamento.':'');}
    }catch{el('vod-feedback').textContent='Sem comunicação com o aplicativo.';}
  }
  el('vod-analyze').addEventListener('click',()=>action(async()=>{await api('twitch/start',{url:el('vod-url').value,profile_id:el('vod-profile').value,limit:Number(el('vod-limit').value),duration:Number(el('vod-duration').value),consent:el('vod-consent').checked,repeat:el('vod-repeat').checked});await refresh();}));
  el('vod-pick').addEventListener('click',()=>action(async()=>{const d=await api('pick-file',{});if(d.source)el('vod-file').value=d.source;}));
  el('vod-start').addEventListener('click',()=>action(async()=>{await api('start',{source:el('vod-file').value,profile_id:el('vod-profile').value,limit:Number(el('vod-limit').value),duration:Number(el('vod-duration').value),consent:el('vod-consent').checked,repeat:el('vod-repeat').checked});await refresh();}));
  el('vod-cancel').addEventListener('click',()=>action(async()=>{await api('cancel',{});await refresh();}));
  el('vod-comparison').addEventListener('click',()=>action(async()=>{const d=await api('candidates');el('vod-candidates').textContent=d.candidates.map(c=>`${c.event_pts.toFixed(1)}s | ${c.score}/100 | ${c.selection} | ${c.start.toFixed(1)}–${c.end.toFixed(1)}s`).join('\n')||'Nenhum candidato registrado.';}));
  async function config(){try{const [v,s]=await Promise.all([fetch('/api/v1/vision/profiles').then(r=>r.json()),fetch('/api/v1/bot/storage').then(r=>r.json())]);for(const p of v.profiles){const o=document.createElement('option');o.value=p.id;o.textContent=p.name;el('vod-profile').appendChild(o);}el('vod-destination').textContent='Destino: '+(s.mp4_directory||s.storage?.mp4_directory||'configure em Meu bot → Armazenamento');}catch{el('vod-destination').textContent='Confira o perfil OCR e o armazenamento em Meu bot.';}}
  config();window.scheduleRefresh(refresh,1500);
})();
