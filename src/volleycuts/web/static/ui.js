
(() => {
  const links = [...document.querySelectorAll('nav a[data-page]')];
  function navigate() {
    const key = location.hash.slice(1);
    const selected = links.find(link => link.dataset.page === key) || links[0];
    for (const link of links) {
      const active = link === selected;
      if (active) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
      document.getElementById('page-' + link.dataset.page).hidden = !active;
    }
    const advanced = selected.closest('details');if(advanced)advanced.open=true;
    document.getElementById('current-page').textContent = selected.textContent.trim();
  }
  window.addEventListener('hashchange', navigate); navigate();
  async function read(path) { const response = await fetch(path); if (!response.ok) throw Error(); return response.json(); }
  function set(id, label, value, tone) { const node = document.getElementById(id); node.textContent = label + ': ' + value; node.dataset.tone = tone; }
  async function status() {
    const results = await Promise.allSettled([read('/api/v1/twitch/auth/status'), read('/api/v1/monitor/status'), read('/api/v1/capture/status'), read('/api/v1/version')]);
    if (results[0].status === 'fulfilled') { const d = results[0].value; set('header-auth','Twitch',d.account ? 'conectada' : ({disconnected:'desconectada', authorizing:'autorizando', unavailable:'indisponível', reauthorization_required:'requer autorização', storage_error:'erro de armazenamento'})[d.state] || d.state || 'indisponível', d.account ? 'ok' : (['unavailable','storage_error','unavailable_reconnect'].includes(d.state) ? 'error' : 'idle')); } else set('header-auth','Twitch','indisponível','error');
    if (results[1].status === 'fulfilled') { const d = results[1].value; const state = d.live_state || 'indisponível'; set('header-live','Live',state === 'LIVE' ? 'ao vivo' : state === 'OFFLINE' ? 'offline' : state === 'UNKNOWN' ? 'desconhecida' : state, state === 'LIVE' ? 'ok' : d.state === 'ERROR' ? 'error' : 'idle'); } else set('header-live','Live','indisponível','error');
    if (results[2].status === 'fulfilled') { const d = results[2].value; set('header-capture','Captura',({DISABLED:'desativada', CAPTURING:'capturando', STOPPED:'parada', ERROR:'erro'})[d.state] || d.state || 'indisponível', d.error ? 'error' : d.state === 'CAPTURING' ? 'ok' : 'idle'); } else set('header-capture','Captura','indisponível','error');
    if (results[3].status === 'fulfilled') { const v = 'v' + results[3].value.version; document.getElementById('header-version').textContent = v; document.getElementById('side-version').textContent = v; } else document.getElementById('header-version').textContent = 'versão indisponível';
  }
  scheduleRefresh(status, 5000);
})();
