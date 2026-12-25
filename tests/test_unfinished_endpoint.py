import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'we walked along a quiet path then'
PREFIX = 'the children looked across the moonlit'


def feed(matcher, tail, time):
    text = f'{LEAD} {PREFIX} {tail}'.strip()
    return matcher.process(text, [dict(start=0, end=time, text=text, completed=False)])


def acquired(ending, stability=1):
    cue = f'{PREFIX} {ending}'
    matcher = TimelyEvidenceMatcher(dict(
        book_id='example', stability=stability, threshold=82, min_coverage=.8,
        pages=[dict(page=1, text=f'{LEAD} {cue}')],
        checkpoints=[dict(id='scene', book_id='example', checkpoint_position=1,
                          checkpoint_text=cue, effect={'effect_id': 'scene'})],
    ))
    matcher.process(LEAD, [dict(start=0, end=1, text=LEAD, completed=False)])
    feed(matcher, '', 2)
    return matcher


class UnfinishedEndpointTests(unittest.TestCase):
    def test_restart_waits_for_the_word_and_keeps_progress_through_a_pause(self):
        matcher = acquired('garden')
        for tail, time in [('gar', 3), ('gar gar', 4)]:
            update = feed(matcher, tail, time)
            self.assertFalse(update.triggered)
            self.assertFalse(update.effect_suppressed)
            self.assertEqual(matcher.current_index, 0)
            self.assertEqual(matcher.tracked_word_position, len(matcher.words) - 1)
        self.assertTrue(feed(matcher, 'gar gar garden', 34).triggered)
        self.assertFalse(feed(matcher, 'gar gar garden garden', 35).triggered)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'scene'})

    def test_revised_fragment_can_finish_without_another_word(self):
        matcher = acquired('bridge')
        self.assertFalse(feed(matcher, 'br', 3).triggered)
        self.assertTrue(feed(matcher, 'bridge', 4).triggered)

    def test_spelling_and_sound_evidence_still_count_immediately(self):
        for ending, heard in [('singing', 'singin'), ('high', 'hi'), ('coat', 'goat'), ('sort', 'sought')]:
            with self.subTest(ending=ending):
                matcher = acquired(ending)
                self.assertTrue(feed(matcher, heard, 3).triggered)
                self.assertEqual(matcher._buffer[-1], heard)

    def test_two_confirmation_cue_keeps_its_first_observation(self):
        matcher = acquired('garden', stability=2)
        first = feed(matcher, 'gar', 3)
        self.assertFalse(first.triggered)
        self.assertEqual(first.confirmations, 1)
        self.assertTrue(feed(matcher, 'garden', 4).triggered)
