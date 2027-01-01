"""Offline A / B / C comparison on frozen paired streaming captures.

Run python -m benchmarks.replay_pod_variants --part 25 (likewise 15, 5,
night), then --part merge. This does not change panel settings. One active
cue per clip. All policies see the same elapsed audio, with no EOF revision.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from benchmarks.capture_pod_dual import PACKET, RATE, pcm_bytes
from benchmarks.ending_checks import CueAlternatives, EndingChecks
from benchmarks.lenient_sentence import LenientSentence, _context, _similarity, normalize_text
from benchmarks.replay_endings import decide
from benchmarks.replay_lenient import classify, load, releases, summarize, write_csv
from benchmarks.replay_speech_pauses import read_captures, decode_events, text_releases

LEVELS = (25, 15, 5)
# One-based positions in the normalized cue. Keep the compound on p12
# and short identification on p17 intact. These are proposed markers.
NIGHT_MARKERS = {
    6: (3, 'fills'), 8: (7, 'bed'), 10: (6, 'corners'), 12: (6, 'grey'),
    14: (5, 'wait'), 17: (4, 'tiger'), 19: (5, 'unblinking'), 21: (7, 'tiger'),
    23: (5, 'pounce'), 26: (9, 'stare'), 29: (10, 'paws'), 31: (4, 'spell'),
    33: (9, 'window'), 35: (6, 'night'),
}
COMMON = frozenset("""
    the and for too you your him her has have had are was were with then there
    from that this they them she his our out into back will would could should
    shall can did does not may its all what where why who how when one two
    i'm it's don't now some more very but
""".split())


def content(w):
    return len(w) >= 3 and w not in COMMON


def marker(cue, page=None):
    if page is not None:
        count, word = NIGHT_MARKERS[page]
        if cue[count-1] != word:
            raise ValueError(f'Night Tiger text changed on page {page}')
        return count
    # No authored markers for the generic prompts. Use only the known cue,
    # never the transcript, timing annotations or whether this is a cutoff.
    for i in (len(cue)-2, len(cue)-3):
        if i >= 2 and content(cue[i]) and cue.count(cue[i]) == 1 and any(
                content(w) for w in cue[:i]):
            return i + 1
    return len(cue)


def keywords(prefix, words):
    """Two distinct, ordered content words, one exact, plus prefix coverage."""
    end = prefix[-1]
    if not content(end):
        return False
    # Require support after the prior copy of a repeated trigger word.
    start = max((i + 1 for i, w in enumerate(prefix[:-1]) if w == end), default=0)
    anchors = {w for w in prefix[start:-1] if content(w) and w != end}
    for i in range(len(words) - 1, max(-1, len(words)-4), -1):
        heard = words[i]
        if heard != end and (end.startswith(heard) or heard.startswith(end)
                             or _similarity(end, heard) < .8):
            continue
        before = words[max(0, i-len(prefix)-2):i]
        if not any((w == v or (end == heard and _similarity(w, v) >= .8))
                   for w in anchors for v in before):
            continue
        if _context(prefix[:-1], before) + 1 >= .6 * len(prefix):
            return True
    return False


def keyword_release(prefix, history, length, boundaries=()):
    """A marker must survive one decoder step. Revisions come before releases."""
    due = None
    previous = ''
    for t, full, _, final in history:
        at = round(t * RATE)
        if final or at > length:
            raise ValueError('Unexpected stream end')
        if due is not None and due < at:
            return due / RATE
        if full != previous:
            previous = full
            if not keywords(prefix, normalize_text(full).split()):
                due = None
            elif due is None:
                target = at + LenientSentence.STABLE
                # Find first real packet boundary at or after the target.
                begin = 0
                for stop in (*boundaries, length):
                    if target <= stop:
                        due = min(stop, begin + ((target-begin+PACKET-1)//PACKET)*PACKET)
                        break
                    begin = stop
        if due == at:
            return at / RATE
    return None if due is None else due / RATE


def first_play(options):
    return min(((t, route) for t, route in options if t is not None),
               key=lambda pair: pair[0], default=(None, 'silent'))


def evaluate(reference, pcm, history, split, windows, ticks, frames, policy, page=None):
    """Only inputs available to the tracker. Class labels enter after scoring."""
    samples = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768.
    boundary = (split,) if split < len(samples) else ()
    pending = text_releases(dict(reference=reference, seconds=split/RATE,
                                 pad=len(samples)-split, id='replay'), samples, pcm, history)
    events, acoustic = [], {}
    for at in ticks:
        event, release, text = windows[at]
        events.append(event)
        if release is not None:
            acoustic[release] = text
            pending.setdefault(round(release*RATE), 'acoustic')
    a, ar, _ = decide(samples.astype(np.float64), history, sorted(pending.items()),
                      events, frames, policy, [])
    single = []
    for t, full, _, final in history:
        if not single or full != single[-1][1]:
            single.append((t, full, '', final))
    b, br, *_ = next(releases(reference, pcm, single, boundary, guarded=False))
    cue = normalize_text(reference).split()
    count = marker(cue, page)
    k = keyword_release(cue[:count], single, len(samples), boundary)
    sound = min(acoustic, default=None)
    c, cr = first_play([(b, br), (k, 'keyword'), (sound, 'acoustic')])
    result = dict(marker_index=count, marker_word=cue[count-1], cue_length=len(cue),
                  keyword_s=k, acoustic_s=sound)
    for key, t, route in (('a', a, ar), ('b', b, br), ('c', c, cr)):
        left, right = next((row[1:3] for row in reversed(history)
                           if t is None or row[0] <= t), ('', ''))
        heard = left
        if key == 'a' and right != left:
            heard += ' / ' + right
        if route == 'acoustic':
            heard = acoustic[t]
        result[key+'_s'] = t
        result[key+'_route'] = route or 'silent'
        result[key+'_text'] = heard
    return result


def run(root, directory, part):
    target = directory / 'abc'
    target.mkdir(exist_ok=True)
    night = part == 'night'
    if night:
        source = out = target / 'capture'
    else:
        source = directory if part == '15' else directory / f'snr{part}'
        out = directory / 'vad' / part
    jobs = load(source/'jobs.json')
    gpu = load(source/'gpu_jobs.json')
    plan = load(out/'plan.json')
    if not len(jobs) == len(gpu) == len(plan) == (42 if night else 1413):
        raise ValueError('Missing cases')
    if night:
        old = load(source/'ctc.json')
        frames = np.load(source/'ctc.npy', allow_pickle=False)
        if (old['rate'] != RATE or old['job_keys'] != [[j['sha'], 0.] for j in jobs]
                or not np.isfinite(frames).all() or frames.shape[1] != len(old['labels'])):
            raise ValueError('Night Tiger acoustic mismatch')
        offset = len(frames)
    else:
        old, extra, frames, offset = read_captures(source, out, jobs)
        baseline = load(out/'comparison.json')
    book = CueAlternatives([j['reference'] for j in jobs])
    rows = []
    for i, (job, spec, scheduled) in enumerate(zip(jobs, gpu, plan)):
        stream = load(source/'streams'/f'{i:04d}.json')
        if not all(job[k] == spec[k] == stream[k] == scheduled[k] for k in ('id','sha')):
            raise ValueError(f'Mismatched audio or ASR at {i}')
        pcm = pcm_bytes(root, spec)
        if len(pcm) != 2*round((job['seconds'] + job['pad'])*RATE):
            raise ValueError(f'Incorrect duration at {i}')
        reference = job['reference']
        windows = decode_events(reference, frames, old['labels'], len(pcm)//2,
                                old['events'][i], [] if night else extra['events'][i], offset)
        ticks = scheduled['new' if night else 'hybrid']
        if sorted(set(ticks)) != ticks or (night and ticks != sorted(windows)):
            raise ValueError(f'Invalid event times at {i}')
        policy = EndingChecks(reference, old['labels'], book, check_late=True)
        decisions = evaluate(reference, pcm, stream['history'], round(job['seconds']*RATE),
                             windows, ticks, frames, policy, job.get('page') if night else None)
        if not night:
            frozen = baseline[i]
            if (frozen['sha'] != job['sha'] or frozen['id'] != job['id']
                    or decisions['a_s'] != frozen['hybrid_s']
                    or decisions['a_route'] != frozen['hybrid_route']):
                raise ValueError(f'A differs from frozen baseline at {i}')
        row = {key: job.get(key) for key in ('id','source_id','set','kind','age','reader',
               'reference','first_end_s','first_last_word_onset_s','page','sha','clean_sha',
               'path','offsets')}
        if night:
            row['id'] = job['source_id']
        row.update(decisions, level=job['level'] if night else int(part))
        for key in 'abc':
            t = row[key+'_s']
            row[key+'_class'] = (('silent' if t is None else 'false')
                                 if row['set'] == 'stress' else classify(row,t))
            row[key+'_delay_ms'] = (None if t is None or row['first_end_s'] is None
                                   else round(1000*(t-row['first_end_s']), 4))
        rows.append(row)
        if i % 250 == 0:
            print(part, i+1, 'verified', flush=True)
    (target/f'{part}.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf8')
    print(part, 'complete', len(rows), flush=True)

def aggregate(rows, mode, group, level):
    stress = group == 'stress'
    key = mode + '_s'
    stats = summarize(rows, key) if not stress else {}
    deltas = [r[mode+'_delay_ms'] for r in rows if r[mode+'_delay_ms'] is not None]
    near = sum(-300 <= ms < 0 for ms in deltas)
    paired = [r[mode+'_delay_ms'] for r in rows if all(r[k+'_class']=='ok' for k in 'abc')]
    return dict(group=group, snr_db=level, version=mode.upper(), n=len(rows),
                timed=sum(r['first_end_s'] is not None for r in rows) if not stress else None,
                ok=stats.get('ok'), premature=sum(d<0 for d in deltas) if not stress else None,
                before_last=stats.get('early'), during_last=stats.get('overlap'),
                over_300ms_early=sum(d < -300 for d in deltas) if not stress else None,
                ok_with_300ms=stats['ok']+near if not stress else None, miss=stats.get('miss'),
                unverified_plays=stats.get('unverified'), unverified_silent=stats.get('silent'),
                stress_false_plays=sum(r[key] is not None for r in rows) if stress else None,
                median_ms=stats.get('median_ms'), p95_ms=stats.get('p95_ms'),
                over_2s=stats.get('over_2s'), matched_by_all=len(paired) if not stress else None,
                paired_median_ms=round(float(np.median(paired))) if paired else None,
                paired_p95_ms=round(float(np.percentile(paired,95))) if paired else None)


def merge(target):
    data = [row for part in ('25','15','5','night') for row in load(target/f'{part}.json')]
    fixed = {}
    summary = []
    for level in LEVELS:
        rows = [r for r in data if r['level'] == level]
        if (Counter(r['set'] for r in rows) != dict(main=963,extra=240,stress=210,night=14)
                or len({r['id'] for r in rows}) != len(rows)):
            raise ValueError('Unpaired cases')
        for r in rows:
            fields = [r[k] for k in ('set','reference','clean_sha','offsets','age','reader',
                                      'first_end_s','first_last_word_onset_s','marker_index')]
            if fixed.setdefault(r['id'], fields) != fields:
                raise ValueError('Sources, noise or labels differ across levels')
            if r['b_s'] is not None and (r['c_s'] is None or r['b_s'] < r['c_s']):
                raise ValueError('C failed to retain B proposal')
        readings = [r for r in rows if r['set'] in ('main','extra')]
        groups = {'recordings': readings}
        for name in ('main','extra','night','stress'):
            groups[name] = [r for r in rows if r['set'] == name]
        for who in ('adult','child'):
            subset = [r for r in readings if r['reader'] == who]
            groups[who] = subset
            groups[who+' 3-7'] = [r for r in subset if 3 <= (r['age'] or 0) <= 7]
            for age in sorted({r['age'] for r in subset if r['age'] is not None}):
                groups[f'{who} {age}'] = [r for r in subset if r['age'] == age]
        for group, subset in groups.items():
            for mode in 'abc':
                summary.append(aggregate(subset,mode,group,level))
    if len(fixed) != 1427 or len(data) != 4281:
        raise ValueError('Expected 1427 unique cases and 4281 mixes')
    (target/'results.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
    write_csv(target/'summary.csv', summary)
    write_csv(target/'decisions.csv', data)
    print('Verified',len(data),'mixes and',len(data)*3,'decisions')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--part', choices=('25','15','5','night','merge'), required=True)
    options = parser.parse_args()
    directory = options.root/'output/room-eval'
    if options.part == 'merge':
        merge(directory/'abc')
    else:
        run(options.root, directory, options.part)
