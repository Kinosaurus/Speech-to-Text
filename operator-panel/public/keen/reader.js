// A fresh frame owns the SDK and its Web Audio overrides for one 14-minute run.
// Python captures the selected device once. The frame gets only that stream.
const id = new URLSearchParams(location.search).get('id');
const query = '?id=' + encodeURIComponent(id);
const sampleRate = 16000;
let generation = 0;
let sdk, input, source, heartbeat, listeningState, panelContext;
let ready = false;
let stopped = false;
let nextFrame = 0;
let lastPacket = 0;
let lastClock = -1;
let pending = Promise.resolve();

async function send(type, fields = {}, eventGeneration = generation) {
  const response = await fetch('/api/keen/event', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, generation: eventGeneration, type, ...fields }),
    signal: AbortSignal.timeout(2500),
  });
  if (!response.ok) throw new Error('Panel rejected the KeenASR event (' + response.status + ').');
}

function close() {
  if (stopped) return;
  stopped = true;
  ready = false;
  clearInterval(heartbeat);
  source?.close();
  for (const ctx of new Set([panelContext, input?.context])) {
    if (ctx && ctx.state !== 'closed') ctx.close().catch(() => {});
  }
}

function fail(error) {
  if (stopped) return;
  close();
  send('failed', { reason: String(error.message || error).slice(0, 180) }).catch(() => {});
}

function usePanelAudio() {
  // The SDK expects a MediaStream and constructs its own audio context.
  // Inject PCM into that exact clock to avoid resampling or capturing twice.
  panelContext = new AudioContext({ sampleRate });
  let destination;
  navigator.mediaDevices.getUserMedia = async constraints => {
    if (!constraints?.audio || constraints.video) throw new Error('Expected panel audio.');
    destination = panelContext.createMediaStreamDestination();
    return destination.stream;
  };
  AudioContext.prototype.createMediaStreamSource = function (stream) {
    if (!destination || stream !== destination.stream) throw new Error('Unexpected KeenASR input.');
    input = this.createGain();
    input.channelCount = 1;
    input.channelCountMode = 'explicit';
    return input;
  };

  // On a browser that blocks autoplay, let the operator explicitly enable
  // the SDK's audio context via a click in the parent panel.
  const resume = AudioContext.prototype.resume;
  AudioContext.prototype.resume = async function () {
    const status = blocked => {
      if (!stopped) parent.postMessage({ type: 'keen-audio', id, blocked }, location.origin);
    };
    const timer = setTimeout(() => status(true), 500);
    window.enableKeenAudio = () => resume.call(this).catch(fail);
    try {
      await resume.call(this);
    } finally {
      clearTimeout(timer);
      status(false);
    }
  };
  return panelContext.resume();
}

function playPacket(event) {
  if (!ready || stopped) return;
  const pcm = atob(event.data);
  const ctx = input.context;
  if (!pcm.length || pcm.length % 2) throw new Error('Invalid panel audio.');
  if (nextFrame - ctx.currentTime > 0.5) throw new Error('KeenASR audio fell behind.');
  const audio = ctx.createBuffer(1, pcm.length / 2, sampleRate);
  const channel = audio.getChannelData(0);
  for (let i = 0; i < pcm.length; i += 2) {
    const sample = pcm.charCodeAt(i) | (pcm.charCodeAt(i + 1) << 8);
    channel[i / 2] = (sample >= 32768 ? sample - 65536 : sample) / 32768;
  }
  const node = ctx.createBufferSource();
  node.buffer = audio;
  node.connect(input);
  // Schedule consecutive packets without inserting silence between them.
  if (nextFrame < ctx.currentTime + 0.008) nextFrame = ctx.currentTime + 0.048;
  node.start(nextFrame);
  nextFrame += audio.duration;
  lastPacket = performance.now();
}

function checkAudio() {
  if (!ready || stopped) return;
  const ctx = input.context;
  if (ctx.state !== 'running' || ctx.currentTime <= lastClock || sdk.getRecognizerState() !== listeningState) {
    throw new Error('KeenASR stopped listening.');
  }
  if (lastPacket && performance.now() - lastPacket > 4000) throw new Error('Panel audio stopped.');
  lastClock = ctx.currentTime;
  send('heartbeat').catch(fail);
}

async function listen() {
  // The panel owns the 14-minute deadline, including across page jumps.
  // A child pausing before or during the story should not end the stream.
  sdk.setVADParameters({ timeoutForNoSpeech: 840, timeoutEndSilenceForGoodMatch: 840,
    timeoutEndSilenceForAnyMatch: 840, timeoutMaxDuration: 840 });
  let turn = generation;
  sdk.onFinalResponse = () => {
    if (turn === generation) fail(new Error('KeenASR ended the stream.'));
  };
  sdk.onPartialResult = result => {
    // An empty revision withdraws speech that may still be awaiting release.
    if (!ready || stopped || turn !== generation || typeof result?.text !== 'string') return;
    const text = result.text;
    // Preserve callback order even if HTTP responses complete out of order.
    pending = pending.then(() => {
      if (turn === generation && ready && !stopped) return send('partial', { text }, turn);
    }).catch(fail);
  };
  await sdk.startListening();
  if (stopped) return;
  const ctx = input?.context;
  if (ctx?.sampleRate !== sampleRate || ctx.state !== 'running') {
    throw new Error('KeenASR audio did not start at 16 kHz.');
  }
  // Keep standby recognition in charge until the new audio clock advances.
  // A context can briefly report "running" before it processes its first frame.
  listeningState = sdk.RecognizerState?.LISTENING ?? sdk.getRecognizerState();
  const start = ctx.currentTime;
  const deadline = performance.now() + 1500;
  while (!stopped && ctx.currentTime <= start && performance.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  if (stopped) return;
  if (ctx.state !== 'running' || ctx.currentTime <= start || sdk.getRecognizerState() !== listeningState) {
    throw new Error('KeenASR did not start listening.');
  }
  turn = generation;
  lastClock = ctx.currentTime;
  lastPacket = nextFrame = 0;
  ready = true;
  await send('ready');
}

async function reset(event) {
  const next = Number(event.data);
  if (!Number.isSafeInteger(next) || next < 0) throw new Error('Invalid reading position.');
  if (next <= generation || stopped) return;
  generation = next;
  if (!ready) return;
  // Drain the old decoder before accepting any audio or results for the
  // new page. Keep the same SDK instance, decoding graph and session clock.
  ready = false;
  // Manual stop resolves without a final recognition callback.
  await sdk.stopListening();
  if (!stopped) await listen();
}

async function run() {
  if (!window.crossOriginIsolated) throw new Error('KeenASR needs an isolated local panel.');
  const response = await fetch('/api/keen/book' + query, { cache: 'no-store' });
  if (!response.ok) throw new Error('Could not load the reading passage.');
  const book = await response.json();
  if (stopped) return;
  generation = book.generation ?? 0;
  source = new EventSource('/api/keen/audio' + query);
  source.onmessage = playPacket;
  source.addEventListener('reset', event => reset(event).catch(fail));
  source.onerror = () => fail(new Error('KeenASR lost the local audio stream.'));
  const opened = new Promise(resolve => { source.onopen = resolve; });
  sdk = (await import('/keen-sdk/keenasr-web.js')).default;
  if (stopped) return;
  await usePanelAudio();
  await sdk.requestMicrophoneAccess(() => {});
  await sdk.initialize({
    asrBundleURL: new URL('/keen-sdk/models/keenAK3m-nnet3chain-en-us.tgz', location.href),
    onCoreReady() {}, onASRBundleReady() {},
  });
  const built = await sdk.createDecodingGraphFromPhrases('reading', [book.text],
    { speakingTaskType: sdk.SpeakingTask.ORAL_READING });
  if (!built) throw new Error('KeenASR could not prepare this book.');
  await sdk.prepareForListeningWithDecodingGraphWithName('reading');
  await opened;
  if (stopped) return;
  await listen();
  if (!stopped) heartbeat = setInterval(checkAudio, 1000);
}

window.addEventListener('pagehide', close);
window.addEventListener('error', event => fail(new Error(event.message || 'KeenASR failed.')));
window.addEventListener('unhandledrejection', event => fail(event.reason || 'KeenASR failed.'));

// Only one tab may feed events into this reading session.
if (id) {
  navigator.locks.request('pod-keen-' + id, { ifAvailable: true }, async lock => {
    if (!lock) return;
    await run();
    await new Promise(resolve => window.addEventListener('pagehide', resolve, { once: true }));
  }).catch(fail);
}
