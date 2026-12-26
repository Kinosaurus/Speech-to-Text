"""Exact cue prefixes can corroborate a batch that passes the endpoint."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'we followed a narrow path through the garden'
CUE = 'small rabbit crossed the wide meadow'
AFTER = 'towards an ancient oak tree'
PREFIX = LEAD + ' small rabbit crossed'
COMPLETE = LEAD + ' ' + CUE + ' towards'


def tracker(*, stability=2, extra_page=None):
    pages = [dict(page=1, text=f'{LEAD} {CUE} {AFTER}')]
    if extra_page:
        pages.append(dict(page=2, text=extra_page))
    return TimelyEvidenceMatcher(dict(
        book_id='grouped', pages=pages, stability=stability,
        checkpoints=[dict(id='rabbit', book_id='grouped', checkpoint_position=1, page=1,
                          checkpoint_text=CUE, effect={'effect_id': 'rabbit'})],
    ))


def feed(matcher, text, time, *, start=0, completed=False):
    return matcher.process(text, [dict(start=start, end=time, text=text, completed=completed)])


class GroupedCompletionTests(unittest.TestCase):
    def test_first_complete_batch_fires_once_at_every_four_word_offset(self):
        for trailing in range(4):
            with self.subTest(trailing=trailing):
                matcher = tracker()
                matcher.explain_matches = True
                stop = matcher.checkpoint_ranges[0][1] + trailing
                feed(matcher, 'we followed a narrow path', 0.5)
                feed(matcher, LEAD, 1)
                prefix = ' '.join(matcher.words[:stop-4])
                self.assertFalse(feed(matcher, prefix, 2).triggered)
                full = ' '.join(matcher.words[:stop])
                update = feed(matcher, full, 3.8)
                self.assertTrue(update.triggered)
                self.assertEqual(update.confirmations, 2)
                self.assertEqual(update.tracked_word_position, stop)
                self.assertEqual([item.kind for item in update.cue_word_evidence], ['exact'] * 6)
                self.assertFalse(feed(matcher, full, 4).triggered)

    def test_identical_timestamp_stale_audio_and_new_segment_do_not_supply_a_vote(self):
        for case in ('same time', 'expired', 'silent interval', 'new segment', 'closed', 'interruption'):
            with self.subTest(case=case):
                matcher = tracker()
                feed(matcher, LEAD, 1)
                feed(matcher, PREFIX, 2, completed=case == 'closed')
                if case == 'silent interval':
                    feed(matcher, PREFIX, 30)
                if case == 'interruption':
                    feed(matcher, PREFIX + ' who is at the door', 2.5)
                time = {'same time': 2, 'expired': 5, 'silent interval': 31}.get(case, 3)
                if case == 'new segment':
                    update = feed(matcher, 'the wide meadow towards', 3, start=2)
                else:
                    update = feed(matcher, COMPLETE, time)
                self.assertFalse(update.triggered)
                self.assertLessEqual(update.confirmations, 1)

    def test_inexact_or_unrelated_batches_do_not_gain_grouped_confirmation(self):
        for prefix, final in [
            (LEAD, COMPLETE),
            (LEAD + ' small', COMPLETE),
            (PREFIX.replace('rabbit', 'kitten'), COMPLETE),
            (PREFIX, COMPLETE.replace('rabbit', 'kitten')),
            (PREFIX, COMPLETE.replace('meadow', 'mea')),
            # Close enough for alignment through the extra word, but not
            # an exact continuation eligible for the additional vote.
            (PREFIX, COMPLETE.replace('towards', 'toward')),
        ]:
            with self.subTest(prefix=prefix, final=final):
                matcher = tracker()
                feed(matcher, LEAD, 1)
                self.assertFalse(feed(matcher, prefix, 2).triggered)
                self.assertFalse(feed(matcher, final, 3).triggered)

    def test_verified_prefix_can_confirm_a_larger_verbatim_batch(self):
        matcher = tracker()
        feed(matcher, LEAD, 1)
        self.assertFalse(feed(matcher, PREFIX, 2).triggered)
        self.assertTrue(feed(matcher, COMPLETE + ' an ancient oak tree', 3).triggered)

    def test_preceding_words_do_not_veto_an_exact_grouped_completion(self):
        for phrase in ('please repeat', 'do not', 'she asked', 'skip', 'wrong', 'instead'):
            with self.subTest(phrase=phrase):
                matcher = tracker()
                feed(matcher, LEAD, 1)
                self.assertFalse(feed(matcher, f'{phrase} {PREFIX}', 2).triggered)
                update = feed(matcher, f'{phrase} {COMPLETE}', 3)
                self.assertTrue(update.triggered)
                self.assertEqual(update.confirmations, 2)

    def test_repeated_context_repeated_cue_and_three_required_votes_stay_conservative(self):
        for options in (dict(extra_page='the garden small rabbit crossed an old road'),
                        dict(extra_page=CUE), dict(stability=3)):
            with self.subTest(options=options):
                matcher = tracker(**options)
                feed(matcher, LEAD, 1)
                feed(matcher, PREFIX, 2)
                self.assertFalse(feed(matcher, COMPLETE, 3).triggered)

    def test_landing_in_a_prefix_can_confirm_the_next_cue_but_never_a_skipped_one(self):
        opening = 'red leaves fell quietly beneath the tree'
        matcher = TimelyEvidenceMatcher(dict(
            book_id='jump', stability=2,
            pages=[dict(page=1, text=opening), dict(page=19, text=f'{LEAD} {CUE} {AFTER}')],
            checkpoints=[
                dict(id='leaves', book_id='jump', page=1, checkpoint_position=1,
                     checkpoint_text=opening, effect={}),
                dict(id='rabbit', book_id='jump', page=19, checkpoint_position=2,
                     checkpoint_text=CUE, effect={}),
            ],
        ))
        self.assertFalse(feed(matcher, LEAD, 1).triggered)
        landing = feed(matcher, PREFIX, 2)
        self.assertFalse(landing.triggered)
        self.assertEqual(landing.skipped_checkpoint_ids, ('leaves',))
        update = feed(matcher, COMPLETE, 3)
        self.assertTrue(update.triggered)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'rabbit'})
        self.assertEqual(matcher.skipped_checkpoint_ids, {'leaves'})


if __name__ == '__main__':
    unittest.main()
