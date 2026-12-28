"""Tests requiring neither a GPU nor the private audio corpus."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import wave

import numpy as np

from benchmarks.pod_asr_hints import corroborated_hits, short_hints
from benchmarks.pod_training_data import RATE, noisy_room, read_splits, restarts


class ShortHintTests(unittest.TestCase):
    def test_groups_cannot_join_two_checkpoints(self):
        self.assertEqual(short_hints("The light goes out, good night, GOOD NIGHT"),
                         "The light, goes out, good night")
        self.assertEqual(short_hints("one two three four five"), "one two three, four five")
        self.assertEqual(short_hints("never say don't go", 2), "never say, don't go")
        self.assertIsNone(short_hints(" , , "))
        self.assertIsNone(short_hints(None))
        with self.assertRaises(ValueError):
            short_hints("hi", 0)

    def test_caps_to_nemo_hint_limit(self):
        text = ",".join(" ".join(str(j*4+i) for i in range(4)) for j in range(24))
        self.assertEqual(len(short_hints(text).split(", ")), 32)


class CorroborationTests(unittest.TestCase):
    lines = ["They found a little kitten.", "It ran away."]
    full = dict(events=[(1., "a little kitten", False)], fired=[(1, 1., False)])

    def replay(self, short):
        return list(corroborated_hits(self.full, short, self.lines))

    def test_waits_for_evidence_and_does_not_replay(self):
        short = dict(events=[(.8, "they found", False), (1.48, "the little kitten", False),
                             (1.64, "the little kitten it", False)], fired=[(1, 1.64, False)])
        self.assertEqual(self.replay(short), [(1, 1.48, "both")])

    def test_cannot_confirm_from_middle_words_or_expired_text(self):
        full = dict(events=[(1., "kitten they found", False)], fired=[(1, 1., False)])
        short = dict(events=[(1., "yesterday they found", False), (2.44, "a little kitten", False)],
                     fired=[])
        self.assertEqual(list(corroborated_hits(full, short, self.lines)), [])
        self.assertEqual(list(corroborated_hits(full, short, self.lines, require_ending=False)),
                         [(1, 1., "both")])
        self.assertEqual(self.replay(short), [])

    def test_later_checkpoint_supersedes_earlier_and_end_only_is_excluded(self):
        short = dict(events=[(1.16, "it ran away", False), (1.32, "a little kitten", False),
                             (1.48, "a little kitten", True)],
                     fired=[(2, 1.16, False), (1, 1.48, True)])
        self.assertEqual(self.replay(short), [(2, 1.16, "short")])
        self.assertEqual(self.replay(dict(events=[(1.16, "a little kitten", True)],
                                          fired=[(1, 1.16, True)])), [])

    def test_same_packet_only_releases_once(self):
        self.assertEqual(self.replay(self.full), [(1, 1., "short")])


class DataTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.jobs = self.root / "jobs.json"
        self.jobs.write_text(json.dumps([dict(sha="held-out", sentences=["Do not train."])]))
        self.clip("a", "Green frogs jump", 230)
        self.clip("b", "The red kite", 330)
        self.clip("c", "Under the trees", 430)
        self.manifest("train", ["a", "b"])
        self.manifest("test", ["c"])

    def clip(self, name, label, freq):
        samples = (9000*np.sin(2*np.pi*freq*np.arange(RATE)/RATE)).astype("<i2")
        with wave.open(str(self.root / f"{name}.wav"), "wb") as wav:
            wav.setparams((1, 2, RATE, 0, "NONE", ""))
            wav.writeframes(samples.tobytes())
        setattr(self, name, dict(audio_filepath=name+".wav", text=label, group="test",
                                 speaker=name, label_source="fixture"))

    def manifest(self, split, keys):
        path = self.root / (split + ".jsonl")
        path.write_text("".join(json.dumps(getattr(self, k))+"\n" for k in keys))

    def load(self):
        return read_splits([self.root], self.jobs)

    def test_disjoint_and_leakage(self):
        self.assertEqual(len(self.load()["train"]), 2)
        for field, new in [("speaker", "a"), ("audio_filepath", "b.wav"),
                           ("text", "Green, frogs JUMP!"), ("text", "do not train")]:
            with self.subTest(field=field):
                old = self.c[field]
                self.c[field] = new
                self.manifest("test", ["c"])
                with self.assertRaises(ValueError):
                    self.load()
                self.c[field] = old

    def test_restart_has_repeated_label_and_real_silence(self):
        data = self.load()
        markers = self.root / "marks.json"
        markers.write_text(json.dumps([dict(audio_filepath="a.wav", prefix="Green", at_s=.3)]))
        row, = restarts(data["train"], [markers], 11)
        self.assertEqual(row.text, "Green Green frogs jump")
        self.assertTrue(row.pcm.endswith(data["train"][0].pcm))
        self.assertEqual(set(row.pcm[int(.3*RATE)*2:-2*RATE]), {0})
        with self.assertRaises(KeyError):
            list(restarts(data["test"], [markers], 11))

    def test_extra_test_is_never_trained_and_rejects_training_speakers(self):
        extra = self.root / "holdout"
        extra.mkdir()
        self.clip("d", "She hears a bird", 520)
        (self.root / "d.wav").rename(extra / "d.wav")
        manifest = extra / "test.jsonl"
        manifest.write_text(json.dumps(self.d))
        data = read_splits([self.root], self.jobs, evaluation_only=[extra])
        self.assertEqual([r.speaker for r in data["train"]], ["a", "b"])
        self.assertEqual([r.speaker for r in data["test"]], ["c", "d"])
        manifest.write_text(json.dumps(dict(self.d, speaker="a")))
        with self.assertRaises(ValueError):
            read_splits([self.root], self.jobs, evaluation_only=[extra])

    def test_noise_is_finite_reproducible_and_keeps_duration(self):
        rows = self.load()["train"]
        x = noisy_room(rows[0], rows, np.random.default_rng(1), 12)
        np.testing.assert_equal(x, noisy_room(rows[0], rows, np.random.default_rng(1), 12))
        self.assertEqual(x.shape, (RATE,))
        self.assertLessEqual(np.max(abs(x)), .981)
        self.assertFalse(np.array_equal(x, rows[0].samples()))
        with self.assertRaises(ValueError):
            noisy_room(rows[0], rows[:1], np.random.default_rng(1), 12)
