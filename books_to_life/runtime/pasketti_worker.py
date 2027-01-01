"""Offline Pasketti-Phonetic GPU process. No book or microphone access.

Each request is a little-endian uint32 byte count followed by a causal
window of mono 16 kHz PCM16. Only the resulting IPA and phone age leave
this process. The local model cache and CUDA environment live in WSL.
"""
import json
import os
from pathlib import Path
import struct
import sys


REVISION = "675dfe392a2af7050f1374eeab4458cb1f003b3e"


def main():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
    import numpy as np
    import torch
    from transformers import Wav2Vec2Processor, WavLMForCTC

    torch.set_num_threads(2)
    cache = Path.home() / ".cache" / "pod-pasketti" / "phonetic" / REVISION
    if not cache.is_dir():
        raise FileNotFoundError(f"Missing Pasketti-Phonetic model in {cache}")
    processor = Wav2Vec2Processor.from_pretrained(str(cache), local_files_only=True)
    if processor.tokenizer.pad_token_id != 0 or processor.tokenizer.word_delimiter_token_id != 1:
        raise ValueError("Unexpected Pasketti-Phonetic vocabulary")
    model = WavLMForCTC.from_pretrained(str(cache), local_files_only=True)
    model.to("cuda", dtype=torch.float32).eval()

    @torch.inference_mode()
    def infer(audio):
        inputs = processor([audio], sampling_rate=16000, padding=True, return_tensors="pt").to("cuda")
        scores = model(**inputs).logits[0].float().log_softmax(-1).cpu().numpy()
        if not np.isfinite(scores).all():
            raise ValueError("Non-finite Pasketti-Phonetic output")
        ids = scores.argmax(-1)
        ipa = processor.batch_decode(ids[None, :])[0].strip()
        changes = np.flatnonzero(np.diff(ids, prepend=-1, append=-1))
        last = 0
        for left, right in zip(changes, changes[1:]):
            if ids[left] > 1:
                last = left + int(np.argmax(scores[left:right, ids[left]]))
        return ipa, int(len(ids) - last)

    infer(np.zeros(128000, dtype=np.float32))
    print("PASKETTI READY", flush=True)
    stream = sys.stdin.buffer
    while header := stream.read(4):
        size, = struct.unpack("<I", header)
        if not 800 <= size <= 256000 or size % 2:
            raise ValueError("Invalid Pasketti PCM16 length")
        pcm = stream.read(size)
        if len(pcm) != size:
            raise EOFError("Truncated Pasketti input")
        answer = infer(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.)
        print("PASKETTI " + json.dumps(answer), flush=True)


if __name__ == "__main__":
    main()
