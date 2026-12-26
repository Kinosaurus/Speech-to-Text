import unittest

from books_to_life.matching.word_boundaries import NEGATIONS, exact_boundary_match
from books_to_life.matching.effect_permission import EffectPermission
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


class WordBoundaryTests(unittest.TestCase):
    def test_split_points_are_general(self):
        # Exercise every split position, not a hand-authored alias per word.
        for word in ('notebook', 'snowman', 'playground', 'sunflower', 'riverside'):
            for index in range(1, len(word)):
                pieces = [word[:index], word[index:]]
                with self.subTest(word=word, index=index):
                    self.assertTrue(exact_boundary_match([word], pieces))
                    if not NEGATIONS.intersection(pieces):
                        self.assertTrue(exact_boundary_match(pieces, [word]))

    def test_all_content_is_required_and_tokens_cannot_be_reused(self):
        for ref, heard in [(['notebook', 'book'], ['note', 'book']),
                           (['snowman'], ['snow']), (['snowman'], ['snow', 'men']),
                           (['snowman'], ['snow', 'old', 'man']),
                           (['hibernate'], ['hi', 'nate']),
                           (['not', 'ice'], ['notice']),
                           (['a', 'b', 'c'], ['abc']), (['abcd'], ['a', 'b', 'c', 'd'])]:
            with self.subTest(ref=ref, heard=heard):
                self.assertFalse(exact_boundary_match(ref, heard))

    def test_internal_and_final_boundaries_allow_preceding_speech_and_preserve_recency(self):
        for anchor, heard in [
            ('we opened the red notebook', 'we opened the red note book'),
            ('she put the teapot on the stove', 'she put the tea pot on the stove'),
            ('we watched the snowman outside', 'we watched the snow man outside'),
        ]:
            permission = EffectPermission(dict(checkpoint_text=anchor), 1, [])
            with self.subTest(anchor=anchor):
                self.assertTrue(permission.permits(heard.split(), allow_word_boundaries=True)[0])
                self.assertTrue(permission.permits(('please repeat '+heard).split(), allow_word_boundaries=True)[0])
                self.assertFalse(permission.permits((heard+' and then we walked away').split(), allow_word_boundaries=True)[0])

    def test_required_words_may_split_but_cannot_disappear(self):
        cp = dict(checkpoint_text='bears hibernate from october to april', required_words=['hibernate'])
        permission = EffectPermission(cp, .8, [])
        self.assertTrue(permission.permits('bears hi bernate from october to april'.split(), allow_word_boundaries=True)[0])
        self.assertFalse(permission.permits('bears from october to april'.split(), allow_word_boundaries=True)[0])
        endpoint = EffectPermission(dict(checkpoint_text='they help it to escape from its enemies'), .8, [])
        self.assertFalse(endpoint.permits('they help it to escape from its a bird flies away'.split(), allow_word_boundaries=True)[0])
        negation = EffectPermission(dict(checkpoint_text='we will not ice the cake', required_words=['not']), .8, [])
        self.assertFalse(negation.permits('we will notice the cake'.split(), allow_word_boundaries=True)[0])

    def test_acquired_progress_accepts_split_endpoint_without_asr_rewriting(self):
        text = 'he had a hundred sheep one day he took the sheep to the riverside there was grass'
        cfg = dict(book_id='boundaries', threshold=82, stability=1, min_coverage=.8,
            alignment={'window_words': 30},
            pages=[dict(page=1, text=text)], checkpoints=[
                dict(id='first', book_id='boundaries', checkpoint_position=1, checkpoint_text='he had a hundred sheep', effect={}),
                dict(id='second', book_id='boundaries', checkpoint_position=2, checkpoint_text='he took the sheep to the riverside', effect={})])
        matcher = TimelyEvidenceMatcher(cfg)
        self.assertTrue(matcher.process('he had a hundred sheep').triggered)
        prefix = 'he had a hundred sheep one day he took the sheep to the'
        self.assertFalse(matcher.process(prefix).triggered)
        heard = prefix+' river side there'
        update = matcher.process(heard)
        self.assertTrue(update.triggered)
        self.assertEqual(update.checkpoint_id, 'second')
        self.assertEqual(matcher._buffer[-3:], ['river', 'side', 'there'])
        self.assertFalse(matcher.process(heard+' was grass').triggered)
        cold = TimelyEvidenceMatcher(cfg)
        update = cold.process(heard)
        self.assertFalse(update.triggered)
        self.assertTrue(update.effect_suppressed)

    def test_split_final_word_needs_no_following_book_words(self):
        text = 'he had a hundred sheep one day he took the sheep to the riverside'
        cfg = dict(book_id='end', threshold=82, stability=2, min_coverage=.8,
            pages=[dict(page=1, text=text)], checkpoints=[
                dict(id='first', book_id='end', checkpoint_position=1, checkpoint_text='he had a hundred sheep', effect={}),
                dict(id='last', book_id='end', checkpoint_position=2, checkpoint_text='he took the sheep to the riverside', effect={})])
        matcher = TimelyEvidenceMatcher(cfg)
        prefix = 'he had a hundred sheep one day he took the sheep to the'
        snapshots = ['he had a hundred', 'he had a hundred sheep',
                     'he had a hundred sheep one',
                     'he had a hundred sheep one day he took the sheep', prefix, prefix+' river side']
        effects = []
        for time, spoken in enumerate(snapshots, 1):
            update = matcher.process(spoken, [dict(start=0, end=time, text=spoken, completed=False)])
            if update.triggered: effects.append(update.checkpoint_id)
            if time < len(snapshots): self.assertNotIn('last', effects)
        spoken = snapshots[-1]
        duplicate = matcher.process(spoken, [dict(start=0, end=6, text=spoken, completed=False)])
        self.assertFalse(duplicate.triggered)
        update = matcher.process(spoken, [dict(start=0, end=7, text=spoken, completed=True)])
        if update.triggered: effects.append(update.checkpoint_id)
        self.assertEqual(effects, ['first', 'last'])
        self.assertTrue(matcher.completed)

    def test_split_candidate_requires_acquisition_and_unique_book_anchor(self):
        phrase = 'we opened the red notebook'
        for text, acquired, expected in [(phrase, False, False),
                                         (phrase, True, True),
                                         (phrase+' then '+phrase, True, False)]:
            cfg = dict(book_id='unique', pages=[dict(page=1, text=text)], checkpoints=[
                dict(id='one', book_id='unique', checkpoint_position=1, checkpoint_text=phrase,
                     word_start=0, word_end=5, effect={})])
            matcher = TimelyEvidenceMatcher(cfg)
            matcher.tracked_word_position = 4 if acquired else 0
            matcher._buffer = 'we opened the red note book'.split()
            spans = matcher._alignment_candidates(0, len(matcher.words))
            exact = [s for s in spans if s.start==0 and s.end==5 and s.score==100]
            self.assertEqual(bool(exact), expected)

    def test_split_continuation_after_exact_prefix_is_not_an_interruption(self):
        opening = 'once there lived a shepherd in a village he was a kind and good man'
        first = 'he had a hundred sheep'
        intro = f'{opening} {first} one day'
        cue_prefix = 'he took the sheep to the'
        prefix = f'{intro} {cue_prefix}'

        def feed(matcher, text, end, *, completed=False):
            return matcher.process(text, [dict(start=0, end=end, text=text, completed=completed)])

        for suffix, ending, required, should_fire in (
            ('riverside', 'river side', [], True),
            ('riverside', 'river boat', [], False),
            ('riverside', 'please pass the blue notebook river side', [], False),
            ('riverside', 'river please pass the blue notebook side', [], False),
            ('riverside', 'river repeat side', [], False),
            ('riverside', 'river | side', [], False),
            ('riverside village', 'river side villages', [], True),
            ('riverside village', 'river side mountain', [], False),
            ('riverside village', 'please pass the blue notebook river side villages', [], False),
            ('riverside village', 'river side repeat villages', [], False),
            ('riverside village', 'river | side villages', [], False),
            ('riverside slowly', 'river side slow', [], True),
            ('riverside slowly', 'river side slow', ['slowly'], False),
        ):
            with self.subTest(ending=ending, required=required):
                anchor = f'{cue_prefix} {suffix}'
                book = f'{intro} {anchor} there was a lot of grass there'
                checkpoints = [
                    dict(id='first', book_id='split', checkpoint_position=1, checkpoint_text=first, effect={}),
                    dict(id='riverside', book_id='split', checkpoint_position=2, checkpoint_text=anchor,
                         effect={}, required_words=required),
                ]
                manifest = dict(book_id='split', stability=2, min_coverage=1,
                                pages=[dict(page=1, text=book)], checkpoints=checkpoints)
                matcher = TimelyEvidenceMatcher(manifest)
                matcher.explain_matches = True
                snapshots = [
                    'once there lived a shepherd',
                    'once there lived a shepherd in a village',
                    opening, f'{opening} {first}', intro,
                    f'{intro} he took the sheep', prefix, f'{prefix} river',
                ]
                for time, text in enumerate(snapshots, 1):
                    update = feed(matcher, text, time)
                    self.assertFalse(update.triggered and update.checkpoint_id == 'riverside')
                self.assertIsNotNone(matcher._aside_prefix)
                if ' | ' in ending:
                    left, right = ending.split(' | ')
                    first_segment = dict(start=0, end=8, text=f'{prefix} {left}', completed=True)
                    second_segment = dict(start=8, end=9, text=right, completed=False)
                    text = f'{prefix} {left} {right}'
                    updates = [matcher.process(text, [first_segment, second_segment]),
                               matcher.process(text, [first_segment, dict(second_segment, end=10, completed=True)])]
                else:
                    text = f'{prefix} {ending}'
                    updates = [feed(matcher, text, 9), feed(matcher, text, 10, completed=True)]
                fired = [update for update in updates if update.triggered and update.checkpoint_id == 'riverside']
                self.assertEqual(len(fired), int(should_fire))
                if fired:
                    self.assertTrue(any(word.heard == 'river side' and word.kind == 'split'
                                        for word in fired[0].cue_word_evidence))
                    self.assertEqual(matcher._buffer, text.split()[-matcher.transcript_words:])

    def test_split_and_join_can_each_combine_with_fuzzy_spelling(self):
        opening = 'we walked along the river'
        prefix = 'the children slowly opened their red'
        for book_words, heard_words in [('notebook', 'note book'), ('note book', 'notebook')]:
            with self.subTest(book_words=book_words):
                cue = f'{prefix} {book_words}'
                manifest = dict(book_id='boundaries', stability=2,
                                pages=[dict(page=1, text=f'{opening} {cue}')], checkpoints=[
                                    dict(id='first', book_id='boundaries', checkpoint_position=1,
                                         checkpoint_text=opening, effect={}),
                                    dict(id='last', book_id='boundaries', checkpoint_position=2,
                                         checkpoint_text=cue, effect={}),
                                ])
                matcher = TimelyEvidenceMatcher(manifest)
                matcher.explain_matches = True

                def feed(text, end, completed=False):
                    return matcher.process(text, [dict(start=0, end=end, text=text, completed=completed)])

                self.assertFalse(feed(opening, 1).triggered)
                self.assertTrue(feed(opening, 2, completed=True).triggered)
                self.assertFalse(feed(f'{opening} {prefix}', 3).triggered)
                heard = f'{opening} {prefix.replace("slowly", "slow")} {heard_words}'
                self.assertFalse(feed(heard, 4).triggered)
                update = feed(heard, 5, completed=True)
                self.assertTrue(update.triggered)
                self.assertEqual(update.checkpoint_id, 'last')
                self.assertAlmostEqual(update.score, 100 * (len(cue.split()) - .2) / len(cue.split()))
                self.assertEqual(matcher._buffer, heard.split())
                self.assertEqual(update.cue_word_evidence[-1].expected, book_words)
                self.assertEqual(update.cue_word_evidence[-1].heard, heard_words)
                self.assertFalse(feed(heard, 5, completed=True).triggered)

    def test_fuzzy_word_in_a_split_cue_still_uses_the_required_word_threshold(self):
        cue = 'the children slowly opened their red notebook'
        heard = 'the children slow opened their red note book'.split()
        optional = EffectPermission(dict(checkpoint_text=cue), .8, [])
        required = EffectPermission(dict(checkpoint_text=cue, required_words=['slowly']), .8, [])
        self.assertTrue(optional.supports_split_anchor(heard))
        self.assertFalse(required.supports_split_anchor(heard))


if __name__ == '__main__':
    unittest.main()
