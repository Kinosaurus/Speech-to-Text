import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { createContext, runInContext, Script } from 'node:vm';

const reader = new Script(readFileSync(new URL('../public/keen/reader.js', import.meta.url), 'utf8'));

// One isolated reader frame. Replace the SDK and its input without opening a
// microphone, loading the model or contacting the live panel.
function frame(id) {
  const events = [];
  const audio = {
    sampleRate: 16000, state: 'running', currentTime: 0,
    async close() { this.state = 'closed'; },
  };
  const recognizer = {
    RecognizerState: { LISTENING: 1 },
    getRecognizerState: () => 1,
    setVADParameters() {},
    async startListening() {},
  };
  let now = 0, wake;
  const scope = createContext({
    audio, recognizer, AbortSignal, URLSearchParams, clearInterval,
    location: { search: '?id=' + id },
    navigator: { locks: { request: async () => {} } },
    window: { addEventListener() {} },
    performance: { now: () => now },
    setTimeout(callback) { wake = callback; },
    async fetch(path, { body }) {
      assert.equal(path, '/api/keen/event');
      events.push(JSON.parse(body));
      return { ok: true };
    },
  });
  reader.runInContext(scope);
  const api = runInContext('sdk = recognizer; input = { context: audio }; ({ listen, close })', scope);
  return {
    ...api, events, recognizer, audio,
    tick(seconds = .02) {
      now += 2000;
      audio.currentTime += seconds;
      wake();
    },
  };
}

test('standby keeps control until a fresh reader has a working audio clock', async () => {
  const next = frame('next');
  const startup = next.listen();
  await setImmediate();
  assert.deepEqual(next.events, []);
  next.tick();
  await startup;
  assert.deepEqual(next.events, [{ id: 'next', generation: 0, type: 'ready' }]);
  next.recognizer.onPartialResult({ text: 'a pending cue' });
  next.close();
  await setImmediate();
  assert.equal(next.audio.state, 'closed');
  assert.equal(next.events.length, 1);
});

test('retiring a frame during startup suppresses late ready and partial callbacks', async () => {
  const old = frame('old');
  const startup = old.listen();
  await setImmediate();
  old.close();
  old.tick();
  await startup;
  old.recognizer.onPartialResult({ text: 'late result' });
  await setImmediate();
  assert.deepEqual(old.events, []);
});

test('a stalled clock or inactive recognizer cannot announce readiness', async () => {
  for (const stalled of [true, false]) {
    const next = frame('next');
    if (!stalled) next.recognizer.getRecognizerState = () => 0;
    const startup = next.listen();
    await setImmediate();
    next.tick(stalled ? 0 : .02);
    await assert.rejects(startup, /did not start listening/);
    assert.deepEqual(next.events, []);
  }
});
