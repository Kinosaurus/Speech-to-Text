"""Two internal omissions require exact, independently observed book context."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'we followed a narrow path through'
CUE = 'red foxes quickly leapt over fences'
PREFIX = LEAD + ' red foxes'
SHORT = PREFIX + ' over fences'


def tracker(cue=CUE, *, lead=LEAD, other=None, **settings):
    pages = [dict(page=1, text=f'{lead} {cue} before the sun went down')]
    checkpoints = [dict(id='foxes', book_id='gap', page=1, checkpoint_position=1,
                        checkpoint_text=cue, effect={}, **settings)]
    if other:
        pages.append(dict(page=2, text=other))
        checkpoints.append(dict(id='other', book_id='gap', page=2, checkpoint_position=2,
                                checkpoint_text=other, effect={}))
    matcher = TimelyEvidenceMatcher(dict(book_id='gap', pages=pages, checkpoints=checkpoints))
    matcher.explain_matches = True
    return matcher


def feed(matcher, text, end, *, start=0, completed=False):
    segment = dict(start=start, end=end, text=text, completed=completed)
    return matcher.process(text, [segment])


class InternalOmissionTests(unittest.TestCase):
    def test_on_time_with_exact_context_and_both_missing_words_uncredited(self):
        for stability in (1, 2):
            for grouped in (False, True):
                with self.subTest(stability=stability, grouped=grouped):
                    matcher = tracker(stability=stability)
                    feed(matcher, LEAD, 1)
                    self.assertFalse(feed(matcher, PREFIX, 2).triggered)
                    if not grouped:
                        self.assertFalse(feed(matcher, PREFIX + ' over', 2.5).triggered)
                    result = feed(matcher, SHORT, 3)
                    self.assertTrue(result.triggered)
                    self.assertEqual(result.tracked_word_position, 12)
                    self.assertGreaterEqual(result.confirmations, stability)
                    omitted = [(word.expected, word.heard, word.credit)
                               for word in result.cue_word_evidence if word.kind == 'omitted']
                    self.assertEqual(omitted, [('quickly', None, None), ('leapt', None, None)])
                    self.assertEqual(matcher._buffer, SHORT.split())
                    self.assertFalse(feed(matcher, SHORT + ' before', 4).triggered)

    def test_one_update_weak_context_and_missing_ending_do_not_qualify(self):
        matcher = tracker(stability=1)
        self.assertFalse(feed(matcher, SHORT, 1).triggered)
        for text in ('red foxes', PREFIX.replace('narrow', 'wide')):
            with self.subTest(text=text):
                matcher = tracker(stability=1)
                feed(matcher, text, 1)
                self.assertFalse(feed(matcher, text + ' over fences', 2).triggered)
        for suffix in ('over', 'over fen', 'over mountains', 'fences over',
                       'over the fences', 'instead over fences', 'over fences before'):
            with self.subTest(suffix=suffix):
                matcher = tracker(stability=1)
                feed(matcher, PREFIX, 1)
                self.assertFalse(feed(matcher, PREFIX + ' ' + suffix, 2).triggered)

    def test_preceding_words_do_not_block_recovery_of_two_internal_omissions(self):
        for phrase in ('please repeat', 'do not', 'she said', 'wrong', 'instead'):
            with self.subTest(phrase=phrase):
                matcher = tracker(stability=1)
                self.assertFalse(feed(matcher, f'{phrase} {PREFIX}', 1).triggered)
                result = feed(matcher, f'{phrase} {SHORT}', 2)
                self.assertTrue(result.triggered)
                self.assertEqual([w.expected for w in result.cue_word_evidence if w.kind == 'omitted'],
                                 ['quickly', 'leapt'])

    def test_no_credit_from_stale_prefix_revision_or_unrelated_speech(self):
        for case in ('old', 'same', 'rewind', 'revision', 'segment', 'closed', 'aside', 'timestamp'):
            with self.subTest(case=case):
                matcher = tracker(stability=1)
                feed(matcher, PREFIX, 2, completed=case == 'closed')
                if case in ('same', 'rewind'):
                    feed(matcher, PREFIX + ' over', 3)
                if case == 'timestamp':
                    feed(matcher, PREFIX, 30)
                if case == 'aside':
                    feed(matcher, PREFIX + ' I want some water', 2.5)
                end = {'old': 32, 'rewind': 2.75, 'timestamp': 31}.get(case, 3)
                if case == 'segment':
                    result = feed(matcher, 'over fences', end, start=2)
                elif case == 'revision':
                    result = feed(matcher, SHORT.replace('foxes', 'rabbits'), end)
                else:
                    result = feed(matcher, SHORT, end)
                self.assertFalse(result.triggered)
                self.assertFalse(feed(matcher, SHORT, end+1).triggered)

    def test_required_words_negations_and_stricter_settings_stay_protected(self):
        for pair in ('not ever', 'never once', "wouldn't ever", 'without any',
                     'cannot ever', 'didnt ever', 'wouldn’t', 'can’t', 'don’t'):
            with self.subTest(pair=pair):
                matcher = tracker(f'red foxes {pair} over fences', stability=1)
                feed(matcher, PREFIX, 1)
                self.assertFalse(feed(matcher, SHORT, 2).triggered)
        for settings in (dict(required_words=['leapt']), dict(min_coverage=.9),
                         dict(threshold=90), dict(stability=3)):
            with self.subTest(settings=settings):
                matcher = tracker(**settings)
                feed(matcher, LEAD, 1)
                feed(matcher, PREFIX, 2)
                self.assertFalse(feed(matcher, SHORT, 3).triggered)

    def test_another_cue_with_the_same_short_form_cannot_borrow_evidence(self):
        for other in ('red foxes over fences', 'red foxes slowly climbed over fences'):
            with self.subTest(other=other):
                matcher = tracker(stability=1, other=other)
                feed(matcher, PREFIX, 1)
                self.assertFalse(feed(matcher, SHORT, 2).triggered)

    def test_repeated_ending_and_too_few_cue_words_remain_silent(self):
        for cue, before, after in [
            ('red foxes quickly leapt over foxes', 'red foxes', 'over foxes'),
            ('red foxes quickly leapt home', 'red foxes', 'home'),
            ('red foxes ran home', 'red', 'home'),
        ]:
            with self.subTest(cue=cue):
                lead = 'last evening ' + LEAD
                matcher = tracker(cue, lead=lead, stability=1)
                prefix = lead + ' ' + before
                feed(matcher, prefix, 1)
                self.assertFalse(feed(matcher, prefix + ' ' + after, 2).triggered)


if __name__ == '__main__':
    unittest.main()
