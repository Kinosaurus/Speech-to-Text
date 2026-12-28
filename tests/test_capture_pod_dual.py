"""Local checks for private input handling and timing review."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import wave

from benchmarks.capture_pod_dual import compare, pcm_bytes, verify_stream


class CaptureTests(unittest.TestCase):
    def test_hash_and_duration_cover_audio_not_wav_header(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            samples = b"\x01\x00" * 1600
            with wave.open(str(root / "sample.wav"), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                wav.writeframes(samples)
            job = dict(path="sample.wav", sha=hashlib.sha256(samples).hexdigest(), seconds=.1)
            self.assertEqual(pcm_bytes(root, job), samples)
            for invalid in (dict(path="../other.wav"), dict(seconds=.2), dict(sha="0" * 64)):
                with self.assertRaises(ValueError):
                    pcm_bytes(root, {**job, **invalid})

    def test_hints_are_part_of_the_tracker_check(self):
        job = dict(id="sample", sentences=["There is a bright red flower."], seconds=2.)
        stream = dict(events=[[2., "", True]], fired=[], hints=[])
        with self.assertRaisesRegex(ValueError, "hints changed"):
            verify_stream(job, True, stream)

    def test_new_times_are_not_scored_from_an_old_early_flag(self):
        job = dict(id="sample", sentences=["The little frog hopped."])
        old = dict(collection="SEA", stock_s="1", stock_flag="early",
                   agree_s="1", agree_flag="early", ending_s="", ending_flag="")
        full = dict(events=[[1., "frog hopped", False]], fired=[[1, 1., False]])
        short = dict(events=[[1.16, "frog hopped", False]], fired=[])
        row, = compare(job, [full, short], {("sample", 1): old})
        self.assertEqual(row["stock_flag"], "early")
        self.assertFalse(row["stock_changed"])
        self.assertEqual(row["agree_flag"], "unreviewed")
        self.assertEqual(row["ending_flag"], "unreviewed")
        self.assertEqual(row["ending_s"], 1.16)
