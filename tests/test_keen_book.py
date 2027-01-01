import unittest

import numpy as np

from benchmarks.replay_keen_variants import replay
from benchmarks.replay_keen_tracker import classify
from books_to_life.matching.keen_book import KeenBookTracker
from books_to_life.matching.keen_tracker import KeenTracker, RATE


T = RATE
DUE = T + KeenTracker.SETTLE
PCM = (6000 * np.sin(np.arange(6 * T) * .11)).astype("<i2").tobytes()
FRUIT = ["He put apples in it", "He put blueberries in it"]


def play(book, changes, version="D", pcm=PCM):
    return replay(book, pcm, changes, version)


class BookTrackerTest(unittest.TestCase):
    def test_restart_keeps_fruit_contrasts_and_clears_pending_speech(self):
        tracker = KeenBookTracker(FRUIT, version="DABC", recovery_guard="full")
        tracker.observe(T, keen=FRUIT[1], pcm=PCM[:2 * T])
        self.assertEqual(tracker.due_sample, DUE)
        tracker.restart_stream(1)  # The backup completed apples.
        self.assertIsNone(tracker.due_sample)
        for text in (FRUIT[0], "He put coins in it"):
            tracker.observe(T, keen=text, pcm=PCM[:2 * T])
            self.assertFalse(tracker.observe(DUE, pcm=PCM[:2 * DUE]))
            tracker.restart_stream(1)
        tracker.observe(T, keen=FRUIT[1], pcm=PCM[:2 * T])
        self.assertEqual([d.index for d in tracker.observe(DUE, pcm=PCM[:2 * DUE])], [2])

    def test_deadline_is_inclusive_and_late_plays_are_misses(self):
        self.assertEqual(classify("story", "3", "2", 3), ("ok", 0))
        self.assertEqual(classify("story", "3", "2", 5), ("ok", 2000))
        self.assertEqual(classify("story", "3", "2", 5.0000625)[0], "miss-late")
        self.assertEqual(classify("story", "3", "2", 2.9999375)[0], "overlap")
        self.assertEqual(classify("stress", "", "", 2)[0], "false")

    def test_evidence_is_exclusive_even_with_competing_matches(self):
        text = "He put apples blueberries in it"
        for arm in ("D", "DAB", "DABC"):
            self.assertFalse(play(FRUIT, [(T, text)], arm))
            # A longer exact match owns the suffix.
            book = ["The bell rang", "rang"]
            self.assertEqual(play(book, [(T, book[0])], arm), {1: (DUE, "exact")})
            # Two distinct spans can be reported on the same callback.
            self.assertEqual(play(["One", "Two"], [(T, "One two")], arm),
                             {1: (DUE, "exact"), 2: (DUE, "exact")})

    def test_distinguishing_word_and_separate_releases(self):
        first, second = FRUIT
        self.assertEqual(list(play(FRUIT, [(T, first)], "Keen")), [1, 2])
        for arm in ("D", "DAB", "DABC"):
            events = [(T, first), (DUE, first + " he"), (2 * T, first + " " + second)]
            self.assertEqual(play(FRUIT, events, arm),
                             {1: (DUE, "exact"), 2: (DUE + T, "exact")})
            self.assertEqual(play(FRUIT, [(T, second)], arm), {2: (DUE, "exact")})
            for text in ("He put in it", "He put apples#INC in it", "He put coins in it"):
                self.assertEqual(play(FRUIT, [(T, text)], arm), {})

    def test_same_speech_is_not_fresh_after_revision(self):
        first, second = FRUIT
        events = [(T, first), (2 * T, second), (3 * T, "now " + second)]
        self.assertEqual(list(play(FRUIT, events)), [1])
        events.append((4 * T, "now " + second + " " + second))
        self.assertEqual(list(play(FRUIT, events)), [1, 2])

    def test_repeated_lines_need_two_different_spans(self):
        line = "The bell rang"
        changes = [(T, line), (2 * T, line), (3 * T, line + " " + line)]
        self.assertEqual(play([line, line], changes), {1: (DUE, "exact"), 2: (DUE + 2 * T, "exact")})

    def test_retraction_before_timer_and_no_eof(self):
        first, second = FRUIT
        self.assertFalse(play(FRUIT, [(T, first), (DUE, "")]))
        self.assertEqual(play(FRUIT, [(T, first), (DUE, second)]),
                         {2: (DUE + KeenTracker.SETTLE, "exact")})
        self.assertFalse(play(FRUIT, [(T, first)], pcm=PCM[:2 * (DUE - 1)]))
        self.assertTrue(play(FRUIT, [(T, first)], pcm=PCM[:2 * DUE]))

    def test_gap_keeps_two_anchors_and_complete_ending(self):
        book = ["The little bird opened its wings and flew away"]
        prefix = "The little bird flapped wings and flew away"
        self.assertFalse(play(book, [(T, prefix)]))
        for v in ("DAB", "DABC"):
            self.assertEqual(play(book, [(T, prefix)], v), {1: (DUE, "phrase-gap")})
            self.assertFalse(play(book, [(T, prefix + "#INC")], v))
            self.assertFalse(play(book, [(T, "The little bird flapped flew away")], v))
            self.assertFalse(play(book, [(T, "The little bird"), (T + 1, "wings and flew away")], v))

    def test_bounded_restart(self):
        book = ["The bear came down the hill"]
        text = "The bear came down wait wait down the hill"
        self.assertEqual(play(book, [(T, text)], "DAB"), {1: (DUE, "restart")})
        self.assertFalse(play(book, [(T, text)], "D"))
        self.assertFalse(play(book, [(T, text.replace("wait", "wait wait wait wait"))], "DABC"))

    def test_short_recovery_requires_real_anchors(self):
        book = ["Nell was glad"]
        for text in ("Nell glad", "Nell Nell glad"):
            self.assertFalse(play(book, [(T, text)], "DAB"))
            self.assertEqual(play(book, [(T, text)], "DABC"), {1: (DUE, "connector")})
        for text in ("Nell Nell glad#INC", "Nell#INC glad", "Nell ran glad", "glad"):
            self.assertFalse(play(book, [(T, text)], "DABC"))
        self.assertFalse(play(["Nell felt glad"], [(T, "Nell glad")], "DABC"))
        self.assertFalse(play(["Nell was glad", "Nell is glad"], [(T, "Nell glad")], "DABC"))

    def test_recovery_does_not_jump_across_two_uncertain_lines(self):
        book = ["One", "Two", "Nell was glad"]
        self.assertFalse(play(book, [(T, "Nell glad")], "DABC"))
        self.assertEqual(list(play(book, [(T, "Nell was glad")], "DABC")), [3])

    def test_cutoff_and_close_apply_to_recovery_too(self):
        book = ["Nell was glad"]
        self.assertFalse(play(book, [(T, "Nell glad")], "DABC", PCM[:2 * T] + bytes(2 * T)))
        tracker = KeenBookTracker(book, version="DABC")
        tracker.observe(T, keen="Nell glad", pcm=PCM[:2 * T])
        self.assertEqual(tracker.due_sample, DUE)
        tracker.close()
        self.assertFalse(tracker.observe(DUE, pcm=PCM[:2 * DUE]))
        self.assertIsNone(tracker.due_sample)

    def test_rejects_future_audio_and_backwards_clock(self):
        tracker = KeenBookTracker(FRUIT)
        with self.assertRaises(ValueError):
            tracker.observe(T, pcm=PCM)
        tracker.observe(T, pcm=PCM[:2 * T])
        with self.assertRaises(ValueError):
            tracker.observe(T, pcm=PCM[:2 * T])
