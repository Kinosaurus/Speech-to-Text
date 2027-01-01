import React, { useEffect, useState } from 'react';
import {
  CheckCircle2, ChevronDown, CircleHelp, CircleX, ClipboardCheck, MinusCircle, RotateCw, TriangleAlert,
} from 'lucide-react';
import { reportSummary } from './setup-checks.mjs';
import './setup-check.css';

const states = {
  ready: ['Passed', CheckCircle2], error: ['Failed', CircleX], warning: ['Review', TriangleAlert],
  unknown: ['Unverified', CircleHelp], unconfigured: ['N/A', MinusCircle],
};
const liveLabels = {
  ready: 'Ready', error: 'Needs attention', unknown: 'Unverified', unconfigured: 'Not configured',
  starting: 'Starting…', restarting: 'Restarting…', checking: 'Checking…',
};

function CheckingNotice() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = performance.now();
    const timer = setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, []);
  return (
    <p role="status" className="setup-notice">
      Checking the selected book, audio, recognition and projection. No microphone recording or playback.
      <span aria-hidden="true"> · {seconds} s</span>
    </p>
  );
}

function CheckRow({ item }) {
  const [status, Icon] = states[item.state] ?? states.unknown;
  return (
    <li className={`setup-result is-${item.state}`}>
      <div className="setup-name"><Icon size={18} aria-hidden="true" />{item.label}</div>
      <div className="setup-detail">
        <strong>{item.summary}</strong>
        <p>{item.detail}</p>
        {!!item.notes?.length && (
          <details>
            <summary>Technical details{item.notes.length > 1 && ` (${item.notes.length})`}</summary>
            <ul>{item.notes.map((note, index) => <li key={index}>{note}</li>)}</ul>
          </details>
        )}
      </div>
      <span className="setup-tag">{status}</span>
    </li>
  );
}

function Report({ checks }) {
  const date = new Date(checks.checked_at);
  const [open, setOpen] = useState(true);
  const issues = checks.items.filter(item => ['error', 'warning', 'unknown'].includes(item.state));
  const other = checks.items.filter(item => !issues.includes(item));
  return (
    <div className="setup-report">
      <button type="button" className="setup-disclosure" aria-expanded={open} aria-controls="setup-results"
        onClick={() => setOpen(!open)}>
        <span>
          <strong role="status">{reportSummary(checks.items)}</strong>
          <small>{checks.title} · {checks.mode} · Checked {date.toLocaleTimeString()} · {(checks.elapsed_ms / 1000).toFixed(1)} s</small>
        </span>
        <span>{open ? 'Hide results' : 'Show results'}<ChevronDown size={16} aria-hidden="true" /></span>
      </button>
      <div id="setup-results" hidden={!open}>
        <ul className="setup-results">
          {[...issues, ...other].map(item => <CheckRow key={item.id} item={item} />)}
        </ul>
        <div className="setup-live-note">
          <strong>Still to test in person</strong>
          <p>Speak into the selected microphone and check the meter and transcript. Read a cue to verify sound,
            timing and {checks.projection ? 'alignment across the three walls' : 'playback'}.
            Test a printed book QR while idle. A valid scan starts a reading.</p>
        </div>
      </div>
    </div>
  );
}

function Service({ name, service, children }) {
  return (
    <div className="setup-service">
      <div>
        <strong>{name}</strong>
        <span className={`setup-state is-${service?.state ?? 'unknown'}`}>
          {liveLabels[service?.state] ?? 'Waiting…'}
        </span>
      </div>
      {children}
    </div>
  );
}

export function SetupCheck({ checks, checking, disabled, disconnected, reading, onCheck, recognition,
  recognitionLabel, onServer, serverDisabled, mapmap, onOpenMapMap, preparing }) {
  return (
    <section className="card setup-check" aria-label="Preflight">
      <div className="setup-bar">
        <button type="button" className="check-setup-button" disabled={disabled} onClick={onCheck}>
          <ClipboardCheck size={18} aria-hidden="true" />{checking ? 'Checking…' : 'Check setup'}
        </button>
        {disconnected ? <span role="status">Live status unavailable</span> : <>
          {recognition && (
            <Service name={recognitionLabel} service={recognition}>
              {recognition.managed && <div className="setup-actions">
                {recognition.state !== 'ready' && !reading &&
                  <button type="button" disabled={serverDisabled} onClick={() => onServer('start')}>Start recognition server</button>}
                <button type="button" disabled={serverDisabled} onClick={() => onServer('restart')}
                  title={reading ? 'Restart ends the current reading session.' : 'Restart recognition server'}>
                  <RotateCw size={14} aria-hidden="true" />{reading ? 'End & restart server' : 'Restart server'}
                </button>
              </div>}
            </Service>
          )}
          {mapmap && (
            <Service name="MapMap" service={mapmap}>
              {mapmap.managed && mapmap.state !== 'ready' &&
                <button type="button" disabled={disabled || mapmap.busy} onClick={onOpenMapMap}>
                  {mapmap.state === 'starting' ? 'Opening…' : 'Open MapMap'}
                </button>}
            </Service>
          )}
        </>}
      </div>
      {checking && <CheckingNotice />}
      {!disconnected && !checks && !checking && !reading && (recognition?.state === 'error' || mapmap?.state === 'error') &&
        <p className="setup-notice">{[recognition, mapmap].filter(service => service?.state === 'error').map(service => service.detail).join(' ')}</p>}
      {preparing && <p className="setup-notice">Book setup is in progress. End the experience to cancel.</p>}
      {checks && <Report key={checks.checked_at} checks={checks} />}
    </section>
  );
}
