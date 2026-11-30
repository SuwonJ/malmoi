// Run against the local server: node tests/test_dictionary_web.mjs
import assert from 'node:assert/strict';
const base = 'http://localhost:8000';
async function request(action, body, expected = 200, origin = base) {
    const response = await fetch(base + '/api/dictionary/' + action, {
        method:'POST', headers:{'Content-Type':'application/json', Origin:origin}, body:JSON.stringify(body)
    });
    const result = await response.json();
    assert.equal(response.status, expected, JSON.stringify(result));
    return result;
}
const found = await request('search', {query:'아주 가늘게 내리는 비'});
assert.ok(found.results.length > 0);
assert.ok(found.results.every(r => r.word && r.definition && Number.isFinite(r.score)));
assert.ok(found.results.every((r,i,a) => i === 0 || a[i-1].score >= r.score));
console.log('PASS reverse dictionary:', found.results.slice(0,3).map(r=>r.word).join(', '));
const similar = await request('similar', {query:'이슬비'});
assert.ok(similar.results.length > 0);
assert.ok(similar.results.every(r => r.word !== '이슬비'));
console.log('PASS similar words');
const bridge = await request('bridge', {query:'이슬비',target:similar.results[0].word});
assert.ok(bridge.results.length >= 2);
assert.equal(bridge.results[0].word, '이슬비');
assert.equal(bridge.results.at(-1).word, similar.results[0].word);
console.log('PASS word bridge');
await request('search', {query:''}, 400);
await request('search', {query:123}, 400);
await request('search', {query:'a\0b'}, 400);
await request('search', {query:'가'.repeat(3000)}, 400);
await request('similar', {query:'없는단어xyz98765'}, 400);
await request('bridge', {query:'이슬비'}, 400);
await request('search', {query:'비'}, 403, 'https://untrusted.invalid');
assert.equal((await fetch(base + '/health')).status, 200);
console.log('PASS invalid input, unknown word, origin restriction, health');
