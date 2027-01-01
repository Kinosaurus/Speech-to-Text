"""Replay noisy audio and model outputs with ending checks off, AB and ABC or ABDE.

Run python -m benchmarks.replay_endings --pooled for the simulated multi-cue
experiment. Omit --pooled for isolated prompts, or pass --book FILE containing
a JSON list of the book's checkpoint texts. Only references index competitors.
Use --late to compare AB against ABDE with C disabled in both.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
from time import perf_counter_ns

import numpy as np

from benchmarks.acoustic_capture import CONTEXT, PACKET, RATE, pauses
from benchmarks.acoustic_sentence import AcousticSentence
from benchmarks.capture_pod_dual import pcm_bytes
from benchmarks.ending_checks import CueAlternatives, EndingChecks
from benchmarks.replay_acoustic import release_tick, summarize_group
from benchmarks.replay_lenient import classify, load, releases, write_csv
from benchmarks.replay_short_opening import track


MODES = ('current', 'ab', 'abc', 'a_only', 'ac_only')
LATE_MODES = ('current', 'ab', 'abde')


def candidates(sentence, pcm, history, split, confirmed, events, labels, frames):
    """Merge the two paths in sample order, keeping retries on both."""
    proposed = {}
    for t, via, _, _ in releases(sentence, pcm, history, split,
                                confirmed_s=confirmed, guarded=False):
        if t is not None:
            proposed[round(t * RATE)] = via
    detector = AcousticSentence(sentence, labels)
    n = len(pcm) // 2
    for at, start, count in events:
        if (at > n or at % PACKET or count != min(at, CONTEXT) // 320 - 1
                or start < 0 or start + count > len(frames)):
            raise ValueError('Invalid acoustic window')
        if detector.check(frames[start:start + count]).accepted:
            t = release_tick(detector.cue, at, n, (), 'relaxed')
            if t is not None:
                proposed.setdefault(round(t * RATE), 'acoustic')
    return sorted(proposed.items())


def decide(samples, history, proposals, events, frames, policy, costs):
    """Read only the snapshots already delivered before each eligible release."""
    attempts = []
    for n, route in proposals:
        pair = next((e[1:3] for e in reversed(history) if e[0] <= n / RATE), ('', ''))
        reason, detail = '', ''
        if policy:
            window = next(((at, frames[start:start + count])
                           for at, start, count in reversed(events) if at <= n), None)
            start = perf_counter_ns()
            reason, evidence = policy.evaluate(*pair, samples[:n], window, history=history)
            costs.append((perf_counter_ns() - start) / 1.e6)
            detail = evidence.detail
        attempts.append(dict(time=n / RATE, route=route, reason=reason, detail=detail))
        if not reason:
            return n / RATE, route, attempts
    return None, 'silent', attempts


def compare_one(job, pcm, history, events, labels, frames, alternatives, costs, *, modes=MODES):
    # Recreate tracker confirmation from the cached dual ASR changes. End the
    # clock with an empty sentinel that supplies no words or confirmation.
    sentence = job['reference']
    n = len(pcm) // 2
    samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768.
    if any(e[3] for e in history) or any(a[0] >= b[0] for a, b in zip(history, history[1:])):
        raise ValueError('Expected ordered streaming updates only')
    basic = dict(id=job['id'], sentences=[sentence])
    hits, _, _ = track(basic, history + [[n / RATE, '', '', True]], samples, True)
    confirmed = hits.get(1, (None, ''))[0]
    split = (round(job['seconds'] * RATE),) if job['pad'] else ()
    pending = candidates(sentence, pcm, history, split, confirmed, events, labels, frames)
    samples = samples.astype(np.float64)
    result = dict(job, windows=len(events))
    log = {}
    for mode in modes:
        policy = None
        if mode != 'current':
            book = alternatives if mode in ('ab', 'abc', 'abde') else None
            policy = EndingChecks(sentence, labels, book, verify_word=mode in ('abc', 'ac_only'),
                                  check_late=mode == 'abde')
        t, route, log[mode] = decide(samples, history, pending, events, frames, policy, costs[mode])
        result[mode + '_s'] = t
        result[mode + '_route'] = route
        result[mode + '_class'] = (classify(job, t) if job['set'] != 'stress'
                                   else 'silent' if t is None else 'false')
        reasons = [x['reason'] for x in log[mode] if x['reason']]
        result[mode + '_reason'] = next(
            (v for v in reasons if mode == 'abde' and v.startswith(('D:', 'E:'))),
            reasons[0] if reasons else '')
    if 'abc' in log:
        result['c_detail'] = next((x['detail'] for x in log['abc']
                                   if x['reason'].startswith('C:')),
                                  log['abc'][0]['detail'] if log['abc'] else '')
    # In the late comparison, show the evidence at AB's first allowed release.
    stop = pending[0][0] if pending else n
    if 'abde' in log and result['ab_s'] is not None:
        stop = round(result['ab_s'] * RATE)
    result['full'], result['short'] = next(
        (event[1:3] for event in reversed(history) if event[0] <= stop / RATE), ('', ''))
    result['acoustic_text'] = ''
    for at, start, count in reversed(events):
        if at <= stop:
            result['acoustic_text'] = AcousticSentence(sentence, labels).check(
                frames[start:start + count]).text
            break
    return result, log


def summary(rows, modes=MODES):
    table = []
    for group in ('main', 'extra', 'reading', 'stress'):
        sub = [r for r in rows if r['set'] == group or
               (group == 'reading' and r['set'] != 'stress')]
        ages = sorted({str(r['age'] or 'unknown') for r in sub},
                      key=lambda k: int(k) if k.isdigit() else 99)
        for age in ['all'] + ages:
            items = [r for r in sub if age == 'all' or str(r['age'] or 'unknown') == age]
            if not items:
                continue
            for mode in modes:
                stats = dict(n=len(items), timed=None, ok=None, early=None, overlap=None,
                             miss=None, unverified=None, silent=None, median_ms=None, p95_ms=None,
                             over_2s=None, plays=None, from_start_median_ms=None, from_start_p95_ms=None)
                k = mode + '_s'
                stats.update(summarize_group(items, k))
                if group != 'stress':
                    stats['timed'] = sum(r['first_end_s'] is not None for r in items)
                    baseline = 'ab' if 'abde' in modes and mode != 'current' else 'current'
                    good = [r for r in items if r[baseline + '_class'] == 'ok']
                    stats['lost'] = sum(r[k] is None for r in good)
                    stats['delayed'] = sum(r[k] is not None and r[k] > r[baseline + '_s'] for r in good)
                else:
                    stats.update(lost=None, delayed=None)
                table.append(dict(group=group, age=age, mode=mode, **stats))
                if age == 'all':
                    print(group, mode, {k: v for k, v in stats.items() if v is not None})
    return table


def replay(root, directory, out, book=None, pooled=False, *, late=False):
    modes = LATE_MODES if late else MODES
    jobs = load(directory / 'jobs.json')
    inputs = load(directory / 'gpu_jobs.json')
    meta = load(directory / 'ctc.json')
    frames = np.load(directory / 'ctc.npy', mmap_mode='r', allow_pickle=False)
    if (len(jobs) != len(inputs) or len(jobs) != len(meta['events'])
            or meta['rate'] != RATE or frames.shape[1] != len(meta['labels'])
            or meta['job_keys'] != [[j['sha'], 0.] for j in jobs]
            or not np.isfinite(frames).all()):
        raise ValueError('Mismatched acoustic capture')
    cues = [j['reference'] for j in jobs] if pooled else (load(book) if book else [])
    if not isinstance(cues, list) or not all(isinstance(cue, str) for cue in cues):
        raise ValueError('Book must contain a JSON list of cue texts')
    alternatives = CueAlternatives(cues)
    costs = {mode: [] for mode in modes}
    rows, logs = [], []
    for i, (job, spec, events) in enumerate(zip(jobs, inputs, meta['events'])):
        stream = load(directory / 'streams' / f'{i:04d}.json')
        if any(job[k] != stream[k] or job[k] != spec[k] for k in ('id', 'sha')):
            raise ValueError(f'Invalid source for row {i}')
        pcm = pcm_bytes(root, spec)
        if (round((job['seconds'] + job['pad']) * RATE) != len(pcm) // 2
                or list(pauses(pcm)) != [event[0] for event in events]):
            raise ValueError(f'Mismatched timing for row {i}')
        row, attempts = compare_one(job, pcm, stream['history'], events, meta['labels'],
                                    frames, alternatives, costs, modes=modes)
        rows.append(row)
        logs.append(dict(id=row['id'], **attempts))
        if (i + 1) % 200 == 0:
            print('Replayed', i + 1, '/', len(jobs), flush=True)
    # Check the reference run after scoring. No previous decisions enter the matcher.
    if (directory / 'results.json').is_file():
        old = load(directory / 'results.json')
        if len(old) != len(rows) or any(
                a['id'] != b['id'] or a['sha'] != b['sha'] or a['before_s'] != b['current_s']
                for a, b in zip(old, rows)):
            raise ValueError('Current replay does not reproduce the frozen reference')
    info = dict(competitors='pooled references' if pooled else 'book' if book else 'none',
                cue_count=len(set(cues)), sets=dict(Counter(r['set'] for r in rows)))
    for mode, ms in costs.items():
        if ms:
            info[mode] = dict(checks=len(ms), median_ms=float(np.median(ms)),
                              p95_ms=float(np.percentile(ms, 95)))
    print(info)
    out.mkdir(parents=True, exist_ok=True)
    for key, obj in [('results', rows), ('attempts', logs), ('metadata', info)]:
        (out / (key + '.json')).write_text(json.dumps(obj, ensure_ascii=False), encoding='utf8')
    write_csv(out / 'comparison.csv', summary(rows, modes))
    write_csv(out / 'decisions.csv', rows)
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--directory', type=Path, default=Path('output/room-eval'))
    parser.add_argument('--out', type=Path)
    parser.add_argument('--late', action='store_true', help='compare A+B with A+B+D+E')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--pooled', action='store_true')
    source.add_argument('--book', type=Path)
    args = parser.parse_args()
    dest = args.out or args.directory / ('endings-late' if args.late else 'endings')
    replay(args.root, args.directory, dest, args.book, args.pooled, late=args.late)
