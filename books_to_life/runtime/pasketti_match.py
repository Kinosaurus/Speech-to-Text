"""Continuous Pasketti-Phonetic support for dual Nemotron snapshots."""
from collections import deque
from functools import lru_cache
import re

import numpy as np

from books_to_life.matching.checkpoint_matcher import fuzz, normalize_text
from books_to_life.matching.keen_acoustic import _ipa_word
from books_to_life.matching.phonetic_endpoint import pronunciations
from books_to_life.runtime.pasketti_checks import Pause, PauseConfirmation, abrupt_cutoff


@lru_cache(maxsize=8192)
def _cmu(word):
    """Canonical dictionary reading, then generic regular forms and compounds."""
    known = pronunciations(word)
    if known:
        return known[0]
    if word.endswith('ed'):
        stem = pronunciations(word[:-2]) or pronunciations(word[:-1])
        if stem:
            last = stem[0][-1]
            if last in ('T', 'D'):
                return stem[0] + ('IH', 'D')
            if last in ('P', 'K', 'F', 'TH', 'S', 'SH', 'CH'):
                return stem[0] + ('T',)
            return stem[0] + ('D',)
    for i in range(len(word)-3, 2, -1):
        left, right = word[:i], word[i:]
        first = pronunciations(left)
        if not first and left.startswith('kn'):
            first = pronunciations(left[1:])
        second = pronunciations(right)
        if first and second:
            return first[0] + second[0]
    # Unavailable dictionary phones cannot contribute any credit. Retain
    # one nonmatching position per letter to keep omissions in the denominator.
    return tuple('OOV:' + c for c in word)


@lru_cache(maxsize=8192)
def reference(sentence):
    return tuple(_cmu(w) for w in re.findall("[a-z]+(?:'[a-z]+)*", sentence.lower().replace('’', "'")))


def _score(expected, actual, free_start):
    """Hard phone votes reduce the acoustic alignment to a longest common subsequence."""
    n, m = len(expected), len(actual)
    if not n or not m:
        return 0.
    heard = np.asarray(actual[::-1])
    row = np.zeros(m + 1)
    for phone in reversed(expected):
        row[1:] = np.maximum.accumulate(np.maximum(row[1:], row[:-1] + (heard == phone)))
    if free_start:
        return float(np.max(2 * row[1:] / (n + np.arange(1, m + 1))))
    return float(2 * row[-1] / (n + m))


def _phonetic(cue, words, frames_since_last):
    """Ordered prefix agreement plus an exact or well-supported final word."""
    if len(cue) < 4 or len(words) < 3:
        return False
    target, heard = cue[-1], words[-1]
    prefix = tuple(c for word in cue[:-1] for c in word)
    before = tuple(c for word in words[:-1] for c in word)
    context = _score(prefix, before, True)
    ending = _score(tuple(target), tuple(heard), False)
    if frames_since_last > PauseConfirmation.MAX_AGE:
        return False
    if target != heard and (target[:len(heard)] == heard or heard[:len(target)] == target):
        return False
    copies = 1
    while copies < len(cue) and cue[-1-copies] == target:
        copies += 1
    if copies > 1 and words[-copies:] != cue[-copies:]:
        return False
    opening = max((fuzz.ratio(cue[0], w) / 100 for w in words[-len(cue)-2:-2]), default=0.)
    distinct = len(cue) > 5 or opening >= .5
    exact = target == heard and ending >= .85
    close = (len(target) >= 3 and len(heard) >= 3 and ending >= .60
             and fuzz.ratio(target, heard) / 100 >= 2 / 3 and target[-1] == heard[-1])
    enough = ((exact and context >= (.62 if len(target) < 3 else .52))
              or (close and context >= .70))
    return bool(distinct and enough)


class PauseMatcher:
    """Give each pause at most one unambiguous release in a three-cue window.

    The GPU and Nemotron finish independently. Use only transcripts up to
    the pause for A and B. A later snapshot must satisfy C, including when
    it arrived before the corresponding GPU result.
    """

    def __init__(self, cues):
        self.cues = list(cues)
        self.refs = [reference(cue) for cue in self.cues]
        self.cursor = 0
        self._progress_at = -1
        self._snapshots = deque(maxlen=64)
        self._pause_at = -1
        self._pause = None
        self._pending = {}

    def _discard(self):
        self._pending.clear()
        self._pause = None

    def advance(self, index):
        if index > self.cursor:
            self.cursor = index
            self._discard()

    def observe(self, sample, full, short, progress):
        if progress > self.cursor:
            self.advance(progress)
            self._progress_at = sample
        if self._snapshots and sample <= self._snapshots[-1][0]:
            return
        self._snapshots.append((sample, (full, short)))
        if self._pause is None:
            return
        if sample <= self._pause_at:
            # A late same-tick decoder result still belongs to this pause.
            return self._evaluate()
        return self._confirm(sample, (full, short))

    def pause(self, sample, pcm, ipa, age):
        if sample <= max(self._pause_at, self._progress_at):
            return
        self._discard()
        self._pause_at = sample
        if abrupt_cutoff(pcm).reject:
            return
        decoded = (tuple(_ipa_word(w)) for w in ipa.replace('|', ' ').split())
        self._words = tuple(w for w in decoded if w)
        self._pause = Pause(self._words[-1] if self._words else (), age, pcm)
        return self._evaluate()

    def _evaluate(self):
        self._pending.clear()
        acoustic = set()
        for i in range(self.cursor + 1, min(len(self.cues), self.cursor + 3) + 1):
            cue, ref = self.cues[i - 1], self.refs[i - 1]
            if _phonetic(ref, self._words, self._pause.age_frames):
                acoustic.add(i)
            elif ref and len(normalize_text(cue).split()) >= 4:
                self._pending[i] = PauseConfirmation(cue, ref[-1], allow_revision=True)
        texts = next((t for s, t in reversed(self._snapshots) if s <= self._pause_at), ("", ""))
        hit = self._confirm(self._pause_at, texts, self._pause, acoustic)
        for sample, pair in self._snapshots:
            if self._pause is None:
                break
            if sample > self._pause_at:
                hit = self._confirm(sample, pair)
        return hit

    def _confirm(self, sample, texts, pause=None, acoustic=()):
        accepted = set(acoustic)
        for index, helper in self._pending.items():
            if helper.observe(sample, texts=texts, pause=pause):
                accepted.add(index)
        if accepted:
            self._discard()
            if len(accepted) == 1:
                self.cursor, = accepted
                return self.cursor, self._pause_at
