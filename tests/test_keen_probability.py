import unittest

import numpy as np

from benchmarks.replay_keen_acoustic import replay_audio
from benchmarks.replay_keen_sea import label, window
from books_to_life.matching.keen_probability import (
    LOOKAHEAD, SoundResult, SoundVerifier, pending_verification,
)
from books_to_life.matching.keen_tracker import RATE, KeenDecision, KeenTracker


VOCAB = {"<blank>": 0, "|": 1, "k": 2, "æ": 3, "t": 4, "ɪ": 5}


def log_probs(ipa):
    p = np.full((len(ipa), len(VOCAB)), 1e-7)
    for i, symbol in enumerate(ipa):
        p[i, VOCAB.get(symbol, 0)] = 1.
    return np.log(p / p.sum(axis=1, keepdims=True))


class TestKeenProbability(unittest.TestCase):
    def setUp(self):
        self.verifier = SoundVerifier(VOCAB)

    def test_checks_prefix_evidence_on_identical_frames(self):
        partial = self.verifier.inspect("cat", log_probs("ɪt|k_æ__|"))
        self.assertTrue(partial.reject)
        self.assertEqual(partial.prefix, 2)
        self.assertGreater(partial.partial_mass, .99)
        self.assertLess(partial.full_mass, .001)
        full = self.verifier.inspect("cat", log_probs("ɪt|k_æ_t_|"))
        self.assertFalse(full.reject)
        self.assertGreater(full.full_mass, .99)

    def test_greedy_result_alone_is_insufficient(self):
        frames = log_probs("k_æ_")
        self.assertTrue(self.verifier.inspect("cat", frames).reject)
        # Same top symbols, but a plausible /t/ beneath the last blank.
        frames[-1, [0, VOCAB["t"]]] = np.log([.65, .35])
        self.assertFalse(self.verifier.inspect("cat", frames).reject)

    def test_missing_unknown_short_stale_and_unrelated_sounds(self):
        for word, ipa in (("cat", "___"), ("cat", "k"), ("it", "ɪ__"),
                          ("cat", "kæ|ɪt"), ("cat", "kæ" + "_" * 41),
                          ("xyzxyzqqq", "kæ_"), ("dog", "kæ_")):
            with self.subTest(word=word, ipa=ipa):
                self.assertFalse(self.verifier.inspect(word, log_probs(ipa)).reject)
        with self.assertRaises(ValueError):
            self.verifier.inspect("cat", np.zeros((5, len(VOCAB))))

    def test_late_and_wrong_candidate_predictions_cannot_veto(self):
        partial = self.verifier.inspect("cat", log_probs("kæ_"))
        tick = RATE + KeenTracker.SETTLE
        decision = KeenDecision(tick, RATE, "exact", False)
        def apply(when, candidate=RATE, end=RATE+LOOKAHEAD):
            return SoundResult(candidate, end, when, partial).veto(decision)
        self.assertTrue(apply(tick))
        self.assertFalse(apply(tick + 1))
        self.assertFalse(apply(tick, candidate=RATE - 1))
        self.assertFalse(apply(tick, end=tick + 1))
        self.assertFalse(apply(RATE))

    def test_jobs_can_be_scheduled_before_the_release_tick(self):
        tracker = KeenTracker("a cat")
        self.assertIsNone(pending_verification(tracker, 0))
        tracker.observe(RATE, keen="a cat")
        self.assertEqual(pending_verification(tracker, RATE), (RATE, 0, RATE + LOOKAHEAD))
        tracker.observe(RATE + 1, keen="a")
        self.assertIsNone(pending_verification(tracker, RATE + 1))
        tracker.observe(5 * RATE, keen="a cat")
        self.assertEqual(pending_verification(tracker, 5 * RATE),
                         (5 * RATE, 2 * RATE + LOOKAHEAD, 5 * RATE + LOOKAHEAD))

    def test_veto_does_not_resurrect_but_an_actual_correction_can_play(self):
        pcm = (np.sin(np.arange(3 * RATE) * .1) * 10000).astype("<i2").tobytes()
        events = [(RATE, "a cat"), (RATE+6000, "a cat and")]
        def veto(decision):
            return decision.candidate_sample == RATE
        play, why, _ = replay_audio("a cat", events, pcm, [], probability_veto=veto)
        self.assertIsNone(play)
        self.assertEqual(why, "incomplete-sounds")
        events.extend([(RATE+7000, "a"), (RATE+8000, "a cat")])
        play, _, _ = replay_audio("a cat", events, pcm, [], probability_veto=veto)
        self.assertEqual(play.sample, RATE + 8000 + KeenTracker.SETTLE)

    def test_future_audio_has_no_effect_and_scoring_uses_first_play(self):
        raw = bytes(2 * (RATE+LOOKAHEAD))
        self.assertEqual(window(raw, RATE), window(raw + b"extra", RATE))
        with self.assertRaises(ValueError):
            window(raw[:-2], RATE)
        def play(sample):
            return KeenDecision(sample, 0, "exact", False)
        self.assertEqual(label("reading", 1, play(RATE-1))[0], "early")
        self.assertEqual(label("reading", 1, play(3*RATE))[0], "ok")
        self.assertEqual(label("reading", 1, play(3*RATE+1))[0], "miss-late")
        self.assertEqual(label("cut", "", play(RATE))[0], "false")
        self.assertEqual(label("distractor", "", None)[0], "silent")
