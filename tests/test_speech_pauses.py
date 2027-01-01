"""Speech-aware scheduler tests. Synthetic probabilities, no child data."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import wave
import hashlib

import numpy as np

from benchmarks.acoustic_capture import collect, PACKET, RATE
from benchmarks.speech_pauses import FRAME, SpeechClock, SpeechStream, hybrid_pauses, scheduled


def ticks(scores):
    return list(scheduled(scores, len(scores) * FRAME))


class PauseTests(unittest.TestCase):
    def test_no_fake_pause_on_silence_click_or_unfinished_speech(self):
        for values in ([0.] * 100, [0.] * 20 + [.98] * 3 + [0.] * 20,
                       [.9] * 70, [.9] * 30 + [0.] * 5):
            self.assertEqual(ticks(values), [])

    def test_rearms_on_a_new_utterance_and_waits_through_uncertainty(self):
        # 800 ms voice, a stretch of speech above the exit threshold,
        # then a single decision after at least 200 ms without speech.
        scores = [.9] * 25 + [.4] * 5 + [.05] * 20
        self.assertEqual(ticks(scores), [15 * PACKET])
        self.assertEqual(ticks(scores * 2), [15 * PACKET, 35 * PACKET])
        self.assertEqual(ticks([.4] * 25 + [.05] * 25), [])

    def test_schedule_does_not_use_future_frames(self):
        stream = [.91] * 20 + [.06] * 25 + [.7] * 30 + [.21] * 15
        expected = ticks(stream)
        for n in range(1, len(stream)):
            self.assertEqual(ticks(stream[:n]), [t for t in expected if t <= n * FRAME])

    def test_reject_inconsistent_clock_and_nonfinite_scores(self):
        with self.assertRaises(ValueError):
            list(scheduled([.1], 2 * FRAME))
        with self.assertRaises(ValueError):
            SpeechClock().tick(PACKET, [.9, .8, .1])
        with self.assertRaises(ValueError):
            SpeechClock().tick(PACKET, [np.nan, 0.])

    def test_hybrid_keeps_every_original_event_and_never_looks_ahead(self):
        old = [11, 26, 41]
        new = [10, 11, 14, 22, 28, 35, 41, 45, 48]
        def merge(a, b):
            return [t // PACKET for t in hybrid_pauses([x*PACKET for x in a], [x*PACKET for x in b])]
        both = merge(old, new)
        self.assertEqual(both, [10, 11, 22, 26, 35, 41, 48])
        for n in range(50):
            self.assertEqual(merge([t for t in old if t <= n], [t for t in new if t <= n]),
                             [t for t in both if t <= n])

    def test_planned_capture_reads_only_the_requested_audio_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = np.arange(RATE, dtype='<i2').tobytes()
            with wave.open(str(root / 'clip.wav'), 'wb') as wav:
                wav.setparams((1, 2, RATE, 0, 'NONE', 'NONE'))
                wav.writeframes(audio)
            sha = hashlib.sha256(audio).hexdigest()
            jobs = [dict(path='clip.wav', seconds=1., pad=0., sha=sha)]
            at = 10 * PACKET
            plan = [dict(sha=sha, new=[at])]
            data = collect(root, jobs, plan=plan)
            self.assertEqual(bytes(data[at][0][2]), audio[:at*2])
            for bad in ([at, at], [at+1], [20*PACKET], [-PACKET]):
                with self.assertRaises(ValueError):
                    collect(root, jobs, plan=[dict(sha=sha, new=bad)])
            with self.assertRaises(ValueError):
                collect(root, jobs, plan=[dict(sha='different', new=[at])])

    @unittest.skipUnless(importlib.util.find_spec('faster_whisper') and
                         importlib.util.find_spec('onnxruntime'), 'Optional VAD assets')
    def test_one_stream_same_scores_across_packet_sizes(self):
        rng = np.random.default_rng(450)
        samples = rng.integers(-2000, 2000, size=RATE*2 + 41, dtype='<i2').tobytes()
        direct = SpeechStream().feed(samples)
        for n in [PACKET, FRAME, 901]:
            serial = SpeechStream()
            packets = []
            for pos in range(0, len(samples), n*2):
                packets.extend(serial.feed(samples[pos:pos+n*2]))
            np.testing.assert_allclose(direct, packets, atol=1.e-5)
            self.assertEqual(ticks(direct), ticks(packets))
