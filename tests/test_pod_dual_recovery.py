"""Exercise same-packet recovery with synthetic decoder hypotheses."""
import unittest

from benchmarks.pod_asr_hints import DualConfirmation, corroborated_hits


class RecoveryTests(unittest.TestCase):
    def attempt(self, line, full, short, *, recover=True):
        gate = DualConfirmation([line], recover=recover)
        return gate.step(1., [full, short], [1, 0])

    def test_single_requires_the_same_word_and_continuation(self):
        for text in ("hush we crept past", "hush we crept past him"):
            self.assertEqual(self.attempt("Hush!", text, text), (1, 1., "single"))
            self.assertIsNone(self.attempt("Hush!", text, text, recover=False))
        text = "hush we crept past him"
        for other in ("rush we crept past him", "hush she crept past him",
                      "hush we crept past", "hush", ""):
            with self.subTest(other=other):
                self.assertIsNone(self.attempt("Hush!", text, other))
        late = text + " quietly"
        self.assertIsNone(self.attempt("Hush!", late, late))
        self.assertIsNone(self.attempt("Be quiet!", text, text))

    def test_missing_consonants_with_an_omitted_article(self):
        self.assertEqual(self.attempt("He saw a beast.", "he saw a beast", "he saw bee"),
                         (1, 1., "phonetic"))
        self.assertIsNone(self.attempt("He saw a beast.", "he saw a beast", "he saw bee", recover=False))
        self.assertEqual(self.attempt("They saw the nose.", "they saw the nose", "they saw no"),
                         (1, 1., "phonetic"))

    def test_unfinished_syllables_wrong_context_and_imperfect_full_text(self):
        for word, heard in (("pilot", "pie"), ("teacher", "tea"), ("ready", "red"),
                            ("beast", "b"), ("beast", "bear"), ("beast", "zzqq")):
            with self.subTest(word=word, heard=heard):
                ref = "he saw a " + word
                self.assertIsNone(self.attempt(ref, ref, "he saw " + heard))
        ref = "he saw a beast"
        for full, short in (("she saw a beast", "she saw bee"),
                            ("he saw a bee", "he saw bee"), (ref, "he ran bee"),
                            (ref, "she saw bee"), (ref, "he saw the bee")):
            self.assertIsNone(self.attempt(ref, full, short))
        self.assertIsNone(self.attempt("A beast.", "a beast", "a bee"))

    def test_stale_and_late_updates_do_not_enable_recovery(self):
        for line, text, short in (("Hush!", "hush we crept past", "hush we crept past"),
                                   ("He saw a beast.", "he saw a beast", "he saw bee")):
            full = dict(events=[[1., text, False]], fired=[[1, 1., False]])
            for clock, final in ((.84, False), (1.16, False), (1., True)):
                other = dict(events=[[clock, short, final]], fired=[])
                self.assertEqual(list(corroborated_hits(full, other, [line], recover=True)), [])

    def test_recovered_hit_consumes_pending_and_cannot_repeat(self):
        line = "he saw a beast"
        gate = DualConfirmation([line, "It ran away."], recover=True)
        self.assertEqual(gate.step(1., [line, "he saw bee"], [1, 0]), (1, 1., "phonetic"))
        self.assertIsNone(gate.step(1.16, [None, line], [0, 1]))
        self.assertEqual(gate.step(1.32, ["it ran away"] * 2, [2, 2]), (2, 1.32, "short"))
        self.assertIsNone(gate.step(1.48, [line, "he saw bee"], [1, 0]))
        with self.assertRaises(ValueError):
            DualConfirmation([line], require_ending=False, recover=True)

    def test_ordinary_evidence_has_priority(self):
        self.assertEqual(self.attempt("Hush!", "hush we left", "hush we left"), (1, 1., "both"))
        # With the article present, "saw a" already meets the existing gate.
        self.assertEqual(self.attempt("He saw a beast.", "he saw a beast", "he saw a bee"),
                         (1, 1., "both"))
        gate = DualConfirmation(["He saw a beast."], recover=True)
        self.assertEqual(gate.step(1., ["he saw a beast", "he saw bee"], [1, 1]),
                         (1, 1., "short"))
