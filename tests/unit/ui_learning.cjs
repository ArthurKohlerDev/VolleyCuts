const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag='div',id='') {
    this.tagName=tag;this.id=id;this.textContent='';this.hidden=false;this.disabled=false;
    this.children=[];this.handlers={};this.attributes={};this.dataset={};this.value='';
    this.checked=false;this.className='';
  }
  addEventListener(type,fn){this.handlers[type]=fn;}
  appendChild(child){this.children.push(child);return child;}
  replaceChildren(...children){this.children=[...children];}
  setAttribute(name,value){this.attributes[name]=String(value);}
}
const ids=[
  'page-memoria','learning-memory','learning-summary','learning-approved','learning-rejected',
  'learning-vods','learning-total','learning-rated','learning-live','learning-legacy',
  'learning-alert','learning-message','learning-readiness','learning-progress','learning-active-version',
  'learning-active-status','learning-train','learning-activate','learning-revert','learning-comparison',
  'learning-caveat','learning-categories','learning-models','learning-recent'
];
const elements=new Map(ids.map(id=>[id,new Element('div',id)]));
const byId=id=>elements.get(id);
byId('page-memoria').hidden=false;
const labels={BOM_RALLY:'Bom rally',PONTO_RELEVANTE:'Ponto relevante',SEM_ACAO:'Sem ação',PLACAR_ERRADO:'Placar lido errado',CORTE_RUIM:'Corte ruim',OUTRO:'Outro'};
const metrics={split:'leave_one_vod_out',samples:16,approved:8,rejected:8,vods:3,baseline:{precision_at_10:0.8,precision_at_20:0.6,accuracy:0.7},adaptive:{precision_at_10:0.9,precision_at_20:0.65,accuracy:0.75},delta:{precision_at_10:0.1,precision_at_20:0.05,accuracy:0.05},recommendation:'READY',note:'Validação leave-one-VOD-out não inferior ao baseline.'};
const model={model_id:'adaptive-x-2026',version:'adaptive-1-x',status:'TRAINED',created_at:'2026-12-06T00:00:00Z',metrics};
const baseStatus={
  stats:{approved:8,rejected:8,vods:3,total:16,rated:4,live:0,legacy:0},
  readiness:{approved:8,rejected:8,vods:3,minimum:{approved:8,rejected:8,vods:3},ready:true,missing:{approved:0,rejected:0,vods:0}},
  categories:{BOM_RALLY:3,CORTE_RUIM:2},category_labels:labels,
  active:null,latest:model,models:[model],recent:[{clip_id:'a'.repeat(32),source:'VOD',decision:'APPROVED',rating:4,categories:['BOM_RALLY'],original_score:72,updated_at:'2026-12-06T00:00:00Z'}],
  state:{active_model_id:null,last_message:'Nenhum modelo ativo.'},comparison:{model_id:model.model_id,version:model.version,metrics}
};
const calls=[];let status=baseStatus,failStatus=false,trainError=null;
function response(data,ok=true,statusCode=200){return {ok,status:statusCode,json:async()=>data};}
async function fetch(path,opts={}){
  calls.push({path,opts});
  if(path==='/api/v1/learning/status')return failStatus?response({detail:'synthetic'},false,503):response(status);
  if(path==='/api/v1/learning/train'&&opts.method==='POST'){
    if(trainError)return response({detail:'insufficient_examples',message:trainError},false,409);
    return response({model,status});
  }
  if(path==='/api/v1/learning/activate'&&opts.method==='POST'){
    status={...status,active:model};
    return response({active:model,status});
  }
  if(path==='/api/v1/learning/revert'&&opts.method==='POST'){
    status={...status,active:null};
    return response({status});
  }
  return response({detail:'unexpected synthetic request: '+path},false,404);
}
const document={hidden:false,getElementById:byId,createElement:tag=>new Element(tag)};
const window={addEventListener(){},scheduleRefresh(callback){refreshCallback=callback;callback();}};
let refreshCallback=null;
const context={document,window,fetch,console,Date,Intl,Number,Set,Map,Object,Array,Math,JSON,Promise,Error,encodeURIComponent};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function settle(){for(let i=0;i<8;i++)await flush();}
function walk(node){return [node,...node.children.flatMap(walk)];}
async function click(node){assert(node,'expected a control');const handler=node.handlers.click||node.onclick;assert.equal(typeof handler,'function');await handler({target:node});await settle();}
(async()=>{
  vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);
  await settle();
  assert.equal(byId('learning-approved').textContent,'8');
  assert.equal(byId('learning-rejected').textContent,'8');
  assert.equal(byId('learning-vods').textContent,'3');
  assert.match(byId('learning-summary').textContent,/pronto para treinar/);
  assert.match(byId('learning-comparison').textContent,/Baseline/);
  assert.match(byId('learning-caveat').textContent,/Validação leave-one-VOD-out/);
  assert.match(walk(byId('learning-categories')).map(node=>node.textContent).join(' '),/Bom rally: 3/);
  assert.match(walk(byId('learning-recent')).map(node=>node.textContent).join(' '),/4\/5/);
  assert.equal(byId('learning-train').disabled,false);
  assert.equal(byId('learning-activate').disabled,false);
  assert.equal(byId('learning-revert').disabled,true,'revert is unavailable without an active model');

  await click(byId('learning-train'));
  assert(calls.some(call=>call.path==='/api/v1/learning/train'&&call.opts.method==='POST'));
  assert.match(byId('learning-message').textContent,/Treino concluído/);

  await click(byId('learning-activate'));
  const activate=calls.find(call=>call.path==='/api/v1/learning/activate');
  assert(activate,'activation posts to the local API');
  assert.equal(JSON.parse(activate.opts.body).model_id,model.model_id);
  assert.match(byId('learning-active-version').textContent,/adaptive-1-x/);
  assert.equal(byId('learning-revert').disabled,false);

  await click(byId('learning-revert'));
  assert(calls.some(call=>call.path==='/api/v1/learning/revert'&&call.opts.method==='POST'));
  assert.match(byId('learning-active-version').textContent,/highlights-1/);

  trainError='São necessários mais exemplos.';
  await click(byId('learning-train'));
  assert.match(byId('learning-message').textContent,/mais exemplos/);
  assert.equal(byId('learning-message').dataset.tone,'error');

  failStatus=true;
  await refreshCallback();await settle();
  assert.equal(byId('learning-alert').hidden,false);
  assert.match(byId('learning-alert').textContent,/indisponível/);
  console.log('Synthetic memory summary, readiness, train, activation, revert and error states passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
