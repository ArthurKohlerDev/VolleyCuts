const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{constructor(){this.value='';this.checked=false;this.disabled=false;this.hidden=false;this.dataset={};this.handlers={};this.textContent='';}addEventListener(type,fn){this.handlers[type]=fn;}reportValidity(){return true;}}
const html=fs.readFileSync(process.argv[3],'utf8'),ids=[...html.matchAll(/id="([^"]+)"/g)].map(m=>m[1]);
const elements=new Map([...ids,'page-bot'].map(id=>[id,new Element()])),get=id=>elements.get(id);
let state={state:'STOPPED',requested:false,blocked:false,live_state:'OFFLINE',totals:{generated:0,pending:0},capture_consent:false,window_seconds:1800,window_limit:10,failure_message:null,preferences:{window_minutes:30,window_limit:10}},callback;
const calls=[];let offline=false,stopFailure=false;
const response=(data,status=200)=>({ok:status<400,json:async()=>structuredClone(data)});
async function fetch(path,options={}){calls.push({path,options});if(offline)throw Error('offline');if(path.endsWith('/status'))return response(state);if(path.endsWith('/analysis'))return response({config:{visual_enabled:true,audio_enabled:false,playfield:{x:0,y:0.25,width:1,height:0.75},exclude:[]}});const body=JSON.parse(options.body||'{}');if(path.endsWith('/start')){if(!body.confirm_capture)return response({message:'Confirme a captura local.'},409);state.requested=true;state.capture_consent=true;state.state='WAITING_LIVE';return response(state);}if(path.endsWith('/stop')){state.requested=false;state.state=stopFailure?'RECOVERING':'STOPPED';state.blocked=stopFailure;if(stopFailure)state.failure_message='Um módulo não encerrou; clique em PARAR BOT novamente.';return response(state);}if(path.endsWith('/preferences')){state.preferences=body;return response({status:state});}throw Error('unexpected API');}
const context={document:{getElementById:get},window:{addEventListener(){},scheduleRefresh:fn=>{callback=fn;fn();}},fetch,console};
const settle=async()=>{for(let i=0;i<20;i++)await new Promise(r=>setImmediate(r));};
(async()=>{vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);await settle();
assert.equal(calls.some(c=>c.options.method==='POST'),false,'loading does not start bot or modules');
get('bot-start').onclick();await settle();assert.match(get('bot-feedback').textContent,/captura/);
get('bot-consent').checked=true;get('bot-consent').handlers.change();get('bot-start').onclick();await settle();assert.equal(state.state,'WAITING_LIVE');assert.equal(get('bot-start').disabled,true);
state.state='RUNNING';state.live_state='LIVE';state.totals={generated:3,pending:2};await callback();assert.equal(get('bot-live').textContent,'Online');assert.equal(get('bot-generated').textContent,'3');assert.equal(get('bot-pending').textContent,'2');
get('bot-window').value=60;get('bot-limit').value=5;get('bot-preferences').handlers.input();await callback();assert.equal(get('bot-window').value,60);
get('bot-preferences').handlers.submit({preventDefault(){}});await settle();assert.equal(state.preferences.window_minutes,60);assert.match(get('bot-policy').textContent,/não por partida/);
state.state='RECOVERING';state.blocked=true;state.failure_message='Falha no OCR; confira os diagnósticos.';await callback();assert.match(get('bot-state').textContent,/Com erro/);assert.match(get('bot-failure').textContent,/OCR/);
stopFailure=true;get('bot-stop').onclick();await settle();assert.equal(state.requested,false);assert.match(get('bot-feedback').textContent,/PARAR BOT novamente/);
stopFailure=false;get('bot-stop').onclick();await settle();assert.equal(state.state,'STOPPED');
offline=true;await callback();assert.equal(get('bot-start').disabled,true);assert.equal(get('bot-stop').disabled,false);assert.match(get('bot-state').textContent,/não confirmado/);
assert(calls.every(c=>c.path.startsWith('/api/v1/bot/')),'normal operation never requires direct capture/OCR/partida APIs');
assert.match(html,/href="#biblioteca"/);console.log('Bot UI: one-click lifecycle, consent, live counts, provisional policy, preferences and offline state passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
