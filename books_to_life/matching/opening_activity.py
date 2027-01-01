"""Causal audio evidence for an exact, short opening line."""
import numpy as np

from books_to_life.matching.checkpoint_matcher import normalize_text


class OpeningClock:
    """Schedule checks on the 16 kHz audio clock, relative to actual word changes."""

    INTERVAL = 2560  # 160 ms

    def __init__(self):
        self.next_sample = None
        self._words = ([], [])
        self._remaining = 0
        self.active = True

    def observe(self, pair, samples):
        if not self.active:
            return
        words = tuple(normalize_text(text).split() for text in pair)
        if any(len(side) > 5 for side in words):
            self.active = False
            self.next_sample = None
        elif words != self._words:
            self._words = words
            self._remaining = 2
            self.next_sample = samples + self.INTERVAL
        elif samples == self.next_sample:
            # Formatting changes can satisfy a due check, but must never
            # reschedule it relative to a punctuation-only update.
            self._remaining -= 1
            self.next_sample = samples + self.INTERVAL if self._remaining else None


class OpeningActivity:
    """Summarize mono 16 kHz audio in complete 20 ms frames.

    The threshold adapts to the session volume. Neither the noise floor nor
    the quiet check may use audio beyond the current decoder packet.
    """

    FRAME_SAMPLES = 320

    def __init__(self):
        self._tail = np.empty(0, dtype=np.float32)
        self._levels = []

    def feed(self, block):
        samples = np.asarray(block, dtype=np.float32)
        if self._tail.size:
            samples = np.concatenate((self._tail, samples))
        end = len(samples) - len(samples) % self.FRAME_SAMPLES
        self._tail = samples[end:].copy()
        if end:
            frames = samples[:end].reshape(-1, self.FRAME_SAMPLES)
            power = np.mean(frames ** 2, axis=1)
            self._levels.extend(10 * np.log10(1e-11 + power))

    def snapshot(self):
        if not self._levels:
            return {'recent': False, 'quiet': False}
        threshold = max(-50., float(np.percentile(self._levels, 95)) - 26.)
        # At least 60 ms together within 800 ms. A single peak is insufficient.
        active = np.asarray(self._levels[-40:]) >= threshold
        return {
            'recent': bool((active[:-2] & active[1:-1] & active[2:]).any()),
            'quiet': len(active) >= 8 and not active[-8:].any(),
        }
