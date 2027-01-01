import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { RotateCw } from 'lucide-react';
import { BookIntakeDemo } from './book-intake-demo.jsx';
import { BookLabels } from './book-labels.jsx';
import { listenForBookScans } from './book-scanner.mjs';
import { WallEditor } from './wall-editor.jsx';
import './styles.css';
import { SetupCheck } from './setup-check.jsx';
import { checkBrowser } from './setup-checks.mjs';

const defaults = { passage: 'sample', model: 'nemotron', nemotron_mode: 'keen', microphone: 'default', hints: true, strength: 'medium', save: false };
const activePhases = ['preparing', 'starting', 'listening', 'jumping', 'resetting', 'ending'];
const phases = {
  idle: 'Idle',
  preparing: 'Preparing book',
  starting: 'Connecting',
  listening: 'Listening',
  jumping: 'Changing page',
  resetting: 'Resetting experience',
  ending: 'Ending session',
  ended: 'Session ended',
  error: 'Session interrupted',
};
const wordLabels = {
  exact: 'Exact match',
  spelling: 'Similar spelling or word form',
  sound: 'Similar sound',
  split: 'Split word',
  article_waived: 'Forgiven article',
  omitted: 'Missing word · no credit',
  unmatched: 'No word credit',
};
const playbackLabels = {
  mapmap: 'MapMap projection',
  local_sound: 'Local sound',
  tracking: 'Tracking only',
};

async function request(path, body, signal) {
  const response = await fetch(path, {
    signal,
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });
  if (!response.headers.get('Content-Type')?.includes('application/json')) {
    if (path === '/api/session/reset' && response.status === 404) {
      throw new Error('Restart the Reading Pod panel server to enable Reset experience.');
    }
    throw new Error('The local panel server did not respond. Check that it is running.');
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'The request failed.');
  return data;
}

function Toggle({ label, description, checked, onChange, disabled }) {
  return (
    <label className="toggle">
      <span>
        <strong>{label}</strong>
        <small>{description}</small>
      </span>
      <input type="checkbox" role="switch" checked={checked} onChange={onChange} disabled={disabled} />
    </label>
  );
}

const nemotronModes = {
  keen: {
    label: 'KeenASR Full E',
    description: 'KeenASR restarts every 14 minutes. Nemotron + Pasketti follow the reading until KeenASR is ready again.',
    noHints: 'KeenASR uses the full book and restarts every 14 minutes. Nemotron + Pasketti cover each restart without phrase boosts.',
  },
  dual: {
    label: 'Nemotron · Dual + ending + A+B',
    description: 'Checks endings with full and short hints. Can recover one-word cues and partial pronunciations.',
    noHints: 'Reading hints are off. Both decoders run without phrase boosts, which limits recovery.',
  },
  original: {
    label: 'Nemotron · Original 1.3',
    description: 'Uses one decoder with full phrases at boost 1.3.',
    noHints: 'Reading hints are off. The single decoder runs without the 1.3 phrase boost.',
  },
};

function RecognitionMode({ models, selection, onChange }) {
  // One operator choice can configure both the server and its reading mode.
  const model = models.find(({ id }) => id === selection.model);
  const mode = selection.nemotron_mode ?? defaults.nemotron_mode;
  const selected = model?.id === 'nemotron' ? nemotronModes[mode] : null;
  const value = selected ? `nemotron:${mode}` : selection.model;
  return (
    <label className="field">
      <span>Recognition mode</span>
      <select value={value} aria-describedby="recognition-help" onChange={(event) => {
        const [model, nemotron_mode] = event.target.value.split(':');
        onChange({ model, nemotron_mode });
      }}>
        {models.some(({ id }) => id === 'nemotron') && Object.entries(nemotronModes).map(([id, { label }]) => (
          <option key={id} value={`nemotron:${id}`}>{label}</option>
        ))}
        {models.filter(({ id }) => id !== 'nemotron').map(({ id, label }) => (
          <option key={id} value={id}>{label}</option>
        ))}
      </select>
      <small id="recognition-help">
        {selected ? (selection.hints ? selected.description : selected.noHints)
          : model && `Local recognition server · port ${model.port}`}
      </small>
    </label>
  );
}

function KeenSession({ keen, restartDisabled, onRestart }) {
  const frame = useRef(null);
  const [needsAudio, setNeedsAudio] = useState(false);
  const fallback = keen.engine === 'fallback';
  const restarting = keen.engine === 'restarting';
  const usingStandby = fallback || restarting;
  const running = keen.engine === 'keen';
  const canRestart = running || (fallback && keen.can_restart === true);
  const seconds = Math.max(0, Math.ceil(keen.remaining_s ?? 0));
  const remaining = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
  const hasPasketti = keen.pasketti === 'ready';
  const backup = hasPasketti ? 'Nemotron + Pasketti' : 'Nemotron';
  const warning = (usingStandby && !hasPasketti) || keen.pasketti?.startsWith('unavailable');

  useEffect(() => {
    function audioStatus(event) {
      if (event.origin === location.origin && event.source === frame.current?.contentWindow &&
          event.data?.type === 'keen-audio' && event.data.id === keen.id) setNeedsAudio(event.data.blocked);
    }
    window.addEventListener('message', audioStatus);
    return () => window.removeEventListener('message', audioStatus);
  }, [keen.id]);

  return (
    <div className={`keen-status${warning ? ' warning' : ''}`}>
      {keen.id && !fallback && (
        <iframe ref={frame} src={`/keen/index.html?id=${encodeURIComponent(keen.id)}`}
          hidden title="KeenASR recognizer" allow="autoplay; microphone 'none'" />
      )}
      <strong role="status">
        {usingStandby ? backup
          : running ? 'KeenASR Full E' : 'Starting KeenASR…'}
        {restarting && ' · Restarting KeenASR…'}
      </strong>
      {running && <span>Next KeenASR restart in {remaining}</span>}
      {canRestart && keen.id && <>
        <button type="button" className="keen-restart" disabled={restartDisabled}
          aria-describedby="keen-restart-help" onClick={onRestart}>
          <RotateCw size={15} aria-hidden="true" />Restart KeenASR
        </button>
        <span id="keen-restart-help">{backup} {hasPasketti ? 'keep' : 'keeps'} your place during restart. Effects won’t replay.</span>
      </>}
      {keen.pasketti && (!usingStandby || !hasPasketti) && <span>Pasketti {keen.pasketti}</span>}
      {keen.reason && <span>{keen.reason}</span>}
      {needsAudio && !fallback && (
        <button type="button" className="start" onClick={() => frame.current?.contentWindow?.enableKeenAudio?.()}>
          Enable KeenASR audio
        </button>
      )}
    </div>
  );
}

function PageJump({ pages, currentPage, disabled, onJump }) {
  const [target, setTarget] = useState('');
  return (
    <fieldset className="page-jump" disabled={disabled}>
      <legend>{currentPage == null ? 'Reading position' : `Current page ${currentPage}`}</legend>
      <div className="page-jump-actions">
        <select aria-label="Jump to page" value={target} onChange={(event) => setTarget(event.target.value)}>
          <option value="">Select page</option>
          {pages.map((page) => <option key={page} value={page}>Page {page}</option>)}
        </select>
        <button type="button" disabled={!target} aria-describedby="page-jump-help" onClick={() => {
          onJump(Number(target));
          setTarget('');
        }}>Jump to page</button>
      </div>
      <small id="page-jump-help">The mic briefly reconnects and a new transcript starts.
        Wait for <strong>Listening</strong> before reading. Played cues won’t repeat until you reset the experience.</small>
    </fieldset>
  );
}

function MicrophoneMeter({ listening }) {
  const [level, setLevel] = useState(null);
  const [quiet, setQuiet] = useState(false);

  useEffect(() => {
    if (!listening) return;
    const stream = new EventSource('/api/microphone-level');
    let quietSince = null;
    function update(db) {
      setLevel(db);
      const now = performance.now();
      quietSince = db !== null && db <= -54 ? (quietSince ?? now) : null;
      setQuiet(quietSince !== null && now - quietSince >= 5000);
    }
    stream.onmessage = (event) => update(JSON.parse(event.data));
    stream.onerror = () => update(null);
    return () => {
      stream.close();
      update(null);
    };
  }, [listening]);

  const live = listening && level !== null;
  const label = !listening ? 'Off' : !live ? 'Waiting for audio' :
    level === -60 ? '≤ −60 dBFS' : `${level} dBFS`;
  const warning = !live ? '' : quiet ? 'Very low input. Check the mic if you’re speaking.' :
    level >= -1 ? 'Near clipping. Lower the mic gain.' : '';
  return (
    <div className="mic-meter">
      <div className="mic-meter-label">
        <strong>Input level</strong>
        <span>{label}</span>
      </div>
      <div className="mic-meter-track" role="meter" aria-label="Microphone peak level"
        aria-valuemin={-60} aria-valuemax={0} aria-valuenow={live ? level : -60} aria-valuetext={label}>
        <div style={{ transform: `scaleX(${live ? -level / 60 : 1})` }} />
      </div>
      {warning && <small role="status">{warning}</small>}
    </div>
  );
}

function OutputLayout({ disabled, onLayout, wallProject }) {
  const [width, setWidth] = useState('1024');
  const [height, setHeight] = useState('768');
  function fit(event) {
    event.preventDefault();
    onLayout({ mode: 'fit', width: Number(width), height: Number(height) });
  }
  return (
    <details className="output-layout">
      <summary>Output layout</summary>
      <div className="preflight-controls output-actions">
        <button type="button" disabled={disabled} onClick={() => onLayout({ mode: 'auto' })}>Fit output</button>
        <button type="button" disabled={disabled} onClick={() => onLayout({ mode: 'original' })}>Restore original</button>
        {wallProject && <WallEditor disabled={disabled} project={wallProject} request={request} />}
      </div>
      <details className="manual-layout">
        <summary>Manual dimensions</summary>
        <form onSubmit={fit}>
          <fieldset disabled={disabled}>
            <div className="output-dimensions">
              <label>Width (px)<input type="number" min="240" max="8192" required value={width} onChange={(event) => setWidth(event.target.value)} /></label>
              <label>Height (px)<input type="number" min="240" max="8192" required value={height} onChange={(event) => setHeight(event.target.value)} /></label>
            </div>
            <button type="submit" disabled={disabled}>Fit manual size</button>
          </fieldset>
        </form>
      </details>
    </details>
  );
}

function ProjectionControls({ projection, silverSeedTest, transition, cues, layout, wallProject, disabled, message,
  sceneDirectory, sceneUpdate, sceneAction, onSceneAction, onTest, onReset, onTransition, onPreview, onLayout }) {
  const showSilverSeedTest = silverSeedTest && cues.length <= 1;
  if (!projection && !message) return null;
  return (
    <section className="preflight" aria-labelledby="projection-title">
      <h3 id="projection-title">Projection controls</h3>
      {sceneDirectory && (
        <fieldset className="scene-library" disabled={disabled}>
          <legend>Scene library</legend>
          <p>Drop MP4, MOV, WebM, PNG, or JPEG files in this folder. Save and close MapMap before importing.</p>
          <code>{sceneDirectory}</code>
          <div className="preflight-controls">
            <button type="button" onClick={() => onSceneAction('import')}>
              {sceneAction === 'import' ? 'Importing…' : 'Import scenes'}
            </button>
            <button type="button" onClick={() => onSceneAction('apply-layout')}>
              {sceneAction === 'apply-layout' ? 'Applying layout…' : 'Apply wall layout to all scenes'}
            </button>
          </div>
          {sceneUpdate && (
            <p role="status">
              {sceneUpdate.imported
                ? (sceneUpdate.imported.length ? `Imported ${sceneUpdate.imported.length}.` : 'No new scenes imported.')
                : `Wall layout applied to ${sceneUpdate.updated} scenes.`}
              {sceneUpdate.existing > 0 && ` ${sceneUpdate.existing} already in the project.`}
              {(sceneUpdate.imported?.length > 0 || sceneUpdate.updated > 0)
                && ' Open the updated project in MapMap before projecting.'}
            </p>
          )}
          {sceneUpdate?.skipped.length > 0 && (
            <details>
              <summary>{sceneUpdate.skipped.length} skipped</summary>
              <ul>{sceneUpdate.skipped.map((issue, index) => <li key={`${index}-${issue}`}>{issue}</li>)}</ul>
            </details>
          )}
        </fieldset>
      )}
      {!showSilverSeedTest && cues.length > 0 && (
        <fieldset className="scene-preview" disabled={disabled}>
          <legend>Preview scenes</legend>
          <div className="scene-preview-buttons">
            {cues.map(({ id, title }) => (
              <button key={id} type="button" onClick={() => onPreview(id)}>Show {title}</button>
            ))}
          </div>
        </fieldset>
      )}
      <div className="preflight-controls">
        {showSilverSeedTest && <button type="button" disabled={disabled} onClick={onTest}>Test Silver Seed</button>}
        <button type="button" disabled={disabled || !projection} onClick={onReset}>Reset to grid</button>
      </div>
      {transition && (
        <label className="field mapmap-transition">
          <span>Scene transition</span>
          <select disabled={disabled} value={transition.fade_ms} onChange={(event) => onTransition(Number(event.target.value))}>
            {transition.options_ms.map((ms) => <option key={ms} value={ms}>{ms ? `Crossfade · ${ms} ms` : 'Cut'}</option>)}
          </select>
        </label>
      )}
      {layout && <OutputLayout disabled={disabled} onLayout={onLayout} wallProject={wallProject} />}
      {message && <p className="preflight-message" role="status">{message}</p>}
    </section>
  );
}

function highlightTranscript(text, partial) {
  if (!partial.length) return text;
  const characters = Array.from(text);
  const parts = [];
  let cursor = 0;
  for (const { start, end, expected, credit } of [...partial].sort((a, b) => a.start - b.start)) {
    if (start < cursor || end <= start || end > characters.length) continue;
    parts.push(characters.slice(cursor, start).join(''));
    const heard = characters.slice(start, end).join('');
    const detail = credit == null
      ? `Approximate match for “${expected}”`
      : `${Math.round(credit * 100)}% word credit toward “${expected}”`;
    parts.push(<mark key={start} title={detail} aria-label={`${heard}. ${detail}`}>{heard}</mark>);
    cursor = end;
  }
  parts.push(characters.slice(cursor).join(''));
  return parts;
}

function LiveTranscript({ text, partial, listening }) {
  const box = useRef(null);
  useEffect(() => {
    box.current.scrollTop = box.current.scrollHeight;
  }, [text]);

  return (
    <section className="live-transcript" aria-labelledby="transcript-title">
      <h3 id="transcript-title">Live transcript</h3>
      <div className="transcript-text" ref={box} tabIndex={0} aria-labelledby="transcript-title">
        {text ? highlightTranscript(text, partial) : <span>{listening ? 'Waiting for speech…' : 'Speech appears here during a session.'}</span>}
      </div>
      {partial.length > 0 && <small className="transcript-key">Highlighted words received approximate match credit.</small>}
    </section>
  );
}

function MatchWords({ title, words }) {
  return (
    <table className="match-words">
      <caption>{title}</caption>
      <thead><tr><th scope="col">Book</th><th scope="col">Recognized</th><th scope="col">How it counted</th></tr></thead>
      <tbody>
        {words.map(({ expected, heard, kind, credit }, index) => (
          <tr key={index}>
            <td>{expected}</td>
            <td>{heard ?? '—'}</td>
            <td>
              <span className={`word-badge word-${kind}`}>{wordLabels[kind]}</span>
              {credit != null && credit < 1 && <span className="word-credit">{Math.round(credit * 100)}% word credit</span>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const confirmationLabels = {
  opening: 'Both decoders heard the short opening line. A pause followed recent speech.',
  both: 'Both decoders agreed on the ending.',
  short: 'The short-hint decoder matched the checkpoint.',
  single: 'Both decoders confirmed a one-word checkpoint from the words that followed.',
  phonetic: 'A partial pronunciation supported the final word.',
};

function CheckpointEvidence({ evidence, autoOpen }) {
  const { words = [], cue_words: cueWords = [], confirmations, required, reason, confirmation_source: source } = evidence;
  const primary = cueWords.length ? cueWords : words;
  const counts = new Map();
  for (const { kind } of primary) counts.set(kind, (counts.get(kind) ?? 0) + 1);
  const alignmentDiffers = cueWords.length && words.length && (
    words.length !== cueWords.length || words.some((word, index) => (
      word.expected !== cueWords[index].expected || word.heard !== cueWords[index].heard || word.kind !== cueWords[index].kind
    ))
  );

  return (
    <details className="checkpoint-evidence" open={autoOpen}>
      <summary>
        Match evidence
        {counts.size > 0 && (
          <span className="evidence-counts">
            {[...counts].map(([kind, count]) => (
              <span key={kind} className={`word-badge word-${kind}`}>{wordLabels[kind]} ({count})</span>
            ))}
          </span>
        )}
      </summary>
      {source && <p>{confirmationLabels[source] ?? source}</p>}
      {confirmations != null && required > 0 && <p>{confirmations} of {required} required alignment confirmations</p>}
      {reason && <p className="evidence-reason">{reason}</p>}
      {primary.length > 0 && <MatchWords title={cueWords.length ? 'Checkpoint evidence' : 'Latest reading alignment'} words={primary} />}
      {Boolean(alignmentDiffers) && (
        <>
          <p>The reading alignment gives the match score. The checkpoint evidence shows which words supported playback.</p>
          <MatchWords title="Reading alignment" words={words} />
        </>
      )}
    </details>
  );
}

function passagePlaybackLabel({ checkpoints }) {
  const kinds = new Set(checkpoints.map(({ playback }) => playback?.kind));
  if (kinds.has(undefined)) return '';
  const localSound = kinds.has('local_sound') || checkpoints.some(({ playback }) => playback.local_sound);
  if (kinds.has('mapmap')) return localSound ? 'MapMap + local sounds' : 'MapMap projection';
  return localSound ? 'Local sounds only' : 'Tracking only';
}

function PassagePreview({ passage, fired, transcript, partial, scores, cueStatus, matchEvidence, readingCheckpoint, readingPage, listening,
  cueOptions, mapmapProject, canEditCues, cueEditingDisabled, assignmentMessage, onAssignCue, previewDisabled }) {
  const [editingCues, setEditingCues] = useState(false);
  const [currentPreview, setCurrentPreview] = useState(null);
  const previewPlayer = useRef(null);
  const pageBox = useRef(null);
  const currentPage = useRef(null);
  useEffect(() => {
    // Keep the operator's scroll position outside the passage intact.
    const box = pageBox.current;
    if (currentPage.current) box.scrollTop = currentPage.current.offsetTop - box.firstElementChild.offsetTop;
    else if (!listening) box.scrollTop = 0;
  }, [readingPage, listening]);

  const attachPreviewPlayer = useCallback((video) => {
    previewPlayer.current = video;
    return () => {
      video.pause();
      previewPlayer.current = null;
    };
  }, []);
  useEffect(() => {
    if (previewDisabled) setCurrentPreview(null);
  }, [previewDisabled]);

  function togglePreview(url) {
    if (currentPreview === url) {
      setCurrentPreview(null);
      return;
    }
    // Keep play() inside the button's click so browser audio can start.
    flushSync(() => setCurrentPreview(url));
    previewPlayer.current?.play().catch(() => {
      // The player's controls are still available if browser settings block playback.
    });
  }

  const showCueEditors = canEditCues && editingCues;
  const playbackLabel = passagePlaybackLabel(passage);
  const evidenceCheckpoint = matchEvidence[readingCheckpoint] ? readingCheckpoint
    : passage.checkpoints.findLast(({ id }) => matchEvidence[id] && (
      fired.includes(id) || ['Checking ending', 'Checkpoint withheld'].includes(cueStatus[id])
    ))?.id;
  return (
    <section className="card preview" aria-labelledby="preview-title">
      <header className="section-header">
        <div>
          <h2 id="preview-title">{passage.title}</h2>
          {playbackLabel && <small className="passage-playback">{playbackLabel}</small>}
        </div>
        <span className="count">{fired.length} / {passage.checkpoints.length} fired</span>
      </header>
      <div className="reading-columns">
        <section aria-labelledby="passage-title">
          <h3 id="passage-title">Reading passage</h3>
          <div className="passage" ref={pageBox} tabIndex={0} aria-labelledby="passage-title">
            {passage.pages.length
              ? passage.pages.map(({ page, text }) => (
                <div key={page} ref={page === readingPage ? currentPage : null}
                  aria-current={page === readingPage ? 'page' : undefined}>
                  <span className="page-label">Page {page}</span><p>{text}</p>
                </div>
              ))
              : <p>Only checkpoint phrases are available for this passage.</p>}
          </div>
        </section>
        <LiveTranscript text={transcript} partial={partial} listening={listening} />
      </div>
      <div className="checkpoint-heading">
        <h3>Checkpoints</h3>
        {canEditCues && (
          <button type="button" disabled={cueEditingDisabled} aria-expanded={showCueEditors}
            onClick={() => setEditingCues(!editingCues)}>{showCueEditors ? 'Done editing scenes' : 'Edit MapMap scenes'}</button>
        )}
      </div>
      {showCueEditors && <small className="cue-editor-note">Scenes from {mapmapProject}. Changes save locally as you make them.</small>}
      {assignmentMessage && <p className="cue-editor-note" role="status">{assignmentMessage}</p>}
      <ol className="checkpoints">
        {passage.checkpoints.map(({ id, checkpoint_text, page, playback, preview_url: previewUrl, mapmap_cue: assignedCue }) => {
          const didFire = fired.includes(String(id));
          const isCurrent = listening && String(id) === readingCheckpoint;
          const cueAvailable = cueOptions.some(({ id: cueId }) => cueId === assignedCue);
          const previewOpen = !previewDisabled && currentPreview === previewUrl && Boolean(previewUrl);
          return (
            <li key={id} className={isCurrent ? 'current' : didFire ? 'fired' : ''} aria-current={isCurrent ? 'step' : undefined}>
              <span className="checkpoint-marker" aria-hidden="true">{didFire ? '✓' : ''}</span>
              <div>
                <div className="checkpoint-meta">Page {page} · {id}</div>
                <p>{checkpoint_text}</p>
                {playback && (
                  <div className="checkpoint-playback">
                    <span className={`playback-badge playback-${playback.kind}`}>{playbackLabels[playback.kind]}</span>
                    {playback.local_sound && <span className="playback-badge playback-local_sound">Local sound</span>}
                    {playback.detail && <small>{playback.detail}</small>}
                  </div>
                )}
                {assignedCue && !cueAvailable && <small className="cue-unavailable">The saved MapMap scene is unavailable in this project.</small>}
                {previewUrl && (
                  <button type="button" className="checkpoint-preview-button" aria-expanded={previewOpen}
                    aria-label={`${previewOpen ? 'Close preview' : 'Test checkpoint'} for page ${page}, ${checkpoint_text}`}
                    disabled={previewDisabled} onClick={() => togglePreview(previewUrl)}>
                    {previewOpen ? 'Close preview' : 'Test checkpoint'}
                  </button>
                )}
                {showCueEditors && (
                  <label className="cue-editor">
                    <span>MapMap scene</span>
                    <select aria-label={`MapMap scene for ${id}`} value={assignedCue ?? ''}
                      disabled={cueEditingDisabled} onChange={(event) => onAssignCue(String(id), event.target.value || null)}>
                      <option value="">No MapMap scene</option>
                      {assignedCue && !cueAvailable && <option value={assignedCue} disabled>Unavailable scene</option>}
                      {cueOptions.map(({ id: cueId, title }) => <option key={cueId} value={cueId}>{title}</option>)}
                    </select>
                  </label>
                )}
              </div>
              <div className="checkpoint-status">
                <span>{didFire ? 'Fired' : cueStatus[id] ?? (isCurrent ? 'Reading now' : 'Waiting')}</span>
                {scores[id] != null && (
                  <span className="checkpoint-score" title="Alignment score. Firing also requires evidence for the checkpoint phrase.">
                    Match {scores[id]}%
                  </span>
                )}
              </div>
              {previewOpen && (
                <video className="checkpoint-preview-video" ref={attachPreviewPlayer} src={previewUrl}
                  aria-label={`Checkpoint preview for page ${page}`} controls playsInline preload="none" />
              )}
              {matchEvidence[id] && <CheckpointEvidence evidence={matchEvidence[id]} autoOpen={id === evidenceCheckpoint} />}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function panelView() {
  return { '#intake': 'intake' }[window.location.hash] || 'reading';
}

function App() {
  const [view, setView] = useState(panelView);
  useEffect(() => {
    const onNavigation = () => setView(panelView());
    window.addEventListener('hashchange', onNavigation);
    return () => window.removeEventListener('hashchange', onNavigation);
  }, []);
  const [catalog, setCatalog] = useState(null);
  const [session, setSession] = useState({ phase: 'idle', fired: [] });
  const [settings, setSettings] = useState(defaults);
  const [pending, setPending] = useState('');
  const [checks, setChecks] = useState(null);
  const [projectionMessage, setProjectionMessage] = useState('');
  const [sceneUpdate, setSceneUpdate] = useState(null);
  const [assignmentMessage, setAssignmentMessage] = useState('');
  const [connectionError, setConnectionError] = useState('');
  const [actionError, setActionError] = useState('');
  const [connected, setConnected] = useState(false);
  const sessionRevision = useRef(0);
  const canReset = ['starting', 'listening'].includes(session.phase);
  const active = activePhases.includes(session.phase);
  const keen = active && session.phase !== 'ending' && session.keen;
  const phase = session.phase === 'listening' && keen?.engine === 'starting' ? 'starting' : session.phase;
  const busy = Boolean(pending) || session.mapmap?.state === 'starting';
  const selection = active ? session.settings || settings : settings;
  const microphone = selection.microphone ?? defaults.microphone;
  const missingMicrophone = microphone !== defaults.microphone &&
    !catalog?.microphones?.some(({ id }) => id === microphone);
  const model = catalog?.models.find((item) => item.id === selection.model);
  const serverBusy = Boolean(session.recognition?.busy);
  const recognitionBackend = model?.managed ? selection.model : catalog?.default_model ?? defaults.model;
  const recognition = session.recognition && session.recognition.backend !== recognitionBackend
    ? { ...session.recognition, state: serverBusy ? session.recognition.state : 'unconfigured',
        detail: serverBusy ? session.recognition.detail : 'Start the selected recognition model.' }
    : session.recognition;
  const waitingForNemo = model?.managed && (!recognition || recognition.state !== 'ready' || serverBusy);
  const passage = catalog?.passages.find((item) => item.id === selection.passage);
  const assignedScenes = new Set(passage?.checkpoints.map((checkpoint) => checkpoint.mapmap_cue));
  const previewScenes = (catalog?.mapmap_cues ?? []).filter(({ id }) => !catalog?.mapmap_story || assignedScenes.has(id));
  const samePassage = session.settings?.passage === selection.passage;
  const fired = samePassage ? session.fired : [];
  const pages = [...new Set((passage?.pages ?? []).map(({ page }) => page).filter(Number.isInteger))];
  const currentPage = session.reading_page ?? passage?.checkpoints.find(({ id }) => String(id) === session.reading_checkpoint)?.page;
  const connecting = ['preparing', 'jumping', 'starting'].includes(session.phase);
  const readingPage = active ? (connecting ? session.start_page ?? currentPage : currentPage) : settings.start_page;

  useEffect(() => {
    const controller = new AbortController();
    let loaded = false;
    let restoreSession = true;
    let timer;
    async function poll() {
      try {
        if (!loaded) {
          const data = await request('/api/catalog', undefined, controller.signal);
          setCatalog(data);
          setSettings((current) => {
            const preferred = data.mapmap_story || current.passage;
            const passage = data.passages.find(({ id }) => id === preferred) ?? data.passages[0];
            return { ...current, model: data.default_model ?? current.model,
              nemotron_mode: data.default_nemotron_mode ?? current.nemotron_mode, passage: passage?.id ?? '' };
          });
          loaded = true;
        }
        const revision = sessionRevision.current;
        const status = await request('/api/session', undefined, controller.signal);
        // A slow poll must not restore an old session or retired KeenASR frame.
        if (revision === sessionRevision.current) {
          if (activePhases.includes(status.phase)) setChecks(null);
          setSession(status);
          // A tab opened during a reading should keep that setup when the reading ends.
          if (restoreSession && activePhases.includes(status.phase) && status.settings) {
            setSettings((current) => ({ ...current, ...status.settings, start_page: status.start_page }));
          }
          restoreSession = false;
        }
        setConnected(true);
        setConnectionError('');
      } catch (error) {
        if (!controller.signal.aborted) {
          setConnected(false);
          setConnectionError(error.message);
        }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 500);
      }
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, []);

  const checkingMicrophones = useRef(false);
  const deviceRevision = useRef(0);
  const refreshMicrophones = useCallback(async () => {
    if (!connected || active || checkingMicrophones.current) return;
    checkingMicrophones.current = true;
    try {
      const { microphones } = await request('/api/microphones');
      setCatalog((current) => ({ ...current, microphones }));
    } catch {
      // Keep the last successful list. Session polling reports connection errors.
    } finally {
      checkingMicrophones.current = false;
    }
  }, [connected, active]);

  useEffect(() => {
    function devicesChanged() {
      deviceRevision.current += 1;
      setChecks(null);
      refreshMicrophones();
    }
    navigator.mediaDevices?.addEventListener('devicechange', devicesChanged);
    return () => navigator.mediaDevices?.removeEventListener('devicechange', devicesChanged);
  }, [refreshMicrophones]);

  function change(key, value) {
    setChecks(null);
    setSettings((current) => ({
      ...current, [key]: value, ...(key === 'passage' && { start_page: undefined }),
    }));
    setActionError('');
    if (key === 'passage') {
      setAssignmentMessage('');
      if (catalog?.mapmap_story) {
        act('/api/mapmap/story', { passage: value }, ({ message }) => setProjectionMessage(message));
      }
    }
  }

  async function act(path, body, onSuccess) {
    const updatesSession = path.startsWith('/api/session/') || path === '/api/keen/restart';
    if (updatesSession || path.startsWith('/api/recognition/') || path.startsWith('/api/mapmap/')) {
      setChecks(null);
    }
    setPending(path);
    setActionError('');
    setProjectionMessage('');
    setAssignmentMessage('');
    try {
      const result = await request(path, body);
      if (updatesSession) sessionRevision.current += 1;
      onSuccess(result);
    } catch (error) {
      setActionError(error.message);
    } finally {
      setPending('');
    }
  }

  // Keep one keyboard listener across renders. A scan that starts while busy
  // stays blocked even if the session ends before the scanner sends Enter.
  const scanner = useRef(null);
  const scanning = useRef(false);
  const scanReady = connected && !!session.scan_token && !active && !pending;
  useLayoutEffect(() => {
    scanner.current = {
      blocked: !scanReady,
      async scan(code) {
        window.location.hash = 'reading';
        if (missingMicrophone) {
          setActionError('Reconnect the selected microphone or choose another one, then scan again.');
          return;
        }
        scanning.current = true;
        try {
          await act('/api/session/scan', {
            code, scan_token: session.scan_token, microphone,
            hints: settings.hints, strength: settings.strength, save: settings.save,
          }, (status) => {
            setChecks(null);
            setSettings((current) => ({ ...current, ...status.settings, start_page: undefined }));
            setSession(status);
          });
        } finally {
          scanning.current = false;
        }
      },
    };
  });
  useEffect(() => listenForBookScans(window,
    () => scanning.current || scanner.current.blocked,
    (code) => scanner.current.scan(code)), []);

  async function checkSetup() {
    const devices = deviceRevision.current;
    const started = performance.now();
    setChecks(null);
    setActionError('');
    setPending('/api/preflight');
    const isKeen = selection.model === 'nemotron' && selection.nemotron_mode === 'keen';
    try {
      const [report, browser] = await Promise.all([
        request('/api/preflight', selection),
        isKeen ? checkBrowser() : null,
      ]);
      if (!report.items) throw new Error('Restart the panel to use the detailed setup check.');
      if (devices !== deviceRevision.current) throw new Error('Audio devices changed. Run Check setup again.');
      setChecks({
        ...report, items: browser ? [...report.items, browser] : report.items,
        elapsed_ms: performance.now() - started,
        title: passage?.title ?? 'No book selected',
        projection: Boolean(catalog?.projection),
        mode: selection.model === 'nemotron' ? nemotronModes[selection.nemotron_mode]?.label : model?.label,
      });
    } catch (error) {
      setActionError(error.message);
    } finally {
      setPending('');
    }
  }

  function manualCue(action, body = {}) {
    act(`/api/mapmap/${action}`, body, ({ message }) => setProjectionMessage(message));
  }

  function assignCue(checkpoint, cue) {
    act('/api/mapmap/assignment', { passage: selection.passage, checkpoint, cue }, (updatedCatalog) => {
      setCatalog(updatedCatalog);
      setAssignmentMessage(cue ? 'MapMap scene assigned.' : 'MapMap scene removed.');
    });
  }

  function updateScenes(action) {
    setSceneUpdate(null);
    act(`/api/mapmap/scenes/${action}`, {}, ({ catalog: updatedCatalog, ...result }) => {
      setCatalog(updatedCatalog);
      setSceneUpdate(result);
      setChecks(null);
    });
  }

  function changeTransition(fadeMs) {
    act('/api/mapmap/transition', { fade_ms: fadeMs }, (updatedCatalog) => {
      setCatalog(updatedCatalog);
      setProjectionMessage('Scene transition saved.');
    });
  }

  return (
    <>
      <header className="top">
        <div className="top-inner">
          <div>
            <p className="eyebrow">Operator panel</p>
            <h1>Reading Pod</h1>
          </div>
          <div className="session-controls">
            <span role="status" className={`phase ${connected ? phase : 'offline'}`}>
              <span aria-hidden="true" />
              {connected ? phases[phase] : connectionError ? 'Disconnected' : 'Connecting to panel'}
            </span>
            {(view === 'reading' || active) && <button type="button" className="end" disabled={!connected || !canReset || busy} onClick={() => act('/api/session/reset', {}, setSession)}>Reset experience</button>}
            {(view === 'reading' || active) && <button type="button" className="end" disabled={!connected || !active || !!pending || session.phase === 'ending'} onClick={() => act('/api/session/end', {}, setSession)}>End experience</button>}
            {view === 'reading' && <button type="button" className="start" disabled={!connected || !model || !passage || busy || active || waitingForNemo || missingMicrophone} onClick={() => act('/api/session/start', settings, setSession)}>Start experience</button>}
          </div>
        </div>
        <nav className="panel-navigation" aria-label="Panel views">
          <button type="button" aria-pressed={view === 'reading'} onClick={() => { window.location.hash = 'reading'; }}>Reading session</button>
          <button type="button" aria-pressed={view === 'intake'} onClick={() => { window.location.hash = 'intake'; }}>Book intake <span>Demo</span></button>
        </nav>
        {keen && <KeenSession key={keen.id} keen={keen}
          restartDisabled={!connected || session.phase !== 'listening' || busy || serverBusy}
          onRestart={() => act('/api/keen/restart', { id: keen.id }, setSession)} />}
      </header>
      {view === 'intake' ? <BookIntakeDemo /> : <main>
        {(connectionError || actionError || session.message) && (
          <p role="alert" className="error-message">{connectionError || actionError || session.message}</p>
        )}
        <SetupCheck checks={active || !connected ? null : checks} checking={pending === '/api/preflight'} onCheck={checkSetup}
          disabled={!connected || !!pending || active} disconnected={!connected} reading={active}
          preparing={session.phase === 'preparing'}
          mapmap={session.mapmap} onOpenMapMap={() => act('/api/mapmap/open', {}, (status) => {
            setSession((current) => ({ ...current, mapmap: status }));
          })}
          recognition={model?.managed ? recognition : null} recognitionLabel={model?.label}
          serverDisabled={!connected || busy || serverBusy || session.phase === 'jumping' || session.phase === 'preparing'}
          onServer={(action) => act(`/api/recognition/${action}`, { model: recognitionBackend }, (status) => {
            setSession((current) => ({ ...current, recognition: status }));
          })} />
        <div className="workspace">
          <section className="card settings" aria-labelledby="settings-title">
            <div className="setup-heading">
              <h2 id="settings-title">Session setup</h2>
              <BookLabels passages={catalog?.passages} selectedId={selection.passage}
                disabled={!connected || busy || active} />
            </div>
            <p className="scan-status" role="status">
              {active ? (session.phase === 'preparing' ? 'Preparing the book and its scenes…' : 'Book scans paused until the experience ends.')
                : scanReady ? 'Scan a book QR to start with KeenASR Full E.' : 'Book scanning unavailable.'}
            </p>
            <fieldset disabled={!catalog || busy || active}>
              <label className="field">
                <span>Passage</span>
                <select value={selection.passage} onChange={(event) => change('passage', event.target.value)}>
                  {catalog && !catalog.passages.length && <option value="">No books available</option>}
                  {catalog?.passages.map((item) => {
                    const playback = passagePlaybackLabel(item);
                    return <option key={item.id} value={item.id}>{item.title}{playback && ` · ${playback}`}</option>;
                  })}
                </select>
                {pending === '/api/mapmap/story' && <small role="status">Loading the story’s projection scenes…</small>}
              </label>
              {catalog?.book_errors?.length > 0 && (
                <details className="error-message">
                  <summary>Could not load {catalog.book_errors.length === 1 ? '1 book' : `${catalog.book_errors.length} books`}</summary>
                  <ul>
                    {catalog.book_errors.map(({ path, error }) => <li key={path}><code>{path}</code><br />{error}</li>)}
                  </ul>
                  <small>Restart the panel after fixing the files.</small>
                </details>
              )}
              {!active && pages.length > 0 && (
                <label className="field">
                  <span>Start on page</span>
                  <select value={settings.start_page ?? ''} onChange={(event) =>
                    change('start_page', event.target.value === '' ? undefined : Number(event.target.value))}>
                    <option value="">From the beginning</option>
                    {pages.map((page) => <option key={page} value={page}>Page {page}</option>)}
                  </select>
                </label>
              )}
            </fieldset>
            {active && pages.length > 0 && (
              <PageJump key={passage.id} pages={pages} currentPage={readingPage}
                disabled={!connected || !samePassage || busy || phase !== 'listening'}
                onJump={(page) => act('/api/session/jump', { page, passage: passage.id }, setSession)} />
            )}
            <fieldset disabled={!catalog || busy || active}>
              <RecognitionMode models={catalog?.models ?? []} selection={selection} onChange={(mode) => {
                setSettings((current) => ({ ...current, ...mode }));
                setActionError('');
                setChecks(null);
              }} />
              <label className="field">
                <span>Microphone</span>
                <select value={microphone} onFocus={refreshMicrophones} onPointerDown={refreshMicrophones}
                  onChange={(event) => change('microphone', event.target.value)}>
                  <option value="default">System default</option>
                  {missingMicrophone && <option value={microphone} disabled>
                    {(active && session.microphone) || 'Selected microphone unavailable'}
                  </option>}
                  {catalog?.microphones?.map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
                </select>
                {missingMicrophone && !active && <small role="status">Reconnect your microphone or choose another input.</small>}
                {!missingMicrophone && catalog && !catalog.microphones?.length && <small>Connect a microphone and reopen this list.</small>}
              </label>
              {session.microphone && (
                <p className="microphone-status" role="status">
                  <strong>{active ? 'Input in use' : 'Last input used'}</strong>
                  <small>{session.microphone}</small>
                </p>
              )}
              <MicrophoneMeter listening={connected && session.phase === 'listening'} />
              <div className="setting-block">
                <Toggle label="Reading hints" description={model?.hints ? 'Help recognition with upcoming checkpoint phrases. The tracker follows the full story.' : 'The selected model does not support reading hints.'}
                  checked={Boolean(model?.hints && selection.hints)} disabled={!model?.hints}
                  onChange={(event) => change('hints', event.target.checked)} />
                <fieldset className="strength" disabled={!model?.hints || !selection.hints}>
                  <legend>Hint strength</legend>
                  <div className="segments">
                    {['low', 'medium', 'high'].map((level) => (
                      <label key={level}>
                        <input type="radio" name="strength" value={level} checked={selection.strength === level}
                          onChange={() => change('strength', level)} />
                        <span>{level}</span>
                      </label>
                    ))}
                  </div>
                  <small>{model?.managed
                    ? 'Medium includes the current checkpoint and up to two ahead. An unfinished checkpoint stays included while its ending is checked.'
                    : 'Changes how much upcoming passage context is included.'}</small>
                </fieldset>
              </div>
              <div className="setting-block">
                <Toggle label="Save recording" description="Keep a local WAV. Transcripts are always stored locally."
                  checked={selection.save} onChange={(event) => change('save', event.target.checked)} />
              </div>
            </fieldset>
            <ProjectionControls projection={catalog?.projection}
              silverSeedTest={!catalog?.mapmap_story && (catalog?.silver_seed_test ?? catalog?.projection)}
              transition={catalog?.mapmap_transition} onTransition={changeTransition} cues={previewScenes}
              sceneDirectory={catalog?.mapmap_scene_directory} sceneUpdate={sceneUpdate} onSceneAction={updateScenes}
              sceneAction={pending.startsWith('/api/mapmap/scenes/') ? pending.split('/').at(-1) : ''}
              layout={catalog?.mapmap_layout} wallProject={catalog?.mapmap_scene_directory && catalog.mapmap_project}
              onLayout={(settings) => manualCue('layout', settings)}
              disabled={!connected || busy || active}
              message={projectionMessage}
              onTest={() => manualCue('test')} onReset={() => manualCue('reset')}
              onPreview={(cue) => manualCue('preview', { cue })} />
          </section>
          {passage && (
            <PassagePreview key={passage.id} passage={passage} fired={fired}
              transcript={samePassage ? session.transcript : ''}
              partial={samePassage ? session.partial ?? [] : []}
              scores={samePassage ? session.scores ?? {} : {}}
              cueStatus={samePassage ? session.cue_status ?? {} : {}}
              matchEvidence={samePassage ? session.match_evidence ?? {} : {}}
              readingCheckpoint={samePassage ? session.reading_checkpoint : null}
              readingPage={readingPage}
              listening={session.phase === 'listening'}
              cueOptions={catalog?.mapmap_cues ?? []} mapmapProject={catalog?.mapmap_project}
              canEditCues={!active && Boolean(catalog?.mapmap_project)} cueEditingDisabled={!connected || busy}
              assignmentMessage={assignmentMessage} onAssignCue={assignCue} previewDisabled={active || pending === '/api/session/start'} />
          )}
        </div>
      </main>}
    </>
  );
}

createRoot(document.getElementById('root')).render(<App />);
