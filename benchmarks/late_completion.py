"""Two optional vetoes for late Nemotron completions in the acoustic replay.

The audio clock is 16 kHz. Only use a window and changed ASR snapshots
already available when either branch proposes an animation. The elapsed
intervals below are evidence tests and never schedule a future decision.
"""

import numpy as np

from benchmarks.acoustic_capture import RATE
from benchmarks.lenient_sentence import _similarity, normalize_text
from books_to_life.matching.audio_cutoff import sustained_drop as _sustained_drop


FRAME = RATE // 50  # 20 ms


def _last(text):
    words = normalize_text(text).split()
    return words[-1] if words else ''


def _arrival(target, history, stop):
    """Return the first decoder completion and its preceding snapshot."""
    prior = None
    for t, full, short, final in history:
        n = round(t * RATE)
        if n > stop:
            break
        if final:
            raise ValueError('Unexpected decoder flush')
        pair = _last(full), _last(short)
        if target in pair:
            return n, prior
        prior = n, pair
    return None, None


def _power(samples):
    n = min(len(samples) // FRAME, 250)
    if not n:
        return np.empty(0)
    return np.mean(samples[-n * FRAME:].reshape(n, FRAME) ** 2, axis=1)


def _quiet_gap(samples, start, stop):
    gap = stop - start
    if gap < round(.64 * RATE):
        return False
    levels = 10 * np.log10(_power(samples[:stop]) + 1e-12)
    return bool(levels[-(gap // FRAME):].max() <= np.percentile(levels, 95) - 6.)


def late_completion(cue, samples, history, peak, acoustic_text):
    """Return a D or E veto, or abstain when evidence is missing."""
    heard = _last(acoustic_text)
    if peak is None or not heard or len(cue) < 2:
        return ''
    end, prior = _arrival(cue[-1], history, len(samples))
    if prior is None:
        return ''
    start, pair = prior
    # D. Both earlier transcripts and the acoustic pass stopped one word
    # short. The new ending appeared after a quiet gap in decoder updates.
    if (pair == (cue[-2], cue[-2]) and heard == cue[-2]
            and _quiet_gap(samples, start, end)):
        return 'D: last word added after quiet gap'

    # E. An unsupported final word arrives well after the last acoustic
    # letter. Apply the existing short/long activity intervals, then test
    # for a sustained cutoff in either full-band or high-frequency energy.
    interval = .8 if len(cue) <= 5 else 1.6
    if end - peak < round(interval * RATE) or _similarity(cue[-1], heard) >= .6:
        return ''
    levels = 10 * np.log10(_power(samples) + 10 ** -6.5)
    low, high = np.percentile(levels, [10, 95])
    drop, treble = _sustained_drop(samples, peak)
    if drop >= max(10., .4 * (high - low)):
        return 'E: late completion after sustained cutoff'
    if treble >= max(15., .5 * (high - low)):
        return 'E: late completion after high-frequency cutoff'
    return ''
