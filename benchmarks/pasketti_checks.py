"""Offline checks on a proposed phonetic release. Neither schedules another tick.

The input is the existing pause window (at most eight seconds of PCM16),
its greedy ending match and the CTC log probabilities from that same call.
The primary recogniser remains independent. A veto rejects just this proposal.
"""
from dataclasses import dataclass
from math import log

import numpy as np

from books_to_life.runtime.pasketti_checks import Cutoff, abrupt_cutoff
from books_to_life.matching.ctc_prefixes import CTCPrefixes


@dataclass(frozen=True)
class Partial:
    reason: str
    reject: bool = False
    prefix_length: int = 0
    prefix_logp: float | None = None
    full_logp: float | None = None


class PhonePrefixes(CTCPrefixes):
    def inspect(self, phones, log_probs, ending, frames_since_last):
        """B. Only question an inexact ending peaking on the last frame."""
        if ending >= 1. or frames_since_last != 1:
            return Partial("not flagged")
        if len(phones) < 3:
            return Partial("short word")
        if log_probs.ndim != 2 or log_probs.shape[1] != self.width:
            raise ValueError("CTC vocabulary mismatch")
        best = log_probs.argmax(axis=1)
        boundaries = np.flatnonzero(best == 1)
        if not len(boundaries) or not np.any(best[:boundaries[-1]] > 1):
            return Partial("no word boundary")
        scores = self.scores(phones, log_probs[boundaries[-1] + 1:])
        if scores is None or not np.isfinite(scores[-1]):
            return Partial("unsupported or too few frames")
        # Reuse the partial-word evidence standard from ending_checks.py.
        # Compare on identical frames, at boundaries between complete phones.
        length = int(np.argmax(scores[1:-1])) + 2
        prefix, full = float(scores[length - 1]), float(scores[-1])
        reject = prefix >= log(.5) and prefix - full >= log(100.)
        return Partial("partial" if reject else "no clear partial", reject, length, prefix, full)


def release(primary, passed, proposals):
    """Return the first eligible release and origin, without replaying a skip.

    Each proposal is (time, rejected). A tie belongs to the primary.
    Use either the arrival clock or the audio clock consistently.
    """
    for when, rejected in proposals:
        if primary is not None and when >= primary:
            break
        if passed is not None and when >= passed:
            break
        if not rejected:
            return when, 'phonetic'
    return (primary, 'nemotron') if primary is not None else (None, '')
