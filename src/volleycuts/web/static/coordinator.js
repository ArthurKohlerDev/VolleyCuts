(() => {
  'use strict';
  const original = window.fetch.bind(window), requests = new Map();
  window.fetch = (input, options) => {
    const path = typeof input === 'string' ? input : null;
    const method = (options?.method || 'GET').toUpperCase();
    if (!path || !path.startsWith('/api/v1/') || path.startsWith('/api/v1/vision/preview')) return original(input, options);
    if (method !== 'GET') { requests.clear(); return original(input, options).finally(() => requests.clear()); }
    let entry = requests.get(path);
    if (!entry || (entry.expires && entry.expires <= Date.now())) {
      entry = {expires:0, pending:null};
      entry.pending = original(input, options).then(response => {
        if (!response.ok) { if (requests.get(path) === entry) requests.delete(path); }
        else entry.expires = Date.now() + 1000;
        return response;
      }, error => { if (requests.get(path) === entry) requests.delete(path); throw error; });
      requests.set(path, entry);
    }
    return entry.pending.then(response => response.clone());
  };
  window.scheduleRefresh = (callback, milliseconds) => {
    async function cycle() { try { if (!document.hidden) await callback(); } finally { setTimeout(cycle, milliseconds); } }
    cycle();
  };
})();
