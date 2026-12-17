import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const source = readFileSync(new URL('../../data/packages/installed/tools/public-files/site/worker.js', import.meta.url));
const {default: worker} = await import('data:text/javascript;base64,' + source.toString('base64'));

test('public page forwards only the declared routes and caches only immutable files', async t => {
  const calls = [], cache = new Map();
  const env = {
    ORIGIN_BASE: 'https://origin.invalid', SHOWCASE_SECRET:'fixture',
    BUCKET: {
      get: async key => cache.get(key),
      put: async (key, body) => cache.set(key, {uploaded:new Date(), body}),
    },
  };
  const ctx = {waitUntil(){}};
  const send = (path, init) => worker.fetch(new Request('https://site.invalid/p/' + path, init), env, ctx);
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    const path = new URL(url).pathname;
    calls.push(path);
    assert.equal(init.headers['X-Showcase-Secret'], 'fixture');
    if (init.method === 'POST') {
      assert.equal(init.headers['X-Client-Ip'], '192.0.2.9');
      assert.equal(await init.body.text(), 'sample');
    }
    if (path.endsWith('missing')) return new Response('missing', {status:404});
    const mime = path.includes('/shell/') ? 'application/javascript' : 'image/jpeg';
    return new Response('ok', {headers:{'content-type':mime}});
  });
  const post = {method:'POST', body:'sample', headers:{'cf-connecting-ip':'192.0.2.9'}};
  assert.equal((await send('abc123/blob', {...post,headers:{'content-length':20971521}})).status,413);
  assert.equal((await send('abc123/admin')).status,404);
  assert.equal((await send('abc123/run')).status,404);
  assert.equal(calls.length,0);
  for (const path of ['abc123/', 'abc123/run', 'abc123/blob']) {
    const r = await send(path, path.endsWith('/') ? {} : post);
    assert.equal(r.status,200);
    assert.equal(r.headers.get('cache-control'),'no-store');
  }
  assert.deepEqual(calls,['/pub/page/abc123','/pub/run/abc123','/pub/blob/abc123']);
  assert.equal(cache.size,0);
  assert.equal((await send('missing/')).status,404);
  const asset = '_shell/' + 'a'.repeat(64) + '.js', photo = 'abc123/blob/'+'b'.repeat(32);
  for (const path of [asset,photo]) {
    const n = calls.length;
    const r = await send(path);
    assert.equal(r.status,200);
    assert.match(r.headers.get('cache-control'),path===asset ? /immutable/ : /86400/);
    assert.equal(await (await send(path)).text(),'ok');
    assert.equal(calls.length,n+1);
  }
  for (const item of cache.values()) item.uploaded = new Date(0);
  const n = calls.length;
  await send(asset);
  await send(photo);
  assert.equal(calls.length,n+1);
  assert.equal(calls.at(-1),'/pub/blob/abc123/'+'b'.repeat(32));
});
