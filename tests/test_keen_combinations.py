"""Check that each independent switch has its intended scope."""

from collections import Counter
import unittest

import numpy as np

from benchmarks.replay_keen_combinations import ARMS
from benchmarks.replay_keen_e import compare
from books_to_life.matching.keen_tracker import RATE


PCM = (6000 * np.sin(np.arange(5 * RATE) * .11)).astype("<i2").tobytes()
LINE = "The bear came down the hill"
RESTART = "The bear came down wait wait down the hill"


class CombinationsTest(unittest.TestCase):
    def test_full_factorial(self):
        self.assertEqual(len(ARMS), 32)
        self.assertEqual(len(set(ARMS.values())), 32)
        self.assertEqual(Counter(c for flags, _ in ARMS.values() for c in flags),
                         dict.fromkeys("ABCD", 16))
        self.assertEqual(ARMS["None"], ("", "off"))
        self.assertEqual(ARMS["ABCDE"], ("ABCD", "full"))

    def test_each_recovery_can_operate_alone(self):
        for flag, cue, text, route in [
            ("A", "The little bird opened its wings and flew away",
             "The little bird flapped wings and flew away", "phrase-gap"),
            ("B", LINE, RESTART, "restart"),
            ("B", LINE, "The bear came now wait here down the hill", "interruption"),
            ("C", "Nell was glad", "Nell glad", "connector"),
        ]:
            runs, _ = compare("probe", [cue], PCM, [(RATE, text)], {}, ARMS)
            for name, hits in runs.items():
                with self.subTest(flag=flag, name=name, route=route):
                    self.assertEqual(bool(hits), flag in name)
                    if hits:
                        self.assertEqual(hits[1][1], route)

    def test_d_protects_similar_cues_and_reused_speech(self):
        for book in [
            ["He put apples in it", "He put blueberries in it"],
            ["The bell rang", "The bell rang"],
            ["The bell rang", "bell rang"],
        ]:
            runs, _ = compare("probe", book, PCM, [(RATE, book[0])], {}, ARMS)
            for name, hits in runs.items():
                self.assertEqual(list(hits), [1] if "D" in name else [1, 2], name)

    def test_e_only_vetoes_stale_b_recoveries(self):
        runs, log = compare("probe", [LINE], PCM,
                            [(RATE, "The bear came down"), (4 * RATE, RESTART)],
                            {1: (2 * RATE, "helper")}, ARMS)
        for name, hits in runs.items():
            self.assertEqual(bool(hits), "B" in name and "E" not in name, name)
        self.assertEqual({r["arm"] for r in log},
                         {name for name in ARMS if "B" in name and "E" in name})
