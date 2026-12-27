"""Sentence boundaries with a damaged opening and an independently confirmed ending."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'the little fox walked under the bright green tree'
CUE = 'this pie is for the cooks'
LONG = 'gentle summer winds began to blow across the garden'
NOISY = 'gentle summer nice began to float across the purple'
NEXT = 'over by the dining hall'


def make(*cues, overrides=None):
    checkpoints = [
        dict(id=str(i), checkpoint_position=i, book_id='forest', page=1,
             checkpoint_text=cue, effect={'effect_id': str(i)}, **(overrides or {}).get(i, {}))
        for i, cue in enumerate(cues, 1)
    ]
    matcher = TimelyEvidenceMatcher(dict(
        book_id='forest', threshold=82, stability=2, min_coverage=.8,
        pages=[dict(page=1, text=' '.join(cues))], checkpoints=checkpoints))
    matcher.explain_matches = True
    return matcher


def send(matcher, text, t, start=0):
    return matcher.process(text, [dict(text=text, start=start, end=t, completed=False)])


def stream(matcher, text):
    words = text.split()
    return [send(matcher, ' '.join(words[:i]), i*.25) for i in range(1, len(words)+1)]


def hits(steps):
    return [u.checkpoint_id for u in steps if u.triggered]


class DistinctEndingTests(unittest.TestCase):
    def test_dropped_opening_and_singular_endpoint(self):
        m = make(LEAD, CUE)
        text = LEAD + ' is for the cook'
        steps = stream(m, text)
        self.assertEqual(hits(steps), ['1', '2'])
        self.assertTrue(steps[-1].triggered)
        self.assertEqual([w.kind for w in steps[-1].cue_word_evidence],
                         ['omitted', 'omitted', 'exact', 'exact', 'exact', 'spelling'])
        self.assertFalse(send(m, text, 5).triggered)
        self.assertEqual(m._buffer, text.split())

    def test_damaged_opening_and_one_interior_substitution(self):
        lead = 'near a tall tree where a family of owls always gathered to watch and share stories ' + LEAD
        m = make(lead, 'the secret joy and kindness guide the children')
        steps = stream(m, lead + ' rocket joy as kindness guide the children')
        self.assertEqual(hits(steps), ['1', '2'])
        self.assertEqual(steps[-1].cue_word_evidence[3].heard, 'as')
        self.assertEqual(steps[-1].cue_word_evidence[3].kind, 'unmatched')

    def test_no_cold_start_or_manual_position_credit(self):
        for manual in (False, True):
            m = make(CUE)
            if manual:
                m.start_at_page(1)
            self.assertFalse(hits(stream(m, 'is for the cook')))

    def test_stricter_settings_negation_and_other_endings(self):
        for cue, last, settings in [
                (CUE, 'cook', dict(required_words=['pie'])),
                (CUE, 'cook', dict(required_words=['cooks'])),
                (CUE, 'cook', dict(min_coverage=.9)),
                ('do not is for the cooks', 'cook', {}),
                (CUE, 'crook', {}), (CUE, 'books', {})]:
            with self.subTest(cue=cue, last=last, settings=settings):
                m = make(LEAD, cue, overrides={2: settings})
                self.assertEqual(hits(stream(m, LEAD + ' is for the ' + last)), ['1'])

    def test_ambiguous_ending_is_not_enough(self):
        for duplicate in ('is for the cooks', 'is for the cook'):
            m = make(LEAD, CUE, 'this soup ' + duplicate)
            self.assertEqual(hits(stream(m, LEAD + ' is for the cook')), ['1'])

    def test_same_audio_or_stale_ending_cannot_supply_support(self):
        for t in (3, 12):
            m = make(LEAD, CUE)
            prefix = LEAD + ' is for the'
            stream(m, prefix)
            self.assertFalse(send(m, prefix + ' cook', t).triggered)


class ShortCueTests(unittest.TestCase):
    def test_unmatched_opening_then_distinct_continuation(self):
        m = make(LEAD, LONG, 'there', NEXT)
        text = f'{LEAD} {NOISY} there all by the dining hall'
        steps = stream(m, text)
        self.assertEqual(hits(steps[:-2]), ['1'])
        self.assertEqual(hits(steps[-2:]), ['3', '4'])
        self.assertEqual(steps[-2].skipped_checkpoint_ids, ('2',))
        self.assertEqual(steps[-2].cue_word_evidence[0].heard, 'there')
        self.assertEqual(steps[-2].cue_word_evidence[0].kind, 'exact')
        self.assertEqual(steps[-1].confirmations, 2)
        self.assertFalse(send(m, text, 7).triggered)

    def test_require_same_occurrence_in_same_utterance_and_new_audio(self):
        prefix = f'{LEAD} {NOISY} hush all'
        for t, start, changed in [(8, 0, False), (5.5, 1, False), (5.5, 0, True)]:
            with self.subTest(t=t, start=start, changed=changed):
                m = make(LEAD, LONG, 'hush', NEXT)
                stream(m, prefix)
                text = prefix.replace('hush', 'then') if changed else prefix
                self.assertFalse(send(m, text + ' by the dining', t, start).triggered)

    def test_revisions_at_first_vote_timestamp_cannot_confirm(self):
        m = make(LEAD, LONG, 'hush', NEXT)
        prefix = f'{LEAD} {NOISY} hush'
        self.assertEqual(stream(m, prefix)[-1].confirmations, 1)
        t = len(prefix.split()) * .25
        self.assertFalse(send(m, prefix + ' all', t).triggered)
        self.assertFalse(send(m, prefix + ' all by the dining', t).triggered)

    def test_partial_or_ambiguous_continuation_cannot_confirm_short_cue(self):
        for suffix, extra in [(' all by the', []), (' all by my cabin', []),
                              (' all by the dining', ['by the dining window'])]:
            m = make(LEAD, LONG, 'hush', NEXT, *extra)
            self.assertEqual(hits(stream(m, f'{LEAD} {NOISY} hush' + suffix)), ['1'])

    def test_carry_does_not_waive_required_opening_or_extra_confirmations(self):
        text = f'{LEAD} {NOISY} there all by the dining hall'
        for settings in (dict(required_words=['over']), dict(min_coverage=.95)):
            m = make(LEAD, LONG, 'there', NEXT, overrides={4: settings})
            self.assertEqual(hits(stream(m, text)), ['1', '3'])
        strict = make(LEAD, LONG, 'there', NEXT, overrides={3: dict(stability=3)})
        self.assertEqual(hits(stream(strict, text)), ['1'])


if __name__ == '__main__':
    unittest.main()
