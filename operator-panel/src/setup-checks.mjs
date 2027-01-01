// Exercise the local delivery path without starting an SDK trial or acquiring audio.
const files = [
  ['/keen/index.html', 'text/html'],
  ['/keen/reader.js', 'text/javascript'],
  ['/keen-sdk/keenasr-web.js', 'text/javascript'],
  ['/keen-sdk/KeenASRCore.js', 'text/javascript'],
  ['/keen-sdk/KeenASRCore.aw.js', 'text/javascript'],
  ['/keen-sdk/KeenASRCore.ww.js', 'text/javascript'],
  ['/keen-sdk/KeenASRCore.wasm', 'application/wasm'],
  ['/keen-sdk/models/keenAK3m-nnet3chain-en-us.tgz', 'application/octet-stream'],
];

export async function checkBrowser(env = window) {
  const capabilities = [
    ['secure local context', env.isSecureContext],
    ['cross-origin isolation', env.crossOriginIsolated],
    ['shared memory', env.SharedArrayBuffer],
    ['WebAssembly', env.WebAssembly],
    ['Web Audio', env.AudioContext],
    ['audio worklets', env.AudioWorkletNode],
    ['media devices', env.navigator.mediaDevices],
    ['Web Locks', env.navigator.locks?.request],
    ['audio event stream', env.EventSource],
    ['request timeouts', env.AbortSignal?.timeout],
  ];
  const missing = capabilities.filter(([, present]) => !present).map(([name]) => name);
  const problems = await Promise.all(files.map(async ([path, type]) => {
    try {
      const response = await env.fetch(path, {
        method: 'HEAD', cache: 'no-store', signal: env.AbortSignal.timeout(5000),
      });
      if (!response.ok) return `${path} · HTTP ${response.status}`;
      if (response.headers.get('content-type')?.split(';')[0] !== type) return path + ' · wrong content type';
      if (!(Number(response.headers.get('content-length')) > 0)) return path + ' · missing size or empty file';
      if (path.endsWith('.tgz') && response.headers.get('content-encoding') !== 'gzip') {
        return path + ' · missing gzip encoding';
      }
      if (path.endsWith('.html') && response.headers.get('cross-origin-embedder-policy') !== 'require-corp') {
        return path + ' · missing isolation header';
      }
    } catch (error) {
      return path + ' · ' + error.message;
    }
  }));
  const failures = problems.filter(Boolean);
  const notes = [...missing.map(feature => 'Missing ' + feature), ...failures];
  return {
    id: 'browser', label: 'KeenASR in this browser', notes,
    state: notes.length ? 'error' : 'ready',
    summary: notes.length ? 'Browser or local files need attention' : 'Browser features and file headers verified',
    detail: notes.length
      ? 'Use the local panel in Chrome or Edge. Check the SDK folder and rebuild the panel if reader files are missing.'
      : `This tab supports shared memory, Web Audio and isolated workers. All ${files.length} local resources responded. The SDK starts only with a reading.`,
  };
}

export function reportSummary(items) {
  const counts = { ready: 0, error: 0, warning: 0, unknown: 0, unconfigured: 0 };
  for (const item of items) {
    counts[Object.hasOwn(counts, item.state) ? item.state : 'unknown']++;
  }
  return Object.entries(counts).filter(([, n]) => n).map(([key, n]) => {
    const status = { ready: 'passed', error: 'failed', warning: 'to review', unknown: 'unverified', unconfigured: 'not applicable' };
    return n + ' ' + status[key];
  }).join(' · ');
}
