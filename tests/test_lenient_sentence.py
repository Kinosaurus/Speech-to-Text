"""Behavioral checks for the offline single-sentence experiment."""

import unittest

import numpy as np

from benchmarks.lenient_sentence import LenientSentence
from benchmarks.replay_lenient import classify, replay


def tone(ms):
    samples = np.arange(ms * 16)
    return (8000 * np.sin(2 * np.pi * samples * 220 / 16000)).astype('<i2').tobytes()


def silence(ms):
    return bytes(ms * 32)


CUE = 'The small rabbit hides behind the tree'


class LenientSentenceTests(unittest.TestCase):
    def test_complete_cue_without_separate_prefix_and_later_repetition(self):
        matcher = LenientSentence(CUE)
        self.assertEqual(matcher.feed(tone(480) + silence(160), CUE, CUE), 'exact')
        self.assertIsNone(matcher.feed(tone(480) + silence(160), CUE, CUE))

    def test_ordered_words_survive_restarts_and_skips(self):
        for text in ('the the rabbit hides behind the tree',
                     'small rabbit behind the tree',
                     'the small rabbit rabbit the tree'):
            with self.subTest(text=text):
                trial = LenientSentence(CUE)
                self.assertEqual(trial.feed(tone(800) + silence(240), text, text), 'ordered')

    def test_sound_alike_ending_needs_stability(self):
        text = 'the small rabbit hides behind the three'
        trial = LenientSentence(CUE)
        self.assertIsNone(trial.feed(tone(480) + silence(160), text, text))
        self.assertEqual(trial.feed(silence(160), text, text), 'phonetic')

    def test_pause_before_ending_never_supplies_it(self):
        prefix = CUE.rsplit(' ', 1)[0]
        for seconds in (10, 30):
            for guarded in (False, True):
                trial = LenientSentence(CUE, guarded=guarded)
                self.assertIsNone(trial.feed(tone(800), prefix, prefix))
                self.assertIsNone(trial.feed(silence(seconds * 1000), prefix, prefix))
                self.assertEqual(trial.feed(tone(320) + silence(240), CUE, CUE), 'exact')

    def test_word_fragment_cannot_trigger_on_silence(self):
        for guarded in (False, True):
            matcher = LenientSentence(CUE, guarded=guarded)
            self.assertIsNone(matcher.feed(tone(400), CUE, CUE[:-1]))
            self.assertIsNone(matcher.feed(silence(1200), CUE, CUE[:-1]))

    def test_authored_repeated_ending_requires_each_copy(self):
        for guarded in (False, True):
            for copies in (2, 3):
                cue = 'please come back' + ' now' * copies
                prefix = cue.rsplit(' ', 1)[0]
                trial = LenientSentence(cue, guarded=guarded)
                self.assertIsNone(trial.feed(tone(480) + silence(160), prefix, prefix))
                self.assertEqual(trial.feed(tone(320) + silence(160), cue, cue), 'exact')

    def test_guarded_requires_second_decoder_and_short_subject(self):
        cue = 'Noah finds a shell'
        other = 'Ann finds a shell'
        pcm = tone(480) + silence(160)
        self.assertIsNone(LenientSentence(cue).feed(pcm, other, other))
        self.assertIsNone(LenientSentence(cue).feed(pcm, cue, ''))
        self.assertEqual(LenientSentence(cue, guarded=False).feed(pcm, cue, ''), 'exact')

    def test_correction_withdraws_pending_support(self):
        trial = LenientSentence(CUE)
        self.assertIsNone(trial.feed(tone(480), CUE, CUE))
        self.assertIsNone(trial.feed(silence(160), CUE, 'the rabbit'))
        self.assertIsNone(trial.feed(silence(800), CUE, 'the rabbit'))

    def test_noise_after_pause_cannot_reopen_short_cue(self):
        cue = 'A bear likes honey'
        trial = LenientSentence(cue)
        trial.feed(tone(560), 'A bear likes', 'A bear likes')
        trial.feed(silence(880), 'A bear likes', 'A bear likes')
        self.assertIsNone(trial.feed(tone(80), cue, cue, confirmed=True))
        self.assertIsNone(trial.feed(silence(480), cue, cue))

    def test_confirmed_word_waits_during_speech(self):
        trial = LenientSentence(CUE)
        self.assertIsNone(trial.feed(tone(400), CUE, CUE, confirmed=True))
        self.assertIsNone(trial.feed(tone(80), CUE, CUE))
        self.assertEqual(trial.feed(tone(80), CUE, CUE), 'confirmed')

    def test_changed_text_on_stale_audio_does_not_fire(self):
        trial = LenientSentence(CUE)
        self.assertIsNone(trial.feed(tone(320) + silence(3000), CUE, CUE))
        self.assertIsNone(trial.feed(tone(320) + silence(160), CUE, CUE))

    def test_replay_no_end_flush_and_no_future_input(self):
        history = [[.48, CUE, CUE, False]]
        self.assertIsNone(replay(CUE, tone(480), history)[0])
        self.assertEqual(replay(CUE, tone(480) + silence(320), history)[0], .64)
        with self.assertRaises(ValueError):
            replay(CUE, tone(480), [[.48, CUE, CUE, True]])

    def test_separate_end_from_onset_and_unknowns(self):
        row = dict(first_last_word_onset_s=1.5, first_end_s=2.)
        self.assertEqual([classify(row, value) for value in (1., 1.5, 2., None)],
                         ['early', 'overlap', 'ok', 'miss'])
        self.assertEqual(classify(dict(first_end_s=None), 2.), 'unverified')


if __name__ == '__main__':
    unittest.main()
