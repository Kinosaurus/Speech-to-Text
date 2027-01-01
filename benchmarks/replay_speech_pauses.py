"""Compare energy, Silero, and combined pause schedules on fixed A+B+D+E.

All three paths use the same paired ASR history. Share identical acoustic
windows and recompute the first allowed release separately for each path.
The original result is only used for a final reproducibility assertion.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from benchmarks.acoustic_capture import CONTEXT, RATE, PACKET, pauses
from benchmarks.acoustic_sentence import AcousticSentence
from benchmarks.capture_pod_dual import pcm_bytes
from benchmarks.ending_checks import CueAlternatives, EndingChecks
from benchmarks.replay_acoustic import release_tick, summarize_group
from benchmarks.replay_endings import decide
from benchmarks.replay_lenient import classify, releases, load, write_csv
from benchmarks.replay_short_opening import track
from benchmarks.speech_pauses import hybrid_pauses


MODES = ('before', 'after', 'hybrid')


def read_captures(source, out, jobs):
    old, extra = (load(folder / 'ctc.json') for folder in (source, out))
    arrays = [np.load(folder / 'ctc.npy', mmap_mode='r', allow_pickle=False)
              for folder in (source, out)]
    for attr in ('model', 'sha256', 'rate', 'labels', 'job_keys'):
        if old[attr] != extra[attr]:
            raise ValueError(f'Different acoustic inputs or weights for {attr}')
    if old['rate'] != RATE or old['job_keys'] != [[j['sha'], 0.] for j in jobs]:
        raise ValueError('Audio fingerprint mismatch')
    for meta, arr in zip((old, extra), arrays):
        if (len(meta['events']) != len(jobs) or arr.shape[1] != len(old['labels'])
                or not np.isfinite(arr).all()):
            raise ValueError('Invalid acoustic capture')
    return old, extra, np.concatenate(arrays), len(arrays[0])


def text_releases(job, samples, pcm, history):
    full = len(samples)
    split = round(job['seconds'] * RATE)
    boundaries = (split,) if job['pad'] else ()
    basic = dict(id=job['id'], sentences=[job['reference']])
    if any(e[3] for e in history) or any(a[0] >= b[0] for a, b in zip(history, history[1:])):
        raise ValueError('Expected ordered streaming updates')
    hits, _, _ = track(basic, history + [[full / RATE, '', '', True]], samples, True)
    confirmed = hits.get(1, (None, ''))[0]
    return {round(t * RATE): via for t, via, _, _ in
            releases(job['reference'], pcm, history, boundaries, confirmed_s=confirmed,
                     guarded=False) if t is not None}


def decode_events(sentence, frames, labels, length, original, new, offset):
    detector = AcousticSentence(sentence, labels)
    windows = {}
    for events, base, bound in ((original, 0, offset), (new, offset, len(frames))):
        for at, start, count in events:
            start += base
            if (at in windows or at > length or at <= 0 or at % PACKET
                    or start < base or start + count > bound
                    or count != min(CONTEXT, at) // 320 - 1):
                raise ValueError('Invalid or duplicate window')
            evidence = detector.check(frames[start:start+count])
            t = (release_tick(detector.cue, at, length, (), 'relaxed')
                 if evidence.accepted else None)
            windows[at] = ((at, start, count), t, evidence.text)
    return windows


def compare(job, pcm, history, old, extra, plan, labels, frames, offset, book):
    energy = [e[0] for e in old]
    speech = plan['speech']
    if (energy != list(pauses(pcm)) or speech != sorted(set(speech))
            or plan['hybrid'] != list(hybrid_pauses(energy, speech))
            or [e[0] for e in extra] != sorted(set(speech) - set(energy))):
        raise ValueError('Inconsistent pause time or input audio')
    schedules = dict(before=energy, after=speech, hybrid=plan['hybrid'])
    samples = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768.
    text = text_releases(job, samples, pcm, history)
    samples = samples.astype(np.float64)
    windows = decode_events(job['reference'], frames, labels, len(samples), old, extra, offset)
    policy = EndingChecks(job['reference'], labels, book, check_late=True)
    row, log = dict(job), dict(id=job['id'])
    for mode, ticks in schedules.items():
        pending = text.copy()
        events = []
        for tick in ticks:
            event, release, _ = windows[tick]
            events.append(event)
            if release is not None:
                pending.setdefault(round(release * RATE), 'acoustic')
        t, route, log[mode] = decide(samples, history, sorted(pending.items()), events,
                                     frames, policy, [])
        state = (classify(job, t) if job['set'] != 'stress'
                 else 'silent' if t is None else 'false')
        row[mode + '_s'] = t
        row[mode + '_route'] = route
        row[mode + '_class'] = state
        row[mode + '_reason'] = next((e['reason'] for e in log[mode] if e['reason']), '')
        row[mode + '_windows'] = len(ticks)
        stop = round(t * RATE) if t is not None else len(samples)
        past = [tick for tick in ticks if tick <= stop]
        row[mode + '_prior'] = len(past) if t is not None else None
        row[mode + '_acoustic_text'] = windows[past[-1]][2] if past else ''
        if mode == 'after':
            row['full'], row['short'] = next(
                (e[1:3] for e in reversed(history) if e[0] <= stop / RATE), ('', ''))
            row['acoustic_text'] = row[mode + '_acoustic_text']
    return row, log


def scores(rows, level):
    table = []
    for group in ('reading', 'main', 'extra', 'stress'):
        subset = [r for r in rows if r['set'] == group or
                  (group == 'reading' and r['set'] != 'stress')]
        if not subset:
            continue
        for mode in MODES:
            key = mode + '_s'
            row = dict(level=level, group=group, mode=mode, n=len(subset), timed=None,
                       ok=None, miss=None, early=None, overlap=None, unverified=None,
                       silent=None, median_ms=None, p95_ms=None, over_2s=None, plays=None,
                       from_start_median_ms=None, from_start_p95_ms=None)
            row.update(summarize_group(subset, key))
            if group != 'stress':
                row['timed'] = sum(r['first_end_s'] is not None for r in subset)
            row['with_pause'] = sum(bool(r[mode + '_windows']) for r in subset)
            row['with_prior'] = sum(bool(r[mode + '_prior']) for r in subset)
            wanted = 'false' if group == 'stress' else 'ok'
            row['lost'] = sum(r['before_class'] == wanted and r[mode+'_class'] != wanted for r in subset)
            row['gained'] = sum(r['before_class'] != wanted and r[mode+'_class'] == wanted for r in subset)
            shared = [r for r in subset if r['before_class'] == r[mode+'_class'] == wanted]
            deltas = [(r[key] - r['before_s']) * 1000 for r in shared]
            row['slower'] = sum(d > 0 for d in deltas)
            row['faster'] = sum(d < 0 for d in deltas)
            row['shared_median_delta_ms'] = round(float(np.median(deltas))) if deltas else None
            table.append(row)
    return table


def run(root, directory, level):
    source = directory if level == 15 else directory / f'snr{level}'
    out = directory / 'vad' / str(level)
    jobs, gpu = [load(source / name) for name in ('jobs.json', 'gpu_jobs.json')]
    plan = load(out / 'plan.json')
    old, extra, frames, offset = read_captures(source, out, jobs)
    if not len(jobs) == len(gpu) == len(plan):
        raise ValueError('Incomplete schedule')
    # Same pooled reference list and A+B+D+E policy as the noise sweep.
    book = CueAlternatives([j['reference'] for j in jobs])
    rows, logs = [], []
    for i, (job, spec, scheduled) in enumerate(zip(jobs, gpu, plan)):
        stream = load(source / 'streams' / f'{i:04d}.json')
        if not all(job[k] == spec[k] == stream[k] == scheduled[k] for k in ('id', 'sha')):
            raise ValueError(f'Unpaired inputs at row {i}')
        pcm = pcm_bytes(root, spec)
        if len(pcm) != 2 * round((job['seconds'] + job['pad']) * RATE):
            raise ValueError('Incorrect clip duration')
        result, log = compare(job, pcm, stream['history'], old['events'][i], extra['events'][i],
                              scheduled, old['labels'], frames, offset, book)
        rows.append(result)
        logs.append(log)
    previous = load(directory / 'sweep' / str(level) / 'results.json')
    if len(previous) != len(rows) or not all(
            r['sha'] == a['sha'] and r['id'] == a['id'] and r['before_s'] == a['abde_s']
            and r['before_class'] == a['abde_class'] for r, a in zip(rows, previous)):
        raise ValueError('Energy replay changed from the previous A+B+D+E comparison')
    for name, data in [('attempts', logs), ('comparison', rows)]:
        (out / (name + '.json')).write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
    table = scores(rows, level)
    write_csv(out / 'summary.csv', table)
    write_csv(out / 'decisions.csv', rows)
    print('Verified', level, 'dB', Counter(r['set'] for r in rows), flush=True)
    for row in table:
        if row['group'] in ('reading', 'stress'):
            print(row['group'], row['mode'], row['ok'], row['overlap'], row['early'],
                  row['plays'], row['median_ms'], row['p95_ms'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--directory', type=Path, default=Path('output/room-eval'))
    parser.add_argument('--level', type=int, required=True, choices=(5, 15, 25))
    args = parser.parse_args()
    run(args.root, args.directory, args.level)
