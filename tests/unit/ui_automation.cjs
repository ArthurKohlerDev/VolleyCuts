const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element {
  constructor(){this.value='';this.checked=false;this.hidden=false;this.disabled=false;this.children=[];this.handlers={};this.dataset={};this.textContent='';}
  addEventListener(type,handler){this.handlers[type]=handler;}
  reportValidity(){return true;}
  replaceChildren(...children){this.children=children;}
  appendChild(child){this.children.push(child);return child;}
  append(...children){this.children.push(...children);}
}
const ids=[...fs.readFileSync(process.argv[3],'utf8').matchAll(/id="([^"]+)"/g)].map(m=>m[1]);
const elements=new Map([...ids,'page-automaticos'].map(id=>[id,new Element()])),get=id=>elements.get(id);
get('auto-threshold').value=60;get('auto-duration').value=30;get('auto-limit').value=10;
const calls=[],events=[],callbacks=[];
let failing=false,history=[],state={enabled:false,threshold:60,experimental:false,duration_seconds:30,clip_limit:10,state:'DISABLED',match:null,capture_state:'CAPTURING',vision_state:'ANALYZING',counters:{candidates:0,generated:0,rejected:0,errors:0,reserved:0},candidates:[]};
function response(data,status=200){return {ok:status<400,status,json:async()=>structuredClone(data)};}
async function fetch(path,options={}){
  calls.push({path,options});if(failing)throw Error('offline');
  if(path.endsWith('/status'))return response(state);
  if(path.endsWith('/matches')&&!options.body)return response({matches:history});
  const body=JSON.parse(options.body||'{}');
  if(path.endsWith('/config')){
    if(body.threshold<60&&!body.experimental)return response({message:'Confirme o modo experimental.'},409);
    Object.assign(state,{enabled:body.enabled,threshold:body.threshold,experimental:body.experimental});state.state=body.enabled?'ACTIVE':'DISABLED';
    return response({config:state,status:state});
  }
  if(path.endsWith('/matches')){state.match={id:body.identifier,label:body.label||'Partida 1',state:'OPEN',clip_limit:10};history=[state.match];return response({match:state.match,status:state});}
  if(path.endsWith('/end')){state.match.state='CLOSED';state.enabled=false;state.state='DISABLED';return response({match:state.match,status:state});}
  throw Error('unexpected request');
}
const context={document:{getElementById:get,createElement:()=>new Element()},window:{addEventListener(){},dispatchEvent:event=>events.push(event),scheduleRefresh:fn=>{callbacks.push(fn);fn();}},fetch,console,crypto:{randomUUID:()=> '12345678-1234-1234-1234-123456789012'},CustomEvent:class{constructor(type,options){this.type=type;this.detail=options.detail;}},encodeURIComponent};
const settle=async()=>{for(let i=0;i<20;i++)await new Promise(resolve=>setImmediate(resolve));};
const click=async id=>{assert(!get(id).disabled,id+' should be usable');get(id).onclick();await settle();};
(async()=>{
  vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);await settle();
  assert.equal(calls.filter(c=>c.options.method==='PUT'||c.options.method==='POST').length,0,'loading never activates automation');
  assert.equal(get('auto-start').disabled,true);
  await click('auto-begin');assert.equal(state.enabled,false);assert.equal(get('auto-start').disabled,false);
  await click('auto-start');assert.equal(state.enabled,true);assert.equal(state.threshold,60);assert.equal(state.experimental,false);
  get('auto-threshold').value=40;get('auto-settings').handlers.input();assert.equal(get('auto-experimental-warning').hidden,false);
  get('auto-settings').handlers.submit({preventDefault(){}});await settle();assert.match(get('auto-alert').textContent,/experimental/);
  get('auto-experimental').checked=true;get('auto-settings').handlers.submit({preventDefault(){}});await settle();assert.equal(state.threshold,40);assert.equal(state.experimental,true);
  await click('auto-stop');assert.equal(state.enabled,false);assert.equal(state.match.state,'OPEN');
  state.candidates=[{match_id:state.match.id,job_id:'mp4',score:59,state:'SUCCEEDED'}];state.counters.generated=1;
  await callbacks[0]();assert.equal(get('auto-count-generated').textContent,'1');
  get('auto-candidates').children[0].children[3].children[0].onclick();assert.equal(events.at(-1).detail.clipId,'mp4');
  state.state='LIMIT_REACHED';state.enabled=true;state.counters.reserved=10;await callbacks[0]();assert.match(get('auto-quota').textContent,/10 \/ 10/);assert.equal(get('auto-start').disabled,true);assert.equal(get('auto-stop').disabled,false);
  await click('auto-end');assert.equal(state.match.state,'CLOSED');assert.equal(state.enabled,false);
  get('auto-duration').value=45;get('auto-settings').handlers.input();await callbacks[0]();assert.equal(Number(get('auto-duration').value),45,'polling preserves edited fields');
  state.match.scope_kind='LIVE_WINDOW';state.managed_by_bot=true;state.state='LIMIT_REACHED';await callbacks[0]();assert.match(get('auto-scope-kind').textContent,/INTERVALO/);assert.match(get('auto-state').textContent,/intervalo/);assert.equal(get('auto-begin').disabled,true);assert.equal(get('auto-save').disabled,true);assert.equal(get('auto-stop').disabled,true);
  state.managed_by_bot=false;await callbacks[0]();
  failing=true;await callbacks[0]();assert.match(get('auto-state').textContent,/Sem conexão/);assert.equal(get('auto-start').disabled,true);assert.equal(get('auto-stop').disabled,false);
  assert(calls.every(c=>c.path.startsWith('/api/v1/score-automation/')),'controls never start or stop capture');
  console.log('Automation UI: explicit controls, matches, experimental consent, quota, counters, library link and offline state passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
