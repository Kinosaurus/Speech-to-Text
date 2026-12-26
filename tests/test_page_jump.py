import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


ORCHARD_CUE = 'owls quietly gathered above the empty orchard'
GATE_CUE = 'the gardener rang a bronze bell beside the gate'
LATER_OPENING = 'yellow butterflies drifted gently amongst blue flowers'
LATER_PASSAGE = LATER_OPENING + ' before lunch'
FOX_CUE = 'a small fox carried apples into its den'


def manifest(pages, cues, *, stability=2, window_words=None):
    result = {
        'book_id': 'page-jump',
        'threshold': 82,
        'stability': stability,
        'pages': [{'page': number, 'text': text} for number, text in enumerate(pages, 1)],
        'checkpoints': [
            {
                'id': name,
                'book_id': 'page-jump',
                'checkpoint_position': number,
                'checkpoint_text': text,
                'page': page,
                'effect_policy': policy,
                'effect': {'effect_id': name},
            }
            for number, (name, page, text, policy) in enumerate(cues, 1)
        ],
    }
    if window_words is not None:
        result['alignment'] = {'window_words': window_words}
    return result


def story(*, cue_at_landing=False):
    return manifest(
        [
            ORCHARD_CUE + ' while tall shadows fell slowly over the field',
            GATE_CUE + ' before the children set off down a winding path',
            LATER_PASSAGE + ' ' + FOX_CUE,
        ],
        [
            ('orchard', 1, ORCHARD_CUE, 'one_shot'),
            ('gate', 2, GATE_CUE, 'ambience'),
            ('landing' if cue_at_landing else 'fox', 3,
             LATER_PASSAGE if cue_at_landing else FOX_CUE, 'one_shot'),
        ],
    )


def feed(matcher, text, end, *, start=0):
    return matcher.process(text, [{'start': start, 'end': end, 'text': text, 'completed': False}])


class PageJumpTests(unittest.TestCase):
    def test_rereading_the_first_word_after_a_page_cannot_turn_the_page(self):
        matcher = TimelyEvidenceMatcher(story())
        page = matcher.words[:matcher.page_ranges[1][1]]
        for i in range(1, len(page) + 1):
            feed(matcher, ' '.join(page[:i]), i)
        self.assertEqual(matcher.tracked_word_position, len(page))
        feed(matcher, ' '.join(page + [page[0]]), len(page) + 1)
        self.assertEqual(matcher.tracked_page, 1)
        self.assertEqual(matcher.tracked_word_position, len(page))
        feed(matcher, ' '.join(page + GATE_CUE.split()[:3]), len(page) + 2)
        self.assertEqual(matcher.tracked_page, 2)

    def test_an_earlier_line_ending_with_the_next_page_first_word_cannot_turn_the_page(self):
        earlier = 'we found all the'
        current = ORCHARD_CUE + ' while tall shadows fell slowly over the field'
        matcher = TimelyEvidenceMatcher(manifest(
            [earlier, current, GATE_CUE],
            [('start', 1, earlier, 'one_shot'), ('owls', 2, ORCHARD_CUE, 'one_shot'),
             ('gate', 3, GATE_CUE, 'one_shot')], stability=1))
        matcher.start_at_page(2)
        words = current.split() + earlier.split()
        for i in range(1, len(words) + 1):
            feed(matcher, ' '.join(words[:i]), i)
            self.assertEqual(matcher.tracked_page, 2)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'owls'})

    def test_rereading_before_a_manual_start_cannot_move_the_tracker_back(self):
        book = story()
        matcher = TimelyEvidenceMatcher(book)
        matcher.start_at_page(3)
        later = book['pages'][2]['text'].split()
        feed(matcher, ' '.join(later[:8]), 1)
        feed(matcher, ' '.join(later[:10]), 2)
        position = matcher.tracked_word_position
        self.assertGreater(position, matcher.page_ranges[3][0])
        previous = book['pages'][1]['text'].split()[-7:]
        feed(matcher, ' '.join(previous[:-1]), 3, start=2)
        update = feed(matcher, ' '.join(previous), 4, start=2)
        self.assertEqual(matcher.tracked_page, 3)
        self.assertEqual(update.tracked_word_position, position)
        self.assertEqual(matcher.skipped_checkpoint_ids, {'orchard', 'gate'})
        self.assertFalse(update.triggered)

    def test_manual_jump_to_an_earlier_page_can_play_a_previously_skipped_cue(self):
        book = story()
        original = TimelyEvidenceMatcher(book)
        original.start_at_page(3)
        self.assertIn('orchard', original.skipped_checkpoint_ids)

        # The panel starts a fresh stream on a manual page change.
        restarted = TimelyEvidenceMatcher(book)
        restarted.start_at_page(1)
        self.assertEqual(restarted.tracked_page, 1)
        self.assertFalse(restarted.skipped_checkpoint_ids)
        self.assertFalse(restarted.triggered_checkpoint_ids)
        self.assertFalse(feed(restarted, ORCHARD_CUE, 1).triggered)
        self.assertTrue(feed(restarted, ORCHARD_CUE + ' while tall shadows', 2).triggered)
        self.assertEqual(restarted.triggered_checkpoint_ids, {'orchard'})

    def test_unique_five_word_landmark_can_start_a_silent_jump(self):
        matcher = TimelyEvidenceMatcher(story())
        words = LATER_PASSAGE.split()
        first = feed(matcher, ' '.join(words[:5]), 1)
        self.assertEqual(first.tracked_word_position, 0)
        jump = feed(matcher, ' '.join(words[:6]), 2)
        self.assertEqual(jump.page, 3)
        self.assertTrue(jump.recovering)
        self.assertFalse(jump.triggered)
        self.assertEqual(jump.skipped_checkpoint_ids, ('orchard', 'gate'))

    def test_cold_start_picks_up_later_page_and_leaves_passed_effects_silent(self):
        matcher = TimelyEvidenceMatcher(story())
        page_start, _ = matcher.page_ranges[3]
        self.assertGreater(page_start, matcher.window_words)

        first = feed(matcher, LATER_OPENING, 1)
        self.assertFalse(first.triggered)
        self.assertEqual(first.tracked_word_position, 0)
        jump = feed(matcher, LATER_PASSAGE, 2)
        self.assertTrue(jump.recovering)
        self.assertEqual(jump.page, 3)
        self.assertEqual(jump.tracked_word_position, page_start + len(LATER_PASSAGE.split()))
        self.assertFalse(jump.triggered)
        self.assertIsNone(jump.effect)
        self.assertEqual(jump.skipped_checkpoint_ids, ('orchard', 'gate'))
        self.assertEqual(matcher.current_checkpoint['id'], 'fox')

        feed(matcher, LATER_PASSAGE + ' a small fox carried apples into', 3)
        cue = feed(matcher, LATER_PASSAGE + ' ' + FOX_CUE, 4)
        self.assertTrue(cue.triggered)
        self.assertEqual(cue.checkpoint_id, 'fox')
        self.assertFalse(feed(matcher, LATER_PASSAGE + ' ' + FOX_CUE, 5).triggered)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'fox'})
        self.assertEqual(matcher.skipped_checkpoint_ids, {'orchard', 'gate'})

    def test_nearby_page_jump_leaves_unheard_ambience_silent(self):
        landing = 'under bright stars they walked home'
        matcher = TimelyEvidenceMatcher(manifest(
            [GATE_CUE, landing], [('gate', 1, GATE_CUE, 'ambience')], stability=1, window_words=32,
        ))

        first = feed(matcher, 'under bright stars they walked', 1)
        self.assertFalse(first.triggered)
        jump = feed(matcher, landing, 2)
        self.assertEqual(jump.page, 2)
        self.assertFalse(jump.triggered)
        self.assertIsNone(jump.effect)
        self.assertEqual(jump.skipped_checkpoint_ids, ('gate',))
        self.assertEqual(matcher.triggered_checkpoint_ids, set())

    def test_adjacent_repeats_do_not_block_or_confirm_a_five_word_landmark(self):
        matcher = TimelyEvidenceMatcher(story())
        words = LATER_PASSAGE.split()
        opening = ' '.join(words[:5])
        self.assertEqual(feed(matcher, opening, 1).tracked_word_position, 0)
        repeated = f'{opening} {words[4]} {words[4]}'
        self.assertEqual(feed(matcher, repeated, 2).tracked_word_position, 0)
        self.assertEqual(feed(matcher, f'{repeated} {words[5][:2]}', 3).tracked_word_position, 0)
        jump = feed(matcher, f'{repeated} {words[5]}', 4)
        self.assertEqual(jump.page, 3)
        self.assertFalse(jump.triggered)
        self.assertEqual(jump.skipped_checkpoint_ids, ('orchard', 'gate'))

    def test_spoken_landing_cue_can_fire_once(self):
        matcher = TimelyEvidenceMatcher(story(cue_at_landing=True))
        feed(matcher, LATER_OPENING, 1)
        jump = feed(matcher, LATER_PASSAGE, 2)
        self.assertTrue(jump.triggered)
        self.assertEqual(jump.checkpoint_id, 'landing')
        self.assertEqual(jump.skipped_checkpoint_ids, ('orchard', 'gate'))
        self.assertFalse(feed(matcher, LATER_PASSAGE + ' a small fox carried apples', 3).triggered)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'landing'})

    def test_spoken_landing_cue_honors_its_confirmation_count(self):
        config = story(cue_at_landing=True)
        config['checkpoints'][-1]['stability'] = 3
        matcher = TimelyEvidenceMatcher(config)
        feed(matcher, LATER_PASSAGE, 1)
        jump = feed(matcher, LATER_PASSAGE + ' a small fox carried', 2)
        self.assertEqual(jump.page, 3)
        self.assertFalse(jump.triggered)
        self.assertEqual(jump.skipped_checkpoint_ids, ('orchard', 'gate'))
        cue = feed(matcher, LATER_PASSAGE + ' a small fox carried apples', 3)
        self.assertTrue(cue.triggered)
        self.assertEqual(cue.checkpoint_id, 'landing')

    def test_rereading_after_final_cue_preserves_position_and_checkpoint_states(self):
        matcher = TimelyEvidenceMatcher(story(cue_at_landing=True))
        feed(matcher, LATER_OPENING, 1)
        final_cue = feed(matcher, LATER_PASSAGE, 2)
        self.assertTrue(final_cue.triggered)
        self.assertTrue(matcher.completed)

        first = feed(matcher, LATER_PASSAGE + ' ' + ORCHARD_CUE, 3)
        self.assertFalse(first.triggered)
        back = feed(matcher, LATER_PASSAGE + ' ' + ORCHARD_CUE + ' while tall shadows fell', 4)
        self.assertEqual(matcher.tracked_page, 3)
        self.assertEqual(back.tracked_word_position, final_cue.tracked_word_position)
        self.assertFalse(back.triggered)
        self.assertFalse(back.skipped_checkpoint_ids)

        feed(matcher, LATER_PASSAGE + ' ' + ORCHARD_CUE + ' while tall shadows fell ' + LATER_OPENING, 5)
        again = feed(matcher, LATER_PASSAGE + ' ' + ORCHARD_CUE + ' while tall shadows fell ' + LATER_PASSAGE, 6)
        self.assertEqual(matcher.tracked_page, 3)
        self.assertEqual(again.tracked_word_position, final_cue.tracked_word_position)
        self.assertFalse(again.triggered)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'landing'})
        self.assertEqual(matcher.skipped_checkpoint_ids, {'orchard', 'gate'})

    def test_earlier_speech_during_story_preserves_position_and_next_unread_cue(self):
        matcher = TimelyEvidenceMatcher(story())
        feed(matcher, ORCHARD_CUE, 1)
        first_cue = feed(matcher, ORCHARD_CUE + ' while tall shadows', 2)
        self.assertTrue(first_cue.triggered)
        self.assertEqual(first_cue.checkpoint_id, 'orchard')

        feed(matcher, LATER_OPENING, 4, start=3)
        forward = feed(matcher, LATER_PASSAGE, 5, start=3)
        self.assertEqual(forward.page, 3)
        self.assertFalse(forward.triggered)
        self.assertEqual(forward.skipped_checkpoint_ids, ('gate',))

        feed(matcher, ORCHARD_CUE, 7, start=6)
        back = feed(matcher, ORCHARD_CUE + ' while tall shadows fell', 8, start=6)
        self.assertEqual(matcher.tracked_page, 3)
        self.assertEqual(back.tracked_word_position, forward.tracked_word_position)
        self.assertFalse(back.triggered)
        self.assertEqual(matcher.current_checkpoint['id'], 'fox')
        self.assertEqual(matcher.triggered_checkpoint_ids, {'orchard'})
        self.assertEqual(matcher.skipped_checkpoint_ids, {'gate'})

    def test_distant_reread_on_the_same_page_cannot_rewind_the_word_position(self):
        text = ORCHARD_CUE + ' while tall shadows fell ' + 'pebble ' * 48 + LATER_PASSAGE + ' ' + FOX_CUE
        matcher = TimelyEvidenceMatcher(manifest([text], [('fox', 1, FOX_CUE, 'one_shot')]))
        feed(matcher, LATER_OPENING, 1)
        forward = feed(matcher, LATER_PASSAGE, 2)
        self.assertGreater(forward.tracked_word_position, matcher.backtrack_words + 11)
        for end, earlier in enumerate((ORCHARD_CUE, ORCHARD_CUE + ' while tall shadows fell'), 4):
            update = feed(matcher, earlier, end, start=3)
            self.assertFalse(update.triggered)
            self.assertEqual(update.tracked_word_position, forward.tracked_word_position)
        self.assertEqual(matcher.current_checkpoint['id'], 'fox')

    def test_repeated_opening_waits_for_unique_passage(self):
        matcher = TimelyEvidenceMatcher(manifest(
            [
                ORCHARD_CUE + ' while tall shadows fell slowly over the field',
                LATER_PASSAGE + ' they turned towards the river',
                LATER_PASSAGE + ' a painter sketched their wings',
            ],
            [('orchard', 1, ORCHARD_CUE, 'one_shot')],
        ))

        for end, text in enumerate((LATER_OPENING, LATER_PASSAGE), 1):
            update = feed(matcher, text, end)
            self.assertTrue(update.ambiguous)
            self.assertEqual(update.tracked_word_position, 0)
            self.assertFalse(update.triggered)
        self.assertEqual(feed(matcher, LATER_PASSAGE + ' a painter', 3).tracked_word_position, 0)
        jump = feed(matcher, LATER_PASSAGE + ' a painter sketched their wings', 4)
        self.assertEqual(jump.page, 3)
        self.assertEqual(jump.skipped_checkpoint_ids, ('orchard',))
        self.assertFalse(jump.triggered)

    def test_same_audio_revision_and_timestamp_only_update_do_not_confirm_jump(self):
        matcher = TimelyEvidenceMatcher(story())
        extended_opening = LATER_OPENING + ' before'
        for text, end in ((LATER_OPENING, 1), (extended_opening, 1), (extended_opening, 2)):
            update = feed(matcher, text, end)
            self.assertEqual(update.tracked_word_position, 0)
            self.assertFalse(update.triggered)
        self.assertEqual(feed(matcher, LATER_PASSAGE, 3).page, 3)

    def test_one_extra_word_cannot_choose_a_distant_repeated_line(self):
        text = f'{ORCHARD_CUE} {LATER_PASSAGE} then they rested ' + 'pebble ' * 48
        text += f'today {LATER_PASSAGE} then they danced'
        matcher = TimelyEvidenceMatcher(manifest([text], [('orchard', 1, ORCHARD_CUE, 'one_shot')]))
        words = LATER_PASSAGE.split()
        for end, count in enumerate((5, 6), 1):
            update = feed(matcher, 'today ' + ' '.join(words[:count]), end)
            self.assertTrue(update.ambiguous)
            self.assertEqual(update.tracked_word_position, 0)
            self.assertFalse(update.triggered)
        self.assertFalse(matcher.skipped_checkpoint_ids)

    def test_preceding_speech_does_not_block_confirmed_forward_relocation(self):
        matcher = TimelyEvidenceMatcher(story())
        first = feed(matcher, 'please repeat ' + LATER_OPENING, 1)
        self.assertEqual(first.tracked_word_position, 0)
        update = feed(matcher, 'please repeat ' + LATER_PASSAGE, 2)
        self.assertFalse(update.triggered)
        self.assertEqual(matcher.tracked_page, 3)
        self.assertEqual(update.skipped_checkpoint_ids, ('orchard', 'gate'))
