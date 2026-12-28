"""Local, offline LoRA pilot for the pod's cache-aware Nemotron checkpoint.

Run as python -m benchmarks.train_pod_asr in the pinned NeMo environment.
The original .nemo and the operator panel are never written to.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import random
import time

import numpy as np

from benchmarks.pod_training_data import noisy_room, read_splits, restarts

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "output/asr-pilot"
BASE = ROOT / "model-cache/nemotron-nemo/nemotron-speech-streaming-en-0.6b.nemo"


def errors(ref, hyp):
    from benchmarks.metrics import edit_alignment
    result, _ = edit_alignment(ref, hyp)
    return sum(result[k] for k in ("insertions", "deletions", "substitutions")), result["reference_words"]


def add_adapters(model, rank=8, layers=6):
    """Adapt only attention in the final encoder blocks. No decoder or BN updates."""
    import torch
    from torch.nn.utils import parametrize

    class LowRank(torch.nn.Module):
        def __init__(self, weight):
            super().__init__()
            self.left = torch.nn.Parameter(weight.new_zeros((weight.shape[0], rank)))
            self.right = torch.nn.Parameter(weight.new_empty((rank, weight.shape[1])))
            torch.nn.init.kaiming_uniform_(self.right, a=5 ** 0.5)

        def forward(self, w):
            return w + self.left @ self.right

    model.eval().requires_grad_(False)
    linear = {}
    for i in range(len(model.encoder.layers) - layers, len(model.encoder.layers)):
        for name in ("linear_q", "linear_v", "linear_out"):
            module = getattr(model.encoder.layers[i].self_attn, name)
            module.float()
            parametrize.register_parametrization(module, "weight", LowRank(module.weight))
            linear[f"{i}.{name}"] = module
    return linear


def save_adapters(modules, path):
    import torch
    params = {}
    for name, module in modules.items():
        adapter = module.parametrizations.weight[0]
        for side in ("left", "right"):
            params[f"{name}.{side}"] = getattr(adapter, side).detach().cpu()
    if not all(torch.isfinite(p).all() for p in params.values()):
        raise ValueError("Non-finite adapter")
    if not any(v.count_nonzero() for k, v in params.items() if k.endswith(".left")):
        raise ValueError("No adapter updates")
    torch.save(params, path)


def merge_checkpoint(model, path):
    """Load learned matrices into this process only, without changing the base file."""
    import torch
    from torch.nn.utils import parametrize
    tensors = torch.load(path, weights_only=True, map_location="cpu")
    modules = add_adapters(model)
    with torch.no_grad():
        for name, module in modules.items():
            adapter = module.parametrizations.weight[0]
            for side in ("left", "right"):
                value = tensors.pop(name + "." + side)
                dest = getattr(adapter, side)
                if value.shape != dest.shape or not torch.isfinite(value).all():
                    raise ValueError("Invalid adapter dimensions or values")
                dest.copy_(value)
            parametrize.remove_parametrizations(module, "weight", leave_parametrized=True)
    if tensors:
        raise ValueError("Unexpected adapter parameters")
    model.to(dtype=torch.bfloat16).eval().requires_grad_(False)


def transcribe(model, samples):
    """Use the same incremental decoder with no phrase hints, even for the first line."""
    from books_to_life.runtime.nemotron import NemotronSession
    session = NemotronSession(model, chunk_ms=160, phrases=())
    try:
        for i in range(0, len(samples), 1280):
            session.feed(samples[i:i+1280])
        return session.finish()
    finally:
        session.close()


def score(model, samples, path):
    totals = defaultdict(Counter)
    with path.open("x", encoding="utf8") as f:
        for n, (group, row, wave_data) in enumerate(samples, 1):
            text = transcribe(model, wave_data)
            changes, words = errors(row.text, text)
            f.write(json.dumps(dict(file=row.path.name, condition=group, text=row.text,
                                    predicted=text, errors=changes, words=words)) + "\n")
            totals[group].update(files=1, errors=changes, words=words)
            if n % 20 == 0:
                print("Scored", n, "of", len(samples), flush=True)
                f.flush()
    return {k: dict(c, wer=round(100*c["errors"]/c["words"], 3)) for k, c in totals.items()}


def loss_one(model, row, samples):
    import torch
    from torchaudio.functional import rnnt_loss
    device = model.device
    x = torch.tensor(samples, dtype=torch.float32, device=device).unsqueeze(0)
    n = torch.tensor([len(samples)], device=device, dtype=torch.long)
    y = torch.tensor([model.tokenizer.text_to_ids(row.text)], device=device, dtype=torch.long)
    m = torch.tensor([y.size(1)], device=device, dtype=torch.long)
    with torch.autocast(device_type="cuda", dtype=torch.bfloat16):
        enc, lengths = model(input_signal=x, input_signal_length=n)
        pred, _, _ = model.decoder(targets=y, target_length=m)
        logits = model.joint.joint(enc.transpose(1, 2), pred.transpose(1, 2))
    logits = logits[:, :int(lengths[0]), :y.size(1) + 1].float().contiguous()
    if logits.size(-1) != model.decoder.blank_idx + 1:
        raise ValueError("This pilot expects Nemotron's last-index blank.")
    return rnnt_loss(logits, y.int(), lengths.int(), m.int(), blank=model.decoder.blank_idx) / y.size(1)


def tune(model, rows, clean, args, temp):
    import torch
    from torch.nn.utils import parametrize
    modules = add_adapters(model)
    params = [p for p in model.parameters() if p.requires_grad]
    count = sum(p.numel() for p in params)
    if not (0 < count < 2_000_000):
        raise ValueError(f"Unexpected number of trainable parameters: {count}")
    print("Trainable weights", count, flush=True)
    rng = np.random.default_rng(args.seed)
    optimizer = torch.optim.AdamW(params, lr=args.lr, weight_decay=.01)
    losses = []
    conditions = Counter()
    for epoch in range(args.epochs):
        order = list(rng.permutation(len(rows)))
        values = []
        optimizer.zero_grad(set_to_none=True)
        for i in range(0, len(order), 4):
            indices = order[i:i+4]
            for ix in indices:
                row = rows[ix]
                noisy = rng.random() < .5
                x = noisy_room(row, clean, rng, rng.uniform(10, 24)) if noisy else row.samples()
                conditions[(row.kind if not noisy else "noisy_" + row.kind)] += 1
                loss = loss_one(model, row, x)
                if not loss.isfinite() or not loss.requires_grad:
                    raise ValueError("Training loss is non-finite or detached")
                (loss / len(indices)).backward()
                values.append(loss.item())
            norm = torch.nn.utils.clip_grad_norm_(params, 1., error_if_nonfinite=True)
            if not i and norm.item() == 0:
                raise ValueError("No gradient reached the LoRA weights")
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            if i % 40 == 0:
                print("Epoch", epoch + 1, "items", i+len(indices), "mean loss", round(float(np.mean(values)), 4), flush=True)
        losses.append(float(np.mean(values)))
    save_adapters(modules, temp)
    # Exercise the on-disk adapter reload against the original frozen weights.
    for module in modules.values():
        parametrize.remove_parametrizations(module, "weight", leave_parametrized=False)
    return dict(parameters=count, examples=conditions, mean_loss=losses)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--evaluation-only", type=Path, action="append", default=[],
                   help="Extra test.jsonl directory. Score as recorded, excluded from training and noise.")
    p.add_argument("--benchmark", type=Path, default=ROOT / "output/boost-4/jobs.json")
    p.add_argument("--model", type=Path, default=BASE)
    p.add_argument("--out", type=Path, required=True, help="New private run directory")
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--lr", type=float, default=0.0005)
    p.add_argument("--seed", type=int, default=5217)
    args = p.parse_args()
    if not (1 <= args.epochs <= 10 and 0 < args.lr <= .01):
        p.error("Expected 1-10 epochs and a learning rate in (0, .01].")
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        os.environ[name] = "1"
    os.environ["NEMO_TELEMETRY_ENABLED"] = "false"
    os.environ["WANDB_MODE"] = "disabled"
    sources = [args.data / "ocean", args.data / "sg"]
    data = read_splits(sources, args.benchmark, evaluation_only=args.evaluation_only)
    clean = data["train"]
    augmented = list(restarts(clean, [args.data / "ocean/restarts.json"], args.seed))
    # Keep the original noise seed, background speakers and restart markers fixed.
    test, held_out = [], []
    extra_dirs = [p.resolve() for p in args.evaluation_only]
    for row in data["test"]:
        extra = any(row.path.is_relative_to(p) for p in extra_dirs)
        (held_out if extra else test).append(row)
    test_rng = np.random.default_rng(args.seed + 1)
    samples = [(r.group, r, r.samples()) for r in test]
    samples += [(r.group + "_room", r, noisy_room(r, test, test_rng, 12)) for r in test]
    test_restarts = restarts(test, [args.data / "ocean/test_restarts.json"], args.seed + 2)
    samples += [("restart", r, r.samples()) for r in test_restarts]
    samples += [(r.group, r, r.samples()) for r in held_out]
    for part in ("train", "test"):
        print(part, len(data[part]), "examples,", len({r.speaker for r in data[part]}), "speakers", flush=True)
    args.out.mkdir(parents=True, exist_ok=False)
    import torch
    from books_to_life.runtime.nemotron import load_model
    torch.set_num_threads(2)
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    start = time.time()
    print("Restoring local Nemotron with 160 ms context", flush=True)
    model = load_model(args.model, chunk_ms=160, enable_hints=False)
    print("Restored and frozen", flush=True)
    # Fail fast on a backend or loss mismatch before scoring all of the clean controls.
    sample = clean[0]
    probe = loss_one(model, sample, sample.samples())
    print("Base loss", probe.item(), flush=True)
    if not probe.isfinite():
        raise ValueError("Invalid base loss")
    before = score(model, samples, args.out / "before.jsonl")
    print("Before", before, flush=True)
    path = args.out / "attention.pt"
    fit = tune(model, clean + augmented, clean, args, path)
    print("Trained", fit, flush=True)
    merge_checkpoint(model, path)
    after = score(model, samples, args.out / "after.jsonl")
    print("After", after, flush=True)
    report = dict(before=before, after=after, fit=fit, model=args.model.name,
                  seed=args.seed, lr=args.lr, epochs=args.epochs, chunks_ms=160,
                  hints=False, seconds=time.time()-start, peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20,
                  train={k: dict(files=len(rows), seconds=sum(len(r.pcm) for r in rows)/32000,
                                 speakers=len({r.speaker for r in rows}))
                         for k, rows in data.items()})
    report["adapter_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (args.out / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Peak allocated MiB", report["peak_allocated_mib"], flush=True)


if __name__ == "__main__":
    main()
