"""Signal and timing checks for the offline acoustic branch. No weights needed."""

import unittest

import numpy as np

from benchmarks.acoustic_capture import RATE, pauses
from benchmarks.acoustic_sentence import AcousticSentence, _alignment
from benchmarks.replay_acoustic import first_release, release_tick


LABELS = list('-|abcdefghijklmnopqrstuvwxyz')
CUE = 'the little fox jumps over the gate'


def frames(text):
    # One spike per letter, separated by blank frames, including doubled letters.
    indices = [0]
    for ch in text.replace(' ', '|'):
        indices.extend([LABELS.index(ch), 0])
    logits = np.full((len(indices), len(LABELS)), -25., np.float32)
    logits[np.arange(len(indices)), indices] = 0.
    return logits


def sound(ms):
    return (5000 * np.sin(np.arange(ms * 16) * 2 * np.pi * 340 / RATE)).astype('<i2').tobytes()


class AcousticTests(unittest.TestCase):
    def test_deletion_and_restart_but_no_ending_guess(self):
        m = AcousticSentence(CUE, LABELS)
        self.assertTrue(m.check(frames(CUE)).accepted)
        self.assertTrue(m.check(frames('try the fox jumps jumps over the gate')).accepted)
        self.assertFalse(m.check(frames(CUE[:-1])).accepted)
        self.assertFalse(m.check(frames('the little fox jumps over the')).accepted)
        self.assertFalse(m.check(frames('the baby fell asleep')).accepted)
        self.assertFalse(m.check(frames('')).accepted)

    def test_acoustic_support_uses_probabilities(self):
        expected = [2, 3, 4]
        observed = np.array([2, 5, 4])
        prob = np.eye(6)[observed]
        low = _alignment(expected, observed, prob, free_start=False)
        prob[1, [3, 5]] = [.4, .6]
        high = _alignment(expected, observed, prob, free_start=False)
        self.assertGreater(high, low)
        self.assertLess(high, 1.)

    def test_written_repetition(self):
        cue = 'stop then go go'
        m = AcousticSentence(cue, LABELS)
        self.assertFalse(m.check(frames('stop then go')).accepted)
        self.assertTrue(m.check(frames(cue)).accepted)

    def test_cannot_borrow_an_old_ending(self):
        m = AcousticSentence(CUE, LABELS)
        blank = frames('')[0]
        scores = np.concatenate([frames(CUE), np.tile(blank, (80, 1))])
        self.assertFalse(m.check(scores).accepted)

    def test_incomplete_sentence_then_valid_next_read(self):
        left, right = frames(CUE[:-2]), frames(CUE)
        events = [(RATE, 0, len(left)), (2 * RATE, len(left), len(right))]
        t, trace = first_release(CUE, events, LABELS, np.concatenate([left, right]))
        self.assertEqual(t, 2.)
        self.assertEqual([v['accepted'] for v in trace], [False, True])

    def test_short_cue_subject(self):
        m = AcousticSentence('ann likes to swim', LABELS)
        self.assertFalse(m.check(frames('bill likes to swim')).accepted)

    def test_checked_waits_for_a_complete_ending_in_the_live_stream(self):
        cue = 'the small bird sings'.split()
        history = [[1., 'the small bird', 'the small bird sin', False],
                   [1.27, 'the small bird sings', 'the small bird sin', False]]
        self.assertEqual(release_tick(cue, RATE, RATE * 2, history, 'checked'), 1.32)
        self.assertIsNone(release_tick(cue, RATE, int(RATE * 1.25), history, 'checked'))
        self.assertIsNone(release_tick(cue, RATE, RATE * 2, history[:1], 'checked'))
        self.assertEqual(release_tick(cue, RATE, RATE * 2, [], 'relaxed'), 1.16)

    def test_stale_guess_cannot_supply_recovery(self):
        cue = 'the small bird sings'.split()
        late = [[1.8, 'the small bird sings', '', False]]
        self.assertIsNone(release_tick(cue, RATE, RATE * 2, late, 'checked'))
        self.assertIsNone(release_tick(CUE.split(), RATE, RATE, [], 'checked'))
        self.assertEqual(release_tick(CUE.split(), RATE, RATE * 2, [], 'checked'), 1.16)

    def test_quiet_on_its_own_never_supplies_a_cue(self):
        self.assertEqual(list(pauses(bytes(RATE * 2 * 30))), [])
        self.assertEqual(list(pauses(sound(80) + bytes(RATE * 2))), [])
        self.assertEqual(list(pauses(sound(1000))), [])

    def test_pause_scheduler_does_not_see_the_future(self):
        audio = sound(800) + bytes(RATE * 2) + sound(800) + bytes(RATE)
        times = list(pauses(audio))
        self.assertEqual(len(times), 2)
        for stop in [int(RATE * x) for x in (1., 1.2, 2.8, 3.)]:
            self.assertEqual(list(pauses(audio[:2 * stop])), [t for t in times if t <= stop])


if __name__ == '__main__':
    unittest.main()
