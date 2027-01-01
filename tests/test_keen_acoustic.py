import unittest

import numpy as np

from benchmarks.replay_keen_acoustic import replay_audio
from books_to_life.matching.keen_acoustic import (
    AcousticKeenTracker, MAX_AGE, PhoneWindow, audio_end, ending_evidence,
)
from books_to_life.matching.keen_tracker import KeenTracker, RATE


CUE = "They made a boat"
T = RATE
DUE = T + KeenTracker.SETTLE
EVENTS = [(T, CUE)]
TONE = (9000 * np.sin(2 * np.pi * 440 * np.arange(3 * RATE) / RATE)).astype("<i2")
PCM = TONE.tobytes()


def window(sample, ipa="bo͡ʊt", age=4):
    return PhoneWindow(sample, ipa, age)


class TestAcousticKeen(unittest.TestCase):
    def test_evidence_is_for_last_word_only(self):
        for word, ipa, expected in (
            ("boat", "ə bˈo͡ʊt", "exact"), ("boat", "koʊt", "ending"),
            ("boat", "boʊ", "prefix"), ("boat", "boʊt | æn", "different"),
            ("it", "sɪt", "different"), ("boat", "", "blank"),
            ("xyzabcdjj", "boʊt", "unknown"),
        ):
            with self.subTest(ipa=ipa):
                self.assertEqual(ending_evidence(word, window(T, ipa), DUE), expected)
        self.assertEqual(ending_evidence("boat", window(T, age=25), DUE), "stale")
        self.assertEqual(ending_evidence("boat", window(T, age=24), DUE), "exact")

    def test_audio_end_sustained_or_brief(self):
        samples = TONE[:DUE].copy()
        samples[T:T + 160] = 0
        self.assertEqual(audio_end(samples.tobytes(), DUE)[0], "clear")
        samples[T:] = 0
        self.assertEqual(audio_end(samples.tobytes(), DUE)[0], "cutoff")
        samples[T-6400:T] = TONE[T-6400:T] * np.linspace(1, 0, 6400)
        self.assertEqual(audio_end(samples.tobytes(), DUE)[0], "clear")

    def test_audio_veto_cannot_age_out(self):
        cut = PCM[:2*T] + bytes(4*T)
        for strict in (True, False):
            for audio, reason in ((cut, "cutoff"), (bytes(6*T), "silent")):
                play, why, _ = replay_audio(CUE, EVENTS, audio, [window(DUE + 800)], strict=strict)
                self.assertIsNone(play)
                self.assertEqual(why, reason)

    def test_uncertainty_and_missing_windows(self):
        for pauses in ([], [window(T, age=30)], [window(T, "")]):
            play, reason, _ = replay_audio(CUE, EVENTS, PCM, pauses)
            self.assertEqual((play.sample, reason), (DUE, "inconclusive"))
            self.assertIsNone(replay_audio(CUE, EVENTS, PCM, pauses, strict=True)[0])

    def test_prefix_blocks_but_fresh_hypothesis_can_recover(self):
        pauses = [window(T, "boʊ"), window(DUE + 3200)]
        self.assertIsNone(replay_audio(CUE, EVENTS, PCM, pauses)[0])
        revised = EVENTS + [(DUE + 200, ""), (DUE + 800, CUE)]
        play, why, _ = replay_audio(CUE, revised, PCM, pauses)
        self.assertEqual(play.sample, DUE + 800 + KeenTracker.SETTLE)
        self.assertEqual(why, "supported")

    def test_different_ending_after_quiet_gap_not_during_continuous_speech(self):
        faded = TONE.copy()
        faded[T-8000:T-1600] = TONE[T-8000:T-1600] * np.linspace(1, 0, 6400)
        faded[T-1600:] = 0
        different = [window(T, "meɪd", 10)]
        play, why, _ = replay_audio(CUE, EVENTS, faded.tobytes(), different)
        self.assertIsNone(play)
        self.assertEqual(why, "after-pause")
        self.assertIsNotNone(replay_audio(CUE, EVENTS, PCM, different)[0])

    def test_older_result_cannot_override_newer_audio(self):
        tracker = AcousticKeenTracker(CUE, strict=True)
        tracker.observe(T, pcm=PCM[:2*T], keen=CUE, pause=window(T, "boʊ"))
        result = tracker.observe(DUE, pcm=PCM[:2*DUE], pause=window(T-640))
        self.assertIsNone(result)
        self.assertEqual(tracker.evidence, "prefix")

    def test_strict_respects_delivery_and_expiry(self):
        for tick in (DUE, T + MAX_AGE):
            play, _, _ = replay_audio(CUE, EVENTS, PCM, [window(tick - 2560)],
                                      strict=True, lag_ms=160)
            self.assertEqual(play.sample, tick)
        self.assertIsNone(replay_audio(CUE, EVENTS, PCM, [window(T + MAX_AGE + 1)], strict=True)[0])
        self.assertIsNone(replay_audio(CUE, EVENTS, PCM[:2*DUE], [window(DUE)],
                                       strict=True, lag_ms=1)[0])

    def test_withdrawal_and_close_precede_release(self):
        for tick in (DUE, DUE + 640):
            self.assertIsNone(replay_audio(CUE, EVENTS + [(tick, "")], PCM,
                                           [window(tick)], strict=True)[0])
        tracker = AcousticKeenTracker(CUE, strict=True)
        tracker.observe(T, pcm=PCM[:2*T], keen=CUE)
        tracker.close()
        self.assertIsNone(tracker.observe(DUE, pcm=PCM[:2*DUE], pause=window(DUE)))

    def test_no_future_evidence_or_play_without_keen(self):
        tracker = AcousticKeenTracker(CUE)
        with self.assertRaises(ValueError):
            tracker.observe(T, pcm=PCM[:2*T+2], keen=CUE)
        with self.assertRaises(ValueError):
            tracker.observe(T, pcm=PCM[:2*T], pause=window(T + 1))
        self.assertIsNone(replay_audio(CUE, [], PCM, [window(T)])[0])
        self.assertIsNone(replay_audio(CUE, EVENTS, PCM[:2*DUE-2], [window(T)])[0])
        self.assertEqual(replay_audio(CUE, EVENTS, PCM[:2*DUE], [window(T)])[0].sample, DUE)
