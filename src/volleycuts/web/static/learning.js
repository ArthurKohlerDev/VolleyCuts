(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const page = byId('page-memoria');
  const messageNode = byId('learning-message');
  const alertNode = byId('learning-alert');
  let state = null, busy = false, lastKey = '';
  const decimals = value => value === null || value === undefined ? '—' : (Number(value) * 100).toFixed(1) + '%';
  const number = value => value === null || value === undefined ? '—' : String(value);

  function setText(id, value) { const node = byId(id); if (node) node.textContent = value == null ? '' : String(value); }
  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function showMessage(value, tone) {
    if (!messageNode) return;
    messageNode.hidden = !value;
    messageNode.textContent = value || '';
    if (tone) messageNode.dataset.tone = tone; else delete messageNode.dataset.tone;
  }
  function showAlert(value) { if (!alertNode) return; alertNode.hidden = !value; alertNode.textContent = value || ''; }
  function api(path, method = 'GET', body) {
    return fetch(path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    }).then(async response => {
      let data = {};
      try { data = await response.json(); } catch {}
      if (!response.ok) {
        const error = Error(data.message || data.detail || 'Operação indisponível.');
        error.status = response.status;
        throw error;
      }
      return data;
    });
  }
  function stat(key) { return state && state.stats ? state.stats[key] : null; }
  function metric(name) {
    const metrics = state && state.comparison && state.comparison.metrics;
    return metrics ? metrics[name] : null;
  }
  function delta(name) {
    const metrics = state && state.comparison && state.comparison.metrics;
    return metrics && metrics.delta ? metrics.delta[name] : null;
  }
  function percentDelta(name) {
    const value = delta(name);
    if (value === null || value === undefined) return 'sem comparação';
    return (value >= 0 ? '+' : '') + (Number(value) * 100).toFixed(1) + ' pontos percentuais';
  }
  function recommendationLabel(value) {
    return ({ READY: 'Apto a comparar na próxima VOD', NOT_RECOMMENDED: 'Inferior ao baseline', INCONCLUSIVE: 'Inconclusivo' })[value] || 'Sem recomendação';
  }

  function renderProgress(readiness) {
    const node = byId('learning-progress');
    if (!node) return;
    node.replaceChildren();
    if (!readiness) return;
    const labels = {
      approved: ['Aprovados', readiness.approved, readiness.minimum.approved],
      rejected: ['Rejeitados', readiness.rejected, readiness.minimum.rejected],
      vods: ['VODs diferentes', readiness.vods, readiness.minimum.vods],
    };
    for (const [key, [label, value, minimum]] of Object.entries(labels)) {
      const item = element('li', value >= minimum ? 'done' : 'pending');
      item.appendChild(element('span', '', label));
      item.appendChild(element('strong', '', value + ' / ' + minimum));
      node.appendChild(item);
    }
  }

  function renderCategories() {
    const node = byId('learning-categories');
    if (!node) return;
    node.replaceChildren();
    if (!state || !state.categories) return;
    const labels = state.category_labels || {};
    let any = false;
    for (const [value, count] of Object.entries(state.categories)) {
      if (!count) continue;
      any = true;
      const badge = element('span', 'clip-badge', (labels[value] || value) + ': ' + count);
      badge.dataset.tone = 'review';
      node.appendChild(badge);
    }
    if (!any) node.appendChild(element('span', 'clip-helper', 'Nenhuma categoria registrada ainda.'));
  }

  function renderModels() {
    const node = byId('learning-models');
    if (!node) return;
    node.replaceChildren();
    if (!state || !state.models || !state.models.length) {
      node.appendChild(element('p', 'clip-helper', 'Nenhum modelo treinado.'));
      return;
    }
    const table = element('table', 'clip-list');
    const head = element('tr');
    ['Versão', 'Criado em', 'Estado', 'Validação', 'Amostras', 'P@10', 'P@20', 'Recomendação'].forEach(label => head.appendChild(element('th', '', label)));
    const thead = element('thead'); thead.appendChild(head); table.appendChild(thead);
    const body = element('tbody');
    for (const model of state.models) {
      const metrics = model.metrics || {};
      const row = element('tr');
      row.appendChild(element('td', '', model.version));
      row.appendChild(element('td', '', model.created_at || '—'));
      row.appendChild(element('td', '', model.status || '—'));
      row.appendChild(element('td', '', metrics.split || '—'));
      row.appendChild(element('td', '', number(metrics.samples)));
      row.appendChild(element('td', '', decimals(metrics.adaptive && metrics.adaptive.precision_at_10)));
      row.appendChild(element('td', '', decimals(metrics.adaptive && metrics.adaptive.precision_at_20)));
      row.appendChild(element('td', '', recommendationLabel(metrics.recommendation)));
      body.appendChild(row);
    }
    table.appendChild(body);
    node.appendChild(table);
  }

  function renderRecent() {
    const node = byId('learning-recent');
    if (!node) return;
    node.replaceChildren();
    if (!state || !state.recent || !state.recent.length) {
      node.appendChild(element('p', 'clip-helper', 'Nenhuma avaliação registrada ainda.'));
      return;
    }
    const table = element('table', 'clip-list');
    const head = element('tr');
    ['Clipe', 'Origem', 'Decisão', 'Nota', 'Categorias', 'Placar original', 'Atualizado em'].forEach(label => head.appendChild(element('th', '', label)));
    const thead = element('thead'); thead.appendChild(head); table.appendChild(thead);
    const body = element('tbody');
    const labels = state.category_labels || {};
    for (const item of state.recent) {
      const row = element('tr');
      row.appendChild(element('td', '', item.clip_id));
      row.appendChild(element('td', '', item.source || '—'));
      row.appendChild(element('td', '', item.decision === 'APPROVED' ? 'Aprovado' : 'Rejeitado'));
      row.appendChild(element('td', '', item.rating == null ? '—' : item.rating + '/5'));
      row.appendChild(element('td', '', (item.categories || []).map(value => labels[value] || value).join(', ') || '—'));
      row.appendChild(element('td', '', number(item.original_score)));
      row.appendChild(element('td', '', item.updated_at || '—'));
      body.appendChild(row);
    }
    table.appendChild(body);
    node.appendChild(table);
  }

  function render() {
    if (!state) return;
    const readiness = state.readiness || {};
    setText('learning-summary',
      (state.stats ? state.stats.total : 0) + ' avaliações na memória local · ' +
      (readiness.ready ? 'pronto para treinar' : 'faltam exemplos para treinar'));
    setText('learning-approved', stat('approved'));
    setText('learning-rejected', stat('rejected'));
    setText('learning-vods', stat('vods'));
    setText('learning-total', stat('total'));
    setText('learning-rated', stat('rated'));
    setText('learning-live', stat('live'));
    setText('learning-legacy', stat('legacy'));
    setText('learning-readiness', readiness.ready
      ? 'Requisitos mínimos atingidos. Revise as categorias e treine quando não houver análise em andamento.'
      : 'Ainda faltam exemplos: ' + ['approved', 'rejected', 'vods']
          .filter(key => readiness.missing && readiness.missing[key] > 0)
          .map(key => {
            const labels = { approved: 'aprovado(s)', rejected: 'rejeitado(s)', vods: 'VOD(s)' };
            return readiness.missing[key] + ' ' + labels[key];
          }).join(', ') + '.');
    renderProgress(readiness);

    const active = state.active;
    setText('learning-active-version', active
      ? 'Modelo ativo: ' + active.version
      : 'Modelo base highlights-1');
    setText('learning-active-status', active
      ? 'Somente as próximas análises VOD usarão o ajuste adaptativo. A VOD em andamento permanece com a versão fixada no início.'
      : (state.state && state.state.last_message) || 'Nenhum modelo adaptativo está ativo. Nenhum clipe ou avaliação foi apagado.');

    const metrics = state.comparison && state.comparison.metrics;
    if (!metrics) {
      setText('learning-comparison', 'Ainda não há modelo treinado para comparar.');
    } else {
      const baseline = metrics.baseline || {};
      const adaptive = metrics.adaptive || {};
      const samples = metrics.samples == null ? 'amostra indisponível' : metrics.samples + ' exemplos';
      const split = metrics.split === 'leave_one_vod_out' ? 'validação por VOD' : 'amostra insuficiente';
      setText('learning-comparison',
        'Baseline ' + decimals(baseline.precision_at_10) + ' P@10 e ' + decimals(baseline.precision_at_20) + ' P@20 · ' +
        'Adaptativo ' + decimals(adaptive.precision_at_10) + ' P@10 e ' + decimals(adaptive.precision_at_20) + ' P@20 · ' +
        samples + ' · ' + split + '.');
    }
    setText('learning-caveat', metrics
      ? (metrics.note || '') + ' Variação: P@10 ' + percentDelta('precision_at_10') + ', P@20 ' + percentDelta('precision_at_20') + '. Limiares e filtros de segurança continuam ativos.'
      : 'Nenhuma melhoria é afirmada sem validação por VOD. Amostras pequenas são marcadas como inconclusivas.');

    renderCategories();
    renderModels();
    renderRecent();

    const train = byId('learning-train');
    const activate = byId('learning-activate');
    const revert = byId('learning-revert');
    if (train) train.disabled = busy || !readiness.ready;
    if (activate) activate.disabled = busy || !state.latest || (state.latest.metrics && state.latest.metrics.recommendation !== 'READY');
    if (revert) revert.disabled = busy || !active;
  }

  async function refresh() {
    if (page && page.hidden && state) return;
    try {
      state = await api('/api/v1/learning/status');
      const key = JSON.stringify(state);
      if (key !== lastKey) { lastKey = key; render(); }
      showAlert('');
    } catch (error) {
      showAlert('A memória do bot está indisponível. Verifique o servidor local e tente novamente.');
    }
  }

  async function run(label, action, confirmation) {
    if (busy) return;
    if (confirmation && window.confirm && !window.confirm(confirmation)) return;
    busy = true;
    showMessage('');
    render();
    try {
      const result = await action();
      if (result && result.status) state = result.status;
      showMessage(label + ' concluído.', 'ok');
      await refresh();
    } catch (error) {
      showMessage(error.message || 'Operação indisponível.', 'error');
    } finally {
      busy = false;
      render();
    }
  }

  const train = byId('learning-train');
  if (train) train.addEventListener('click', () => run(
    'Treino',
    () => api('/api/v1/learning/train', 'POST', {}),
    'Treinar o modelo com as avaliações atuais? O modelo só será usado após ativação manual.'
  ));
  const activate = byId('learning-activate');
  if (activate) activate.addEventListener('click', () => run(
    'Ativação',
    () => api('/api/v1/learning/activate', 'POST', { model_id: state && state.latest ? state.latest.model_id : null }),
    'Ativar o modelo adaptativo somente nas próximas análises VOD? Você poderá voltar ao modelo base a qualquer momento.'
  ));
  const revert = byId('learning-revert');
  if (revert) revert.addEventListener('click', () => run(
    'Retorno ao modelo base',
    () => api('/api/v1/learning/revert', 'POST', {}),
    'Voltar ao modelo base highlights-1? Nenhum clipe ou avaliação será apagado.'
  ));

  render();
  if (window.scheduleRefresh) window.scheduleRefresh(refresh, 10000);
  refresh();
})();
