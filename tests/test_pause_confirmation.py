import unittest

import numpy as np

from benchmarks.acoustic_capture import FRAME, RATE
from benchmarks.pause_confirmation import Pause, PauseConfirmation


class TestPauseConfirmation(unittest.TestCase):
    cue = "Sam sees the red boat."
    ending = ("B", "OW", "T")
    pair = ("Tom sees the red boat", "Tom sees the red coat")
    full = (cue, "sam sees the red boat")

    def matcher(self, revision=False):
        return PauseConfirmation(self.cue, self.ending, allow_revision=revision)

    def pause(self, *, ending=None, age=1, at=RATE):
        return Pause(self.ending if ending is None else ending, age, bytes(at * 2))

    def test_exact_whole_cue_at_pause_only(self):
        m = self.matcher()
        self.assertIsNone(m.observe(RATE // 2, texts=self.full))
        self.assertEqual(m.observe(RATE, pause=self.pause(ending=())), "exact_at_pause")
        self.assertIsNone(m.observe(2 * RATE, texts=self.full, pause=self.pause(at=2 * RATE)))
        extra = ("please " + self.cue,) * 2
        self.assertIsNone(self.matcher().observe(RATE, texts=extra, pause=self.pause(ending=())))

    def test_exact_needs_both_transcripts(self):
        self.assertIsNone(self.matcher().observe(
            RATE, texts=(self.cue, "sam sees the red"), pause=self.pause(ending=())))

    def test_simultaneous_corroboration_in_either_stream(self):
        for pair in (self.pair, self.pair[::-1]):
            self.assertEqual(self.matcher().observe(
                RATE, texts=pair, pause=self.pause()), "joint_at_pause")

    def test_ending_alone_or_partial_is_insufficient(self):
        for texts, pause in [
            (("a green boat", ""), self.pause()),
            (self.pair, self.pause(ending=("B", "OW"))),
            (self.pair, self.pause(age=41)),
            (("Tom sees the red coat", ""), self.pause()),
        ]:
            self.assertIsNone(self.matcher().observe(RATE, texts=texts, pause=pause))

    def test_revision_only_in_c_and_only_while_fresh(self):
        for allow, elapsed, reason in [
            (False, 1, None), (True, 39, "joint_on_revision"), (True, 40, None)
        ]:
            m = self.matcher(allow)
            self.assertIsNone(m.observe(RATE, pause=self.pause()))
            self.assertEqual(m.observe(RATE + elapsed * FRAME, texts=self.pair), reason)

    def test_new_pause_replaces_old_evidence_and_exact_is_not_retrospective(self):
        m = self.matcher(True)
        self.assertIsNone(m.observe(RATE, pause=self.pause()))
        t = RATE + 4 * FRAME
        self.assertIsNone(m.observe(t, pause=self.pause(at=t, ending=())))
        self.assertIsNone(m.observe(t + FRAME, texts=self.full))

    def test_cutoff_applies_to_all_three_and_new_evidence_can_retry(self):
        pcm = np.full(10 * FRAME, 2800, dtype="<i2").tobytes() + bytes(20 * FRAME)
        at = len(pcm) // 2
        cut = Pause(self.ending, 1, pcm)
        for pair in (self.full, self.pair, None):
            m = self.matcher(True)
            self.assertIsNone(m.observe(at, texts=pair, pause=cut))
            self.assertIsNone(m.observe(at + FRAME, texts=self.pair))
            self.assertEqual(m.observe(RATE, pause=self.pause()), "joint_at_pause")

    def test_close_prevents_late_rescue(self):
        m = self.matcher(True)
        m.observe(RATE, pause=self.pause())
        m.close()
        self.assertIsNone(m.observe(RATE + FRAME, texts=self.pair))

    def test_no_out_of_order_events_or_future_samples(self):
        with self.assertRaises(ValueError):
            self.matcher().observe(RATE - FRAME, pause=self.pause())
        m = self.matcher()
        m.observe(RATE, texts=self.full)
        with self.assertRaises(ValueError):
            m.observe(RATE, pause=self.pause())
