import unittest

from benchmarks.keen_session import TrialSession


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.s = TrialSession()
        self.token = self.s.start(10)

    def test_deadline_when_keen_stops_sending_events(self):
        self.assertEqual(self.s.advance(849.99), "keen")
        self.assertEqual(self.s.advance(850), "nemotron")
        self.assertIsNone(self.s.observe(self.token, "keen", 850, 850, trigger=1))
        self.assertEqual(self.s.observe(self.token, "nemotron", 850, 850, trigger=1), 1)

    def test_duplicate_skipped_and_stale_results_at_failover(self):
        self.assertIsNone(self.s.observe(self.token, "nemotron", 20, 19, next_cue=8))
        self.assertEqual(self.s.observe(self.token, "keen", 21, 20, trigger=1, next_cue=3), 1)
        self.s.failed(self.token[0], 22)
        self.assertIsNone(self.s.observe(self.token, "keen", 23, 22, trigger=3))
        self.assertIsNone(self.s.observe(self.token, "nemotron", 23, 21, trigger=3))
        self.assertIsNone(self.s.observe(self.token, "nemotron", 23, 22, trigger=1))
        self.assertIsNone(self.s.observe(self.token, "nemotron", 23, 23, trigger=2))
        self.assertEqual(self.s.observe(self.token, "nemotron", 24, 23, trigger=3), 3)

    def test_new_reading_is_separate(self):
        self.s.failed(self.token[0], 15)
        with self.assertRaises(RuntimeError):
            self.s.start(16)
        self.s.end()
        self.assertIsNone(self.s.observe(self.token, "nemotron", 20, 20, trigger=1))
        new = self.s.start(30)
        self.s.failed(self.token[0], 31)
        self.assertIsNone(self.s.observe(self.token, "keen", 31, 31, trigger=1))
        self.assertEqual(self.s.observe(new, "keen", 31, 31, trigger=1), 1)

    def test_restart_and_jump_cannot_extend_trial_clock(self):
        self.s.observe(self.token, "keen", 15, 14, trigger=2)
        moved = self.s.reposition(820, 1)
        self.assertIsNone(self.s.observe(self.token, "keen", 825, 824, trigger=1))
        self.assertIsNone(self.s.observe(moved, "keen", 826, 825, trigger=2))
        reset = self.s.reposition(830, 1, reset=True)
        self.assertEqual(self.s.advance(850), "nemotron")
        self.assertEqual(self.s.observe(reset, "nemotron", 851, 851, trigger=2), 2)

    def test_unavailable_and_nonmonotonic_clocks(self):
        self.s.end()
        self.s.start(14, keen_ready=False)
        self.assertEqual(self.s.advance(15), "nemotron")
        with self.assertRaises(ValueError):
            self.s.advance(14)
