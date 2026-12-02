(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const text = (id, value) => { const node = byId(id); if (node && node.textContent !== String(value)) node.textContent = String(value); };
  const detail = (key, value) => { const node = document.querySelector(`[data-monitor="${key}"]`); if (node && node.textContent !== String(value)) node.textContent = String(value); };
  const fmtBytes = n => Number.isFinite(n) ? `${(n / 1073741824).toFixed(2)} GiB` : 'indisponível';
  const duration = n => Number.isFinite(n) && n >= 0 ? `${Math.floor(n / 3600)}h ${String(Math.floor(n / 60) % 60).padStart(2, '0')}min` : '—';
  const formatDate = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('pt-BR') : '—';
  const labels = {REQUESTED:'Solicitação registrada',WAITING_MEDIA:'Aguardando mídia',RESERVED:'Na fila',RENDERING:'Renderizando',VALIDATING:'Validando',READY:'Disponível',FAILED:'Falhou',CANCELLED:'Cancelado'};
  const stateLabels = {DISABLED:'Desativado',STOPPED:'Parado',WAITING:'Aguardando',CONNECTING:'Conectando',MONITORING:'Monitorando',RECONNECTING:'Reconectando',DEGRADED:'Degradado',ERROR:'Erro',CAPTURING:'Capturando',WITHIN_LIMITS:'Dentro dos limites',UNKNOWN:'Desconhecido',LIVE:'Ao vivo',OFFLINE:'Offline',UNCALIBRATED:'Não calibrado'};
  const stateLabel = value => stateLabels[value] || value || '—';
  const qualityLabel = value => { const match = typeof value === 'string' && value.match(/^(\d{3,4})p(\d{2,3})$/i); return match ? match[1] + 'p · ' + match[2] + ' FPS' : stateLabel(value); };
  const supported = new Set(['SCORE_CHANGED','VISUAL_MARKER']);
  const endpoints = ['/api/v1/monitor/config','/api/v1/monitor/status','/api/v1/twitch/auth/status','/api/v1/capture/status','/api/v1/capture/buffer','/api/v1/capture/jobs','/api/v1/vision/status','/api/v1/vision/events','/api/v1/clips'];
  let snapshot = null, timer = null, busy = false, actionBusy = false, pendingKey = null, eventKey = '', jobKey = '';
  const request = async (path, options) => { const response = await fetch(path, options); const data = await response.json(); if (!response.ok) throw Error(data.detail || 'Serviço indisponível'); return data; };
  function lines(id, items, fallback, keyName) {
    const key = JSON.stringify([items, fallback]); if ((keyName === 'events' ? eventKey : jobKey) === key) return;
    const targets = keyName === 'events' ? ['ops-event-list','monitor-event-list'] : ['ops-job-list','monitor-job-list'];
    for (const target of targets) { const node = byId(target); node.replaceChildren(); for (const line of items.length ? items : [fallback]) { const li = document.createElement('li'); li.textContent = line; node.appendChild(li); } }
    if (keyName === 'events') eventKey = key; else jobKey = key;
  }
  function render(data) {
    const [config, monitor, auth, capture, buffer, jobs, vision, events, library] = data;
    const stream = monitor?.stream, configRow = config?.config;
    const state = monitor?.live_state, live = !monitor ? 'Indisponível' : state === 'LIVE' ? 'Ao vivo' : state === 'OFFLINE' ? 'Offline' : 'Desconhecida';
    const seconds = stream?.started_at ? Math.max(0, (Date.now() - Date.parse(stream.started_at)) / 1000) : NaN;
    const channel = configRow?.display_name || configRow?.login || 'Não configurado';
    const category = stream?.game_name || '—', viewers = stream?.viewer_count ?? '—';
    const enabled = ['CONNECTING','MONITORING','WAITING','DEGRADED','RECONNECTING'].includes(monitor?.state);
    text('ops-channel', channel); text('ops-category', category); text('ops-live', live); text('ops-viewers', viewers); text('ops-started', formatDate(stream?.started_at)); text('ops-duration', duration(seconds));
    const summary = !monitor ? 'Falha de comunicação com o monitor.' : !auth ? 'Falha de comunicação com a autenticação.' : !auth.account ? 'Twitch desconectada. Conecte sua conta nas configurações.' : monitor.state === 'DISABLED' ? 'Monitoramento desativado.' : monitor.state === 'RECONNECTING' ? 'Reconectando o monitoramento.' : state === 'OFFLINE' ? 'Canal offline.' : state === 'LIVE' ? 'Transmissão ativa.' : 'Aguardando informações da transmissão.';
    text('ops-summary', summary);
    const start = byId('ops-monitor'); start.textContent = enabled ? 'Parar monitoramento' : 'Iniciar monitoramento'; start.disabled = actionBusy || !monitor || (!enabled && (!auth?.account || !configRow));
    const clipButton = byId('ops-clip'); clipButton.disabled = actionBusy || !buffer || !Number.isFinite(buffer.continuous_seconds) || buffer.continuous_seconds < 30;
    clipButton.title = clipButton.disabled ? 'São necessários 30 segundos contínuos no buffer.' : 'Gerar corte local dos últimos 30 segundos';
    const clips = library?.clips; text('ops-clips', clips ? clips.filter(c => c.state === 'READY').length : '—'); text('ops-review', clips ? clips.filter(c => c.state === 'READY' && c.approval === 'PENDING_REVIEW').length : '—');
    const list = events?.events?.filter(event => supported.has(event.type)); text('ops-events', list ? list.length : '—');
    lines('ops-event-list', (list || []).slice(0,5).map(e => `${e.type} · PTS ${Number(e.pts).toFixed(2)} s · confiança ${(Number(e.confidence)*100).toFixed(0)}%`), list ? 'Nenhum evento visual recente.' : 'Eventos indisponíveis.', 'events');
    lines('ops-job-list', (jobs?.jobs || []).slice(0,5).map(j => `${labels[j.state] || j.state}${j.error_category ? ' · ' + j.error_category : ''}`), jobs ? 'Nenhum trabalho local.' : 'Fila indisponível.', 'jobs');
    text('ops-buffer', buffer ? `${fmtBytes(buffer.managed_bytes)} / ${fmtBytes(buffer.limit_bytes)}` : 'Indisponível'); text('ops-continuous', buffer ? `${buffer.continuous_seconds.toFixed(1)} s` : '—'); text('ops-free', buffer ? fmtBytes(buffer.free_bytes) : '—'); text('ops-segments', buffer?.segments ?? '—'); text('ops-ocr', vision ? stateLabel(vision.state) + ' · ' + (vision.calibration === 'UNCALIBRATED' ? 'não calibrado' : stateLabel(vision.calibration)) : 'Indisponível');
    const progress = byId('ops-buffer-progress'); progress.hidden = !buffer || !(buffer.limit_bytes > 0); if (!progress.hidden) progress.value = Math.max(0, Math.min(1, buffer.managed_bytes / buffer.limit_bytes));
    detail('channel',channel); detail('title',stream?.title || '—'); detail('category',category); detail('viewers',viewers); detail('start',formatDate(stream?.started_at)); detail('duration',duration(seconds)); detail('live',live); detail('auth',auth ? (auth.account ? 'Conectada' : 'Desconectada') : 'Indisponível'); detail('eventsub',stateLabel(monitor?.eventsub_state || 'Indisponível')); detail('supervisor',stateLabel(monitor?.state || 'Indisponível')); detail('error',monitor?.error || monitor?.eventsub_error || capture?.error || '—');
    detail('preferred',qualityLabel(capture?.quality_preferred || '—')); detail('effective',capture?.quality_effective ? qualityLabel(capture.quality_effective) : 'Aguardando'); detail('buffer',buffer ? `${buffer.duration_seconds.toFixed(1)} s` : '—'); detail('bytes',buffer ? fmtBytes(buffer.managed_bytes) : '—'); detail('retention',stateLabel(buffer?.retention_state || '—')); detail('reserved',buffer?.reserved_segments ?? '—'); detail('pending',buffer?.validation_pending ?? '—'); detail('gaps',buffer ? `${buffer.gaps_detected} lacunas · ${buffer.overlaps_detected} sobreposições · ${buffer.pts_resets_detected} resets PTS · ${buffer.format_changes_detected} mudanças` : '—'); detail('reconnections',capture?.reconnections ?? '—'); detail('vision',stateLabel(vision?.state || 'Indisponível')); detail('calibration',vision?.calibration === 'UNCALIBRATED' ? 'Não calibrado' : vision?.calibration || '—');
    snapshot = {monitor, auth, buffer};
  }
  async function refresh() {
    if (busy || document.hidden) return; busy = true;
    try { const results = await Promise.allSettled(endpoints.map(path => request(path))); render(results.map(result => result.status === 'fulfilled' ? result.value : null)); }
    finally { busy = false; }
  }
  async function action(path, body) { return request(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}); }
  byId('ops-monitor').addEventListener('click', async () => { if (!snapshot || actionBusy) return; actionBusy = true; try { const active = ['CONNECTING','MONITORING','WAITING','DEGRADED','RECONNECTING'].includes(snapshot.monitor?.state); await action('/api/v1/monitor/' + (active ? 'stop' : 'start'), {}); text('ops-message','Operação solicitada.'); } catch (e) { text('ops-message',e.message); } finally { actionBusy = false; await refresh(); } });
  byId('ops-clip').addEventListener('click', async () => { if (!snapshot?.buffer || snapshot.buffer.continuous_seconds < 30 || actionBusy) return; actionBusy = true; pendingKey ||= crypto.randomUUID().replaceAll('-',''); try { await action('/api/v1/capture/clips',{request_key:pendingKey,mode:'LAST_SECONDS',duration:30}); pendingKey = null; text('ops-message','Corte local solicitado.'); } catch (e) { text('ops-message',e.message + ' A repetição usará a mesma chave.'); } finally { actionBusy = false; await refresh(); } });
  byId('ops-preview').addEventListener('click', async () => { const button = byId('ops-preview'); button.disabled = true; try { const frame = await request('/api/v1/vision/preview'); window.dispatchEvent(new CustomEvent('volleycuts:preview', {detail:frame})); const image = byId('ops-preview-image'); image.src = frame.image; image.hidden = false; text('ops-preview-empty',`Frame estático · PTS ${Number(frame.pts).toFixed(2)} s`); } catch { text('ops-preview-empty','Prévia indisponível: não há frame recente no buffer.'); } finally { button.disabled = false; } });
  function schedule() { clearTimeout(timer); timer = setTimeout(async () => { await refresh(); schedule(); }, 5000); }
  refresh().finally(schedule); document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
})();
