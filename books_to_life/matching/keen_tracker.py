"""One-shot tracker for a supplied cue in a KeenASR oral-reading stream.

The caller owns book position. Arm a fresh tracker on entering a cue and
close the old one on a skip, manual reposition, reset or engine change.
All times are positions on the live 16 kHz input clock.
"""

from collections.abc import Callable
from dataclasses import dataclass
import re

from books_to_life.matching.checkpoint_matcher import normalize_text


RATE = 16_000
_PARTIAL = re.compile(r"#INC\b", re.I)
_PIECES = re.compile(r"<[^>]+>|[^\s<]+")


def _words(text):
    return tuple(normalize_text(text.replace("’", "'").replace("‘", "'")).split())


def _hypothesis(text):
    """Keep an unknown slot for rejected speech. Preserve the #INC flag."""
    for piece in _PIECES.findall(text):
        if piece.startswith("<"):
            yield "", False
            continue
        value, marks = _PARTIAL.subn("", piece)
        for word in _words(value):
            yield word, not marks


@dataclass(frozen=True)
class KeenDecision:
    sample: int
    candidate_sample: int
    match: str
    corroborated: bool


def ordered_span(cue, tokens, end, required=()):
    """Match backwards from a complete final token, never across snapshots."""
    last, complete = tokens[end]
    if not complete or last != cue[-1]:
        return None
    n = len(cue)
    # Fit a local span with at most two insertions (e.g. a restart),
    # optionally omitting one interior word in a longer sentence.
    omissions = range(1, n - 2) if n >= 5 else ()
    for omit in (None, *omissions):
        if omit in required:
            continue
        j = end - 1
        extra = marked = 0
        for i in range(n - 2, -1, -1):
            if i == omit:
                continue
            while j >= 0 and tokens[j][0] != cue[i] and extra < 2:
                j -= 1
                extra += 1
            if j < 0 or tokens[j][0] != cue[i] or (i in required and not tokens[j][1]):
                break
            marked += not tokens[j][1]
            j -= 1
        else:
            if marked + int(omit is not None) > n // 4:
                continue
            kind = "ordered" if extra or marked or omit is not None else "exact"
            return j + 1, kind
    return None


class KeenTracker:
    """Track the current checkpoint using cumulative, revisable partials.

    A completed cue must survive a short revision window. A timer is not
    another observation of a word. In optional corroboration mode a separate
    full-hint Nemotron stream must actually supply the ending too.
    """

    # Roughly two partial-update intervals. This is not the scoring deadline.
    SETTLE = RATE * 320 // 1000
    ENDING_SKEW = RATE * 800 // 1000

    def __init__(self, cue: str, *, require_standby: bool = False,
                 release_check: Callable[[KeenDecision], bool] | None = None):
        self.cue = _words(cue)
        if not self.cue:
            raise ValueError("A cue must contain words")
        self.require_standby = require_standby
        self._release_check = release_check
        # A short ending such as 'it' alone is weak corroboration.
        self._ending = self.cue[-2:] if len(self.cue[-1]) <= 3 else self.cue[-1:]
        self._clock = -1
        self._closed = False
        self._tokens = ()
        self._candidate = None
        self._end = None
        self._match = None
        self._standby = ()
        self._ending_at = None
        self._ending_end = None

    def close(self):
        self._closed = True
        self._candidate = self._end = self._match = None
        self._ending_at = self._ending_end = None
        self._tokens = self._standby = ()

    @property
    def due_sample(self):
        """Call observe on this clock tick, even if the SDK sends no update."""
        if self._candidate is None:
            return None
        due = self._candidate + self.SETTLE
        return due if due > self._clock else None

    def _match_end(self, tokens, end):
        match = ordered_span(self.cue, tokens, end)
        return match[1] if match is not None else None

    def _update_keen(self, sample, text):
        tokens = tuple(_hypothesis(text))
        if tokens == self._tokens:
            return
        previous, self._tokens = self._tokens, tokens
        # A reader can start the next sentence while the timer runs. Appending
        # more words to a still intact candidate must not erase it.
        if self._candidate is not None and previous[:self._end] == tokens[:self._end]:
            return
        self._candidate = self._end = self._match = None
        # A following word can arrive in the same callback as the ending.
        # A replacement must settle afresh. A withdrawal cancels the release.
        for end in range(len(tokens) - 1, max(-1, len(tokens) - 4), -1):
            kind = self._match_end(tokens, end)
            if kind is None:
                continue
            if previous[:end + 1] == tokens[:end + 1]:
                continue  # Old words resurfaced after a suffix was deleted.
            self._candidate = sample
            self._end = end + 1
            self._match = kind
            return

    def _update_standby(self, sample, text):
        words = _words(text)
        if words == self._standby:
            return
        previous, self._standby = self._standby, words
        if words[-len(self._ending):] == self._ending and words != previous[:len(words)]:
            self._ending_at, self._ending_end = sample, len(words)
        elif previous[:self._ending_end] != words[:self._ending_end]:
            self._ending_at = self._ending_end = None

    def observe(self, sample: int, *, keen: str | None = None,
                standby: str | None = None) -> KeenDecision | None:
        """Process one clock tick. None means unchanged and '' retracts text.

        Coalesce changes at the same sample before calling. Apply revisions
        before any timer due at that sample. Never feed an EOF transcript.
        """
        if self._closed:
            return None
        if type(sample) is not int or sample <= self._clock:
            raise ValueError("Expected increasing non-negative sample positions")
        self._clock = sample
        if keen is not None:
            self._update_keen(sample, keen)
        if self.require_standby and standby is not None:
            self._update_standby(sample, standby)
        start = self._candidate
        if start is None or sample < start + self.SETTLE:
            return None
        if self.require_standby:
            if sample > start + self.ENDING_SKEW:
                self._candidate = self._end = self._match = None
                return None
            if self._ending_at is None or abs(self._ending_at - start) > self.ENDING_SKEW:
                return None
        decision = KeenDecision(sample, start, self._match, self.require_standby)
        # Keep an unconfirmed proposal revisable. Only the caller's current
        # clock tick can release it, even if evidence describes older audio.
        if self._release_check is not None and not self._release_check(decision):
            return None
        self.close()
        return decision
