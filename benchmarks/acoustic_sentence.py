"""Compare one expected sentence with independent, causal acoustic windows.

The acoustic pass receives CTC log probabilities, with no text, speaker or
timing annotations from the baseline. It adds a possible release alongside
Extra lenient. A normal release never waits for this branch.
"""

from dataclasses import dataclass
import re

import numpy as np

from benchmarks.lenient_sentence import _similarity


def _words(text):
    return re.findall("[a-z]+", text.lower().replace("'", "").replace("’", ""))


@dataclass(frozen=True)
class Evidence:
    text: str
    context: float
    ending: float
    accepted: bool


def _peaks(log_probs):
    """Collapse non-blank runs, retaining alternatives at each CTC spike."""
    best = log_probs.argmax(axis=1)
    boundaries = np.flatnonzero(np.diff(best, prepend=-1, append=-1))
    peaks = []
    for left, right in zip(boundaries, boundaries[1:]):
        token = best[left]
        if token:
            peaks.append(left + int(log_probs[left:right, token].argmax()))
    return np.asarray(peaks, dtype=int)


def _alignment(expected, observed, posterior, *, free_start):
    """Soft, ordered alignment to acoustic posteriors with insertion costs.

    Projecting the cue onto each peak lets a plausible second-choice sound
    earn partial credit. An absent letter gets no credit. The leading part
    of the window may contain a parent prompt unrelated to the next cue.
    """
    n, m = len(expected), len(observed)
    if not n or not m:
        return 0.
    # Reverse both sequences so a single pass can select the best suffix.
    likelihoods = posterior[::-1, expected[::-1]].T
    votes = np.where(np.asarray(expected[::-1])[:, None] == observed[::-1],
                     .75 + .25 * likelihoods, .75 * np.sqrt(likelihoods))
    row = np.zeros(m + 1)
    for credit in votes:
        # Either omit a reference symbol, align it, or skip a spoken one.
        row[1:] = np.maximum.accumulate(np.maximum(row[1:], row[:-1] + credit))
    if free_start:
        return float(np.max(2 * row[1:] / (n + np.arange(1, m + 1))))
    return float(2 * row[-1] / (n + m))


class AcousticSentence:
    """Score the latest ending without forcing every recording to fit."""

    def __init__(self, sentence, labels):
        self.cue = _words(sentence)
        self.labels = tuple(labels)
        self.lookup = {s: i for i, s in enumerate(labels)}
        if len(self.cue) < 4 or '|' not in self.lookup:
            raise ValueError('Expected an English sentence and word-delimited CTC labels')
        self.prefix = [self.lookup[c] for c in ''.join(self.cue[:-1])]
        self.ending = [self.lookup[c] for c in self.cue[-1]]

    def check(self, log_probs):
        """Inspect one window at the instant it is available."""
        peaks = _peaks(log_probs)
        probs = np.exp(log_probs[peaks].astype(np.float32))
        best = probs.argmax(axis=1)
        raw = ''.join(self.labels[k] for k in best)
        text = raw.replace('|', ' ').strip()
        words = _words(text)
        if len(words) < 3:
            return Evidence(text, 0., 0., False)
        # Delimit the final word before scoring. Punctuation carries no
        # acoustic credit. Word splits in the rest of the line are free.
        letters = np.flatnonzero([c.isalpha() for c in raw])
        boundary = raw.rfind('|', 0, letters[-1])
        head = letters[letters < boundary]
        tail = letters[letters > boundary]
        context = _alignment(self.prefix, best[head], probs[head], free_start=True)
        ending = _alignment(self.ending, best[tail], probs[tail], free_start=False)
        heard, target = words[-1], self.cue[-1]
        # A trailing partial or an older utterance cannot supply an ending.
        if (len(log_probs) - peaks[letters[-1]] > 40
                or (target != heard and (target.startswith(heard) or heard.startswith(target)))):
            return Evidence(text, context, ending, False)
        # Account for a repeated final word in full.
        copies = 1
        while copies < len(self.cue) and self.cue[-1 - copies] == target:
            copies += 1
        if copies > 1 and words[-copies:] != self.cue[-copies:]:
            return Evidence(text, context, ending, False)
        # For short prompts, shared tails alone can change the subject.
        opening = max((_similarity(self.cue[0], word)
                       for word in words[-len(self.cue)-2:-2]), default=0.)
        distinct = len(self.cue) > 5 or opening >= .5
        exact = target == heard and ending >= .85
        close = (len(target) >= 3 and len(heard) >= 3 and ending >= .60
                 and _similarity(target, heard) >= 2 / 3
                 and target[-1] == heard[-1])
        enough = ((exact and context >= (.62 if len(target) < 3 else .52))
                  or (close and context >= .70))
        return Evidence(text, context, ending, bool(distinct and enough))
