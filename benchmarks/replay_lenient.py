"""Evaluate one-sentence alternatives using a private, paired Nemotron replay kit.

Run python -m benchmarks.replay_lenient --root . --out output/lenient-eval
from the checkout with output/age963 and the shared reference timings.
"""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

import numpy as np

from benchmarks.capture_pod_dual import PACKET, RATE, pcm_bytes
from benchmarks.lenient_sentence import LenientSentence

PAD = PACKET * 16


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def replay(sentence, pcm, history, boundaries=(), *, confirmed_s=None, guarded=True):
    """Feed snapshots only on arrival. Quiet ticks cannot supply new words."""
    proposals = releases(sentence, pcm, history, boundaries,
                         confirmed_s=confirmed_s, guarded=guarded)
    return next(proposals)


def releases(sentence, pcm, history, boundaries=(), *, confirmed_s=None, guarded=True):
    """Requesting another proposal declines the preceding one. End with a null time."""
    updates = {}
    for t, full, short, final in history:
        if final:
            raise ValueError('Unexpected EOF revision')
        at = round(t * RATE)
        if not 0 < at <= len(pcm) // 2 or abs(t - at / RATE) > .00004 or at in updates:
            raise ValueError('Invalid timestamp')
        updates[at] = full, short
    ends = set(updates)
    if confirmed_s is not None:
        # This is an input event from the original live tracker. No new
        # tick is created from a reference label or from subsequent speech.
        if not 0 < confirmed_s <= len(pcm) / (2 * RATE):
            raise ValueError('Confirmation outside audio')
        ends.add(round(confirmed_s * RATE))
    start = 0
    for stop in (*boundaries, len(pcm) // 2):
        ends.update(range(start + PACKET, stop, PACKET))
        ends.add(stop)
        start = stop
    trial = LenientSentence(sentence, guarded=guarded)
    pair = ('', '')
    cursor = 0
    for end in sorted(ends):
        pair = updates.get(end, pair)
        via = trial.feed(pcm[2 * cursor:2 * end], *pair, confirmed=end / RATE == confirmed_s)
        if via:
            yield end / RATE, via, *pair
            trial.decline()
        cursor = end
    yield None, '', *pair


def classify(row, time):
    if time is None:
        return 'miss' if row['first_end_s'] is not None else 'silent'
    if row['first_end_s'] is None:
        return 'unverified'
    if time < row['first_last_word_onset_s']:
        return 'early'
    if time < row['first_end_s']:
        return 'overlap'
    return 'ok'


def summarize(rows, field):
    count = Counter(classify(row, row[field]) for row in rows)
    delays = [(row[field] - row['first_end_s']) * 1000 for row in rows
              if classify(row, row[field]) == 'ok']
    return dict(n=len(rows), **{k: count[k] for k in
                ('ok', 'early', 'overlap', 'miss', 'unverified', 'silent')},
                median_ms=round(float(np.median(delays))) if delays else None,
                p95_ms=round(float(np.percentile(delays, 95))) if delays else None,
                over_2s=sum(d > 2000 + 1e-6 for d in delays))


def write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as buf:
        writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def evaluate(root, out):
    source = root / 'output' / 'age963'
    jobs = load(source / 'jobs.json')
    records = load(source / 'shared' / 'records.json')
    if len(jobs) != len(records) or len({j['sha'] for j in jobs}) != len(jobs):
        raise ValueError('Mismatched or duplicated jobs')
    rows = []
    for job, ref in zip(jobs, records):
        sentence, = job['sentences']
        pcm = pcm_bytes(root, job)
        history = load(source / 'streams' / (job['sha'] + '.json'))
        if (job['id'] != ref['id'] or sentence != ref['reference']
                or (history['id'], history['sha'], history['n'], history['ref'])
                != (job['id'], job['sha'], len(pcm) // 2, [sentence])):
            raise ValueError(f"Mismatched capture {job['id']}")
        live = history['history'][:history['live_count']]
        if live != [u for u in history['history'] if u[0] <= job['seconds']]:
            raise ValueError('Inconsistent live update count')
        fields = ('number', 'id', 'age', 'speaker', 'reader', 'reference', 'first_last_word_onset_s',
                  'first_end_s', 'raw_current_s', 'pause_current_s', 'raw_proposed_s', 'pause_proposed_s')
        row = {k: ref[k] for k in fields}
        for name, guarded in [('guarded', True), ('wide', False)]:
            raw = replay(sentence, pcm, live, confirmed_s=ref['raw_current_s'], guarded=guarded)[0]
            t, route, full, short = replay(
                sentence, pcm + bytes(2 * PAD), history['history'], (len(pcm) // 2,),
                confirmed_s=ref['pause_current_s'], guarded=guarded)
            if raw != (t if t is not None and t <= job['seconds'] else None):
                raise ValueError('Future packets changed a decision')
            row[f'raw_{name}_s'] = raw
            row[f'pause_{name}_s'] = t
            row[f'{name}_route'] = route
            row[f'{name}_full'] = full
            row[f'{name}_short'] = short
            row[f'{name}_outcome'] = classify(row, t)
            row[f'{name}_latency_ms'] = (
                round(1000 * (t - row['first_end_s']))
                if t is not None and row['first_end_s'] is not None else None)
            # Independent stress scenario only. Keep pre-onset events,
            # replace the rest by silence and hold the last hypothesis.
            row[f'{name}_hold_s'] = None
            if row['first_last_word_onset_s'] is not None:
                at = min(len(pcm) // 2, round(row['first_last_word_onset_s'] * RATE))
                before = [e for e in live if e[0] * RATE < at]
                previous = ref['raw_current_s']
                confirmed = previous if previous and previous * RATE < at else None
                row[f'{name}_hold_s'] = replay(
                    sentence, pcm[:2 * at] + bytes(2 * PAD), before, (at,),
                    confirmed_s=confirmed, guarded=guarded)[0]
        rows.append(row)
    out.mkdir(exist_ok=True, parents=True)
    write_csv(out / 'checkpoints.csv', rows)
    report = []
    for label, group in [('all', rows)] + [
        (str(value), [r for r in rows if r[k] == value])
        for k in ('age', 'reader') for value in sorted({r[k] for r in rows})
    ]:
        for mode in ('pause', 'raw'):
            for version in ('current', 'proposed', 'guarded', 'wide'):
                report.append(dict(group=label, audio=mode, version=version,
                                   **summarize(group, f'{mode}_{version}_s')))
    write_csv(out / 'summary.csv', report)
    print(*report[:8], sep='\n')
    for name in ('guarded', 'wide'):
        print(name, 'prefix holds fired:', sum(r[f'{name}_hold_s'] is not None for r in rows))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--out', type=Path, default=Path('output/lenient-eval'))
    args = parser.parse_args()
    evaluate(args.root, args.out)
