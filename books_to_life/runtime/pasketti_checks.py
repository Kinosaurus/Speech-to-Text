"""Optional single-sentence confirmations on the existing ASR event clock.

Call observe once per sample position with all transcript and pause changes
at that position. The caller gives the original tracker priority on ties and
closes the cue on a skip, a page change or a play. No end labels or future
audio enter the decision.
"""
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from books_to_life.matching.checkpoint_matcher import fuzz, normalize_text
from books_to_life.matching.phonetic_endpoint import pronunciations
from books_to_life.runtime.pasketti_vad import RATE

CONTEXT = 8 * RATE
FRAME = RATE // 50


@lru_cache(maxsize=16384)
def _similarity(book, heard):
    if book == heard:
        return 1.0
    sounds = max((fuzz.ratio(a, b) for a in pronunciations(book)
                  for b in pronunciations(heard)), default=0)
    return max(sounds, fuzz.ratio(book, heard)) / 100


def _context(book, heard):
    """Best ordered support before the ending. Each word can vote once."""
    row = [0.] * (len(heard) + 1)
    for target in book:
        old = row
        row = [0.]
        for j, word in enumerate(heard, 1):
            similarity = _similarity(target, word)
            vote = similarity if similarity >= .6 else 0.
            row.append(max(old[j], row[-1], old[j - 1] + vote))
    return row[-1]


def _match(cue, words, other, guarded):
    if len(words) < 3:
        return None
    last, heard = cue[-1], words[-1]
    before = words[-(len(cue) + 3):-1]
    # A repeated ending is authored content. Dropping the first copy as
    # a skipped word could release the effect a full word too soon.
    if cue[-2] == last:
        copies = 2
        while copies < len(cue) and cue[-copies - 1] == last:
            copies += 1
        if words[-copies:] != cue[-copies:]:
            return None
    # If the other decoder is still spelling the last word, wait.
    if other and 1 < len(other[-1]) < len(last) and last.startswith(other[-1]):
        return None
    if guarded:
        # Verify the final phrase on a rescue. A different subject can
        # change which of several short, repetitive lines was read.
        if not other or other[-1] != heard or _similarity(cue[-2], words[-2]) < .6:
            return None
        if len(cue) <= 5 and not any(_similarity(cue[0], w) == 1 for w in before[:-1]):
            return None
    if words[-len(cue):] == cue:
        return 'exact'
    exact = last == heard
    if not exact and (last.startswith(heard) or heard.startswith(last)
                      or heard in cue[:-1] or last in before[-2:]
                      or min(len(last), len(heard)) < 3
                      or _similarity(last, heard) < 2 / 3):
        return None
    # Strong disagreement on the beginning and ending at the same time
    # can mean one stream is still hearing the start of the sentence.
    if not any(_similarity(u, v) >= .6 for u in cue[:2] for v in before):
        if not other or other[-1] != heard:
            return None
    evidence = _context(cue[:-1], before)
    if exact and evidence >= max(1.6, .35 * (len(cue) - 1)):
        return 'ordered'
    if not exact and evidence >= max(1.9, .50 * (len(cue) - 1)):
        return 'phonetic'
    return None


def level_change(samples, peak):
    """Largest adjacent 10 ms RMS drop within 40 ms of a final letter.

    Work in 16 kHz, full-scale-normalized float PCM. Estimate speech and
    background from at most five seconds ending at this acoustic snapshot.
    """
    length = min(len(samples) // 320, 250) * 320
    cuts = peak + np.arange(-40, 41) * 16
    cuts = cuts[(cuts >= 160) & (cuts + 160 <= len(samples))]
    if not length or not len(cuts):
        return 0., 15.
    frames = samples[-length:].reshape(-1, 320)
    low, high = np.percentile(np.mean(frames ** 2, axis=1), [10, 95])
    floor = 10 ** -6.5
    span = 10 * np.log10((high + floor) / (low + floor))
    left = cuts[0] - 160
    power = samples[left:cuts[-1] + 160] ** 2
    total = np.r_[0., np.cumsum(power, dtype=np.float64)]
    p = cuts - left
    before = (total[p] - total[p - 160]) / 160
    after = (total[p + 160] - total[p]) / 160
    drop = np.max(10 * np.log10((before + floor) / (after + floor)))
    return float(drop), max(15., float(span) - 3.)


@dataclass(frozen=True)
class Cutoff:
    reject: bool = False
    drop_db: float = 0.
    threshold_db: float = 15.


def abrupt_cutoff(pcm):
    """A. Anchor the existing drop check at the last active 20 ms frame."""
    if len(pcm) % (2 * FRAME):
        raise ValueError("Expected complete 20 ms PCM16 frames")
    if not len(pcm):
        return Cutoff()
    samples = np.frombuffer(pcm[-2 * CONTEXT:], '<i2').astype(np.float64) / 32768.
    power = np.mean(samples.astype(np.float32).reshape(-1, FRAME) ** 2, axis=1)
    db = 10 * np.log10(power + 1e-11)
    low, high = np.percentile(db, [10, 95])
    # Same activity floor as benchmarks.acoustic_capture.pauses.
    floor = max(-55., high - 27., min(low + 9., high - 14.))
    active = np.flatnonzero(db >= floor)
    if not len(active):
        return Cutoff()
    drop, threshold = level_change(samples, (int(active[-1]) + 1) * FRAME)
    return Cutoff(drop >= threshold, drop, threshold)


@dataclass(frozen=True)
class Pause:
    """Final decoded word in broad phones and the PCM16 window ending now."""

    ending: tuple[str, ...]
    age_frames: int
    pcm: bytes | memoryview


class PauseConfirmation:
    """A+B by default. C permits a text revision after the most recent pause."""

    MAX_AGE = 40  # Pasketti's existing 20 ms frame clock, last frame has age 1

    def __init__(self, sentence, expected_ending, *, allow_revision=False):
        self.cue = tuple(normalize_text(sentence).split())
        if len(self.cue) < 4 or not expected_ending:
            raise ValueError("Expected at least four cue words and a final pronunciation")
        self.ending = tuple(expected_ending)
        self.allow_revision = allow_revision
        self._pair = ("", "")
        self._last = -1
        self._pause_at = -1
        self._pause = None
        self._closed = False

    def close(self):
        self._closed = True
        self._pause = None

    def _supports_ending(self, a, b):
        # The older ordered matcher permits substitutions in the context.
        # Both recognisers must supply the actual target ending here.
        return any(
            words and words[-1] == self.cue[-1]
            and _match(self.cue, words, other, False) in ("exact", "ordered")
            for words, other in ((a, b), (b, a))
        )

    def observe(self, sample, *, texts=None, pause=None):
        """Return the first new release reason, or None. Time is in 16 kHz samples."""
        if self._closed:
            return None
        if sample <= self._last:
            raise ValueError("Group simultaneous updates and use increasing sample positions")
        self._last = sample
        if texts is not None:
            self._pair = texts
        if pause is not None:
            if pause.age_frames < 1 or len(pause.pcm) != 2 * min(sample, CONTEXT):
                raise ValueError("Expected a causal pause window and one-based phone age")
            self._pause_at = sample
            self._pause = pause
        elif not self.allow_revision or texts is None or self._pause is None:
            return None

        evidence = self._pause
        age = evidence.age_frames + round((sample - self._pause_at) / FRAME)
        usable = age <= self.MAX_AGE and evidence.ending == self.ending
        if not self.allow_revision or not usable:
            self._pause = None
        if pause is None and not usable:
            return None

        a, b = (tuple(normalize_text(s).split()) for s in self._pair)
        if pause is not None and a == b == self.cue:
            reason = "exact_at_pause"  # A
        elif usable and self._supports_ending(a, b):
            reason = "joint_at_pause" if pause is not None else "joint_on_revision"  # B or C
        else:
            return None
        # C must use the original pause, never the later audio around a revision.
        if abrupt_cutoff(evidence.pcm).reject:
            self._pause = None
            return None
        self.close()
        return reason
