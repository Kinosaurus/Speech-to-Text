import unittest

import numpy as np

from benchmarks.replay_keen_e import compare
from benchmarks.replay_keen_variants import replay
from books_to_life.matching.keen_book import KeenBookTracker
from books_to_life.matching.keen_tracker import RATE, KeenTracker


T = RATE
WAIT = KeenTracker.SETTLE
PCM = (6000 * np.sin(np.arange(8 * T) * .11)).astype("<i2").tobytes()
LINE = "The bear came down the hill"
PREFIX = "The bear came down"
RESTART = "The bear came down wait wait down the hill"


def play(changes, guard="keen", shadow=(), blocked=None, book=(LINE,)):
    return replay(book, PCM, changes, "DABC", guard=guard, shadow=shadow, blocked=blocked)


class GuardTests(unittest.TestCase):
    def test_withdrawn_exact_observation_can_close_a_reused_start(self):
        events = [(T, LINE), (T + 1, PREFIX), (4 * T, RESTART)]
        self.assertEqual(play(events, "off"), {1: (4 * T + WAIT, "restart")})
        for arm in ("keen", "full"):
            log = []
            self.assertFalse(play(events, arm, blocked=log))
            self.assertEqual(len(log), 1)
            self.assertEqual((log[0].completed_at, log[0].source), (T, "keen"))

    def test_boundary_uses_due_time_and_strictly_more_than_two_seconds(self):
        events = [(T, LINE), (T + 1, PREFIX)]
        self.assertTrue(play(events + [(3 * T - WAIT, RESTART)]))
        self.assertFalse(play(events + [(3 * T - WAIT + 1, RESTART)]))
        events = [(T, PREFIX), (4 * T, RESTART)]
        self.assertTrue(play(events, "full", [(2 * T + WAIT, 1)]))
        self.assertFalse(play(events, "full", [(2 * T + WAIT - 1, 1)]))

    def test_shadow_does_not_trigger_or_delay(self):
        events = [(T, PREFIX), (4 * T, RESTART)]
        expected = {1: (4 * T + WAIT, "restart")}
        self.assertEqual(play(events, "full"), expected)
        self.assertEqual(play(events, "full", [(6 * T, 1)]), expected)
        self.assertEqual(play(events, "full", [(4 * T + WAIT, 1)]), expected)
        self.assertEqual(play(events, "full", [(4 * T, 1)]), expected)
        self.assertFalse(play([], "full", [(2 * T, 1)]))
        self.assertFalse(play(events, "full", [(2 * T, 1)]))
        self.assertEqual(play(events), expected)

    def test_guard_does_not_carry_to_other_cues_or_fresh_attempts(self):
        events = [(T, PREFIX), (4 * T, RESTART)]
        self.assertTrue(play(events, "full", [(2 * T, 2)], book=(LINE, "The bird sang")))
        self.assertTrue(play(events, "full", [(T - 1, 1)]))
        self.assertTrue(play([(T, LINE), (T + 1, ""), (4 * T, RESTART)]))
        # A veto does not consume speech or permanently lock the cue.
        self.assertEqual(play(events + [(5 * T, RESTART + " " + RESTART)],
                              "full", [(2 * T, 1)]), {1: (5 * T + WAIT, "restart")})

    def test_partial_ending_is_not_a_completion(self):
        self.assertTrue(play([(T, LINE + "#INC"), (T + 1, PREFIX), (4 * T, RESTART)]))

    def test_interruptions_guarded_but_ordered_exact_a_and_c_are_unaffected(self):
        interrupted = "The bear came now wait here down the hill"
        events = [(T, PREFIX), (4 * T, interrupted)]
        self.assertEqual(play(events)[1][1], "interruption")
        self.assertFalse(play(events, "full", [(2 * T, 1)]))
        for line, text, route in [
            (LINE, LINE, "exact"), (LINE, "The bear came oh down the hill", "ordered"),
            ("The little bird opened its wings and flew away",
             "The little bird flapped wings and flew away", "phrase-gap"),
            ("Nell was glad", "Nell glad", "connector"),
        ]:
            changes = [(T, line.split()[0]), (4 * T, text)]
            self.assertEqual(play(changes, "full", [(2 * T, 1)], book=(line,)),
                             {1: (4 * T + WAIT, route)})

    def test_multiword_replay_rejects_single_word_cues(self):
        with self.assertRaises(ValueError):
            compare("test", ["Crash!"], PCM, [], {})

    def test_guard_input_validation_and_close(self):
        with self.assertRaises(ValueError):
            KeenBookTracker([LINE], recovery_guard="anything")
        tracker = KeenBookTracker([LINE], version="DABC", recovery_guard="full")
        with self.assertRaises(ValueError):
            tracker.observe(T, pcm=PCM[:2 * T], shadow_completed=[2])
        tracker.observe(T, pcm=PCM[:2 * T], keen=PREFIX, shadow_completed=[1])
        tracker.close()
        self.assertFalse(tracker.observe(4 * T, pcm=PCM[:8 * T], keen=RESTART))
