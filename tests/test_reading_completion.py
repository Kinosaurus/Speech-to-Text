"""Imperfect endings need progress inside this cue and new audio."""
import unittest

from books_to_life.matching.phonetic_endpoint import changed_final_consonant
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'by the old mill the children crossed the river and went home before the storm'
SHORT = 'a fat fox and a hen and a bat'
LONG = 'and the small rabbit could not sleep he could only stare at the moon with his tired brown eyes'
NOISY = 'the small robot not sleep he could only stare at a stone with his b two eyes'


def tracker(cue, *, lead=LEAD, follow='', explain=True, **settings):
    cues = [lead, cue] + ([follow] if follow else [])
    checkpoints = []
    offset = 0
    for i, text in enumerate(cues, 1):
        end = offset + len(text.split())
        checkpoints.append(dict(id=str(i), page=1, book_id='farm', checkpoint_position=i,
                                word_start=offset, word_end=end, checkpoint_text=text, effect={}))
        offset = end
    checkpoints[1].update(settings)
    m = TimelyEvidenceMatcher(dict(book_id='farm', threshold=82, stability=2, min_coverage=.8,
                                  pages=[dict(page=1, text=' '.join(cues))], checkpoints=checkpoints))
    m.explain_matches = explain
    return m


def send(m, text, t, start=0):
    return m.process(text, [dict(text=text, start=start, end=t, completed=False)])


def stream(m, text):
    parts = text.split()
    return [send(m, ' '.join(parts[:i]), i*.25) for i in range(1, len(parts)+1)]


def hits(steps):
    return [u.checkpoint_id for u in steps if u.triggered]


class ReadingCompletionTests(unittest.TestCase):
    def test_final_sound_needs_a_full_word_with_the_same_onset_and_vowel(self):
        for a, b in [('bat', 'bag'), ('race', 'rave')]:
            self.assertTrue(changed_final_consonant(a, b))
        for b in ('bat', 'ba', 'b', 'fox', 'bet', 'bats', 'bank', 'bake', 'badly', 'buzz', 'zzzx'):
            self.assertFalse(changed_final_consonant('bat', b), b)

    def test_plays_on_first_near_ending_and_does_not_repeat_on_correction(self):
        heard = f'{LEAD} a fat fox and a hen and a bag'
        m = tracker(SHORT)
        steps = stream(m, heard)
        self.assertEqual(hits(steps[:-1]), ['1'])
        self.assertTrue(steps[-1].triggered)
        self.assertEqual(steps[-1].confirmations, 2)
        word = steps[-1].cue_word_evidence[-1]
        self.assertEqual((word.expected, word.heard, word.kind), ('bat', 'bag', 'sound'))
        self.assertEqual(m._buffer[-1], 'bag')
        self.assertFalse(send(m, heard + ' bat okay bat', 7).triggered)

    def test_long_sentence_requires_the_final_word_and_preserves_actual_score(self):
        for explain in (False, True):
            m = tracker(LONG, explain=explain)
            steps = stream(m, f'{LEAD} {NOISY}')
            self.assertEqual(hits(steps[:-1]), ['1'])
            last = steps[-1]
            self.assertTrue(last.triggered)
            self.assertEqual(last.checkpoint_id, '2')
            self.assertAlmostEqual(last.score, 100*27/34)
            self.assertEqual(bool(last.cue_word_evidence), explain)
            self.assertEqual(m._buffer[-3:], ['b', 'two', 'eyes'])

    def test_no_inferred_ending_on_unrelated_words_or_fragments(self):
        for ending in ('box', 'b', 'dog', 'be', 'but'):
            with self.subTest(ending=ending):
                text = LEAD + ' ' + SHORT.rsplit(' ', 1)[0] + ' ' + ending
                self.assertEqual(hits(stream(tracker(SHORT), text)), ['1'])

    def test_forward_landing_supplies_prefix_even_if_a_longer_line_starts_the_same_way(self):
        # The repeated transitions keep the reading position ambiguous
        # until the final "and a" distinguishes this occurrence.
        lead = ('a fox a log a hen a fat fox a fat fox on a log a fat fox sat on a log '
                'a fat fox and a hen a fat fox and a hen sat on a log')
        m = tracker(SHORT, lead=lead, follow=SHORT + ' sat on a log')
        steps = stream(m, 'flat fox a and a hen set on a log a fat fox and a hen and a bag')
        self.assertEqual(steps[-2].skipped_checkpoint_ids, ('1',))
        self.assertEqual(hits(steps), ['2'])
        self.assertTrue(steps[-1].triggered)

    def test_no_cold_guess_or_timestamp_only_confirmation(self):
        prefix = LEAD + ' ' + SHORT.rsplit(' ', 1)[0]
        self.assertFalse(send(tracker(SHORT), prefix + ' bag', 7).triggered)
        t = len(prefix.split())*.25
        for end, start in [(t, 0), (t+3, 0), (t+.25, 1)]:
            m = tracker(SHORT)
            stream(m, prefix)
            self.assertFalse(send(m, prefix + ' bag', end, start).triggered)

    def test_ambiguous_alternative_and_strict_author_settings(self):
        for settings in (dict(required_words=['bat']), dict(min_coverage=.9), dict(stability=3),
                         dict(threshold=95), dict(follow='a fat fox and a hen and a bag')):
            with self.subTest(settings=settings):
                m = tracker(SHORT, **settings)
                self.assertNotIn('2', hits(stream(m, LEAD + ' a fat fox and a hen and a bag')))

    def test_long_sentence_does_not_waive_missing_required_words_or_negation(self):
        for settings, heard in [
            (dict(required_words=['moon']), NOISY), (dict(threshold=90), NOISY),
            (dict(min_coverage=.95), NOISY), (dict(stability=3), NOISY),
            ({}, NOISY.replace('not', 'can')), ({}, NOISY.replace('b two', 'not two')),
            ({}, NOISY.replace('eyes', 'ears')),
        ]:
            with self.subTest(settings=settings, heard=heard):
                self.assertEqual(hits(stream(tracker(LONG, **settings), LEAD + ' ' + heard)), ['1'])
