"""Offline trial of a permissive, single-cue matcher on paired live transcripts.

Create a new instance for one expected sentence. It has no page search, no
knowledge of other cues and no access to file duration or evaluation labels.
Feed real audio packets even if neither decoder has changed its hypothesis.
"""

from collections import deque
from typing import NamedTuple

import numpy as np

from books_to_life.matching.checkpoint_matcher import normalize_text
from books_to_life.runtime.pasketti_checks import _context, _match, _similarity


class _Activity(NamedTuple):
    recent: bool
    quiet: bool
    hesitant: bool
    sustained: bool


class LenientSentence:
    """One-shot detector for paired, cumulative texts on mono 16 kHz PCM16.

    In guarded mode the fallback checks both endings and the penultimate
    word. In wide mode either decoder can supply a loosely matched phrase.
    Both modes can also hold the usual dual tracker's decision briefly.
    """

    FRAME = 320  # 20 ms
    STABLE = 2560  # If still speaking, wait one decoder step.
    MAX_WAIT = 10240

    def __init__(self, sentence, *, guarded=True):
        self.guarded = guarded
        self.cue = tuple(normalize_text(sentence).split())
        if len(self.cue) < 4:
            raise ValueError('Expected at least four cue words')
        self._tail = np.empty(0, dtype=np.int16)
        self._power = deque(maxlen=250)
        self.samples = 0
        self.fired = False
        self._texts = ("", "")
        self._pending = [None, None]
        self._confirmed = None

    def decline(self):
        """Withdraw a proposed play, allowing a fresh reading to qualify.

        Keep the text and audio history so an unchanged transcript cannot
        trigger the same proposal again on the next packet.
        """
        if not self.fired:
            raise RuntimeError('No release to decline')
        self.fired = False
        self._pending = [None, None]
        self._confirmed = None

    def _feed_audio(self, block):
        samples = np.frombuffer(block, dtype='<i2')
        self.samples += len(samples)
        if self._tail.size:
            samples = np.concatenate((self._tail, samples))
        end = len(samples) // self.FRAME * self.FRAME
        self._tail = samples[end:].copy()
        if end:
            frames = samples[:end].astype(np.float32).reshape(-1, self.FRAME)
            self._power.extend(np.mean(frames ** 2, axis=1))

    def _activity(self):
        # Use a rolling level so loud earlier speakers do not dominate.
        power = np.asarray(self._power)
        if len(power) < 6:
            return _Activity(False, False, False, False)
        cutoff = max(32768**2 * 1e-5, np.percentile(power, 95) * 10**(-2.6))
        active = power >= cutoff
        quiet = not active[-6:].any()
        # Ignore clicks and isolated short bursts after a long gap.
        idx = np.flatnonzero(active)
        if len(idx) < 6:
            return _Activity(False, quiet, False, False)
        # Retain the 800 ms opening window. Give longer, more distinctive
        # phrases up to twice as much time to arrive from the decoder.
        window = 40 if len(self.cue) <= 5 else 80
        sustained = idx[-1] - idx[-6] < 24
        recent = idx[-6] >= len(active) - window and sustained
        hesitant = np.any(np.diff(idx[-100:]) >= 50)
        return _Activity(recent, quiet, hesitant, sustained)

    def feed(self, pcm, full, short, *, confirmed=False):
        """Feed one packet with optional confirmation from the live tracker.

        Pass confirmed only on its actual release packet. No end-of-file
        flush, new speaker label or estimated finish time is needed.
        """
        if self.fired or not pcm:
            return None
        self._feed_audio(pcm)
        state = None
        if confirmed:
            state = self._activity()
            # A standard confirmation already checked recency where
            # necessary. Veto isolated bursts on the short opening route.
            if state.sustained or len(self.cue) > 5:
                self._confirmed = self.samples
        if self._confirmed is not None:
            # A trusted complete final word after a pause needs no extra
            # delay. A fragment or ongoing speech still gets a decoder step.
            state = state or self._activity()
            complete = state.quiet and any(
                normalize_text(text).split()[-1:] == [self.cue[-1]]
                for text in (full, short))
            if complete or self.samples - self._confirmed >= self.STABLE:
                self.fired = True
                return 'confirmed'
        if (full, short) == self._texts and not any(self._pending):
            return None
        if (full, short) != self._texts:
            pair = tuple(tuple(normalize_text(s).split()) for s in (full, short))
            for i, words in enumerate(pair):
                if words == tuple(normalize_text(self._texts[i]).split()):
                    # A correction in the other stream can withdraw support.
                    if self._pending[i] and not _match(self.cue, words, pair[1 - i], self.guarded):
                        self._pending[i] = None
                    continue
                self._pending[i] = None
                route = _match(self.cue, words, pair[1 - i], self.guarded)
                if route:
                    state = state or self._activity()
                    if state.recent:
                        self._pending[i] = self.samples, route, state.hesitant
            self._texts = (full, short)
        for i, pending in enumerate(self._pending):
            if not pending:
                continue
            since, route, hesitant = pending
            elapsed = self.samples - since
            if elapsed > self.MAX_WAIT:
                self._pending[i] = None
                continue
            state = state or self._activity()
            settled = state.quiet and (route != 'phonetic' or elapsed >= self.STABLE)
            if settled or (not hesitant and elapsed >= self.STABLE):
                self.fired = True
                return route
        return None
