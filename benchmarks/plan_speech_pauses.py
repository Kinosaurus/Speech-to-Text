"""Build and validate prefix-only schedules for the speech-aware replay."""
import argparse
from pathlib import Path
import json
import numpy as np

from benchmarks.capture_pod_dual import PACKET, pcm_bytes
from benchmarks.speech_pauses import SpeechClock, SpeechStream, hybrid_pauses, scheduled
from benchmarks.replay_lenient import load


def plan(root, source, out):
    inputs = load(source / 'gpu_jobs.json')
    acoustic = load(source / 'ctc.json')
    if (acoustic['job_keys'] != [[job['sha'], 0.] for job in inputs]
            or len(inputs) != len(acoustic['events'])):
        raise ValueError('Unpaired energy capture')
    out.mkdir(exist_ok=True, parents=True)
    entries = []
    for i, (job, events) in enumerate(zip(inputs, acoustic['events'])):
        pcm = pcm_bytes(root, job)
        scores = SpeechStream().feed(pcm)
        speech = list(scheduled(scores, len(pcm) // 2))
        energy = [e[0] for e in events]
        hybrid = list(hybrid_pauses(energy, speech))
        # Compare the fast encoder batching with packet-by-packet inference.
        if i % 100 == 0 or i == len(inputs) - 1:
            clock, stream = SpeechClock(), SpeechStream()
            serial = []
            for end in range(PACKET, len(pcm) // 2 + 1, PACKET):
                if clock.tick(end, stream.feed(pcm[(end-PACKET)*2:end*2])):
                    serial.append(end)
            if serial != speech:
                raise ValueError(f'Packet-vs-batch mismatch for {job["id"]}')
        entries.append(dict(id=job['id'], sha=job['sha'], speech=speech, hybrid=hybrid,
                            new=sorted(set(speech) - set(energy))))
    for key in ('speech', 'hybrid', 'new'):
        print(key, 'clips', sum(bool(e[key]) for e in entries),
              'windows', sum(len(e[key]) for e in entries), flush=True)
    temp = out / 'plan.part'
    temp.write_text(json.dumps(entries), encoding='utf8')
    temp.replace(out / 'plan.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    plan(Path.cwd(), args.source, args.out)
