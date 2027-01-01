"""A conservative, optional incomplete-word veto for the Keen tracker."""

from dataclasses import dataclass
from math import log, exp

import numpy as np

from books_to_life.matching.ctc_prefixes import CTCPrefixes
from books_to_life.matching.keen_acoustic import _IPA
from books_to_life.matching.keen_tracker import KeenTracker, RATE
from books_to_life.matching.phonetic_endpoint import pronunciations


# Start after one more audio block. Leave the rest of Keen's revision window
# for asynchronous inference. Never hold a trigger to wait for this result.
LOOKAHEAD = RATE * 80 // 1000
CONTEXT = RATE * 3
FRAME = RATE // 50


def verification_window(candidate):
    """Sample bounds for a job launched during Keen's revision interval."""
    end = candidate + LOOKAHEAD
    return max(0, end - CONTEXT), end


def pending_verification(tracker, now):
    """Return (candidate, first sample, exclusive end) for the active timer.

    Schedule once per candidate. Cancel on a changed or withdrawn hypothesis.
    At delivery the result's own candidate and clock are checked again.
    """
    due = tracker.due_sample
    if due is None or now >= due:
        return None
    start = due - KeenTracker.SETTLE
    return start, *verification_window(start)


@dataclass(frozen=True)
class SoundCheck:
    reason: str
    reject: bool = False
    prefix: int = 0
    partial_mass: float = 0.
    full_mass: float = 0.


@dataclass(frozen=True)
class SoundResult:
    candidate: int
    audio_end: int
    ready: int
    check: SoundCheck

    def veto(self, decision):
        return (decision.candidate_sample == self.candidate
                and self.candidate + LOOKAHEAD == self.audio_end
                and self.audio_end <= self.ready <= decision.sample
                and self.check.reject)


class SoundVerifier:
    """Compare the final sound sequence with each unfinished pronunciation.

    Match only the most recent word segment, independent of the Keen text
    apart from its expected ending. Sum all CTC alignments for each sound
    prefix on exactly the same frames. A poor transcript alone is never
    evidence that the speaker stopped short.
    """

    def __init__(self, vocab):
        self.paths = CTCPrefixes(vocab, _IPA)

    def inspect(self, word, frames):
        if (frames.ndim != 2 or frames.shape[1] != self.paths.width
                or not len(frames) or not np.isfinite(frames).all()
                or not np.allclose(np.exp(frames).sum(axis=1), 1, atol=1e-4)):
            raise ValueError("Expected normalized CTC log probabilities")
        variants = pronunciations(word)
        if not variants:
            return SoundCheck("unknown word")
        greedy = frames.argmax(axis=1)
        spikes = np.flatnonzero(greedy > 1)
        if not len(spikes) or (len(frames) - spikes[-1]) * FRAME > RATE * .8:
            return SoundCheck("no recent sound")
        # A trailing delimiter belongs outside the word. Keep internal blanks
        # for repeat sounds, and never join two different words.
        last = int(spikes[-1])
        left = np.flatnonzero(greedy[:last] == 1)
        right = np.flatnonzero(greedy[last + 1:] == 1)
        start = int(left[-1]) + 1 if len(left) else 0
        end = last + 1 + int(right[0]) if len(right) else len(frames)
        segment = frames[start:end]
        best_full = best_prefix = -np.inf
        reached = 0
        for phones in variants:
            scores = self.paths.scores(phones, segment)
            if scores is None:
                return SoundCheck("unsupported sound")
            best_full = max(best_full, scores[-1])
            # A single consonant or vowel is too little evidence for a veto.
            if len(phones) >= 3:
                n = int(np.argmax(scores[1:-1])) + 2
                if scores[n - 1] > best_prefix:
                    reached, best_prefix = n, scores[n - 1]
        # Reuse the prior Pasketti partial-word standard. A dictionary
        # variant with a credible complete ending protects the candidate.
        reject = bool(best_prefix >= log(.5) and best_prefix - best_full >= log(100.))
        if reject:
            reason = "partial"
        elif best_full >= log(.5):
            reason = "supported"
        elif all(len(p) < 3 for p in variants):
            reason = "too short"
        else:
            reason = "uncertain"
        return SoundCheck(reason, reject, reached, exp(best_prefix), exp(best_full))
