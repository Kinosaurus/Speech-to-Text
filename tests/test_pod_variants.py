"""Tests for the offline three-way Reading Pod replay."""
import unittest

from benchmarks.replay_pod_variants import (
    RATE, aggregate, first_play, keyword_release, keywords, marker,
)


class VariantTests(unittest.TestCase):
    def test_marker_uses_only_cue(self):
        # The frozen stop list excludes "the" but keeps "over".
        self.assertEqual(marker('red fox leaps over logs'.split()), 4)
        self.assertEqual(marker('red fox finds the log'.split()), 3)
        self.assertEqual(marker('come here come here'.split()), 4)
        self.assertEqual(marker('the world outside is silver grey'.split(), 12), 6)
        self.assertEqual(marker('sunset red fills my window'.split(), 6), 3)
        with self.assertRaises(ValueError):
            marker('different story on this page'.split(), 6)

    def test_repetition_needs_intervening_anchor(self):
        prefix = 'wait for me moon wait'.split()
        self.assertFalse(keywords(prefix, 'wait for me wait'.split()))
        self.assertFalse(keywords(prefix, 'moon wait'.split()))
        self.assertTrue(keywords(prefix, 'wait for me moon wait'.split()))

    def test_requires_order_and_rejects_fragments(self):
        prefix = 'red fox leaps'.split()
        for words in ('red fox leap', 'leaps fox', 'leaps', 'fox moose'):
            self.assertFalse(keywords(prefix, words.split()))
        self.assertTrue(keywords(prefix, 'red fox leaps over'.split()))

    def test_revision_at_deadline_and_no_eof_flush(self):
        prefix = 'red fox leaps'.split()
        updates = [(.8, 'red fox leaps', '', False)]
        self.assertEqual(keyword_release(prefix, updates, RATE), .96)
        self.assertIsNone(keyword_release(prefix, updates, int(.95*RATE)))
        revision = (.96, 'red fox leaves', '', False)
        self.assertIsNone(keyword_release(prefix, updates+[revision], RATE))
        later = (1., 'red fox leaves', '', False)
        self.assertEqual(keyword_release(prefix, updates+[later], RATE), .96)

    def test_packet_alignment_and_ties(self):
        prefix = 'red fox leaps'.split()
        updates = [(.8, 'red fox leaps', '', False)]
        self.assertEqual(keyword_release(prefix, updates, 2*RATE, (int(.89*RATE),)), .97)
        self.assertEqual(first_play([(None, ''), (1., 'B'), (1., 'keyword')]), (1., 'B'))
        self.assertEqual(first_play([(None, '')]), (None, 'silent'))

    def test_early_tolerance_only_changes_secondary_score(self):
        group = []
        for t in (None, .6, .7, 1., 1.2):
            row = dict(first_end_s=1., first_last_word_onset_s=.65, a_s=t,
                       a_delay_ms=None if t is None else round((t-1)*1000),
                       a_class='miss', b_class='miss', c_class='miss')
            group.append(row)
        stat = aggregate(group, 'a', 'main', 15)
        self.assertEqual((stat['ok'], stat['premature'], stat['ok_with_300ms']), (2, 2, 3))
        self.assertEqual((stat['before_last'],stat['during_last'],stat['miss']), (1,1,1))
        self.assertEqual((stat['median_ms'],stat['p95_ms']), (100,190))

    def test_stress_has_no_completion_latency(self):
        row = dict(a_s=.6, a_delay_ms=None, a_class='false')
        stat = aggregate([row], 'a', 'stress', 5)
        self.assertEqual(stat['stress_false_plays'], 1)
        self.assertIsNone(stat['median_ms'])
        self.assertIsNone(stat['ok'])
