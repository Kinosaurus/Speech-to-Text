import unittest

import numpy as np

from benchmarks.ending_checks import prefix_log_probs
from benchmarks.pasketti_checks import PhonePrefixes, abrupt_cutoff, release


class PauseChecksTest(unittest.TestCase):
    def setUp(self):
        self.guard = PhonePrefixes(
            {'<blank>': 0, '|': 1, 'b': 2, 'd': 3, 'a': 4, 'i': 5, '\u0361': 6},
            {'b': 'B', 'd': 'D', 'a': 'AA', 'i': 'IY', 'ai': 'AY'})

    def logp(self, ids):
        values = np.full((len(ids), 7), 1e-6)
        values[np.arange(len(ids)), ids] = 1 - 6e-6
        return np.log(values)

    def test_quiet_and_abrupt(self):
        self.assertFalse(abrupt_cutoff(bytes(32000)).reject)
        wave = np.tile(np.array([2000, -2000], dtype='<i2'), 8000)
        self.assertFalse(abrupt_cutoff(wave.tobytes()).reject)
        self.assertTrue(abrupt_cutoff(wave.tobytes() + bytes(12800)).reject)
        with self.assertRaises(ValueError):
            abrupt_cutoff(bytes(9))

    def test_repeated_tokens_and_blanks(self):
        logp = self.logp([2, 2, 0, 2, 3, 0])
        np.testing.assert_allclose(self.guard.scores(('B', 'B', 'D'), logp),
                                   prefix_log_probs(logp, [2, 2, 3]))

    def test_tied_and_untied_vowels_end_only_on_phone_boundaries(self):
        for vowel in ([4, 5], [4, 6, 5]):
            lp = self.logp([2, *vowel, 3])
            scores = self.guard.scores(('B', 'AY', 'D'), lp)
            self.assertEqual(len(scores), 3)
            self.assertGreater(scores[-1], np.log(.99))

    def test_partial_and_complete(self):
        partial = self.logp([2, 1, 0, 2, 0, 0, 4])
        complete = self.logp([2, 1, 0, 2, 4, 0, 3])
        phones = ('B', 'AA', 'D')
        self.assertTrue(self.guard.inspect(phones, partial, .7, 1).reject)
        self.assertFalse(self.guard.inspect(phones, complete, .7, 1).reject)
        for score, age in [(1., 1), (.7, 2)]:
            self.assertFalse(self.guard.inspect(phones, partial, score, age).reject)
        self.assertFalse(self.guard.inspect(phones, partial[2:], .7, 1).reject)
        self.assertFalse(self.guard.inspect(phones, partial[:4], .7, 1).reject)
        self.assertFalse(self.guard.inspect(('B', 'AA', 'OOV'), partial, .7, 1).reject)

    def test_unclear_pronunciation_is_inconclusive(self):
        # Neither the prefix nor the whole expected word explains this ending.
        uncertain = self.logp([2, 1, 0, 2, 5, 0, 4])
        result = self.guard.inspect(('B', 'AA', 'D'), uncertain, .7, 1)
        self.assertLess(result.prefix_logp, np.log(.5))
        self.assertFalse(result.reject)

    def test_rejection_does_not_suppress_later_evidence(self):
        attempts = [(1., True), (2., False)]
        self.assertEqual(release(3., None, attempts), (2., 'phonetic'))
        self.assertEqual(release(1.5, None, attempts), (1.5, 'nemotron'))
        self.assertEqual(release(2., 2., attempts), (2., 'nemotron'))
        self.assertEqual(release(None, 1.5, attempts), (None, ''))
        self.assertEqual(release(None, None, attempts[:1]), (None, ''))
