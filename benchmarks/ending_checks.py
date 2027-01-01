"""Optional checks shared by both paths of the single-cue acoustic experiment.

Only pass audio, decoder text and acoustic frames already received. The caller
can retry on a new proposal. No check needs an extra packet or a file boundary.
"""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import log

import numpy as np

from benchmarks.acoustic_capture import CONTEXT, RATE
from benchmarks.acoustic_sentence import _peaks, _words
from benchmarks.late_completion import late_completion
from benchmarks.lenient_sentence import _similarity, normalize_text
from books_to_life.matching.phonetic_endpoint import pronunciations
from books_to_life.runtime.pasketti_checks import level_change


class CueAlternatives:
    """Index the current book's short lines that differ only at the start."""

    def __init__(self, sentences=()):
        self.by_tail = defaultdict(set)
        for sentence in sentences:
            words = tuple(normalize_text(sentence).split())
            if 4 <= len(words) <= 5:
                self.by_tail[words[1:]].add(words[0])

    def conflict(self, cue, full, short):
        alternatives = self.by_tail.get(cue[1:], set()) - {cue[0]}
        if not alternatives:
            return ''
        a, b = (tuple(normalize_text(s).split()) for s in (full, short))
        if (min(len(a), len(b)) < 3 or a[0] != b[0]
                or cue[-3:] not in (a[-3:], b[-3:])):
            return ''
        expected = _similarity(cue[0], a[0])
        if expected >= .6:
            return ''
        rival = max(_similarity(other, a[0]) for other in alternatives)
        if rival >= .6 and rival > expected:
            return 'B: competing first word'
        if a[-1] != b[-1]:
            return 'B: unclear first word and conflicting endings'
        return ''


def prefix_log_probs(frames, tokens):
    """CTC forward sum for every prefix over exactly the same frames.

    Even states emit blanks. Odd states emit the letters of the target.
    Consecutive identical letters require an intervening blank. Include
    paths terminating both with and without a trailing blank.
    """
    states = np.zeros(2 * len(tokens) + 1, dtype=int)
    states[1::2] = tokens
    skip = np.flatnonzero((states[2:] != 0) & (states[2:] != states[:-2])) + 2
    scores = np.full(len(states), -np.inf)
    scores[0] = 0.
    for frame in frames[:, states].astype(np.float64):
        total = scores.copy()
        total[1:] = np.logaddexp(scores[1:], scores[:-1])
        total[skip] = np.logaddexp(total[skip], scores[skip - 2])
        scores = total + frame
    return np.logaddexp(scores[1::2], scores[2::2])


@lru_cache(maxsize=4096)
def _homophones(a, b):
    return bool(set(pronunciations(a)).intersection(pronunciations(b)))


@dataclass(frozen=True)
class Evidence:
    drop_db: float = 0.
    threshold_db: float = 15.
    fragment: str = ''
    detail: str = ''
    last_sample: int | None = None
    acoustic_text: str = ''


def partial_word(target, labels, frames, peaks, last):
    """Experimental C. Compare spelling hypotheses in an independent CTC pass.

    Extract the final acoustic word between detected separator runs. Require
    both an absolute majority of the path probability and 100:1 odds over
    the full form. A poor fit to *both* is inconclusive. This is a letter
    model, so a missing sound need not appear as a missing letter.
    """
    if len(target) < 3 or any(c not in labels for c in target):
        return '', 'short or unsupported ending'
    best = frames.argmax(axis=1)
    sep = labels.index('|')
    prior = np.flatnonzero(best[:last] == sep)
    if not len(prior) or not (peaks < prior[-1]).any():
        return '', 'no clear word boundary'
    following = np.flatnonzero(best[last + 1:] == sep)
    end = last + 1 + following[0] if len(following) else len(frames)
    segment = frames[prior[-1] + 1:end]
    scores = prefix_log_probs(segment, [labels.index(c) for c in target])
    length = 2 + int(np.argmax(scores[1:-1]))
    prefix = target[:length]
    partial, full = scores[length - 1], scores[-1]
    detail = f'{prefix} vs {target}, log scores {partial:.2f} / {full:.2f}'
    if (partial >= log(.5) and partial - full >= log(100.)
            and not _homophones(prefix, target)):
        return prefix, detail
    return '', detail


class EndingChecks:
    """Evaluate one checkpoint against the latest available acoustic window."""

    def __init__(self, sentence, labels, alternatives=None, *, verify_word=False, check_late=False):
        self.cue = tuple(normalize_text(sentence).split())
        self.target = _words(sentence)[-1]
        self.labels = tuple(labels)
        self.alternatives = alternatives or CueAlternatives()
        self.verify_word = verify_word
        self.check_late = check_late

    def inspect(self, samples, at, frames):
        """Samples are a prefix ending at the proposed trigger, in float PCM."""
        if at > len(samples):
            raise ValueError('Future acoustic window')
        peaks = _peaks(frames)
        last = next((p for p in reversed(peaks)
                     if self.labels[frames[p].argmax()].isalpha()), None)
        if last is None:
            return Evidence(detail='no final letter')
        point = max(0, at - CONTEXT) + int(last) * 320 + 200
        if len(samples) - point > 2 * RATE:
            return Evidence(detail='stale window')
        drop, threshold = level_change(samples[:at], point)
        fragment, detail = '', ''
        if self.verify_word:
            fragment, detail = partial_word(self.target, self.labels, frames, peaks, last)
        text = ''
        if self.check_late:
            raw = ''.join(self.labels[token] for token in frames[peaks].argmax(axis=1))
            text = raw.replace('|', ' ').strip()
        return Evidence(drop, threshold, fragment, detail, point, text)

    def evaluate(self, full, short, samples, window=None, *, history=()):
        """Return the reason to decline this attempt or an empty string."""
        evidence = (self.inspect(samples, *window) if window is not None
                    else Evidence(detail='no pause window'))
        if evidence.drop_db >= evidence.threshold_db:
            return 'A: abrupt cutoff', evidence
        conflict = self.alternatives.conflict(self.cue, full, short)
        if conflict:
            return conflict, evidence
        if evidence.fragment:
            return 'C: stronger partial ending', evidence
        if self.check_late and evidence.last_sample is not None:
            return late_completion(self.cue, samples, history, evidence.last_sample,
                                   evidence.acoustic_text), evidence
        return '', evidence
