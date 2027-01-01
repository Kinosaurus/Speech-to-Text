"""Tests for the optional ending checks. No private captures or models required."""
from itertools import product
import unittest

import numpy as np

from benchmarks.ending_checks import (
    CueAlternatives, EndingChecks, level_change, prefix_log_probs,
)
from benchmarks.replay_endings import decide
from benchmarks.replay_lenient import releases


LABELS = list('-|abcdefghijklmnopqrstuvwxyz')
CUE = 'the rabbit wears a shirt'


def frames(text):
    tokens = [0]
    for char in text.replace(' ', '|'):
        tokens.extend((LABELS.index(char), 0))
    scores = np.full((len(tokens), len(LABELS)), -30., np.float32)
    scores[np.arange(len(tokens)), tokens] = 0.
    return np.vstack([scores, np.tile(scores[0], (10, 1))])


def evaluate(check, text):
    scores = frames(text)
    n = (len(scores) + 1) * 320
    return check.evaluate(CUE, CUE, np.zeros(n), (n, scores))


class EndingTests(unittest.TestCase):
    def test_adaptive_drop(self):
        # Abrupt energy change against a steady floor. A uniform gain
        # change should not meaningfully affect the measurement.
        samples = np.repeat([.15, .01], 16000)
        for scale in (1., .5):
            drop, threshold = level_change(samples * scale, 16000)
            self.assertAlmostEqual(drop, 23.52, delta=.1)
            self.assertAlmostEqual(drop - threshold, 3., delta=.1)
        self.assertAlmostEqual(level_change(samples, 12000)[0], 0.)
        self.assertEqual(level_change(np.zeros(1000), 400), (0., 15.))

    def test_adaptive_check_covers_either_release_path_and_allows_retry(self):
        scores = frames(CUE)
        at = (len(scores) + 1) * 320
        peak = (len(scores) - 12) * 320 + 200
        pcm = np.repeat([.2, .01], [peak, at - peak])
        policy = EndingChecks(CUE, LABELS)
        for source in ('exact', 'acoustic'):
            attempts = [(at, source), (at * 2, 'exact')]
            samples = np.r_[pcm, np.full(at, .1)]
            later = np.vstack([scores, scores[0], scores])
            windows = [(at, 0, len(scores)), (at * 2, len(scores), len(later))]
            t, _, log = decide(samples, [], attempts, windows, np.vstack([scores, later]),
                               policy, [])
            self.assertTrue(log[0]['reason'].startswith('A:'))
            self.assertEqual(t, at * 2 / 16000)

    def test_competing_lines_require_book_context(self):
        cue, other = 'she is good at tennis', 'teddy is good at tennis'
        shared = EndingChecks(cue, LABELS, CueAlternatives([cue, other]))
        self.assertTrue(shared.evaluate(other, other, [])[0].startswith('B:'))
        self.assertFalse(shared.evaluate(other, cue, [])[0])
        self.assertFalse(shared.evaluate(cue, cue, [])[0])
        self.assertFalse(EndingChecks(cue, LABELS).evaluate(other, other, [])[0])
        self.assertFalse(shared.evaluate('', '', [])[0])

    def test_conflicting_endings_only_relevant_on_ambiguous_line(self):
        lines = ['a bird has a coat', 'my bird has a coat']
        check = EndingChecks(lines[0], LABELS, CueAlternatives(lines))
        unclear = ('blue bird has a coat', 'blue bird has a cat')
        self.assertTrue(check.evaluate(*unclear, [])[0].startswith('B:'))
        self.assertFalse(EndingChecks(lines[0], LABELS).evaluate(*unclear, [])[0])

    def test_forward_sum_including_doubled_letters(self):
        rng = np.random.default_rng(80)
        probs = rng.dirichlet([2., 1., 1.], size=6)
        expected = {}
        for path in product(range(3), repeat=len(probs)):
            tokens = tuple(c for i, c in enumerate(path) if c and (i == 0 or c != path[i-1]))
            expected[tokens] = expected.get(tokens, 0.) + np.prod(probs[np.arange(len(path)), path])
        for target in ((1, 1, 2), (2, 1, 1), (2, 1, 2)):
            got = np.exp(prefix_log_probs(np.log(probs), target))
            np.testing.assert_allclose(got, [expected[target[:i]] for i in range(1, 4)])

    def test_partial_verifier_is_optional_and_requires_strong_evidence(self):
        policy = EndingChecks(CUE, LABELS, verify_word=True)
        self.assertFalse(evaluate(EndingChecks(CUE, LABELS), CUE[:-1])[0])
        self.assertTrue(evaluate(policy, CUE[:-1])[0].startswith('C:'))
        for text in (CUE, 'different words here', 'a chair', 'shir', ''):
            self.assertFalse(evaluate(policy, text)[0])
        scores = frames(CUE[:-1])
        scores[-12, LABELS.index('r')] = np.log(.3)
        scores[-12, LABELS.index('x')] = np.log(.25)
        scores[-12, LABELS.index('q')] = np.log(.25)
        scores[-12, LABELS.index('y')] = np.log(.2)
        n = (len(scores) + 1) * 320
        self.assertFalse(policy.evaluate(CUE, CUE, np.zeros(n), (n, scores))[0])

    def test_old_or_future_evidence_cannot_block(self):
        policy = EndingChecks(CUE, LABELS, verify_word=True)
        scores = frames(CUE[:-1])
        n = (len(scores) + 1) * 320
        with self.assertRaises(ValueError):
            policy.evaluate(CUE, CUE, np.zeros(n-1), (n, scores))
        self.assertFalse(policy.evaluate(CUE, CUE, np.zeros(n + 32000), (n, scores))[0])
        self.assertFalse(policy.evaluate(CUE, CUE, np.zeros(n))[0])

    def test_rejected_text_needs_a_fresh_update(self):
        pcm = np.full(32000, 5000, dtype='<i2').tobytes()
        events = [[.48, CUE, CUE, False], [1.2, 'the rabbit', 'the rabbit', False],
                  [1.44, CUE, CUE, False]]
        times = [t for t, *_ in releases(CUE, pcm, events, guarded=False)]
        self.assertEqual(times, [.64, 1.6, None])

    def test_future_snapshot_does_not_change_a_release(self):
        policy = EndingChecks(CUE, LABELS, verify_word=True)
        future = frames(CUE[:-1])
        decision, _, _ = decide(np.zeros(48000), [], [(16000, 'ordered')],
                                [(32000, 0, len(future))], future, policy, [])
        self.assertEqual(decision, 1.)


if __name__ == '__main__':
    unittest.main()
