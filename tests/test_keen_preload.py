import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from books_to_life.matching import keen_acoustic as acoustic
from books_to_life.matching.keen_book import KeenBookTracker


CUE = "They made a boat"


class KeenPreloadTests(unittest.TestCase):
    def test_constructors_prime_the_real_filter_before_first_observation(self):
        from scipy import signal

        for factory in (lambda: acoustic.AcousticKeenTracker(CUE),
                        lambda: KeenBookTracker([CUE], version="DABC", recovery_guard="keen"),
                        lambda: KeenBookTracker([CUE], version="DABC", recovery_guard="full")):
            with patch.object(acoustic, "_audio_ready", False), \
                    patch.object(signal, "sosfilt", wraps=signal.sosfilt) as apply_filter:
                tracker = factory()
                self.assertIsNone(tracker.due_sample)
                apply_filter.assert_called_once()
                acoustic.preload_audio_processing()
                apply_filter.assert_called_once()

    def test_multiple_trackers_share_one_warmup(self):
        start = Barrier(4)

        def construct(i):
            start.wait(timeout=5)
            return KeenBookTracker([CUE]) if i % 2 else acoustic.AcousticKeenTracker(CUE)

        with patch.object(acoustic, "_audio_ready", False), \
                patch.object(acoustic, "audio_end", wraps=acoustic.audio_end) as check, \
                ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(construct, range(4)))
            check.assert_called_once()

    def test_failed_warmup_can_be_retried(self):
        with patch.object(acoustic, "_audio_ready", False), \
                patch.object(acoustic, "audio_end", side_effect=[ImportError, ("clear", 0)]) as check:
            with self.assertRaises(ImportError):
                acoustic.preload_audio_processing()
            acoustic.preload_audio_processing()
            acoustic.preload_audio_processing()
            self.assertEqual(check.call_count, 2)
