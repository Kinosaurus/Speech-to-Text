"""Optional audio checks at a KeenASR checkpoint. No second text stream.

Call observe at text changes, scheduled deadlines and phonetic result
deliveries. The PCM tail ends at the delivery clock, not at the last phone.
"""

from dataclasses import dataclass
from threading import Lock
import unicodedata

import numpy as np

from books_to_life.matching.audio_cutoff import sustained_drop
from books_to_life.matching.keen_tracker import KeenDecision, KeenTracker, RATE
from books_to_life.matching.phonetic_endpoint import pronunciations


FRAME = RATE // 50
HISTORY = 5 * RATE
MAX_AGE = RATE * 800 // 1000
SUPPORT = {"exact", "ending"}
_preload_lock = Lock()
_audio_ready = False


# Pasketti's IPA alphabet to unstressed CMU English. Keep unrecognised
# phones as nonmatching symbols instead of dropping them from the window.
_IPA = {
    'b': 'B', 'd': 'D', 'f': 'F', 'g': 'G', 'ɡ': 'G', 'h': 'HH',
    'j': 'Y', 'k': 'K', 'l': 'L', 'ɫ': 'L', 'm': 'M', 'n': 'N',
    'p': 'P', 'r': 'R', 'ɹ': 'R', 's': 'S', 't': 'T', 'v': 'V',
    'w': 'W', 'z': 'Z', 'ð': 'DH', 'ŋ': 'NG', 'ʃ': 'SH', 'ʒ': 'ZH',
    'ʤ': 'JH', 'ʧ': 'CH', 'θ': 'TH', 'dʒ': 'JH', 'tʃ': 'CH',
    'ɑ': 'AA', 'æ': 'AE', 'ʌ': 'AH', 'ə': 'AH', 'ɐ': 'AH',
    'ɔ': 'AO', 'ɛ': 'EH', 'ɚ': 'ER', 'ɝ': 'ER', 'ɪ': 'IH',
    'i': 'IY', 'ʊ': 'UH', 'u': 'UW', 'e': 'EY', 'o': 'OW',
    'ɑʊ': 'AW', 'aʊ': 'AW', 'ɑu': 'AW', 'au': 'AW',
    'ɑɪ': 'AY', 'aɪ': 'AY', 'ɑi': 'AY', 'ai': 'AY',
    'eɪ': 'EY', 'ei': 'EY', 'oʊ': 'OW', 'ou': 'OW',
    'ɔɪ': 'OY', 'ɔi': 'OY',
}
_DROP = str.maketrans('', '', 'ˈˌː\u0303\u0361')


def _ipa_word(word):
    cleaned = unicodedata.normalize('NFD', word).translate(_DROP)
    i = 0
    while i < len(cleaned):
        pair = cleaned[i:i+2]
        if len(pair) == 2 and pair in _IPA:
            yield _IPA[pair]
            i += 2
        else:
            yield _IPA.get(cleaned[i], 'IPA:' + cleaned[i])
            i += 1


@dataclass(frozen=True)
class PhoneWindow:
    """Independent Pasketti-Phonetic output for the pause ending at sample."""

    sample: int
    ipa: str
    age_frames: int  # 20 ms frames since the most recent CTC phone


def ending_evidence(word, pause, now):
    if pause is None:
        return "unavailable"
    if pause.sample > now:
        raise ValueError("Cannot verify with future audio")
    words = pause.ipa.replace("|", " ").split()
    if not words:
        return "blank"
    if now - pause.sample + pause.age_frames * FRAME > MAX_AGE:
        return "stale"
    variants = pronunciations(word)
    if not variants:
        return "unknown"
    heard = tuple(_ipa_word(words[-1]))
    if not heard:
        return "blank"
    if heard in variants:
        return "exact"
    # A partial pronunciation is never rescued by a matching suffix.
    if any(p[:len(heard)] == heard for p in variants):
        return "prefix"
    # A rhyme is evidence of the ending only. Keen supplies the actual word.
    if any(len(p) >= 3 and p[-2:] == heard[-2:] for p in variants):
        return "ending"
    return "different"


def audio_end(pcm, sample):
    """Return sustained cutoff and trailing inactive samples at the proposal."""
    # Align with the input stream's complete 20 ms frames.
    end = len(pcm) // 2 - sample % FRAME
    start = end % FRAME
    if end <= start:
        return "silent", 0
    y = np.frombuffer(pcm[2*start:2*end], "<i2").astype(np.float32) / 32768
    db = 10 * np.log10(np.mean(y.reshape(-1, FRAME) ** 2, axis=1) + 1e-11)
    low, high = np.percentile(db, [10, 95])
    floor = max(-55., high - 27, min(low + 9, high - 14))
    active = np.flatnonzero(db >= floor)
    if not len(active):
        return "silent", len(y)
    stop = (int(active[-1]) + 1) * FRAME
    quiet = len(y) - stop
    drop, treble = sustained_drop(y, stop)
    if drop >= max(10., .4 * (high - low)) or treble >= max(15., .5 * (high - low)):
        return "cutoff", quiet
    return "clear", quiet


def preload_audio_processing() -> None:
    """Warm the real cutoff path once, before starting the listening clock."""
    global _audio_ready
    with _preload_lock:
        if _audio_ready:
            return
        # Silence returns before SciPy loads. An internal level change also
        # exercises the high-pass filter design and its first application.
        probe = np.zeros(RATE, dtype="<i2")
        probe[RATE // 4:3 * RATE // 4] = 5000
        audio_end(probe.tobytes(), RATE)
        _audio_ready = True


class AcousticKeenTracker:
    """Check each settled proposal once. Strict can wait for a phone result.

    Balanced keeps Keen's timing, vetoing a cutoff, a truncated pronunciation
    or an unsupported completion that arrived after speech had stopped.
    Strict also requires positive evidence within 800 ms of the proposal.
    Revisions can replace a rejected proposal. Time alone cannot revive it.
    """

    def __init__(self, cue: str, *, strict=False, probability_veto=None):
        self._tracker = KeenTracker(cue, release_check=self._allow)
        preload_audio_processing()
        self.strict = strict
        self._probability_veto = probability_veto
        self._pause = None
        self._pcm = None
        self._proposal = None
        self._blocked = False
        self.reason = ""
        self.evidence = ""

    @property
    def due_sample(self):
        return self._tracker.due_sample

    def close(self):
        self._tracker.close()
        self._pause = None

    def _allow(self, decision: KeenDecision):
        now, start = decision.sample, decision.candidate_sample
        first = self._proposal != start
        if first:
            self._proposal = start
            self._blocked = False
        if self._blocked:
            return False
        if now - start > MAX_AGE:
            self._blocked = True
            self.reason = "expired"
            return False
        self.evidence = ending_evidence(self._tracker.cue[-1], self._pause, now)
        if first:
            state, quiet = audio_end(self._pcm, now)
            if state != "clear":
                self.reason = state
                self._blocked = True
                return False
            if self._probability_veto is not None and self._probability_veto(decision):
                self.reason = "incomplete-sounds"
                self._blocked = True
                return False
            if not self.strict:
                if self.evidence == "prefix":
                    self.reason = "prefix"
                    self._blocked = True
                    return False
                if (self.evidence == "different" and self._pause.sample <= start
                        and quiet >= now - start):
                    self.reason = "after-pause"
                    self._blocked = True
                    return False
        if self.evidence in SUPPORT:
            self.reason = "supported"
            return True
        self.reason = "unconfirmed" if self.strict else "inconclusive"
        return not self.strict

    def observe(self, sample: int, *, pcm, keen: str | None = None,
                pause: PhoneWindow | None = None) -> KeenDecision | None:
        """Provide exactly the latest min(sample, HISTORY) mono PCM16 samples."""
        tail = memoryview(pcm).cast("B")
        if len(tail) != 2 * min(sample, HISTORY):
            raise ValueError("Expected a PCM16 tail ending at the current clock")
        if pause is not None:
            if (not 0 <= pause.sample <= sample or pause.age_frames < 1
                    or pause.age_frames * FRAME > pause.sample):
                raise ValueError("Invalid or future phone window")
            # A slower job finishing out of order cannot displace newer audio.
            if self._pause is None or pause.sample > self._pause.sample:
                self._pause = pause
        self._pcm = tail
        try:
            return self._tracker.observe(sample, keen=keen)
        finally:
            self._pcm = None
