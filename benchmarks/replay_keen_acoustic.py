"""Compare the dedicated tracker and its optional final-word checks offline."""

import argparse
from collections import Counter
import hashlib
from itertools import groupby
from pathlib import Path

from benchmarks.capture_pod_dual import pcm_bytes
from benchmarks.keen_acoustic_report import render_report
from benchmarks.replay_keen_tracker import (
    ROOT, RATE, _add, _index, _inputs, _read, _require, _sample, _write, replay, summarize,
)
from books_to_life.matching.keen_acoustic import AcousticKeenTracker, HISTORY, PhoneWindow


ARMS = ("Keen", "Cutoff", "Balanced", "Strict", "ABC")
SPLITS = ("development", "check")
LAGS = (0, 160, 320)


def split(source):
    bucket = int(hashlib.sha256(source.encode()).hexdigest(), 16) % 4
    return "development" if bucket == 0 else "check"


def replay_audio(cue, keen, pcm, pauses, *, strict=False, lag_ms=0, probability_veto=None):
    """Deliver only the PCM prefix at each event. No end-of-input callback."""
    _require(lag_ms >= 0 and len(pcm) % 2 == 0, "Invalid lag or PCM length")
    audio = memoryview(pcm)
    length = len(audio) // 2
    tracker = AcousticKeenTracker(cue, strict=strict, probability_veto=probability_veto)
    texts = dict(keen)  # last change at a tick wins
    deliveries = {p.sample + lag_ms * RATE // 1000: p for p in pauses}

    def observe(t):
        tail = audio[2 * max(0, t - HISTORY):2 * t]
        return tracker.observe(t, pcm=tail, keen=texts.get(t), pause=deliveries.get(t))

    play = None
    for tick in sorted(texts.keys() | deliveries.keys()):
        if tick > length:
            break
        due = tracker.due_sample
        if due is not None and due < tick:
            play = observe(due)
            if play:
                break
        play = observe(tick)
        if play:
            break
    due = tracker.due_sample
    if not play and due is not None and due <= length:
        play = observe(due)
    return play, tracker.reason, tracker.evidence


def evaluate(folder):
    frozen = _index(folder / "keen-dedicated/trials.csv")
    rows = []
    windows = 0
    for snr, entries in groupby(_inputs(folder), key=lambda item: item[0]["snr"]):
        room = folder / "room-eval"
        plan = _read(room / "vad" / snr / "plan.json")
        jobs = _read((room if snr == "15" else room / f"snr{snr}") / "gpu_jobs.json")
        phones = _read(folder / "pasketti-ab" / f"phones{snr}.json")
        _require(len(phones) == len(plan) == len(jobs) == 1413, "Missing acoustic records")
        for src, old, keen, _, length in entries:
            i = int(src["i"])
            base = frozen[snr, i]
            job, ph = jobs[i], phones[str(i)]
            _require(job["sha"] == old["audio_sha256"] == base["audio_sha256"]
                     == plan[i]["sha"] == ph["sha"] and job["id"] == plan[i]["id"]
                     and [e[0] for e in ph["events"]] == plan[i]["speech"],
                     f"Acoustic capture mismatch on {snr}/{i}")
            pcm = pcm_bytes(folder.parent, job)
            pauses = [PhoneWindow(t, ipa, age) for t, ipa, age, _, _ in ph["events"]]
            _require(len(pcm) == 2 * length and all(0 < p.sample <= length for p in pauses)
                     and len(set(plan[i]["speech"])) == len(pauses), "Invalid audio timing")
            windows += len(pauses)
            cue = src["reference"]
            primary = replay(cue, keen, length)
            # Run the waveform check independently, with no phonetic model
            # or extra wakeups, to measure the cost of each added check.
            outputs = {"Cutoff": replay_audio(cue, keen, pcm, [])}
            for lag in LAGS:
                for arm in ("Balanced", "Strict"):
                    play, reason, evidence = replay_audio(
                        cue, keen, pcm, pauses, strict=arm == "Strict", lag_ms=lag)
                    outputs[arm if not lag else f"{arm}_{lag}"] = play, reason, evidence

            # Scoring labels and the stored ABC decisions never enter the trackers.
            row = {k: src[k] for k in ("snr", "i", "id", "source", "group", "kind", "age",
                                      "reader", "reference", "finish", "last_onset")}
            _require(all(row[k] == base[k] for k in row), "Frozen label mismatch")
            row.update(audio_sha256=job["sha"], split=split(row["source"]), windows=len(pauses))
            _add(row, "Keen", primary.sample / RATE if primary else "")
            _add(row, "ABC", src["ABC_s"])
            for arm in ("Keen", "ABC"):
                at = row[arm + "_s"]
                _require(row[arm] == base[arm] and str(at) == base[arm + "_s"]
                         and (at == "" or _sample(at) <= length), "Baseline replay changed")
            for arm, (play, reason, evidence) in outputs.items():
                _require(not play or primary and primary.sample <= play.sample <= length,
                         "Acoustic verification cannot originate or accelerate a play")
                _add(row, arm, play.sample / RATE if play else "")
                row[arm + "_reason"] = reason
                row[arm + "_evidence"] = evidence
            rows.append(row)
        print(f"{snr} dB complete, {len(rows):,} mixes verified", flush=True)
    _require(len({(r["snr"], r["id"]) for r in rows}) == 4239 and windows == 8212
             and Counter(r["split"] for r in rows) == dict(development=966, check=3273),
             "Incomplete replay")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "output")
    parser.add_argument("--out", type=Path, default=ROOT / "output/keen-acoustic")
    args = parser.parse_args()
    rows = evaluate(args.data)
    arms = (*ARMS, *(f"{a}_{ms}" for ms in LAGS[1:] for a in ("Balanced", "Strict")))
    summary = summarize(rows, arms, splits=SPLITS)
    args.out.mkdir(parents=True, exist_ok=True)
    _write(args.out / "trials.csv", rows)
    _write(args.out / "summary.csv", summary)
    render_report(args.out, summary, rows)
    for r in summary[:len(arms)]:
        print(*(r[k] for k in ("arm", "hits", "premature", "false", "median_ms", "p95_ms")))


if __name__ == "__main__":
    main()
