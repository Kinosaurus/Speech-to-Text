"""Synthetic synchronized captures for the private recording replay."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks.replay_pod_dual import _check_line, replay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dual = self.root / "output" / "dual-219"
        self.baseline = self.root / "output" / "boost-4"
        for folder in (self.dual, self.baseline):
            (folder / "streams").mkdir(parents=True)
        text = ["A new day.", "I see a red kite.", "Good night."]
        meta = dict(id="16", sha="a" * 64, seconds=1.6)
        jobs = [dict(meta, sentences=text, group="sea", kind="sea")]
        (self.dual / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
        self.full = dict(boost=1.3, steps=10,
                         events=[[.32, "a new day", False], [.96, "day i see", False],
                                 [1.6, "good night", True]],
                         fired=[[1, .32, False], [2, .96, False], [3, 1.6, True]])
        self.short = dict(boost=1.0, steps=10,
                          events=[[.48, "a new day", False], [.96, "day i see", False],
                                  [1.6, "good night", True]],
                          fired=[[3, 1.6, True]])
        base = dict(meta, packet_ms=80, chunk_ms=160, batch=1)
        self.capture(dict(base, run="midpair", **{"1.3": self.full}), self.baseline)
        self.secondary = dict(base, run="short-v1", **{"1.0": self.short})
        self.capture(self.secondary, self.dual)
        self.rows = [dict(recording="16", line=i, reference=sentence, development="True",
                          collection="SEA", review_end="", stock_s="", stock_via="", stock_flag="",
                          agree_s="", agree_via="", agree_flag="", ending_s="", ending_via="",
                          ending_flag="") for i, sentence in enumerate(text, 1)]
        self.rows[0].update(review_end=.4, stock_s=.32, stock_via="full", stock_flag="early",
                            agree_s=.48, agree_via="both", ending_s=.48, ending_via="both")
        self.rows[1].update(stock_s=.96, stock_via="full", agree_s=.96, agree_via="both")
        self.reviews()

    def capture(self, data, folder):
        (folder / "streams" / "16.json").write_text(json.dumps(data), encoding="utf-8")

    def reviews(self):
        with (self.dual / "checkpoints.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(self.rows[0]))
            writer.writeheader()
            writer.writerows(self.rows)

    def test_replay_uses_only_live_evidence_and_matched_offsets(self):
        summary = replay(self.root)
        result = summary["All"]
        for group in ("16", "SEA", "Development"):
            self.assertEqual(summary[group], result)
        self.assertEqual(result["n"], 3)
        self.assertEqual(result["stock"]["early"], 1)
        self.assertEqual(result["ending"]["early"], 0)
        self.assertEqual(result["agree"]["live"], 2)
        self.assertEqual(result["ending"]["live"], 1)
        self.assertEqual(result["stock"]["common_end"]["median"], -80)
        self.assertEqual(result["agree"]["shift"]["median"], 80)
        self.assertEqual(result["ending"]["shift"]["median"], 160)
        self.assertEqual(result["improved"]["live"], 1)
        self.assertEqual(result["improved"]["unreviewed"], 0)

    def test_recovery_needs_a_matching_reviewed_time_for_the_same_line(self):
        job = dict(sentences=[self.rows[0]["reference"]], seconds=1.6)
        hits = dict(stock={1: (.32, "full")}, agree={1: (.48, "both")},
                    ending={1: (.48, "both")}, improved={1: (.32, "single")})
        result = _check_line(self.rows[0], 1, job, hits)
        self.assertEqual(result["improved_flag"], "early")
        self.assertEqual(result["improved_shift_ms"], 0)
        self.assertEqual(result["improved_end_ms"], -80)
        hits["improved"] = {1: (.64, "single")}
        result = _check_line(self.rows[0], 1, job, hits)
        self.assertEqual(result["improved_flag"], "unreviewed")

    def test_rejects_mismatched_captures(self):
        for changes in ({"sha": "b" * 64}, {"packet_ms": 160}, {"run": "midpair"},
                        {"1.0": dict(self.short, steps=9)}, {"1.0": dict(self.short, boost=1.3)},
                        {"1.0": dict(self.short, fired=[[2, .96, False], [1, 1.6, True]])}):
            with self.subTest(changes=changes):
                self.capture(dict(self.secondary, **changes), self.dual)
                with self.assertRaises(ValueError):
                    replay(self.root)

    def test_new_trigger_times_cannot_inherit_old_review(self):
        self.short["events"][0][0] = .64
        self.capture(self.secondary, self.dual)
        with self.assertRaisesRegex(ValueError, "trigger changed"):
            replay(self.root)

    def test_rejects_changed_reference_and_duplicate_or_missing_rows(self):
        self.rows[1]["reference"] = "Another sentence."
        self.reviews()
        with self.assertRaisesRegex(ValueError, "Reference changed"):
            replay(self.root)
        self.rows[1] = self.rows[0]
        self.reviews()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            replay(self.root)
        self.rows.pop(1)
        self.reviews()
        with self.assertRaisesRegex(ValueError, "Missing checkpoint"):
            replay(self.root)


if __name__ == "__main__":
    unittest.main()
