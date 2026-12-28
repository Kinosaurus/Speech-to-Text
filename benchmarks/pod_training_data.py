"""Read separate ASR training data and build reproducible noisy and restart examples."""

from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import wave

import numpy as np


RATE = 16000


def normalized(text):
    return " ".join(re.findall("[a-z0-9]+", text.casefold()))


@dataclass(frozen=True)
class Example:
    path: Path
    group: str
    speaker: str
    text: str
    pcm: bytes
    kind: str = "clean"

    def samples(self):
        return np.frombuffer(self.pcm, dtype="<i2").astype(np.float32) / 32768


def read_splits(directories, benchmark, *, evaluation_only=()):
    """Reject duplicate PCM, prompt leakage and speaker overlap before loading a model."""
    jobs = json.loads(Path(benchmark).read_text(encoding="utf-8-sig"))
    seen_audio = {job["sha"] for job in jobs}
    prompts = {normalized(s) for job in jobs for s in job["sentences"]}
    speakers = set()
    splits = {}
    for split in ("train", "test"):
        rows = []
        sources = list(directories)
        if split == "test":
            sources.extend(evaluation_only)
        for directory in sources:
            directory = Path(directory).resolve()
            for line in (directory / f"{split}.jsonl").read_text(encoding="utf-8-sig").splitlines():
                r = json.loads(line)
                path = (directory / r["audio_filepath"]).resolve()
                if not path.is_relative_to(directory):
                    raise ValueError(f"Clip outside its manifest directory: {path}")
                with wave.open(str(path)) as wav:
                    if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
                        raise ValueError(f"Expected 16 kHz mono PCM16: {path}")
                    pcm = wav.readframes(wav.getnframes())
                    if len(pcm) != 2 * wav.getnframes() or not 0 < len(pcm) <= RATE * 2 * 15:
                        raise ValueError(f"Truncated, empty or over 15 s: {path}")
                digest = hashlib.sha256(pcm).hexdigest()
                text = r["text"].strip()
                if not normalized(text) or not r["speaker"] or not r["label_source"]:
                    raise ValueError(f"Missing training metadata: {path}")
                if digest in seen_audio or normalized(text) in prompts or r["speaker"] in speakers:
                    raise ValueError(f"Overlapping audio, reference or speaker in {split}: {path}")
                seen_audio.add(digest)
                rows.append(Example(path, r["group"], r["speaker"], text, pcm))
        if not rows:
            raise ValueError(f"Empty {split} split")
        splits[split] = rows
        speakers.update(s.speaker for s in rows)
        prompts.update(normalized(s.text) for s in rows)
    return splits


def restarts(rows, markers, seed):
    """Only use hand-marked complete prefixes, never estimated cuts from the book."""
    lookup = {r.path: r for r in rows}
    rng = np.random.default_rng(seed)
    for marker in markers:
        marker = Path(marker)
        for mark in json.loads(marker.read_text(encoding="utf-8-sig")):
            row = lookup[(marker.parent / mark["audio_filepath"]).resolve()]
            prefix = mark["prefix"].strip()
            stop = 2 * round(mark["at_s"] * RATE)
            if (not normalized(prefix) or not normalized(row.text).startswith(normalized(prefix) + " ")
                    or not 0 < stop < len(row.pcm)):
                raise ValueError(f"Invalid restart marker for {row.path}")
            silence = bytes(2 * int(rng.uniform(.25, 1.25) * RATE))
            yield replace(row, text=prefix + " " + row.text,
                          pcm=row.pcm[:stop] + silence + row.pcm, kind="restart")


def noisy_room(row, others, rng, snr_db):
    """Add short reflections, a fan, competing speech and a brief nonmusical effect."""
    x = row.samples()
    candidates = [other for other in others if other.speaker != row.speaker]
    if not candidates:
        raise ValueError("Background speech needs a different speaker in the same split.")
    bg = candidates[int(rng.integers(len(candidates)))].samples()

    def rms(a):
        return max(1e-7, float(np.sqrt(np.mean(a ** 2))))

    t = np.arange(len(x)) / RATE
    voice = np.resize(bg, len(x))
    fan = np.convolve(rng.standard_normal(len(x)), np.ones(19) / 19, mode="same")
    fan += .13 * np.sin(2 * np.pi * rng.uniform(80, 175) * t)
    hit = rng.standard_normal(len(x)) * np.exp(-np.abs(t - rng.uniform(0, t[-1])) / .04)
    noise = fan / rms(fan) + .65 * voice / rms(voice) + .20 * hit / rms(hit)
    mixed = x + noise * (rms(x) / rms(noise)) * 10 ** (-snr_db / 20)
    for delay, gain in ((.022, .15), (.049, .085), (.087, .045)):
        shift = round(delay * RATE)
        mixed[shift:] += x[:-shift] * gain
    mixed /= max(1., np.max(np.abs(mixed)) / .98)
    return mixed.astype(np.float32)
