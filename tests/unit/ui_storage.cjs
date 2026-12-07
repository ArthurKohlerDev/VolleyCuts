const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{constructor(){this.value='';this.disabled=false;this.hidden=false;this.dataset={};this.handlers={};this.textContent='';}addEventListener(type,fn){this.handlers[type]=fn;}reportValidity(){return true;}}
const ids=[...fs.readFileSync(process.argv[3],'utf8').matchAll(/id="([^"]+)"/g)].map(m=>m[1]);
const elements=new Map([...ids,'page-bot'].map(id=>[id,new Element()])),get=id=>elements.get(id),calls=[];
let status={directory:'C:\\local-clips',mp4_directory:'C:\\local-clips\\originals',storage_limit:5*1024**3,min_free_bytes:0.25*1024**3,free_bytes:100*1024**3,used_bytes:1024,active_jobs:0,error:null,message:null},cancelled=false,refresh,offline=false;
async function fetch(path,options={}){calls.push({path,options});if(offline)throw Error('offline');if(path.endsWith('/browse'))return {ok:true,json:async()=>({cancelled,directory:cancelled?null:'D:\\VolleyCuts\\Clipes'})};if(options.method==='PUT'){const body=JSON.parse(options.body);status={...status,...body,mp4_directory:body.directory+'\\originals'};}return {ok:true,json:async()=>structuredClone(status)};}
const context={document:{getElementById:get},window:{addEventListener(){},scheduleRefresh:fn=>{refresh=fn;fn();}},fetch,console};
const settle=async()=>{for(let i=0;i<20;i++)await new Promise(r=>setImmediate(r));};
(async()=>{vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);await settle();
assert(calls.every(c=>c.options.method==='GET'),'loading never changes settings or starts workers');
assert.equal(get('storage-directory').value,status.directory);assert.match(get('storage-free').textContent,/100 GB/);
get('storage-directory').value='D:\\typed';get('storage-form').handlers.input();await refresh();assert.equal(get('storage-directory').value,'D:\\typed');
await get('storage-browse').onclick();assert.equal(get('storage-directory').value,'D:\\VolleyCuts\\Clipes');assert.equal(status.directory,'C:\\local-clips','picker selection alone never saves');
await get('storage-form').handlers.submit({preventDefault(){}});await settle();assert.equal(status.directory,'D:\\VolleyCuts\\Clipes');assert.match(get('storage-feedback').textContent,/Nenhum vídeo existente foi movido/);
status.active_jobs=2;await refresh();assert(get('storage-save').disabled&&get('storage-browse').disabled);assert.match(get('storage-state').textContent,/Aguarde a fila/);
status.active_jobs=0;await refresh();cancelled=true;await get('storage-browse').onclick();assert.equal(status.directory,'D:\\VolleyCuts\\Clipes');assert.match(get('storage-feedback').textContent,/cancelada/);
status.error='local_storage_unavailable';status.message='HD indisponível; reconecte a unidade.';status.free_bytes=null;await refresh();assert.match(get('storage-state').textContent,/HD indisponível/);assert.match(get('storage-free').textContent,/indisponível/);
offline=true;await refresh();assert(get('storage-save').disabled);assert(calls.every(c=>c.path.startsWith('/api/v1/bot/storage')));
console.log('Storage UI: explicit save, picker/cancel, dirty edits, active jobs and unavailable disk passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
