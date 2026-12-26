import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher
from books_to_life.context.book_context import BookContext


INTRO = 'we walked along the quiet lane past the old wooden gate'
PREFIX = INTRO+' then we looked for the small'


def config(ending='puppies', later=False):
    anchor='we looked for the small '+ending
    text=INTRO+' then '+anchor
    anchors=[INTRO,anchor]
    if later:
        text+=' and the bright birds flew above the tall trees'
        anchors.append('the bright birds flew above the tall trees')
    return dict(book_id='pending',threshold=82,stability=1,min_coverage=.8,
        pages=[dict(page=1,text=text)],checkpoints=[dict(id=str(i),book_id='pending',
            checkpoint_position=i,checkpoint_text=words,effect={'effect_id':str(i)})
            for i,words in enumerate(anchors,1)])


def step(matcher,text,time,completed=False):
    return matcher.process(text,[dict(start=0,end=time,text=text,completed=completed)])


class PendingEffectTests(unittest.TestCase):
    def pending(self,ending='puppies',partial='puppy',later=False):
        matcher=TimelyEvidenceMatcher(config(ending,later))
        self.assertTrue(step(matcher,INTRO,1).triggered)
        step(matcher,PREFIX,2)
        update=step(matcher,PREFIX+' '+partial,3)
        self.assertFalse(update.triggered)
        self.assertEqual(update.effect_pending_checkpoint_id,'2')
        self.assertNotIn('2',matcher.suppressed_checkpoint_ids)
        self.assertNotIn('2',matcher.triggered_checkpoint_ids)
        return matcher

    def test_restart_recovery_is_general_and_keeps_raw_asr_tokens(self):
        for partial,ending in [('puppy','puppies'),('pony','ponies'),('leaf','leaves'),('knife','knives')]:
            with self.subTest(ending=ending):
                matcher=self.pending(ending,partial)
                full=PREFIX+' '+partial+' '+ending
                update=step(matcher,full,3.5)
                self.assertTrue(update.triggered)
                self.assertEqual(update.checkpoint_id,'2')
                self.assertEqual(matcher._buffer[-2:],[partial,ending])
                self.assertEqual(matcher.suppressed_checkpoint_ids,set())
                self.assertFalse(step(matcher,full,4).triggered)

    def test_hint_window_retains_pending_cue_until_its_ending_resolves(self):
        matcher = self.pending(later=True)
        context = BookContext(matcher, phrase_only=True)
        self.assertIsNone(context.hints.initial_prompt)
        self.assertIn('we looked for the small puppies', context.hints.hotwords)
        self.assertIn('bright birds', context.hints.hotwords)
        self.assertIsNone(context.refresh())
        update = step(matcher, PREFIX+' puppy puppies', 3.5)
        self.assertTrue(update.triggered)
        hints = context.refresh()
        self.assertNotIn('puppies', hints.hotwords)
        self.assertIn('bright birds', hints.hotwords)

    def test_pending_final_cue_keeps_hint_until_stream_completion(self):
        matcher = self.pending()
        context = BookContext(matcher, phrase_only=True)
        self.assertIn('puppies', context.hints.hotwords)
        self.assertFalse(step(matcher, PREFIX+' puppy', 3).triggered)
        self.assertIsNone(context.refresh())
        self.assertTrue(step(matcher, PREFIX+' puppy puppies', 3, completed=True).triggered)

    def test_omission_and_expiry_never_guess_the_endpoint(self):
        matcher=self.pending()
        update=step(matcher,PREFIX+' puppy',6)
        self.assertFalse(update.triggered)
        self.assertTrue(update.effect_suppressed)
        self.assertEqual(matcher.suppressed_checkpoint_ids,{'2'})
        self.assertTrue(matcher.completed)
        self.assertFalse(step(matcher,PREFIX+' puppies',7).triggered)

    def test_same_audio_revision_and_duplicates_do_not_resolve_pending(self):
        matcher=self.pending()
        partial=PREFIX+' puppy'
        fresh_updates=matcher._fresh_updates
        for _ in range(8):
            self.assertFalse(step(matcher,partial,3).triggered)
        self.assertEqual(matcher._fresh_updates,fresh_updates)
        full=partial+' puppies'
        self.assertFalse(step(matcher,full,3).triggered)
        self.assertTrue(step(matcher,full,3.5).triggered)

    def test_final_completion_can_resolve_a_partial_at_same_audio_time(self):
        matcher=self.pending()
        self.assertFalse(matcher.completed)
        self.assertIsNone(matcher.current_checkpoint)
        update=step(matcher,PREFIX+' puppy puppies',3,completed=True)
        self.assertTrue(update.triggered)
        self.assertTrue(update.completed)
        self.assertTrue(matcher.completed)

    def test_final_completion_without_endpoint_suppresses_once(self):
        matcher=self.pending()
        update=step(matcher,PREFIX+' puppy',3,completed=True)
        self.assertFalse(update.triggered)
        self.assertTrue(update.effect_suppressed)
        self.assertFalse(step(matcher,PREFIX+' puppy puppies',4,completed=True).triggered)

    def test_retry_requires_a_fresh_reread_and_fires_once_at_story_end(self):
        cfg = config()
        cfg['checkpoints'][1]['stability'] = 2
        matcher = TimelyEvidenceMatcher(cfg)
        withheld = PREFIX + ' puppy'
        full_cue = matcher.checkpoints[1]['checkpoint_text']
        step(matcher, INTRO, 1)
        step(matcher, PREFIX, 2)
        step(matcher, withheld, 3)
        self.assertTrue(step(matcher, withheld, 3, completed=True).effect_suppressed)
        position = matcher.tracked_word_position

        self.assertFalse(step(matcher, withheld, 3, completed=True).triggered)
        self.assertFalse(step(matcher, PREFIX + ' puppies', 3).triggered)
        self.assertFalse(step(matcher, withheld + ' puppies', 5).triggered)
        self.assertFalse(step(matcher, withheld + ' we looked for the puppies', 5.5).triggered)
        update = step(matcher, withheld + ' please repeat ' + full_cue, 6)
        self.assertTrue(update.triggered)
        self.assertEqual(update.effect, {'effect_id': '2'})
        self.assertEqual(update.tracked_word_position, position)
        self.assertEqual(matcher.triggered_checkpoint_ids, {'1', '2'})
        self.assertFalse(matcher.suppressed_checkpoint_ids)
        self.assertFalse(step(matcher, withheld + ' ' + full_cue, 8).triggered)

    def test_retry_honors_stability_on_a_new_segment(self):
        cfg = config()
        cfg['checkpoints'][1]['stability'] = 2
        matcher = TimelyEvidenceMatcher(cfg)
        withheld = PREFIX + ' puppy'
        near_cue = 'we looked for the small puppie'
        step(matcher, INTRO, 1)
        step(matcher, PREFIX, 2)
        step(matcher, withheld, 3)
        self.assertTrue(step(matcher, withheld, 3, completed=True).effect_suppressed)

        def reread(end, completed=False):
            return matcher.process(near_cue, [dict(start=4, end=end, text=near_cue, completed=completed)])

        self.assertFalse(reread(5).triggered)
        self.assertFalse(reread(6).triggered)
        self.assertTrue(reread(6, completed=True).triggered)

    def test_retry_rebases_on_a_cumulative_rewrite_and_waits_for_added_words(self):
        matcher = self.pending()
        self.assertTrue(step(matcher, PREFIX + ' puppy', 3, completed=True).effect_suppressed)
        revised = PREFIX + ' puppies'
        self.assertFalse(step(matcher, revised, 4).triggered)
        self.assertFalse(step(matcher, revised, 5).triggered)
        self.assertTrue(step(matcher, revised + ' ' + matcher.checkpoints[1]['checkpoint_text'], 6).triggered)

    def test_retry_clears_when_the_next_checkpoint_fires(self):
        matcher = self.pending(later=True)
        withheld = PREFIX + ' puppy'
        step(matcher, withheld, 3, completed=True)
        text = withheld + ' and the bright birds flew above the tall trees'
        update = step(matcher, text, 4)
        self.assertEqual(update.checkpoint_id, '3')
        self.assertTrue(update.triggered)
        self.assertIn('2', matcher.suppressed_checkpoint_ids)
        self.assertFalse(step(matcher, text + ' ' + matcher.checkpoints[1]['checkpoint_text'], 5).triggered)

    def test_later_effect_is_not_stalled_or_replaced_by_pending_effect(self):
        matcher=self.pending(later=True)
        later=PREFIX+' puppy and the bright birds flew above the tall trees'
        update=step(matcher,later,4)
        self.assertTrue(update.triggered)
        self.assertEqual(update.checkpoint_id,'3')
        self.assertEqual(update.additional_suppressed_checkpoint_ids,('2',))
        self.assertEqual(matcher.suppressed_checkpoint_ids,{'2'})
        self.assertEqual(matcher.triggered_checkpoint_ids,{'1','3'})

    def test_pending_ending_accepts_filler_when_the_correct_word_arrives(self):
        for filler in ('please repeat', 'do not', 'um uh'):
            with self.subTest(filler=filler):
                matcher = self.pending()
                text = PREFIX + f' puppy {filler} puppies'
                self.assertTrue(step(matcher, text, 3.5).triggered)
                self.assertFalse(step(matcher, text, 4).triggered)

    def test_preceding_speech_cannot_supply_a_missing_ending(self):
        matcher = self.pending()
        update = step(matcher, PREFIX + ' puppy please repeat kittens', 3.5, completed=True)
        self.assertFalse(update.triggered)
        self.assertTrue(update.effect_suppressed)

    def test_new_utterance_cannot_borrow_an_old_incomplete_prefix(self):
        matcher=self.pending()
        text='puppies'
        update=matcher.process(text,[dict(start=3,end=3.5,text=text,completed=False)])
        self.assertFalse(update.triggered)
        self.assertTrue(update.effect_suppressed)

    def test_missing_required_word_is_not_deferred_by_an_existing_endpoint(self):
        cfg=config('garden')
        cp=cfg['checkpoints'][1];cp['required_words']=['small']
        matcher=TimelyEvidenceMatcher(cfg)
        step(matcher,INTRO,1)
        missing = 'we looked for the garden'
        withheld = INTRO + ' then ' + missing
        update=step(matcher,withheld,2)
        self.assertFalse(update.triggered)
        self.assertIsNone(update.effect_pending_checkpoint_id)
        self.assertTrue(update.effect_suppressed)
        self.assertFalse(step(matcher, withheld + ' ' + missing, 3).triggered)
        self.assertTrue(step(matcher, withheld + ' ' + missing + ' ' + cp['checkpoint_text'], 4).triggered)

    def test_cold_unacquired_match_does_not_receive_pending_grace(self):
        cfg = config()
        cfg['alignment'] = {'window_words': 30}
        matcher = TimelyEvidenceMatcher(cfg)
        update=step(matcher,PREFIX+' puppy',3)
        self.assertFalse(update.triggered)
        self.assertIsNone(update.effect_pending_checkpoint_id)
        self.assertTrue(update.effect_suppressed)

    def test_text_only_pending_has_a_bounded_fresh_update_budget(self):
        matcher=TimelyEvidenceMatcher(config())
        matcher.process(INTRO)
        matcher.process(PREFIX)
        update=matcher.process(PREFIX+' puppy')
        self.assertEqual(update.effect_pending_checkpoint_id,'2')
        for i in range(5):
            update=matcher.process(PREFIX+' puppy'+str(i))
            self.assertFalse(update.triggered)
        self.assertTrue(update.effect_suppressed)
        self.assertTrue(matcher.completed)


if __name__=='__main__':unittest.main()
