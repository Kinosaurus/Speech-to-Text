"""Resolve a substituted word from context or a unique pronunciation match."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


LEAD = 'the little owl found a basket'
FIRST = 'he put apples in it'
SECOND = 'he put blueberries in it'
FIRST_ASR = 'he put a boys in it'
SECOND_ASR = 'he put two bellies in it'


def tracker(*, lead=LEAD, first=FIRST, second=SECOND, **settings):
    checkpoints = [
        dict(id=str(i), page=1, book_id='basket', checkpoint_position=i, checkpoint_text=cue,
             effect=dict(effect_id=str(i)))
        for i, cue in enumerate((first, second), 1)
    ]
    checkpoints[1].update(settings)
    m = TimelyEvidenceMatcher(dict(book_id='basket', stability=2, checkpoints=checkpoints,
                                  pages=[dict(page=1, text=f'{lead} {first} {second}')]))
    m.explain_matches = True
    return m


def feed(matcher, text, t, *, final=False):
    return matcher.process(text, [dict(text=text, start=0, end=t, completed=final)])


def read(matcher, text):
    words = text.split()
    return [feed(matcher, ' '.join(words[:i]), .4*i) for i in range(1, len(words)+1)]


class MiddleWordTests(unittest.TestCase):
    def test_two_successive_noisy_cues_use_their_own_context_and_exact_endings(self):
        for first, second in ((FIRST_ASR, SECOND_ASR), ('he put velvet in it', SECOND_ASR),
                              (FIRST_ASR, 'he put velvet in it')):
            with self.subTest(first=first, second=second):
                m = tracker()
                raw = f'{LEAD} {first} {second}'
                steps = read(m, raw)
                self.assertEqual([(i, u.checkpoint_id) for i, u in enumerate(steps, 1) if u.triggered],
                                 [(len((LEAD + ' ' + first).split()), '1'), (len(raw.split()), '2')])
                self.assertEqual(steps[-1].confirmations, 2)
                self.assertEqual(m._buffer, raw.split())
                middle = steps[-1].word_evidence[2]
                self.assertEqual((middle.expected, middle.heard), ('blueberries', ' '.join(second.split()[2:-2])))
                self.assertEqual(middle.kind, 'sound' if second == SECOND_ASR else 'unmatched')
                self.assertFalse(feed(m, raw, 10, final=True).triggered)

    def test_cold_start_does_not_guess_between_indistinguishable_fruit_lines(self):
        for manual in (False, True):
            with self.subTest(manual=manual):
                m = tracker(lead='')
                if manual:
                    m.start_at_page(1)
                steps = read(m, 'he put red grapes in it he put a box in it')
                self.assertFalse(any(u.triggered for u in steps))
                self.assertEqual(m.current_index, 0)

    def test_repeating_first_line_cannot_fire_second(self):
        for reread in (FIRST_ASR, 'he put a boy in it', FIRST):
            with self.subTest(reread=reread):
                steps = read(tracker(), f'{LEAD} {FIRST_ASR} {reread}')
                self.assertEqual([u.checkpoint_id for u in steps if u.triggered], ['1'])

    def test_missing_or_changed_ending_and_two_errors_are_not_repaired(self):
        for second in ('he put two bellies in', 'he put two bellies in this',
                       'he put two bellies inside it', 'he placed two bellies in it',
                       'he put two fresh melons in it'):
            with self.subTest(second=second):
                m = tracker()
                steps = read(m, f'{LEAD} {FIRST_ASR} {second}')
                self.assertEqual([u.checkpoint_id for u in steps if u.triggered], ['1'])

    def test_stricter_coverage_threshold_and_required_word_are_respected(self):
        for options in (dict(required_words=['blueberries']), dict(min_coverage=.9),
                        dict(threshold=95), dict(stability=3)):
            with self.subTest(options=options):
                steps = read(tracker(**options), f'{LEAD} {FIRST_ASR} {SECOND_ASR}')
                self.assertFalse(any(u.checkpoint_id == '2' and u.triggered for u in steps))

    def test_no_extra_vote_on_same_audio_duplicate_or_old_progress(self):
        for t in (14 * .4, 30):
            with self.subTest(t=t):
                m = tracker()
                prefix = f'{LEAD} {FIRST_ASR} he put'
                read(m, prefix)
                final = f'{LEAD} {FIRST_ASR} {SECOND_ASR}'
                self.assertFalse(feed(m, final, t).triggered)
                self.assertFalse(feed(m, final, t).triggered)
                self.assertFalse(feed(m, final, t+1).triggered)

    def test_do_not_treat_a_printed_negation_as_a_misheard_word(self):
        m = tracker(second='he did not take it')
        self.assertFalse(read(m, f'{LEAD} {FIRST_ASR} he did really quite take it')[-1].triggered)

    def test_two_identical_surroundings_do_not_disambiguate_a_missing_middle(self):
        m = tracker(lead='in it he put bananas in it')
        steps = read(m, f'in it he put bananas in it {FIRST_ASR} he put velvet in it')
        self.assertFalse(steps[-1].triggered)


class ParallelCueTests(unittest.TestCase):
    def test_distinct_sounds_resolve_both_cues_without_an_opening_sentence(self):
        for manual in (False, True):
            m = tracker(lead='')
            if manual:
                m.start_at_page(1)
            text = f'{FIRST_ASR} {SECOND_ASR}'
            steps = read(m, text)
            self.assertEqual([(i, u.checkpoint_id) for i, u in enumerate(steps, 1) if u.triggered],
                             [(6, '1'), (12, '2')])
            for step, printed, heard in ((steps[5], 'apples', 'a boys'), (steps[11], 'blueberries', 'two bellies')):
                self.assertEqual(step.confirmations, 2)
                self.assertEqual(step.score, 90)
                middle = step.cue_word_evidence[2]
                self.assertEqual((middle.expected, middle.heard, middle.kind, middle.credit),
                                 (printed, heard, 'sound', .5))
            self.assertEqual(m._buffer, text.split())

    def test_sound_alikes_qualify_without_book_specific_aliases(self):
        m = tracker(lead='')
        steps = read(m, 'he put a buzz in it he put two cherries in it')
        self.assertEqual([u.checkpoint_id for u in steps if u.triggered], ['1', '2'])
        other = tracker(lead='', first='we saw bubbles on water', second='we saw fruits on water')
        self.assertTrue(read(other, 'we saw a boys on water')[-1].triggered)

    def test_start_on_second_skips_first_and_never_goes_back(self):
        m = tracker(lead='')
        steps = read(m, f'{SECOND_ASR} {FIRST_ASR}')
        self.assertEqual([u.checkpoint_id for u in steps if u.triggered], ['2'])
        self.assertEqual(steps[5].skipped_checkpoint_ids, ('1',))
        self.assertEqual(m.tracked_word_position, 10)

    def test_reread_stays_silent_even_with_a_different_sound_alike(self):
        for repeated in (FIRST_ASR, 'he put a buzz in it'):
            steps = read(tracker(lead=''), f'{FIRST_ASR} {repeated} {SECOND_ASR}')
            self.assertEqual([(i, u.checkpoint_id) for i, u in enumerate(steps, 1) if u.triggered],
                             [(6, '1'), (18, '2')])

    def test_competing_pronunciations_are_ambiguous(self):
        for first, second, raw in ((FIRST, 'he put bubbles in it', FIRST_ASR),
                                   ('he put strawberries in it', SECOND, SECOND_ASR)):
            m = tracker(lead='', first=first, second=second)
            self.assertFalse(any(u.triggered for u in read(m, raw)))
            self.assertEqual(m.current_index, 0)

    def test_all_four_surrounding_words_and_complete_ending_are_required(self):
        for text in ('he put a boys in', 'he put a boys in this', 'she put a boys in it',
                     'he left a boys in it', 'he put a boys on it', 'he put one qqq in it'):
            self.assertFalse(any(u.triggered for u in read(tracker(lead=''), text)))

    def test_same_audio_revisions_expired_prefix_and_segment_break(self):
        for t, start, prefix in ((1, 0, FIRST_ASR[:-3]), (4, 0, FIRST_ASR[:-3]),
                                 (2, 1, FIRST_ASR[:-3]), (2, 0, 'he put something in')):
            m = tracker(lead='')
            feed(m, prefix, 1)
            self.assertFalse(m.process(FIRST_ASR, [dict(start=start, end=t, text=FIRST_ASR)]).triggered)
        self.assertFalse(feed(tracker(lead=''), FIRST_ASR, 1).triggered)

    def test_middle_word_requirement_and_stricter_book_limits_still_apply(self):
        for options in (dict(required_words=['blueberries']), dict(min_coverage=.9),
                        dict(threshold=95), dict(stability=3)):
            m = tracker(lead='', **options)
            self.assertFalse(any(u.triggered for u in read(m, SECOND_ASR)))


if __name__ == '__main__':
    unittest.main()
