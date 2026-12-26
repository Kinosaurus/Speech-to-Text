import unittest

from books_to_life.matching.effect_permission import EffectPermission
from books_to_life.matching.phonetic_endpoint import child_spellings, inferred_cue_phones
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


def manifest(anchor, **settings):
    text = 'we walked along a quiet path then ' + anchor
    checkpoint = dict(id='last', book_id='features', checkpoint_position=1,
                      checkpoint_text=anchor, effect={}, **settings)
    return dict(book_id='features', threshold=82, stability=2, min_coverage=.8,
                pages=[dict(page=1, text=text)], checkpoints=[checkpoint])


def callback(matcher, text, time, completed=False):
    return matcher.process(text, [dict(start=0, end=time, text=text, completed=completed)])


def acquire_cue_prefix(matcher, anchor, *, completed=False):
    opening = 'we walked along a quiet path'
    initial = opening + ' then '
    prefix = initial + anchor.rsplit(' ', 1)[0]
    for time, text in enumerate((opening, initial.strip(), prefix), 1):
        update = callback(matcher, text, time, completed=completed and time == 3)
        if update.triggered:
            raise AssertionError('The effect fired before the cue endpoint.')
    return initial, prefix


class ContextualPhoneticProgressTests(unittest.TestCase):
    def test_child_spellings_are_directional_and_exclude_dictionary_collisions(self):
        for word, variant in [('rabbit', 'wabbit'), ('little', 'wittle'), ('run', 'wun'),
                              ('unblinking', 'unblinkin')]:
            self.assertIn(variant, child_spellings(word))
        for word, collision in [('red', 'wed'), ('light', 'wight'), ('star', 'tar')]:
            self.assertNotIn(collision, child_spellings(word))
        self.assertIn(('P', 'AW', 'N', 'S', 'IH', 'Z'), inferred_cue_phones('pounces'))
        self.assertFalse(inferred_cue_phones('unknownzzzz'))

    def test_two_internal_variants_keep_the_exact_ending_and_audio_confirmation(self):
        anchor = 'bright birds run then hurry home'
        tracker = TimelyEvidenceMatcher(manifest(anchor))
        tracker.explain_matches = True
        lead, _ = acquire_cue_prefix(tracker, anchor)
        text = lead + 'bright birds wun den hurry home'
        update = callback(tracker, text, 4)
        self.assertTrue(update.triggered)
        self.assertEqual(update.confirmations, 2)
        self.assertEqual([(w.expected, w.heard) for w in update.cue_word_evidence if w.kind == 'sound'],
                         [('run', 'wun'), ('then', 'den')])
        self.assertFalse(callback(tracker, text, 5, completed=True).triggered)

    def test_child_variants_need_exact_context_and_required_words(self):
        anchor = 'bright birds run then hurry home'
        heard = 'bright birds wun den hurry home'.split()
        cue = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        self.assertIsNone(cue.singapore_phrase_support(heard, 92, 6))
        self.assertIsNone(cue.singapore_phrase_support(heard, 82, 5))
        baseline = cue.singapore_phrase_support(heard, 82, len(heard))
        self.assertIsNotNone(baseline)
        for lead in (['repeat'], ['she', 'asked'], ['skip', 'that', 'wrong', 'word']):
            with self.subTest(lead=lead):
                support = cue.singapore_phrase_support(lead + heard, 82, len(lead + heard))
                self.assertIsNotNone(support)
                self.assertEqual(support[:3], baseline[:3])
        for word in ('run', 'then'):
            required = EffectPermission(dict(checkpoint_text=anchor, required_words=[word]), .8, [])
            self.assertIsNone(required.singapore_phrase_support(heard, 82, 6))
        for text in ('bright birds wun den hurry',
                     'bright birds wun den hurry house', 'bright birds fun den hurry home',
                     'bright birds wun never hurry home', 'bright birds wun den home hurry'):
            with self.subTest(text=text):
                self.assertIsNone(cue.singapore_phrase_support(text.split(), 82, len(text.split())))

    def test_short_cue_requires_authored_lead_in_and_existing_alignment(self):
        anchor = 'bright birds run home'
        tracker = TimelyEvidenceMatcher(manifest(anchor))
        lead, _ = acquire_cue_prefix(tracker, anchor)
        heard = 'bright birds wun home'
        self.assertTrue(callback(tracker, lead + heard, 4).triggered)
        cue = EffectPermission(dict(checkpoint_text=anchor), .8, ['path', 'then'])
        self.assertIsNotNone(cue.singapore_phrase_support(('repeat path then ' + heard).split(), 82, 7))
        for prefix, size in [('road then ', 6), ('path then ', 4), ('', 4)]:
            self.assertIsNone(cue.singapore_phrase_support((prefix + heard).split(), 82, size))

    def test_inferred_split_needs_exact_context_and_cannot_end_a_cue(self):
        anchor = 'the kitten pounces over bright silver leaves'
        heard = 'the kitten pounce is over bright silver leaves'.split()
        cue = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        self.assertIsNotNone(cue.phonetic_split_support(heard, 82))
        self.assertEqual(cue.phonetic_split_support(['never'] + heard, 82),
                         cue.phonetic_split_support(heard, 82))
        for text in ('the kitten pounce at over bright silver leaves',
                     'the kitten pounce is over bright silvers leaves'):
            self.assertIsNone(cue.phonetic_split_support(text.split(), 82))
        endpoint = EffectPermission(dict(checkpoint_text='the bright silver kitten pounces'), .8, [])
        self.assertIsNone(endpoint.phonetic_split_support('the bright silver kitten pounce is'.split(), 82))

    def test_grouped_sound_match_and_fuzzy_spelling_can_confirm_the_next_cue(self):
        anchor = 'the children quietly showed great patience'
        heard = 'the children quietly show great pay seance'
        tracker = TimelyEvidenceMatcher(manifest(anchor))
        tracker.explain_matches = True
        opening = 'we walked along a quiet path'

        callback(tracker, opening, 1)
        prefix = opening + ' then the children quietly showed great'
        self.assertFalse(callback(tracker, prefix, 2).triggered)
        transcript = opening + ' then ' + heard
        update = callback(tracker, transcript, 3)
        if not update.triggered:
            update = callback(tracker, transcript, 4, completed=True)
        self.assertTrue(update.triggered)
        self.assertEqual(update.checkpoint_id, 'last')
        self.assertAlmostEqual(update.score, 92.5)
        self.assertEqual(tracker._buffer[-2:], ['pay', 'seance'])
        last_word = update.cue_word_evidence[-1]
        self.assertEqual((last_word.expected, last_word.heard, last_word.kind, last_word.credit),
                         ('patience', 'pay seance', 'sound', .75))
        self.assertFalse(callback(tracker, transcript, 5, completed=True).triggered)

    def test_grouped_sound_match_keeps_exact_context_and_required_word_guards(self):
        anchor = 'the children quietly showed great patience'
        heard = 'the children quietly show great pay seance'.split()
        optional = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        self.assertEqual(optional.phonetic_split_support(heard, 82), (92.5, 6, 6))
        self.assertEqual(optional.phonetic_split_support(['never'] + heard, 82), (92.5, 6, 6))
        self.assertIsNone(optional.phonetic_split_support(heard, 93))
        for word in ('patience', 'showed'):
            required = EffectPermission(dict(checkpoint_text=anchor, required_words=[word]), .8, [])
            self.assertIsNone(required.phonetic_split_support(heard, 82))
        for text in ('the child quietly show great pay seance',
                     'the children quietly show great pay attention'):
            with self.subTest(text=text):
                self.assertIsNone(optional.phonetic_split_support(text.split(), 82))

    def test_sound_alikes_get_partial_credit_at_any_position(self):
        for anchor, heard in (
            ('curled leaves drifted across the empty garden', 'coat leaves drifted across the empty garden'),
            ('the little fern curled beside the garden gate', 'the little fern coat beside the garden gate'),
            ('beside the garden gate the little fern curled', 'beside the garden gate the little fern coat'),
        ):
            with self.subTest(anchor=anchor):
                matcher = TimelyEvidenceMatcher(manifest(anchor, stability=1, threshold=92))
                callback(matcher, 'we walked along a quiet path', 1)
                update = callback(matcher, 'we walked along a quiet path then ' + heard, 2)
                self.assertTrue(update.triggered)
                permission = EffectPermission(dict(checkpoint_text=anchor), .8, [])
                score, _, _ = permission.phonetic_phrase_support(heard.split(), 92)
                self.assertGreater(score, 92)
                self.assertLess(score, 100)
                self.assertIn('coat', matcher._buffer)

    def test_sound_alike_phrase_needs_ordered_context_and_authored_required_words(self):
        anchor = 'the little fern curled beside the garden gate'
        permission = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        required = EffectPermission(dict(checkpoint_text=anchor, required_words=['curled']), .8, [])
        heard = 'the little fern coat beside the garden gate'.split()
        self.assertIsNotNone(permission.phonetic_phrase_support(heard, 82))
        self.assertEqual(permission.phonetic_phrase_support(['repeat'] + heard, 82),
                         permission.phonetic_phrase_support(heard, 82))
        self.assertIsNone(required.phonetic_phrase_support(heard, 82))
        for text in ('the little coat garden fern beside the gate', 'coat beside gate'):
            self.assertIsNone(permission.phonetic_phrase_support(text.split(), 82))

    def test_dress_trap_overlap_and_final_devoicing_get_contextual_credit(self):
        anchor = 'the sleepy cat pads on my bed and purrs'
        heard = 'the sleepy cat pets of my bed and purse'
        matcher = TimelyEvidenceMatcher(manifest(anchor, stability=1))
        matcher.explain_matches = True
        callback(matcher, 'we walked along a quiet path', 1)
        update = callback(matcher, 'we walked along a quiet path then ' + heard, 2)
        self.assertTrue(update.triggered)
        self.assertEqual(matcher._buffer[-6], 'pets')
        self.assertIn(('pads', 'pets', 'sound', .75),
                      [(word.expected, word.heard, word.kind, word.credit)
                       for word in update.cue_word_evidence])

        permission = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        required = EffectPermission(dict(checkpoint_text=anchor, required_words=['pads']), .8, [])
        self.assertIsNone(required.phonetic_phrase_support(heard.split(), 82))
        self.assertIsNotNone(permission.phonetic_phrase_support(('repeat ' + heard).split(), 82))
        for text in (heard.removesuffix(' purse'), heard.replace('pets', 'pots')):
            with self.subTest(text=text):
                self.assertIsNone(permission.phonetic_phrase_support(text.split(), 82))

    def test_prior_progress_and_fresh_endpoint_reach_final_anchor_without_following_words(self):
        for anchor, heard in [('we found the little sheep', 'chip'),
                              ('she carried the winter coat', 'goat'),
                              ('he switched on the fan', 'van'),
                              ('we spotted a playful seal', 'zeal')]:
            with self.subTest(anchor=anchor):
                matcher = TimelyEvidenceMatcher(manifest(anchor))
                prefix = ' '.join(matcher.words[:-1])
                callback(matcher, 'we walked along a quiet path', 1)
                callback(matcher, prefix, 2)
                update = callback(matcher, prefix + ' ' + heard, 3)
                self.assertTrue(update.triggered)
                self.assertEqual(update.checkpoint_id, 'last')
                self.assertEqual(matcher._buffer[-1], heard)
                self.assertTrue(matcher.completed)
                self.assertFalse(callback(matcher, prefix + ' ' + heard, 4, True).triggered)

    def test_same_audio_revision_or_duplicate_cannot_add_an_independent_vote(self):
        for newer_time in (1, 2):
            matcher = TimelyEvidenceMatcher(manifest('she carried the winter coat'))
            matcher.tracked_word_position = matcher.checkpoint_ranges[0][0]
            prefix = ' '.join(matcher.words[:-1])
            callback(matcher, prefix, 1)
            first = callback(matcher, prefix + ' goat', newer_time)
            self.assertEqual(first.triggered, newer_time == 2)
            self.assertFalse(callback(matcher, prefix + ' goat', newer_time).triggered)

    def test_permission_keeps_required_word_prefix_and_recency_guards(self):
        anchor = 'she carried the winter coat'
        normal = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        required = EffectPermission(dict(checkpoint_text=anchor, required_words=['coat']), .8, [])
        self.assertTrue(normal.supports_phonetic_anchor('she carried the winter goat'.split()))
        self.assertTrue(normal.supports_phonetic_anchor('repeat she carried the winter goat'.split()))
        self.assertFalse(required.supports_phonetic_anchor('she carried the winter goat'.split()))
        for text in ('she carried the winter', 'she carried winter goat',
                     'she carried the winter goat and then we went home',
                     'she carried the winter cone'):
            with self.subTest(text=text):
                self.assertFalse(normal.supports_phonetic_anchor(text.split()))

    def test_cold_start_and_repeated_anchor_cannot_generate_phonetic_progress(self):
        for repeated in (False, True):
            cfg = manifest('he switched on the fan')
            cfg['checkpoints'][0].update(word_start=7, word_end=12)
            if repeated:
                cfg['pages'][0]['text'] += ' then he switched on the fan'
            matcher = TimelyEvidenceMatcher(cfg)
            matcher.tracked_word_position = 7 if repeated else 0
            matcher._buffer = 'he switched on the van'.split()
            candidates = matcher._alignment_candidates(0, len(matcher.words))
            self.assertFalse(any(s.start == 7 and s.end == 12 and s.score >= 82 for s in candidates))

    def test_omitted_endpoint_stays_off_when_reading_continues(self):
        matcher = TimelyEvidenceMatcher(manifest('she carried the winter coat'))
        prefix = ' '.join(matcher.words[:-1])
        for time, text in enumerate(['we walked along a quiet path', prefix,
                                     prefix + ' then we went home'], 1):
            self.assertFalse(callback(matcher, text, time, time == 3).triggered)

    def test_singapore_variants_can_confirm_one_cue_and_keep_the_asr_word(self):
        for anchor, heard in [('she remembered what happened back then', 'den'),
                              ('he stopped beside the gate to ask', 'ass'),
                              ('he stopped beside the gate to sort', 'sought')]:
            with self.subTest(anchor=anchor, heard=heard):
                matcher = TimelyEvidenceMatcher(manifest(anchor))
                matcher.explain_matches = True
                _, prefix = acquire_cue_prefix(matcher, anchor)
                transcript = f'{prefix} {heard}'
                self.assertFalse(callback(matcher, transcript, 4).triggered)
                update = callback(matcher, transcript, 5, completed=True)
                self.assertTrue(update.triggered)
                self.assertEqual(update.checkpoint_id, 'last')
                self.assertEqual(matcher._buffer[-1], heard)
                last = update.cue_word_evidence[-1]
                self.assertEqual((last.expected, last.heard, last.kind, last.credit),
                                 (anchor.split()[-1], heard, 'sound', .75))
                self.assertFalse(callback(matcher, transcript, 6, completed=True).triggered)

    def test_singapore_phrase_support_accepts_one_internal_variant_with_exact_context(self):
        anchor = 'the hikers walked slowly and then waved'
        permission = EffectPermission(dict(checkpoint_text=anchor), .8, [])
        heard = 'the hikers walked slowly and den waved'.split()
        evidence = permission.singapore_phrase_support(heard, 82, len(heard))
        self.assertEqual(evidence[3], ((5, 'then', .75),))
        prefixed = permission.singapore_phrase_support(['never'] + heard, 82, len(heard) + 1)
        self.assertIsNotNone(prefixed)
        self.assertEqual(prefixed[3], ((6, 'then', .75),))
        self.assertIsNone(permission.singapore_phrase_support(heard, 98, len(heard)))
        for text in ('the hikers walked slowly and den',
                     'the walkers walked slowly and den waved'):
            with self.subTest(text=text):
                tokens = text.split()
                self.assertIsNone(permission.singapore_phrase_support(tokens, 82, len(tokens)))
        repeated = EffectPermission(dict(checkpoint_text='we go go go to ask'), .8, [])
        self.assertIsNone(repeated.singapore_phrase_support('we go go go to ass'.split(), 82, 6))

    def test_singapore_variant_after_extra_words_still_needs_confirmation_and_fires_once(self):
        anchor = 'he stopped beside the gate to ask'
        variant = 'he stopped beside the gate to ass'
        for lead in ('repeat', 'never', 'she asked', 'please say'):
            with self.subTest(lead=lead):
                matcher = TimelyEvidenceMatcher(manifest(anchor))
                initial, _ = acquire_cue_prefix(matcher, anchor)
                transcript = f'{initial}{lead} {variant}'
                self.assertFalse(callback(matcher, transcript, 4).triggered)
                self.assertTrue(callback(matcher, transcript, 5, completed=True).triggered)
                self.assertFalse(callback(matcher, transcript, 6, completed=True).triggered)
                self.assertEqual(matcher.triggered_checkpoint_ids, {'last'})

    def test_singapore_variant_stays_off_in_noncue_speech(self):
        anchor = 'he stopped beside the gate to ask'
        for heard in ('he stopped beside the gate to add',
                      'he stopped beside the gate', 'he stood beside the gate to ass',
                      'beside the gate he stopped to ass'):
            with self.subTest(heard=heard):
                matcher = TimelyEvidenceMatcher(manifest(anchor))
                initial, _ = acquire_cue_prefix(matcher, anchor)
                self.assertFalse(callback(matcher, initial + heard, 4).triggered)
                self.assertFalse(callback(matcher, initial + heard, 5, completed=True).triggered)
                self.assertFalse(matcher.triggered_checkpoint_ids)

    def test_singapore_variant_cannot_supply_a_required_word_or_disambiguate_book_text(self):
        anchor = 'he stopped beside the gate to ask'
        variant = 'he stopped beside the gate to ass'
        repeated = manifest(anchor, word_start=7, word_end=14)
        repeated['pages'][0]['text'] += f' after a while {anchor}'
        competing = manifest(anchor)
        competing['pages'][0]['text'] += f' after a while {variant}'
        for cfg in (manifest(anchor, required_words=['ask']), repeated, competing):
            with self.subTest(cfg=cfg):
                matcher = TimelyEvidenceMatcher(cfg)
                initial, _ = acquire_cue_prefix(matcher, anchor)
                self.assertFalse(callback(matcher, initial + variant, 4).triggered)
                self.assertFalse(callback(matcher, initial + variant, 5, completed=True).triggered)
                self.assertFalse(matcher.triggered_checkpoint_ids)

    def test_singapore_variant_cannot_confirm_on_cold_start_split_utterance_or_same_audio(self):
        anchor = 'he stopped beside the gate to ask'
        variant = 'he stopped beside the gate to ass'
        cold = TimelyEvidenceMatcher(manifest(anchor))
        self.assertFalse(callback(cold, variant, 1, completed=True).triggered)
        self.assertFalse(callback(cold, variant, 2, completed=True).triggered)

        split = TimelyEvidenceMatcher(manifest(anchor))
        _, prefix = acquire_cue_prefix(split, anchor, completed=True)
        segments = [dict(start=0, end=3, text=prefix, completed=True),
                    dict(start=3, end=4, text='ass', completed=True)]
        self.assertFalse(split.process(f'{prefix} ass', segments).triggered)
        self.assertFalse(split.process(f'{prefix} ass', segments).triggered)

        revision = TimelyEvidenceMatcher(manifest(anchor))
        initial, _ = acquire_cue_prefix(revision, anchor)
        self.assertFalse(callback(revision, initial + variant, 3).triggered)
        self.assertFalse(callback(revision, initial + variant, 3).triggered)


class SlowReadingTests(unittest.TestCase):
    def read(self, parts, *, gap=5, cumulative=False):
        tracker = TimelyEvidenceMatcher(manifest('bright rabbits follow little silver stars home'))
        lead = 'we walked along a quiet path then'
        # The first snapshot below ends at one second. Keep audio time monotonic.
        callback(tracker, lead, .25)
        callback(tracker, lead, .5, completed=True)
        segments = []
        updates = []
        for i, part in enumerate([lead + ' bright rabbits follow', *parts]):
            start = i * gap
            segments.append(dict(start=start, end=start+1, text=part, completed=True))
            text = ' '.join(s['text'] for s in segments)
            snapshot = [dict(start=0, end=start+1, text=text, completed=False)] if cumulative else segments
            updates.append(tracker.process(text, snapshot))
        return tracker, updates

    def test_sounded_out_words_resume_on_exact_endpoint_only_once(self):
        for parts in (['lit', 'tle', 'sil', 'ver', 'stars', 'home'],
                      ['lit', 'tle', 'sil', 'ver', 'stars', 'um', 'home'],
                      ['lit', 'tle', 'sil', 'silver', 'stars', 'stars', 'home']):
            with self.subTest(parts=parts):
                tracker, updates = self.read(parts)
                self.assertEqual([u.triggered for u in updates], [False] * len(parts) + [True])
                self.assertEqual(tracker.triggered_checkpoint_ids, {'last'})
                self.assertIn('lit', tracker._buffer)
                self.assertFalse(tracker.process('home').triggered)

    def test_cumulative_hypothesis_must_retain_the_prefix(self):
        parts = ['lit', 'tle', 'sil', 'ver', 'stars']
        _, updates = self.read([*parts, 'home'], cumulative=True)
        self.assertEqual([u.triggered for u in updates], [False] * 6 + [True])
        tracker, _ = self.read(parts, cumulative=True)
        changed = 'we walked along a quiet path then bright birds left lit tle sil ver stars home'
        self.assertFalse(callback(tracker, changed, 31).triggered)
        self.assertFalse(tracker._slow_completion)

    def test_slow_recovery_rejects_missing_words_interruptions_and_stale_tails(self):
        for parts, gap in [(['lit', 'tle', 'sil', 'ver', 'stars'], 5),
                           (['lit', 'tle', 'sil', 'ver', 'stars', 'house'], 5),
                           (['lit', 'tle', 'sil', 'ver', 'never', 'stars', 'home'], 5),
                           (['lit', 'tle', 'sil', 'ver', 'say', 'stars', 'home'], 5),
                           (['lit', 'tle', 'sil', 'ver', 'stars', 'home'], 14),
                           (['lit', 'tle', 'sil', 'ver', 'stars', 'home'], 8)]:
            with self.subTest(parts=parts, gap=gap):
                tracker, updates = self.read(parts, gap=gap)
                self.assertFalse(tracker._slow_completion)
                self.assertFalse(any(u.triggered for u in updates))


if __name__ == '__main__':
    unittest.main()
