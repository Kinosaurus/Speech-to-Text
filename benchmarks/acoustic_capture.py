"""Capture cue-independent CTC frames at streaming pauses for offline replays.

Run from the checkout, with local PyTorch weights and the private job list.
This step has no use for the sentence, ASR output, age or timing annotations.
Equal-length batches reuse the GPU without audio padding or future context.
"""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import time

import numpy as np

from benchmarks.capture_pod_dual import RATE, PACKET, pcm_bytes

FRAME = RATE // 50
CONTEXT = RATE * 8
WEIGHTS = 'wav2vec2_fairseq_base_ls960_asr_ls960.pth'


def pauses(pcm):
    """Yield sample counts after 200 ms of quiet, once per speech burst.

    At 80 ms packet boundaries only complete 20 ms frames up to that point
    are examined. There is no end-of-file event or final forced decision.
    """
    samples = np.frombuffer(pcm, dtype='<i2')
    full = len(samples) // PACKET * PACKET
    if not full:
        return
    frames = samples[:full].astype(np.float32).reshape(-1, FRAME) / 32768
    db = 10 * np.log10(np.mean(frames ** 2, axis=1) + 1e-11)
    last = 0
    for end in range(40, len(db) + 1, PACKET // FRAME):
        window = db[max(0, end - CONTEXT // FRAME):end]
        low, high = np.percentile(window, [10, 95])
        floor = max(-55., high - 27., min(low + 9., high - 14.))
        active = np.flatnonzero(window >= floor)
        if len(active) < 18:
            continue
        tail = len(window) - 1 - active[-1]
        when = end - tail
        if (10 <= tail < 14 and when - last >= 6
                and active[-1] - active[-6] <= 18):
            last = when
            yield end * FRAME


def collect(root, jobs, *, plan=None):
    if plan is not None and len(plan) != len(jobs):
        raise ValueError('Wrong number of planned acoustic windows')
    groups = defaultdict(list)
    for i, job in enumerate(jobs):
        pcm = pcm_bytes(root, job) + bytes(round(job['pad'] * RATE) * 2)
        ticks = pauses(pcm)
        if plan is not None:
            if plan[i]['sha'] != job['sha']:
                raise ValueError('Wrong audio for speech pause schedule')
            ticks = plan[i]['new']
        previous = 0
        for at in ticks:
            if at <= previous or at % PACKET or at * 2 > len(pcm):
                raise ValueError('Invalid capture time')
            previous = at
            size = min(at, CONTEXT)
            groups[size].append((i, at, memoryview(pcm)[2 * (at-size):2 * at]))
    return groups


def capture(root, directory, device, *, plan=None):
    import torch
    import torchaudio

    torch.set_num_threads(2)
    jobs = json.loads((directory / 'jobs.json').read_text(encoding='utf-8-sig'))
    weights = directory / WEIGHTS
    if not weights.is_file():
        raise FileNotFoundError(weights)
    bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
    model = bundle.get_model(dl_kwargs={'model_dir': str(directory), 'weights_only': True})
    model = model.to(device).eval()
    if bundle.sample_rate != RATE:
        raise ValueError('Unexpected model sample rate')
    labels = [s.lower() for s in bundle.get_labels()]
    print('Loaded', device, torch.__version__, torchaudio.__version__, flush=True)
    start = time.perf_counter()
    groups = collect(root, jobs, plan=plan)
    total = sum(map(len, groups.values()))
    print('Pause windows', total, 'across', len(jobs), 'sessions', flush=True)
    outputs = []
    index = [[] for _ in jobs]
    pos = 0
    with torch.inference_mode():
        for size, group in sorted(groups.items()):
            batch_size = min(32, max(1, RATE * 96 // size))
            for offset in range(0, len(group), batch_size):
                batch = group[offset:offset + batch_size]
                data = np.stack([np.frombuffer(p, dtype='<i2') for _, _, p in batch])
                audio = torch.from_numpy(data).to(device, dtype=torch.float32) / 32768.
                # Normalize only the past window. Each window has its own gain.
                audio = torch.nn.functional.layer_norm(audio, (size,), eps=1e-7)
                with torch.autocast('cuda', enabled=device == 'cuda', dtype=torch.float16):
                    logits, _ = model(audio)
                values = logits.float().log_softmax(-1).cpu().numpy()
                if not np.isfinite(values).all():
                    raise ValueError('Nonfinite acoustic scores')
                for (i, at, _), scores in zip(batch, values):
                    index[i].append([at, pos, len(scores)])
                    pos += len(scores)
                    outputs.append(scores.astype(np.float16))
                if len(outputs) % 500 < len(batch):
                    print(len(outputs), '/', total, 'elapsed', round(time.perf_counter()-start, 1), flush=True)
    meta = dict(model=WEIGHTS, sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),
                labels=labels, rate=RATE, job_keys=[[j['sha'], j['pad']] for j in jobs],
                events=[sorted(events) for events in index])
    data = np.concatenate(outputs) if outputs else np.empty((0, len(labels)), np.float16)
    np.save(directory / 'ctc.npy', data)
    (directory / 'ctc.json').write_text(json.dumps(meta), encoding='utf-8')
    print('Done', total, 'windows,', sum(bool(i) for i in index), 'sessions with pauses',
          round(time.perf_counter() - start, 1), 's', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', choices=['cuda', 'cpu'], default='cuda')
    parser.add_argument('--directory', type=Path, default=Path('output/acoustic-eval'))
    parser.add_argument('--plan', type=Path, help='Capture only additional speech-pause windows')
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding='utf8')) if args.plan else None
    capture(Path.cwd(), args.directory.resolve(), args.device, plan=plan)
