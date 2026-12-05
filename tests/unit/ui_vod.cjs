const fs=require('fs'),vm=require('vm'),assert=require('assert');
const nodes=new Map(),requests=[];
class Node {
  constructor(){this.value='';this.checked=false;this.textContent='';this.children=[];this.handlers={};}
  addEventListener(type,handler){this.handlers[type]=handler;}
  appendChild(node){this.children.push(node);}
}
const get=id=>{if(!nodes.has(id))nodes.set(id,new Node());return nodes.get(id);};
let remoteDenied=true;
let status={active:false,job:{state:'SUCCEEDED',duration:120,progress:100,detected:8,approved:2,selected:2,generated:2}};
const fetch=async(url,options)=>{
  requests.push({url,options});
  let data={};
  if(url.endsWith('/status')||url.endsWith('/start')||url.endsWith('/cancel'))data=status;
  if(url.endsWith('/profiles'))data={profiles:[{id:'saved',name:'Meu perfil'}]};
  if(url.endsWith('/storage'))data={mp4_directory:'D:/clips/originals'};
  if(url.endsWith('/candidates'))data={candidates:[{event_pts:50,score:67,selection:'SELECTED',start:25,end:55}]};
  if(url.endsWith('/twitch/start')&&remoteDenied)return {ok:false,json:async()=>({detail:'invalid_vod_url'})};
  return {ok:true,json:async()=>data};
};
let refresh;
const context={document:{getElementById:get,createElement:()=>new Node()},fetch,window:{scheduleRefresh:f=>{refresh=f;}}};
vm.runInNewContext(fs.readFileSync('src/volleycuts/web/static/vod.js','utf8'),context);
(async()=>{
  await new Promise(resolve=>setImmediate(resolve));
  await refresh();
  assert(get('vod-counts').textContent.includes('8 momentos'));
  assert(get('vod-destination').textContent.includes('D:/clips/originals'));
  assert.equal(get('vod-profile').children[0].value,'saved');
  get('vod-file').value='C:/authorized.mp4';get('vod-profile').value='saved';get('vod-limit').value='10';get('vod-duration').value='30';get('vod-consent').checked=true;
  await get('vod-start').handlers.click();
  const body=JSON.parse(requests.find(r=>r.url.endsWith('/start')).options.body);
  assert.deepEqual(body,{source:'C:/authorized.mp4',profile_id:'saved',limit:10,duration:30,consent:true,repeat:false});
  await get('vod-comparison').handlers.click();
  assert(get('vod-candidates').textContent.includes('67/100 | SELECTED'));
  await get('vod-analyze').handlers.click();
  const message=get('vod-feedback').textContent;assert(message.includes('link'));
  await refresh();assert.equal(get('vod-feedback').textContent,message);
  remoteDenied=false;get('vod-url').value='https://www.twitch.tv/videos/1234';
  await get('vod-analyze').handlers.click();
  const remote=JSON.parse(requests.filter(r=>r.url.endsWith('/twitch/start')).at(-1).options.body);
  assert.equal(remote.url,'https://www.twitch.tv/videos/1234');assert.equal(remote.limit,10);assert.equal(remote.profile_id,'saved');assert(!('source' in remote));
  status={...status,active:true};await refresh();
  assert(get('vod-start').disabled&&!get('vod-cancel').disabled);
  await get('vod-cancel').handlers.click();
  assert(requests.some(r=>r.url.endsWith('/cancel')&&r.options.method==='POST'));
  console.log('VOD DOM: configuration, submission, comparison, error persistence, cancel passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
