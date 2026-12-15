// Offline mock tests; no credentials, Drive access or publishing.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const src = fs.readFileSync('apps-script/TarDispatch.gs', 'utf8');
let queue=[], calls=0, sleeps=0;
const ctx={console:{warn(){}},UrlFetchApp:{fetch(){calls++;const v=queue.shift();if(v instanceof Error)throw v;return {getResponseCode:()=>v};}},Utilities:{sleep(){sleeps++;}}};
vm.createContext(ctx);vm.runInContext(src,ctx);
function reset(items){queue=items;calls=0;sleeps=0;}
reset([new Error('network'),503,200]);
assert.equal(ctx.tarGithub_('test','get','/test').getResponseCode(),200);
assert.equal(calls,3);assert.equal(sleeps,2);
reset([503,503,503]);assert.throws(()=>ctx.tarGithub_('test','get','/test'),/temporarily unavailable/);
assert.equal(calls,3);
reset([401]);assert.throws(()=>ctx.tarReportsToday_('test','2026-01-01'),/HTTP 401/);assert.equal(calls,1);
reset([new Error('response lost'),204]);assert.throws(()=>ctx.tarGithub_('test','post','/test',{}),/temporarily unavailable/);assert.equal(calls,1);assert.equal(sleeps,0);
reset([204]);assert.equal(ctx.tarGithub_('test','post','/test',{}).getResponseCode(),204);assert.equal(calls,1);
console.log('TAR dispatcher retry tests pass');
