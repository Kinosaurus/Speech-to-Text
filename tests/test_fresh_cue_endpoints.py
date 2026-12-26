"""A completed cue belongs to the recognition update that supplied it."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'today the sun is warm and bright'
CUE = 'a little boat crossed the river'
AFTER = 'the water rippled beneath the trees'
ASIDE = 'who is calling again right now'


def tracker(stability=1, *, threshold=None):
    return TimelyEvidenceMatcher(dict(
        book_id='river', stability=stability, alignment=dict(window_words=32),
        pages=[dict(page=1, text=f'{LEAD} {CUE} {AFTER}')],
        checkpoints=[dict(book_id='river', id='boat', checkpoint_position=1,
                          checkpoint_text=CUE, effect=dict(effect_id='boat'))],
    ), threshold=threshold)


def feed(matcher, text, end, *, start=0, completed=False):
    return matcher.process(text, [dict(text=text, start=start, end=end, completed=completed)])


class FreshCueEndpointTests(unittest.TestCase):
    def test_one_bad_word_after_an_exact_cue_can_be_followed_by_real_progress(self):
        for lead in ('', 'outside ' * 32):
            with self.subTest(lead=lead):
                # Six of seven words fall just below threshold. Seven of
                # eight restore alignment on the next word.
                matcher = tracker(stability=2, threshold=86)
                text = lead + CUE
                first = feed(matcher, text, 1)
                self.assertEqual(first.confirmations, 1)
                self.assertFalse(first.triggered)
                self.assertFalse(feed(matcher, text + ' misplaced', 1.4).triggered)
                confirmed = feed(matcher, text + ' misplaced water', 1.6)
                self.assertTrue(confirmed.triggered)
                self.assertEqual(confirmed.confirmations, 2)
                self.assertFalse(feed(matcher, text + ' misplaced water rippled', 2).triggered)

    def test_exact_next_cue_after_a_missed_checkpoint_needs_its_own_votes(self):
        opening = 'the fox raced to the forest'
        cue = 'the hare laughed out loud'
        matcher = TimelyEvidenceMatcher(dict(
            book_id='meadow', stability=2, threshold=84, alignment=dict(window_words=32),
            pages=[dict(page=1, text=f'{opening} {cue} at such a silly idea')],
            checkpoints=[dict(book_id='meadow', id=key, checkpoint_position=i,
                              checkpoint_text=phrase, effect={'effect_id': key})
                         for i, (key, phrase) in enumerate([('fox', opening), ('hare', cue)], 1)]))
        first = feed(matcher, cue, 1)
        self.assertEqual((first.checkpoint_id, first.confirmations), ('hare', 1))
        self.assertFalse(feed(matcher, cue + ' as', 1.8).triggered)
        result = feed(matcher, cue + ' as such', 2)
        self.assertTrue(result.triggered)
        self.assertEqual((result.checkpoint_id, result.skipped_checkpoint_ids), ('hare', ('fox',)))
        self.assertEqual(matcher.triggered_checkpoint_ids, {'hare'})

    def test_one_unmatched_word_cannot_keep_a_cue_alive_indefinitely(self):
        for case in ('late', 'timestamp only', 'same audio', 'second miss', 'new segment',
                     'disjoint', 'cue withdrawn', 'partial ending'):
            with self.subTest(case=case):
                matcher = tracker(stability=2, threshold=86)
                text = CUE[:-2] if case == 'partial ending' else CUE
                self.assertFalse(feed(matcher, text, 1).triggered)
                noise = text + ' misplaced'
                self.assertFalse(feed(matcher, noise, 1 if case == 'same audio' else 1.2).triggered)
                if case == 'timestamp only':
                    self.assertFalse(feed(matcher, noise, 1.3).triggered)
                if case == 'second miss':
                    self.assertFalse(feed(matcher, noise + ' extra', 1.4).triggered)
                if case == 'new segment':
                    result = feed(matcher, 'water', 1.6, start=1.2)
                elif case == 'disjoint':
                    result = feed(matcher, f'{noise} {ASIDE} {AFTER}', 1.6)
                elif case == 'cue withdrawn':
                    result = feed(matcher, CUE.replace('river', 'road') + ' ' + AFTER, 1.6)
                else:
                    result = feed(matcher, noise + ' water', 4 if case == 'late' else 1.6)
                self.assertFalse(result.triggered)

    def test_bad_word_cannot_reduce_required_confirmations(self):
        matcher = tracker(stability=3, threshold=86)
        for t, tail in enumerate(('', ' misplaced', ' misplaced water'), 1):
            self.assertFalse(feed(matcher, CUE + tail, t).triggered)

    def test_new_cue_can_precede_several_more_words_in_the_same_batch(self):
        for tail in (AFTER, ASIDE, ASIDE + ' ' + ASIDE):
            for prefix in ("i don't already", "don't say", 'she asked him to repeat'):
                with self.subTest(tail=tail, prefix=prefix):
                    matcher = tracker()
                    matcher.explain_matches = True
                    text = f'{prefix} {CUE} {tail}'
                    result = feed(matcher, text, 5)
                    self.assertTrue(result.triggered)
                    self.assertEqual([w.kind for w in result.cue_word_evidence], ['exact'] * 6)
                    self.assertFalse(feed(matcher, text, 5, completed=True).triggered)
                    self.assertFalse(feed(matcher, text + ' ' + CUE, 9).triggered)

    def test_new_ending_after_a_buffer_roll_and_pause(self):
        matcher = tracker()
        prefix = ('other words ' * 18) + CUE.rsplit(' ', 1)[0]
        self.assertFalse(feed(matcher, prefix, 15).triggered)
        self.assertTrue(feed(matcher, f'{prefix} river {AFTER}', 45).triggered)

    def test_an_incomplete_cue_with_a_long_tail_stays_silent(self):
        matcher = tracker()
        prefix = CUE.rsplit(' ', 1)[0]
        self.assertFalse(feed(matcher, f'{prefix} {ASIDE}', 4).triggered)
        self.assertFalse(feed(matcher, f'{prefix} {ASIDE} {AFTER}', 7).triggered)

    def test_only_an_independent_vote_can_confirm_the_same_batch(self):
        matcher = tracker(stability=2)
        text = f'{CUE} {ASIDE}'
        self.assertFalse(feed(matcher, text, 5).triggered)
        self.assertFalse(feed(matcher, text, 5).triggered)
        self.assertFalse(feed(matcher, text, 6).triggered)
        self.assertTrue(feed(matcher, text, 6, completed=True).triggered)

    def test_disjoint_following_speech_cannot_reuse_an_old_cue(self):
        for separate in (False, True):
            with self.subTest(separate=separate):
                matcher = tracker(stability=2)
                cumulative = []
                for i, part in enumerate((CUE, ASIDE, AFTER)):
                    cumulative.append(part)
                    result = feed(matcher, part if separate else ' '.join(cumulative), i+1,
                                  start=i if separate else 0, completed=separate)
                    self.assertFalse(result.triggered)

    def test_late_packets_cannot_complete_or_confirm_a_cue(self):
        for stability, initial in ((1, LEAD), (2, CUE)):
            with self.subTest(stability=stability):
                matcher = tracker(stability)
                self.assertFalse(feed(matcher, initial, 20).triggered)
                self.assertFalse(feed(matcher, CUE, 5, completed=True).triggered)
                self.assertTrue(feed(matcher, CUE, 21, completed=True).triggered)

    def test_timestamp_alone_cannot_revive_expired_evidence(self):
        matcher = tracker(stability=2)
        self.assertFalse(feed(matcher, CUE, 1).triggered)
        self.assertFalse(feed(matcher, CUE, 20).triggered)
        self.assertFalse(feed(matcher, CUE, 20, completed=True).triggered)

    def test_exact_correction_inside_a_cue_can_complete_it(self):
        matcher = tracker()
        text = f'{CUE} {ASIDE}'
        self.assertFalse(feed(matcher, text.replace('boat', 'car'), 3).triggered)
        self.assertTrue(feed(matcher, text, 4).triggered)
