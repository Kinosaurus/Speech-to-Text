"""Causal late-completion tests without model weights or private recordings."""
import unittest

import numpy as np

from benchmarks.acoustic_capture import RATE
from benchmarks.ending_checks import EndingChecks
from benchmarks.late_completion import late_completion
from benchmarks.replay_endings import decide


LABELS = tuple('-|abcdefghijklmnopqrstuvwxyz')
CUE = 'we found a toy'
WORDS = tuple(CUE.split())
HALF = 'we found a'
PEAK = RATE


def audio(before=.08, after=.001):
    return np.repeat([before, after], [RATE, RATE + RATE // 2])


def updates(t=1.92, prior=1.12):
    return [[prior, HALF, HALF, False], [t, CUE, CUE, False]]


def window(text, at):
    # The last letter is just before 1 s, followed by blank frames.
    indices = [LABELS.index(ch) for ch in text.replace(' ', '|')]
    frames = np.full((at // 320 - 1, len(LABELS)), -25., np.float32)
    frames[:, 0] = 0.
    for j, token in enumerate(reversed(indices)):
        frames[49 - 2*j, 0] = -25.
        frames[49 - 2*j, token] = 0.
    return frames


class LateCompletionTests(unittest.TestCase):
    def test_quiet_gap_requires_both_earlier_texts_and_the_acoustic_ending(self):
        quiet = audio()
        self.assertTrue(late_completion(WORDS, quiet, updates(1.76), PEAK, HALF).startswith('D:'))
        self.assertFalse(late_completion(WORDS, quiet, updates(1.75), PEAK, HALF))
        self.assertFalse(late_completion(WORDS, quiet, updates(1.76), PEAK, CUE))
        hist = updates(1.76)
        hist[0][2] = 'we found'
        self.assertFalse(late_completion(WORDS, quiet, hist, PEAK, HALF))
        quiet[23000:26000] = .1
        self.assertFalse(late_completion(WORDS, quiet, updates(1.76), PEAK, HALF))

    def test_new_word_after_sustained_cutoff(self):
        samples = audio()
        heard = 'we saw a dog'
        self.assertTrue(late_completion(WORDS, samples, updates(1.8), PEAK, heard).startswith('E:'))
        self.assertFalse(late_completion(WORDS, samples, updates(1.79), PEAK, heard))
        self.assertFalse(late_completion(WORDS, samples, updates(), PEAK, CUE))
        longer = ('today', 'again') + WORDS
        self.assertFalse(late_completion(longer, samples, updates(), PEAK, heard))

    def test_no_rejection_on_a_brief_dip(self):
        samples = audio(after=.08)
        samples[PEAK:PEAK + 160] = 0.
        self.assertFalse(late_completion(WORDS, samples, updates(), PEAK, 'a dog'))

    def test_treble_cutoff_can_survive_a_loud_low_frequency_background(self):
        times = np.arange(2 * RATE) / RATE
        wave = .08 * np.sin(2*np.pi*100*times)
        wave[:PEAK] += .05 * np.sin(2*np.pi*3200*times[:PEAK])
        self.assertIn('high-frequency', late_completion(WORDS, wave, updates(), PEAK, 'a dog'))

    def test_missing_or_future_evidence_abstains(self):
        self.assertFalse(late_completion(WORDS, audio(), updates(), None, HALF))
        self.assertFalse(late_completion(WORDS, audio(), [], PEAK, HALF))
        self.assertFalse(late_completion(WORDS, audio(), updates(), PEAK, ''))
        self.assertFalse(late_completion(WORDS, audio()[:RATE * 2], updates(2.1), PEAK, HALF))
        self.assertFalse(late_completion(WORDS, audio(), updates()[1:], PEAK, HALF))

    def test_paired_release_has_no_lookahead_or_extra_tick(self):
        # These levels make the gap quiet but too small for A to veto.
        samples = audio(after=.025)
        at = 19200
        left, right = window(HALF, at), window(CUE, at)
        scores = np.vstack([left, right])
        later = RATE * 2 + 1280
        events = [(at, 0, len(left)), (later, len(left), len(right))]
        for path in ('acoustic', 'ordered'):
            options = [(RATE*2, path), (later, 'confirmed')]
            for enabled in (False, True):
                check = EndingChecks(CUE, LABELS, check_late=enabled)
                t, _, log = decide(samples, updates(), options, events, scores, check, [])
                self.assertEqual(t, later / RATE if enabled else 2.)
                self.assertEqual(len(log), 2 if enabled else 1)
                self.assertEqual(log[0]['reason'].startswith('D:'), enabled)


if __name__ == '__main__':
    unittest.main()
