"""Local Pasketti inference for candidate-aligned audio only. Run with WSL."""

from hashlib import sha256
import json
import os
from pathlib import Path
import time
import wave

import numpy as np


REVISION = "675dfe392a2af7050f1374eeab4458cb1f003b3e"
ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "output/keen-sea"


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from transformers import Wav2Vec2Processor, WavLMForCTC

    where = Path.home() / ".cache/pod-pasketti/phonetic" / REVISION
    processor = Wav2Vec2Processor.from_pretrained(str(where), local_files_only=True)
    model = WavLMForCTC.from_pretrained(str(where), local_files_only=True).to(
        "cuda", dtype=torch.float32).eval()
    vocab = json.loads((where / "vocab.json").read_text())
    assert vocab == json.loads((ROOT / "output/pasketti-ab/vocab.json").read_text())
    assert processor.tokenizer.pad_token_id == 0 and processor.tokenizer.word_delimiter_token_id == 1

    @torch.inference_mode()
    def infer(pcm):
        x = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.
        inputs = processor([x], sampling_rate=16000, return_tensors="pt").to("cuda")
        return model(**inputs).logits[0].float().log_softmax(-1).cpu().numpy()

    for _ in range(3):
        infer(bytes(96000))
    jobs = json.loads((WORK / "windows.json").read_text())
    times = []
    for job in jobs:
        path = (ROOT / job["path"]).resolve()
        assert path.is_relative_to(WORK / "wav")
        out = WORK / "frames" / (job["hash"] + ".npz")
        if out.exists():
            continue
        with wave.open(str(path), "rb") as f:
            assert f.getparams()[:3] == (1, 2, 16000)
            f.setpos(job["start"])
            pcm = f.readframes(job["end"] - job["start"])
        assert sha256(pcm).hexdigest() == job["hash"]
        start = time.perf_counter()
        scores = infer(pcm)
        ms = (time.perf_counter() - start) * 1000.
        assert np.isfinite(scores).all() and scores.shape[1] == len(vocab)
        times.append(ms)
        tmp = out.with_suffix(".tmp")
        with tmp.open("wb") as f:
            np.savez(f, logp=scores, ms=ms, revision=REVISION, sha=job["hash"])
        tmp.replace(out)
    print("Candidate windows", len(jobs), "new", len(times), "GPU warm median/p95 ms",
          np.round(np.percentile(times, [50, 95]), 2) if times else "cached", flush=True)


if __name__ == "__main__":
    main()
