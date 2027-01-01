import test from 'node:test';
import assert from 'node:assert/strict';
import { checkBrowser, reportSummary } from '../src/setup-checks.mjs';

function fixture() {
  const calls = [];
  const env = {
    isSecureContext: true, crossOriginIsolated: true,
    SharedArrayBuffer, WebAssembly, AudioContext: class {}, AudioWorkletNode: class {},
    navigator: { mediaDevices: {}, locks: { request() {} } }, EventSource: class {}, AbortSignal,
    async fetch(path, options) {
      calls.push({ path, ...options });
      const headers = new Headers({
        'content-type': path.endsWith('.html') ? 'text/html; charset=utf-8' :
          path.endsWith('.tgz') ? 'application/octet-stream' :
          path.endsWith('.wasm') ? 'application/wasm' : 'text/javascript',
        'content-length': '1024',
        'content-encoding': 'gzip',
        'cross-origin-embedder-policy': 'require-corp',
      });
      return { headers, ok: true };
    },
  };
  return { env, calls };
}

test('checks only headers on eight local reader resources without starting Keen', async () => {
  const { env, calls } = fixture();
  assert.equal((await checkBrowser(env)).state, 'ready');
  assert.equal(calls.length, 8);
  assert.ok(calls.every(({ method, path }) => method === 'HEAD' && path.startsWith('/keen')));
});

test('collects missing browser capabilities, bad MIME type and inaccessible files together', async () => {
  const { env } = fixture();
  env.crossOriginIsolated = false;
  env.navigator.locks = null;
  const fetch = env.fetch;
  env.fetch = async (path, options) => {
    if (path.endsWith('.tgz')) throw new Error('Timeout');
    const response = await fetch(path, options);
    if (path.endsWith('.wasm')) response.headers.set('content-type', 'text/plain');
    return response;
  };
  const report = await checkBrowser(env);
  assert.equal(report.state, 'error');
  assert.equal(report.notes.length, 4);
  assert.ok(report.notes.some(note => note.includes('isolation')));
  assert.ok(report.notes.some(note => note.includes('Timeout')));
});

test('unverified or irrelevant checks never contribute to the pass count', () => {
  const rows = ['ready', 'error', 'unknown', 'warning', 'unconfigured', 'unexpected'];
  assert.equal(reportSummary(rows.map(state => ({ state }))),
    '1 passed · 1 failed · 1 to review · 2 unverified · 1 not applicable');
});
