"""Synthetic live pause and GPU-worker tests. No model or microphone needed."""
import io
import struct
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from books_to_life.runtime.pasketti import PACKET, RATE, PaskettiHelper
from books_to_life.runtime.pasketti_match import PauseMatcher


CUE = 'Sam sees the red boat.'
EXACT = (CUE, 'sam sees the red boat')
ORDERED = ('Tom sees the red boat', 'Tom sees the red coat')
IPA = 'sæm siz ðə ɹɛd boʊt'
TAIL = bytes(2 * RATE)


class PauseMatching(unittest.TestCase):
    def test_independent_phonetic_release_at_most_once(self):
        matcher = PauseMatcher(['A dog at the door.', CUE])
        self.assertEqual(matcher.pause(RATE, TAIL, IPA, 11), (2, RATE))
        self.assertIsNone(matcher.pause(2 * RATE, TAIL * 2, IPA, 11))

    def test_same_packet_a_and_b_work_in_either_arrival_order(self):
        for texts, phones in ((EXACT, ''), (ORDERED, 'boʊt')):
            matcher = PauseMatcher([CUE])
            self.assertIsNone(matcher.observe(RATE, *texts, 0))
            self.assertEqual(matcher.pause(RATE, TAIL, phones, 10), (1, RATE))
            matcher = PauseMatcher([CUE])
            self.assertIsNone(matcher.pause(RATE, TAIL, phones, 10))
            self.assertEqual(matcher.observe(RATE, *texts, 0), (1, RATE))

    def test_c_rechecks_only_the_recent_original_pause(self):
        for age, expected in ((15, (1, RATE)), (40, None)):
            matcher = PauseMatcher([CUE])
            self.assertIsNone(matcher.pause(RATE, TAIL, 'boʊt', age))
            self.assertEqual(matcher.observe(RATE + PACKET, *ORDERED, 0), expected)
            matcher = PauseMatcher([CUE])
            self.assertIsNone(matcher.observe(RATE + PACKET, *ORDERED, 0))
            self.assertEqual(matcher.pause(RATE, TAIL, 'boʊt', age), expected)
        matcher = PauseMatcher([CUE])
        matcher.observe(RATE + PACKET, *EXACT, 0)
        self.assertIsNone(matcher.pause(RATE, TAIL, '', 10))

    def test_ambiguous_short_cutoff_or_stale_pause_never_releases(self):
        for cues in ([CUE, CUE], ['Red boat.'], ['Boat.'], [CUE] * 4):
            self.assertIsNone(PauseMatcher(cues).pause(RATE, TAIL, IPA, 10))
        self.assertIsNone(PauseMatcher([CUE]).pause(RATE, TAIL, IPA, 41))
        cutoff = np.full(RATE // 2, 2800, dtype='<i2').tobytes() + bytes(RATE)
        matcher = PauseMatcher([CUE])
        matcher.observe(RATE, *EXACT, 0)
        self.assertIsNone(matcher.pause(RATE, cutoff, IPA, 10))

    def test_primary_progress_wins_and_manual_skip_advances(self):
        matcher = PauseMatcher(['A dog at the door.', CUE])
        matcher.observe(RATE, *EXACT, 1)
        self.assertIsNone(matcher.pause(RATE, TAIL, IPA, 10))
        self.assertEqual(matcher.pause(2 * RATE, TAIL * 2, IPA, 10), (2, 2 * RATE))
        matcher = PauseMatcher([CUE])
        matcher.pause(RATE, TAIL, 'boʊt', 10)
        matcher.advance(1)
        self.assertIsNone(matcher.observe(RATE + PACKET, *ORDERED, 1))


class HelperLifecycle(unittest.TestCase):
    def test_live_stream_arbitrary_pcm_chunks_and_eof(self):
        ready, released = threading.Event(), threading.Event()
        worker = Mock()
        worker.stdout = io.BytesIO(b'library warning\nPASKETTI READY\nPASKETTI ["", 3]\n')
        worker.stdin = io.BytesIO()
        worker.poll.return_value = None
        hits = []

        def on_hit(*hit):
            hits.append(hit)
            released.set()

        def on_status(state):
            if state == 'ready':
                ready.set()

        helper = PaskettiHelper([CUE], on_hit, on_status)
        with (patch('books_to_life.runtime.pasketti._open_worker', return_value=worker),
              patch('books_to_life.runtime.pasketti.SpeechStream') as vad,
              patch('books_to_life.runtime.pasketti.SpeechClock') as clock):
            clock.return_value.tick.side_effect = lambda tick, _: tick == RATE * 4 // 5
            try:
                helper.start()
                self.assertTrue(ready.wait(3))
                helper.observe(5 * PACKET, *EXACT, 0)
                helper.feed(TAIL[:400], 200)
                helper.feed(TAIL[400:], RATE)
                # The first dictionary load can take several seconds on Windows.
                self.assertTrue(released.wait(10))
                self.assertEqual(hits, [(1, 10 * PACKET)])
                expected = TAIL[:20 * PACKET]
                self.assertEqual(worker.stdin.getvalue(), struct.pack('<I', len(expected)) + expected)
                self.assertGreaterEqual(vad.return_value.feed.call_count, 10)
            finally:
                helper.close()
            self.assertTrue(worker.stdin.closed)
            self.assertTrue(worker.stdout.closed)

    def test_missing_worker_is_nonfatal_and_reported(self):
        failed = threading.Event()
        states = []

        def on_status(state):
            states.append(state)
            if state.startswith('unavailable:'):
                failed.set()

        helper = PaskettiHelper([], self.fail, on_status)
        with (patch('books_to_life.runtime.pasketti._open_worker', side_effect=OSError('No WSL')),
              patch('books_to_life.runtime.pasketti.SpeechStream')):
            try:
                helper.start()
                self.assertTrue(failed.wait(3))
                self.assertIn('unavailable: No WSL', states)
                helper.feed(TAIL, RATE)
            finally:
                helper.close()
