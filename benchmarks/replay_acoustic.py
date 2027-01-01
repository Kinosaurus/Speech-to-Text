"""Merge independent CTC releases with the Extra lenient replay.

Use: python -m benchmarks.replay_acoustic after benchmarks.acoustic_capture.
The first decision wins. Times measure audio consumed, excluding computation.
"""

import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

import numpy as np

from benchmarks.acoustic_capture import PACKET, RATE, CONTEXT
from benchmarks.acoustic_sentence import AcousticSentence, _words
from benchmarks.lenient_sentence import _similarity
from benchmarks.replay_lenient import load, summarize, write_csv


def _heard_ending(target, pair):
    """A short acoustic cue needs a separately heard ending, not a stub."""
    for text in pair:
        words = _words(text)
        if not words:
            continue
        last = words[-1]
        if last == target:
            return True
        if (min(len(last), len(target)) >= 3
                and not (target.startswith(last) or last.startswith(target))
                and _similarity(target, last) >= 2 / 3):
            return True
    return False


def release_tick(cue, at, end, history, mode):
    """Test live hypotheses at receipt and subsequent audio ticks only.

    Give a trailing consonant one decoder step to finish. On short cues the
    checked variant can wait for independent support within the existing
    800 ms speech window. The pause check consumed at least 200 ms already.
    """
    if mode == 'immediate':
        return at / RATE
    if mode not in ('checked', 'relaxed'):
        raise ValueError('Unknown replay mode')
    due = at + 2 * PACKET
    if mode == 'relaxed' or len(cue) > 5:
        return due / RATE if due <= end else None
    pair = ('', '')
    index = 0
    latest = min(end, at + 7 * PACKET)
    for tick in range(due, latest + 1, PACKET):
        while index < len(history) and history[index][0] <= tick / RATE:
            _, left, right, final = history[index]
            if final:
                raise ValueError('Unexpected EOF event')
            pair = (left, right)
            index += 1
        if _heard_ending(cue[-1], pair):
            return tick / RATE
    return None


def first_release(sentence, events, labels, frames, *, end=None, history=(), mode='immediate'):
    """Return the first eligible release, with no access to reference timings."""
    detector = AcousticSentence(sentence, labels)
    trace = []
    first = None
    for at, start, count in events:
        if first is not None and at / RATE >= first:
            break
        evidence = detector.check(frames[start:start + count])
        release = (release_tick(detector.cue, at, end, history, mode)
                   if evidence.accepted else None)
        trace.append(dict(at=at / RATE, **asdict(evidence), release=release))
        if release is not None and (first is None or release < first):
            first = release
    return first, trace


def replay(directory, mode='checked', out=None):
    out = out or directory
    out.mkdir(parents=True, exist_ok=True)
    jobs = load(directory / 'jobs.json')
    meta = load(directory / 'ctc.json')
    frames = np.load(directory / 'ctc.npy', mmap_mode='r')
    if (meta['rate'] != RATE or meta['job_keys'] != [[j['sha'], j['pad']] for j in jobs]
            or len(meta['events']) != len(jobs) or frames.shape[1] != len(meta['labels'])):
        raise ValueError('Incorrect acoustic cache')
    streams = (load(directory / 'nemotron.json') if mode == 'checked'
               else [dict(id=j['id'], sha=j['sha'], history=[]) for j in jobs])
    if len(streams) != len(jobs):
        raise ValueError('Incomplete Nemotron cache')
    rows, traces = [], []
    for job, events, stream in zip(jobs, meta['events'], streams):
        if (job['sha'], job['id']) != (stream['sha'], stream['id']):
            raise ValueError('Mismatched Nemotron cache')
        prev = 0
        for at, start, count in events:
            if (at <= prev or at % PACKET or at > round((job['seconds'] + job['pad']) * RATE)
                    or start < 0 or count != min(CONTEXT, at) // 320 - 1 or start + count > len(frames)):
                raise ValueError('Invalid CTC frame timing')
            prev = at
        t, trace = first_release(job['reference'], events, meta['labels'], frames,
                                 end=round((job['seconds'] + job['pad']) * RATE),
                                 history=stream['history'], mode=mode)
        normal = job['before_s']
        rescue = t is not None and (normal is None or t < normal)
        after = t if rescue else normal
        route = 'acoustic' if rescue else 'silent' if normal is None else 'original'
        # Text in the report is diagnostic. Never show words beyond the actual release.
        past = [e for e in trace if after is None or e['at'] <= after]
        text = next((e['text'] for e in past if rescue and e['release'] == after),
                    past[-1]['text'] if past else '')
        rows.append(dict(**job, mode=mode, after_s=after, acoustic_s=t, route=route, acoustic_text=text,
                         windows=len(events)))
        traces.append(dict(id=job['id'], windows=trace))
    for key, data in [('results', rows), ('traces', traces)]:
        (out / (key + '.json')).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    write_csv(out / 'decisions.csv', rows)
    return rows


def summarize_group(rows, field):
    if rows[0]['set'] != 'stress':
        return summarize(rows, field)
    plays = [row[field] * 1000 for row in rows if row[field] is not None]
    return dict(n=len(rows), plays=len(plays),
                from_start_median_ms=round(float(np.median(plays))) if plays else None,
                from_start_p95_ms=round(float(np.percentile(plays, 95))) if plays else None)


def report(rows, directory):
    for dataset in ('main', 'extra', 'stress'):
        group = [r for r in rows if r['set'] == dataset]
        if not group:
            continue
        def key(row):
            return str(row['age']) if row['age'] is not None else row['reader'] + ' unknown'
        summary = []
        for label in sorted(set(map(key, group)), key=lambda s: int(s) if s.isdigit() else 100) + ['all']:
            sub = group if label == 'all' else [r for r in group if key(r) == label]
            row = dict(group=label)
            for mode in ('before', 'after'):
                row.update({mode + '_' + k: v for k, v in summarize_group(sub, mode + '_s').items()})
            summary.append(row)
            if label == 'all':
                print(dataset, Counter(r['route'] for r in group), row)
        write_csv(directory / (dataset + '_by_age.csv'), summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path('output/acoustic-eval'))
    parser.add_argument('--out', type=Path)
    parser.add_argument('--mode', choices=('checked', 'relaxed', 'immediate'), default='checked')
    options = parser.parse_args()
    dest = options.out or options.directory
    report(replay(options.directory, options.mode, dest), dest)
