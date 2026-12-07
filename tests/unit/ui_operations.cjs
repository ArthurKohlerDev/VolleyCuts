const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor() { this.textContent = ''; this.hidden = false; this.disabled = false; this.children = []; this.handlers = {}; this.dataset = {}; }
  addEventListener(type, fn) { this.handlers[type] = fn; }
  replaceChildren() { this.children = []; }
  appendChild(item) { this.children.push(item); }
}
const elements = new Map(), monitor = new Map(), timers = [], calls = [];
const get = id => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
const document = { hidden:false, getElementById:get, querySelector:s => { if (!monitor.has(s)) monitor.set(s,new Element()); return monitor.get(s); }, createElement:() => new Element(), addEventListener() {} };
let state = 'OFFLINE', supervisor = 'DISABLED', connected = false, continuous = 0, failMonitor = false;
const values = path => ({
  '/api/v1/monitor/config': {config:{login:'fixture',display_name:'Canal sintético'}},
  '/api/v1/monitor/status': {state:supervisor,live_state:state,stream:state === 'LIVE' ? {title:'Fixture',game_name:'Jogo sintético',viewer_count:7,started_at:'2026-12-02T00:00:00Z'} : null,eventsub_state:'DISABLED'},
  '/api/v1/twitch/auth/status': {account:connected ? {login:'fixture'} : null},
  '/api/v1/capture/status': {state:'DISABLED',quality_preferred:'720p60',quality_effective:null,reconnections:0},
  '/api/v1/capture/buffer': {duration_seconds:40,continuous_seconds:continuous,managed_bytes:10,limit_bytes:100,free_bytes:100,segments:2,reserved_segments:0,validation_pending:0,gaps_detected:0,overlaps_detected:0,pts_resets_detected:0,format_changes_detected:0,retention_state:'WITHIN_LIMITS'},
  '/api/v1/capture/jobs': {jobs:[]}, '/api/v1/vision/status': {state:'DISABLED',calibration:'UNCALIBRATED'},
  '/api/v1/vision/events': {events:[{type:'SCORE_CHANGED',pts:12.5,confidence:0.9},{type:'POINT_SCORED',pts:20,confidence:0.9}]},
  '/api/v1/clips': {clips:[{state:'READY',approval:'PENDING_REVIEW'}]},
})[path];
const fetch = async (path, opts={}) => { calls.push({path,opts}); if (opts.method === 'POST') return {ok:true,json:async()=>({})}; if (failMonitor && path.endsWith('/monitor/status')) throw Error('offline'); return {ok:true,json:async()=>values(path)}; };
const context = {document,fetch,console,Date,Number,Set,Map,Math,JSON,Promise,Error,crypto:{randomUUID:()=> '12345678-1234-1234-1234-123456789012'},setTimeout:fn => {timers.push(fn); return timers.length;},clearTimeout() {}};
const flush = () => new Promise(resolve => setImmediate(resolve));
async function tick() { await timers.shift()(); await flush(); }
(async () => {
  vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);
  await flush(); await flush();
  assert.match(get('ops-summary').textContent,/desconectada/);
  assert.equal(get('ops-monitor').disabled,true); assert.equal(get('ops-clip').disabled,true);
  assert.equal(get('ops-events').textContent,'1'); assert.equal(get('ops-review').textContent,'1');
  assert.equal(monitor.get('[data-monitor="eventsub"]').textContent,'Desativado'); assert.equal(monitor.get('[data-monitor="preferred"]').textContent,'720p · 60 FPS'); assert.equal(monitor.get('[data-monitor="retention"]').textContent,'Dentro dos limites');
  connected=true; await tick(); assert.equal(get('ops-live').textContent,'Offline'); assert.equal(get('ops-monitor').disabled,false);
  await get('ops-monitor').handlers.click(); assert(calls.some(x=>x.path==='/api/v1/monitor/start' && x.opts.method==='POST'));
  state='LIVE'; supervisor='MONITORING'; continuous=32; await tick(); assert.equal(get('ops-live').textContent,'Ao vivo'); assert.equal(get('ops-clip').disabled,false);
  await get('ops-monitor').handlers.click(); assert(calls.some(x=>x.path==='/api/v1/monitor/stop' && x.opts.method==='POST'));
  await get('ops-clip').handlers.click(); const clip=calls.find(x=>x.path==='/api/v1/capture/clips'); assert.equal(JSON.parse(clip.opts.body).duration,30);
  failMonitor=true; await tick(); assert.match(get('ops-summary').textContent,/Falha/); assert.equal(get('ops-monitor').disabled,true);
  console.log('Synthetic offline, online, error, monitoring and local-clip checks passed');
})().catch(error => { console.error(error); process.exitCode=1; });
