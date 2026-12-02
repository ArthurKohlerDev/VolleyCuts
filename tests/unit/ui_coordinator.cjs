const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let now=10000, calls=[];
const native = async (path, options) => { calls.push({path,method:options?.method || 'GET'}); return {ok:true,clone(){return {ok:true}}}; };
const window = {fetch:native};
const context = {window,document:{hidden:false},Map,Date:{now:()=>now},setTimeout(){},Promise};
(async () => {
  vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),context);
  await Promise.all([window.fetch('/api/v1/monitor/status'),window.fetch('/api/v1/monitor/status')]);
  assert.equal(calls.length,1);
  await window.fetch('/api/v1/monitor/status'); assert.equal(calls.length,1);
  now+=1001; await window.fetch('/api/v1/monitor/status'); assert.equal(calls.length,2);
  await window.fetch('/api/v1/monitor/stop',{method:'POST'});
  await window.fetch('/api/v1/monitor/status'); assert.equal(calls.length,4);
  await window.fetch('/api/v1/vision/preview'); await window.fetch('/api/v1/vision/preview'); assert.equal(calls.length,6);
  console.log('Single-flight, cache expiry, write invalidation and preview bypass passed');
})().catch(error => {console.error(error);process.exitCode=1;});
