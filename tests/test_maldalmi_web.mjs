// Integration test using the real running C engine. Waits for one 30-second turn.
import assert from 'node:assert/strict';
const origin = 'http://localhost:8000';
async function call(action, token='', data={}, expected=200) {
    const r = await fetch(origin+'/api/maldalmi/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Maldalmi-Session':token},body:JSON.stringify(data)});
    const body = await r.json(); assert.equal(r.status,expected,JSON.stringify(body)); return body;
}
let a = await call('start');
const b = await call('start');
assert.notEqual(a.sessionId,b.sessionId);
assert.deepEqual(a.life,[3,3]); assert.equal(a.turn,0); assert.equal(a.turnSeconds,30);
await call('state','invalid',{},404);
await call('submit',a.sessionId,{word:'abc',revision:0},400);
let result=await call('submit',a.sessionId,{word:a.base,revision:0});
assert.equal(result.status,'base'); assert.deepEqual(result.life,[3,3]); assert.equal(result.turn,0);
result=await call('submit',a.sessionId,{word:'쀍쀍쀍쀍',revision:0});
assert.equal(result.status,'unknown'); assert.equal(result.history.length,0);
const similar=await fetch(origin+'/api/dictionary/similar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:a.base})}).then(r=>r.json());
const word=similar.results.map(r=>r.word.replace(/[-^]/g,'')).find(w=>/^[가-힣]+$/.test(w)&&!w.includes(a.base));
assert.ok(word);
a=await call('submit',a.sessionId,{word,revision:0});
assert.equal(a.status,'pass'); assert.equal(a.turn,1); assert.equal(a.success[0],1);
await call('submit',a.sessionId,{word,revision:0},409);
result=await call('submit',a.sessionId,{word,revision:1});
assert.equal(result.status,'duplicate'); assert.equal(result.turn,1);
const recovered=await call('state',a.sessionId);
assert.deepEqual(recovered.history,a.history);
assert.equal((await call('state',b.sessionId)).history.length,0);
console.log('PASS initialization, isolation, validation, C success, duplicate, stale revision, recovery');
let failures = 0;
for (const candidate of ['수소','삼각형','은행','나사','산소','연필','컴퓨터','정치','음악','우주','경제','기차','축구','요리','원자']) {
    if (a.finished) break;
    const before = a.life[a.turn], player = a.turn;
    a = await call('submit',a.sessionId,{word:candidate,revision:a.revision});
    if (a.status === 'fail') { assert.equal(a.life[player],before-1); failures++; }
}
assert.ok(failures > 0, 'Expected at least one below-threshold word');
assert.equal(a.finished,true,'Expected LIFE exhaustion');
assert.equal(a.endReason,1);
console.log('PASS below-threshold LIFE loss and LIFE-exhaustion result');
await new Promise(resolve=>setTimeout(resolve,31000));
const expired=await call('state',b.sessionId);
assert.equal(expired.finished,true); assert.equal(expired.endReason,2); assert.equal(expired.winner,1);
result=await call('submit',b.sessionId,{word:'바다',revision:0});
assert.equal(result.status,'finished'); assert.equal(result.history.length,0);
const restarted=await call('start',b.sessionId);
assert.deepEqual(restarted.life,[3,3]); assert.equal(restarted.finished,false);
await call('state',b.sessionId,{},404);
console.log('PASS server timeout, late submission, restart and old-token invalidation');
