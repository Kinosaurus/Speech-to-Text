import unittest

from benchmarks.keen_session import TrialSession
from benchmarks.replay_keen_tracker import classify, replay, metrics
from books_to_life.matching.keen_tracker import KeenTracker, RATE


CUE = "They made a little boat."
WORDS = "THEY MADE A LITTLE BOAT"
WAIT = 5120  # 320 ms, in 16 kHz samples


class KeenTrackerTest(unittest.TestCase):
    def test_needs_time_and_fires_only_once(self):
        tracker = KeenTracker(CUE)
        self.assertIsNone(tracker.observe(0, keen=WORDS))
        self.assertEqual(tracker.due_sample, WAIT)
        self.assertIsNone(tracker.observe(WAIT - 1, keen=WORDS))
        decision = tracker.observe(WAIT)
        self.assertEqual((decision.sample, decision.match), (WAIT, "exact"))
        self.assertIsNone(tracker.due_sample)
        self.assertIsNone(tracker.observe(2 * WAIT, keen=WORDS))

    def test_markers_are_not_extra_words_or_complete_endings(self):
        for suffix in ("BOAT#INC", "boat#inc.", "BO", "<SPOKEN_NOISE>"):
            with self.subTest(suffix=suffix):
                self.assertIsNone(replay(CUE, [(0, "THEY MADE A LITTLE " + suffix)], RATE))
        decision = replay(CUE, [(0, WORDS + "#INC"), (6400, WORDS)], RATE)
        self.assertEqual(decision.candidate_sample, 6400)
        self.assertEqual(decision.sample, 6400 + WAIT)

    def test_revisions_are_replacements_not_appends(self):
        self.assertIsNone(replay(CUE, [(0, "THEY MADE A"), (100, "LITTLE BOAT")], RATE))
        for text in ("", "THEY MADE A LITTLE", WORDS + "#INC", "THEY MADE A LITTLE COAT"):
            with self.subTest(text=text):
                self.assertIsNone(replay(CUE, [(0, WORDS), (WAIT, text)], RATE))
        corrected = replay(CUE, [(0, WORDS), (160, ""), (240, WORDS)], RATE)
        self.assertEqual(corrected.sample, 240 + WAIT)

    def test_append_does_not_erase_or_delay_a_complete_cue(self):
        decision = replay(CUE, [(0, WORDS), (1500, WORDS + " THEN THEY WENT HOME")], RATE)
        self.assertEqual(decision.sample, WAIT)
        decision = replay(CUE, [(0, "EARLIER " + WORDS + " AND")], RATE)
        self.assertEqual(decision.sample, WAIT)

    def test_changed_evidence_settles_afresh(self):
        decision = replay(CUE, [(0, "THEY MADE LITTLE BOAT"), (WAIT - 1, WORDS)], RATE)
        self.assertEqual(decision.sample, 2 * WAIT - 1)

    def test_restarts_and_single_interior_gap(self):
        for text in ("THEY MADE MADE A LITTLE BOAT", "THEY MADE LITTLE BOAT",
                     "THEY MADE#INC A LITTLE BOAT", "THEY MADE <SPOKEN_NOISE> LITTLE BOAT"):
            with self.subTest(text=text):
                self.assertEqual(replay(CUE, [(0, text)], RATE).match, "ordered")
        for text in ("THEY LITTLE BOAT", "MADE A LITTLE BOAT", "THEY MADE A BOAT",
                     "THEY MADE#INC A#INC LITTLE BOAT"):
            with self.subTest(text=text):
                self.assertIsNone(replay(CUE, [(0, text)], RATE))
        self.assertIsNone(replay("One one two", [(0, "ONE TWO")], RATE))

    def test_no_artificial_time_at_eof(self):
        self.assertIsNone(replay(CUE, [(0, WORDS)], WAIT - 1))
        self.assertEqual(replay(CUE, [(0, WORDS)], WAIT).sample, WAIT)
        self.assertIsNone(replay(CUE, [], RATE))

    def test_same_tick_revisions_precede_timer_and_later_updates_cannot_revoke(self):
        self.assertIsNone(replay(CUE, [(0, WORDS), (0, "")], RATE))
        self.assertIsNone(replay(CUE, [(0, WORDS), (WAIT, WORDS), (WAIT, "")], RATE))
        self.assertEqual(replay(CUE, [(0, WORDS), (WAIT + 1, "")], RATE).sample, WAIT)

    def test_close_cancels_pending_work_on_a_jump(self):
        tracker = KeenTracker(CUE)
        tracker.observe(0, keen=WORDS)
        tracker.close()
        self.assertIsNone(tracker.due_sample)
        self.assertIsNone(tracker.observe(WAIT))
        self.assertIsNone(tracker.observe(RATE, keen=WORDS))

    def test_separate_effect_gate_rejects_keen_after_handoff(self):
        session = TrialSession()
        token = session.start(0)
        due = session.HANDOFF_SECONDS * RATE
        play = replay(CUE, [(due - WAIT, WORDS)], due)
        self.assertIsNone(session.observe(token, "keen", play.sample / RATE,
                                         play.candidate_sample / RATE, trigger=1))
        self.assertEqual(session.observe(token, "nemotron", due / RATE, due / RATE, trigger=1), 1)

    def test_invalid_clock_and_invalid_cue(self):
        with self.assertRaises(ValueError):
            KeenTracker("?!")
        for tick in (1, 0, -1, 2.5, True):
            with self.subTest(tick=tick), self.assertRaises(ValueError):
                tracker = KeenTracker(CUE)
                tracker.observe(1)
                tracker.observe(tick)
        with self.assertRaises(ValueError):
            replay(CUE, [(RATE + 1, WORDS)], RATE)


class StandbyTest(unittest.TestCase):
    def test_no_originating_or_accelerating_a_play(self):
        self.assertIsNone(replay(CUE, [], RATE, standby_events=[(0, WORDS)]))
        self.assertIsNone(replay(CUE, [(0, WORDS)], RATE, standby_events=[]))
        self.assertIsNone(replay(CUE, [(0, WORDS + "#INC")], RATE, standby_events=[(0, WORDS)]))
        play = replay(CUE, [(0, WORDS)], RATE, standby_events=[(10, "a boat")])
        self.assertTrue(play.corroborated)
        self.assertEqual(play.sample, WAIT)

    def test_late_corroboration_uses_actual_arrival(self):
        for t in (WAIT, WAIT + 1, 12800):
            play = replay(CUE, [(0, WORDS)], RATE, standby_events=[(t, "boat")])
            self.assertEqual(play.sample, t)
        self.assertIsNone(replay(CUE, [(0, WORDS)], RATE, standby_events=[(12801, "boat")]))

    def test_corroboration_keeps_appends_but_rejects_revisions_and_stale_words(self):
        self.assertIsNone(replay(CUE, [(0, WORDS)], RATE,
                                 standby_events=[(0, "a boat"), (WAIT, "a coat")]))
        self.assertIsNone(replay(CUE, [(RATE, WORDS)], 2 * RATE,
                                 standby_events=[(0, "a boat"), (RATE, "a boat")]))
        self.assertEqual(replay(CUE, [(0, WORDS)], RATE,
                                standby_events=[(0, "a boat"), (50, "a boat went")]).sample, WAIT)

    def test_short_final_word_requires_context(self):
        cue = "I can see it"
        self.assertIsNone(replay(cue, [(0, cue)], RATE, standby_events=[(0, "it")]))
        self.assertIsNotNone(replay(cue, [(0, cue)], RATE, standby_events=[(0, "see it")]))


class ProtocolTest(unittest.TestCase):
    def test_two_seconds_inclusive_and_premature_boundaries(self):
        for at, label in (("", "miss"), ("0.9", "early"), ("1.1", "overlap"),
                          ("1.2", "ok"), ("3.2", "ok"), ("3.2000625", "miss-late")):
            self.assertEqual(classify("main", "1.2", "1.1", at)[0], label)
        self.assertEqual(classify("stress", "", "", 0)[0], "false")
        self.assertEqual(classify("stress", "", "", "")[0], "silent")
        self.assertEqual(classify("extra", "", "", 1)[0], "untimed-play")
        self.assertEqual(classify("extra", "", "", "")[0], "untimed-silent")

    def test_latency_uses_only_timely_hits(self):
        rows = [dict(finish="1", ABC="ok", ABC_ms=50, Keen=kind, Keen_ms=ms)
                for kind, ms in (("ok", 100), ("ok", 300), ("miss-late", 2500),
                                 ("miss", ""), ("overlap", -10))]
        r = metrics(rows, "Keen")
        self.assertEqual((r["median_ms"], r["p95_ms"], r["paired_delta_ms"]), (200, 290, 150))
        self.assertEqual((r["premature"], r["late"], r["misses"]), (1, 1, 2))
