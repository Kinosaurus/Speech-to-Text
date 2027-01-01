"""Streaming clock, timing and evidence checks for the private opening benchmark."""
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from benchmarks.replay_short_opening import _row, packets, summary, tasks, track


class OpeningReplayTests(unittest.TestCase):
    def test_books_only_does_not_open_supplemental_collections(self):
        def fake_replay(root, *, rows_out):
            rows_out.extend(dict(recording=str(i % 219), line=i) for i in range(1853))

        jobs = [dict(id=str(i)) for i in range(219)]
        with (patch("benchmarks.replay_short_opening.replay", fake_replay),
              patch("benchmarks.replay_short_opening._read", return_value=jobs) as read):
            self.assertEqual(len(list(tasks(Path("kit"), books_only=True))), 219)
        read.assert_called_once_with(Path("kit/output/dual-219/jobs.json"))

    def test_heartbeat_never_peeks_and_never_replaces_real_changes(self):
        pcm = np.zeros(16000, dtype=np.float32)
        pcm[2560:5120] = .1
        history = [(.16, "a", "b", False), (.32, "a", "c", False),
                   (.8, "x", "c", False), (1., "last", "last", True)]
        trace = list(packets(history, pcm, True))
        self.assertEqual([x[0][0]["end"] for x in trace], [.16, .32, .48, .64, .8, .96])
        self.assertEqual([x[2] for x in trace], [[True, True], [False, True], [False, False],
                                                 [False, False], [True, False], [False, False]])
        self.assertEqual(trace[0][0][0]["opening_activity"], {"recent": False, "quiet": True})
        self.assertEqual(trace[1][0][0]["opening_activity"], {"recent": True, "quiet": False})
        self.assertEqual(trace[2][0][0]["opening_activity"], {"recent": True, "quiet": True})
        original = list(packets(history, pcm, False))
        self.assertEqual(len(original), 3)
        self.assertNotIn("opening_activity", original[0][0][0])

    def test_punctuation_change_does_not_reset_the_quiet_check(self):
        pcm = np.zeros(16000, dtype=np.float32)
        history = [(.16, "a", "a", False), (.24, "a.", "a", False), (1., "a.", "a", True)]
        trace = list(packets(history, pcm, True))
        self.assertEqual([x[0][0]["end"] for x in trace], [.16, .24, .32, .48])

    def test_real_audio_can_end_at_the_next_tick_but_flush_is_never_scored(self):
        pcm = np.zeros(5120, dtype=np.float32)
        history = [(.16, "a", "a", False), (.32, "end", "end", True)]
        trace = list(packets(history, pcm, True))
        self.assertEqual([x[0][0]["text"] for x in trace], ["a", "a"])
        with self.assertRaisesRegex(ValueError, "duration"):
            list(packets(history, pcm[:-1], True))

    def test_recovery_requires_new_speech_timing_and_exact_text(self):
        job = dict(id="sample", sentences=["The rabbit went in."])
        prefix = "the rabbit went"
        exact = prefix + " in"
        pcm = np.zeros(10240, dtype=np.float32)
        pcm[:7680] = .1
        history = [(.32, prefix, prefix, False), (.48, exact, exact, False), (.64, exact, exact, True)]
        self.assertEqual(track(job, history, pcm, False)[0], {})
        after, _, agreement = track(job, history, pcm, True)
        self.assertEqual(agreement, .48)
        self.assertEqual(after[1][0], .64)
        self.assertEqual(track(job, history, np.zeros_like(pcm), True)[0], {})
        self.assertEqual(track(job, history[:1] + history[-1:], pcm, True)[0], {})

    def test_moved_hit_does_not_inherit_review_and_untimed_is_not_zero(self):
        job = dict(id="sample", group="sea", sentences=["A cue."])
        before = {1: (1., "short")}
        after = {1: (1.16, "short")}
        review = dict(improved_s=1., improved_via="short", improved_flag="early", review_end="")
        r = _row("books", job, 1, before, after, None, review, 2.)
        self.assertEqual(r["before_flag"], "early")
        self.assertEqual(r["after_flag"], "unreviewed")
        self.assertEqual(r["shift_ms"], 160)
        metric = summary([_row("extra", job, 1, {}, after, 1., None, 2.)])
        self.assertIsNone(metric["before"]["early"])
        self.assertIsNone(metric["after"]["early"])
        self.assertEqual(metric["added_from_first_exact_ms"]["median"], 160)
        self.assertEqual(metric["added_from_clip_end_ms"]["median"], -840)
        self.assertEqual(summary([_row("cut_pre_1.28", job, 1, {}, after, 1., None, 2.)])["after"]["early"], 1)
