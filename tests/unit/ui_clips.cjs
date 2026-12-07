const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag='div',id='') {
    this.tagName=tag;this.id=id;this.textContent='';this.hidden=false;this.disabled=false;
    this.children=[];this.handlers={};this.attributes={};this.dataset={};this.value='';
    this.checked=false;this.className='';this.open=false;this.src='';this.loadCalls=0;this.pauseCalls=0;this.playCalls=0;
  }
  get options(){return this.children;}
  addEventListener(type,fn){this.handlers[type]=fn;}
  appendChild(child){this.children.push(child);return child;}
  replaceChildren(...children){this.children=[...children];}
  setAttribute(name,value){this.attributes[name]=String(value);}
  removeAttribute(name){delete this.attributes[name];if(name==='src')this.src='';}
  pause(){this.pauseCalls++;}
  load(){this.loadCalls++;}
  async play(){this.playCalls++;}
}
const ids=[
  'clip-match','page-biblioteca','clip-items','clip-detail','clip-video','clip-player-wrap','clip-player-message','clip-play',
  'clip-alert','clip-action-message','clip-count','clip-loaded-count','clip-pending-count','clip-approved-count','clip-rejected-count','clip-filters','clip-search','clip-source','clip-state','clip-review','clip-session',
  'clip-date-from','clip-date-to','clip-duration-min','clip-duration-max','clip-sort','clip-clear','clip-view-grid',
  'clip-view-list','clip-detail-close','clip-detail-source','clip-detail-title','clip-detail-meta','clip-detail-state',
  'clip-detail-evidence','clip-detail-actions','clip-official','clip-permissions','clip-scopes','clip-enabled','clip-confirm','clip-duration',
  'clip-auto','clip-dir','clip-ttl','clip-limit','clip-save','clip-title','clip-create','clip-status'
];
const elements=new Map(ids.map(id=>[id,new Element('div',id)]));
const byId=id=>elements.get(id);
byId('page-biblioteca').hidden=false;byId('clip-detail').hidden=true;byId('clip-player-wrap').hidden=true;
byId('clip-sort').value='newest';
const clipA={id:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',origin:'LOCAL_CAPTURE',state:'READY',approval:'PENDING_REVIEW',title:'Ataque sintético',session_id:101,requested_at:'2026-12-02T14:00:00Z',requested_duration:24.5,actual_duration:24.5,file_size:1024};
const clipB={id:'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',origin:'LOCAL_CAPTURE',state:'READY',approval:'PENDING_REVIEW',title:'Bloqueio sintético',session_id:102,requested_at:'2026-12-02T13:00:00Z',requested_duration:18.5,actual_duration:18.5,file_size:1024};
const clipC={id:'cccccccccccccccccccccccccccccccc',origin:'TWITCH_OFFICIAL',state:'FAILED',approval:'PENDING_REVIEW',title:'Clipe oficial sintético',session_id:null,requested_at:'2026-12-02T12:00:00Z',requested_duration:40,actual_duration:null,twitch_id:'synthetic-id',metadata_ready:true,download_requested:false,error_category:'download_failed'};
clipA.automation={assessment_version:'highlights-1',score:74,signal_confidence:{ocr:0.95,visual:0.9,audio:null},reasons:['Atividade visual prolongada.']};
let fixture=[clipA,clipB,clipC],failList=false,failAction=false,refreshCallback=null;
const calls=[];
function response(data,ok=true,status=200){return {ok,status,json:async()=>data};}
async function fetch(path,opts={}) {
  calls.push({path,opts});
  if(path==='/api/v1/clips'&&(opts.method||'GET')==='GET'){
    return failList?response({detail:'synthetic failure'},false,503):response({clips:fixture.map(item=>({...item}))});
  }
  if(path.startsWith('/api/v1/clips/')&&opts.method==='POST'){
    if(failAction)return response({detail:'synthetic action failure'},false,503);
    const parts=path.split('/');const id=parts[4],action=parts[5];const item=fixture.find(value=>value.id===id);
    if(item&&action==='approve')item.approval='APPROVED';
    if(item&&action==='reject')item.approval='REJECTED';
    if(item&&action==='retry-download'){item.state='WAITING_TWITCH';item.download_requested=true;}
    return response({clip:item||{}});
  }
  return response({detail:'unexpected synthetic request: '+path},false,404);
}
const document={hidden:false,getElementById:byId,createElement:tag=>new Element(tag)};
const window={addEventListener(){},scheduleRefresh(callback){refreshCallback=callback;callback();}};
const sessionStorage={values:new Map(),getItem(key){return this.values.get(key)||null;},setItem(key,value){this.values.set(key,value);},removeItem(key){this.values.delete(key);}};
const context={document,window,fetch,console,Date,Intl,Number,Set,Map,Math,JSON,Promise,Error,encodeURIComponent,sessionStorage,crypto:{randomUUID:()=> '12345678-1234-1234-1234-123456789012'},location:{assign(){}},};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function settle(){for(let i=0;i<8;i++)await flush();}
function walk(node){return [node,...node.children.flatMap(walk)];}
function findAction(action,id){return walk(byId('clip-items')).find(node=>node.dataset.action===action&&node.dataset.clipId===id);}
async function click(node){assert(node,'expected a rendered control');const handler=node.handlers.click||node.onclick;assert.equal(typeof handler,'function');await handler({target:node});await settle();}
(async()=>{
  vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);
  assert.equal(byId('clip-items').children[0].className,'clip-skeleton','first render exposes loading state');
  await settle();
  assert.equal(byId('clip-items').children.length,3);
  assert.equal(byId('clip-loaded-count').textContent,'3');
  assert.equal(byId('clip-pending-count').textContent,'2');
  assert.equal(byId('clip-approved-count').textContent,'0');
  assert.equal(byId('clip-rejected-count').textContent,'0');
  assert.equal(calls.filter(call=>call.path==='/api/v1/clips').length,1);
  assert.equal(calls.some(call=>call.path.includes('/media')),false,'library rendering must not request media');
  assert.equal(calls.some(call=>call.path.startsWith('/api/v1/twitch/')),false,'official controls remain inactive while collapsed');

  await click(findAction('select',clipA.id));
  assert.equal(byId('clip-detail-title').textContent,'Ataque sintético');
  assert.equal(byId('clip-detail').hidden,false);assert.match(byId('clip-detail-evidence').textContent,/Confiança OCR: 95%/);assert.match(byId('clip-detail-evidence').textContent,/Atividade visual prolongada/);assert.match(byId('clip-detail-meta').textContent,/Destaque experimental 74/);
  const download=walk(byId('clip-detail-actions')).find(node=>node.tagName==='a');
  assert.match(download.href,/\/api\/v1\/clips\/aaaaaaaa.*\/media\?download=true$/);
  assert.equal(download.download,clipA.id+'.mp4','download uses the existing local MP4 endpoint');
  await click(byId('clip-view-list'));
  assert.equal(byId('clip-view-list').attributes['aria-pressed'],'true');
  assert.equal(byId('clip-detail-title').textContent,'Ataque sintético','view switch preserves selection');
  const selectedRow=walk(byId('clip-items')).find(node=>node.tagName==='tr'&&node.dataset.clipId===clipA.id);
  assert.equal(selectedRow.attributes['aria-selected'],'true');
  await click(walk(selectedRow).find(node=>node.textContent==='Ver detalhes'));
  assert.equal(byId('clip-detail-title').textContent,'Ataque sintético','list action opens the selected record details');

  byId('clip-source').value='TWITCH_OFFICIAL';
  await byId('clip-source').handlers.change({target:byId('clip-source')});
  await settle();
  assert.equal(byId('clip-items').children[0].children[1].children.length,1);
  assert.equal(byId('clip-detail-title').textContent,'Ataque sintético','filtering does not discard an existing selection');

  await click(byId('clip-clear'));
  assert.equal(byId('clip-source').value,'');
  assert.equal(byId('clip-items').children[0].children[1].children.length,3);

  byId('clip-state').value='FAILED';
  await byId('clip-state').handlers.change({target:byId('clip-state')});
  assert.equal(byId('clip-items').children[0].children[1].children.length,1);
  byId('clip-review').value='APPROVED';
  await byId('clip-review').handlers.change({target:byId('clip-review')});
  assert.match(walk(byId('clip-items')).map(node=>node.textContent).join(' '),/Nenhum corte encontrado/);
  await click(byId('clip-clear'));

  byId('clip-session').value='101';
  byId('clip-date-from').value='2026-12-02';
  byId('clip-date-to').value='2026-12-02';
  byId('clip-duration-min').value='24';
  byId('clip-duration-max').value='25';
  await byId('clip-duration-max').handlers.input({target:byId('clip-duration-max')});
  assert.equal(byId('clip-items').children[0].children[1].children.length,1,'session, date and duration filters compose');
  await refreshCallback();await settle();
  assert.equal(byId('clip-session').value,'101','dynamic filter options survive refresh');
  assert.equal(byId('clip-items').children[0].children[1].children.length,1);
  await click(byId('clip-clear'));

  byId('clip-sort').value='duration-asc';
  await byId('clip-sort').handlers.change({target:byId('clip-sort')});
  assert.equal(walk(byId('clip-items')).find(node=>node.dataset.action==='select').dataset.clipId,clipB.id);
  byId('clip-search').value='bloqueio';
  await byId('clip-search').handlers.input({target:byId('clip-search')});
  assert.equal(byId('clip-items').children[0].children[1].children.length,1);
  await click(byId('clip-clear'));
  assert.equal(byId('clip-search').value,'');
  assert.equal(byId('clip-sort').value,'newest');

  await click(findAction('select',clipA.id));
  await click(byId('clip-play'));
  assert.match(byId('clip-video').src,/\/api\/v1\/clips\/aaaaaaaa.*\/media$/);
  assert.equal(byId('clip-video').playCalls,1);
  const retainedSrc=byId('clip-video').src,retainedLoads=byId('clip-video').loadCalls;
  await refreshCallback();await settle();
  assert.equal(byId('clip-video').src,retainedSrc,'refresh must not reset active playback');
  assert.equal(byId('clip-video').loadCalls,retainedLoads,'refresh must not reload active media');
  assert.equal(calls.filter(call=>call.path.includes('/media')).length,0,'the player source is assigned only after the play action');
  await click(byId('clip-detail-close'));
  assert.equal(byId('clip-video').src,'');
  assert(byId('clip-video').pauseCalls>0);

  await click(findAction('select',clipA.id));
  failAction=true;
  await click(walk(byId('clip-detail-actions')).find(node=>node.textContent==='Aprovar'));
  assert.equal(byId('clip-action-message').hidden,false);
  assert.equal(byId('clip-action-message').textContent,'synthetic action failure');
  assert.equal(fixture.find(item=>item.id===clipA.id).approval,'PENDING_REVIEW');
  failAction=false;
  await click(walk(byId('clip-detail-actions')).find(node=>node.textContent==='Aprovar'));
  assert.equal(fixture.find(item=>item.id===clipA.id).approval,'APPROVED');
  assert.equal(byId('clip-pending-count').textContent,'1');
  assert.equal(byId('clip-approved-count').textContent,'1');
  assert(calls.some(call=>call.path.endsWith('/approve')&&call.opts.method==='POST'));
  const saveReview=walk(byId('clip-detail-actions')).find(node=>node.textContent==='Salvar avaliação');
  assert(saveReview,'detailed review is available after a one-click decision');
  const ratingInput=walk(byId('clip-detail-actions')).find(node=>node.tagName==='input'&&node.name==='clip-rating'&&node.value==='4');
  const categoryInput=walk(byId('clip-detail-actions')).find(node=>node.tagName==='input'&&node.value==='BOM_RALLY');
  assert(ratingInput&&categoryInput,'rating and category controls are present');
  ratingInput.checked=true;categoryInput.checked=true;
  await click(saveReview);
  const reviewCall=calls.find(call=>call.path.endsWith('/review')&&call.opts.method==='POST');
  assert(reviewCall,'detailed review uses the dedicated endpoint');
  const reviewBody=JSON.parse(reviewCall.opts.body);
  assert.equal(reviewBody.decision,'APPROVED');
  assert.equal(reviewBody.rating,4);
  assert.deepEqual(reviewBody.categories,['BOM_RALLY']);
  await click(findAction('select',clipB.id));
  await click(walk(byId('clip-detail-actions')).find(node=>node.textContent==='Rejeitar'));
  assert.equal(fixture.find(item=>item.id===clipB.id).approval,'REJECTED');
  assert.equal(byId('clip-pending-count').textContent,'0');
  assert.equal(byId('clip-rejected-count').textContent,'1');
  assert(calls.some(call=>call.path.endsWith('/reject')&&call.opts.method==='POST'));
  await click(findAction('select',clipC.id));
  const officialActions=walk(byId('clip-detail-actions')).map(node=>node.textContent);
  assert.equal(officialActions.includes('Aprovar'),false,'unavailable review actions are omitted before local media is ready');
  assert.equal(officialActions.includes('Rejeitar'),false,'unavailable review actions are omitted before local media is ready');
  await click(walk(byId('clip-detail-actions')).find(node=>node.textContent==='Solicitar download local'));
  assert.equal(fixture.find(item=>item.id===clipC.id).state,'WAITING_TWITCH');
  assert(calls.some(call=>call.path.endsWith('/retry-download')&&call.opts.method==='POST'));

  failList=true;
  await refreshCallback();await settle();
  assert.equal(byId('clip-alert').hidden,false);
  assert.match(byId('clip-alert').textContent,/indisponível/);
  failList=false;fixture=[];
  await refreshCallback();await settle();
  assert.match(walk(byId('clip-items')).map(node=>node.textContent).join(' '),/Ainda não há cortes/);
  console.log('Synthetic clip filters, selection, actions, local playback, error and empty states passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
