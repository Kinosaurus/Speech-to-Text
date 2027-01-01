"""Compare streaming cue decisions on the previously captured room mixes.

Only the replay scheduler sees the end of the available stream. The tracker
receives a cue and successive text updates/clock ticks. The scoring labels
and baseline decisions are used after those decisions, never as evidence.
"""

import argparse
from collections import Counter
import csv
from decimal import Decimal
from itertools import groupby
import json
import math
from pathlib import Path

from benchmarks.keen_tracker_report import render_report
from books_to_life.matching.keen_tracker import KeenTracker, RATE


ROOT = Path(__file__).resolve().parents[1]
ARMS = ("ABC", "Keen", "Guard")
LEVELS = ("25", "15", "5")


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _sample(seconds):
    count = Decimal(str(seconds)) * RATE
    _require(count >= 0 and count == int(count), "Expected a 16 kHz sample boundary")
    return int(count)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write(path, rows):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(path)


def replay(cue, keen_events, total_samples, *, standby_events=None):
    """Deliver snapshots or scheduled wakeups in causal order, stopping at first play.

    The optional standby can only corroborate a Keen candidate. At identical
    sample positions use the last revision from each recognizer before a timer.
    """
    tracker = KeenTracker(cue, require_standby=standby_events is not None)
    changes = []
    for stream, events in (("keen", keen_events), ("standby", standby_events or ())):
        previous = -1
        for tick, text in events:
            _require(type(tick) is int and 0 <= tick <= total_samples and tick >= previous
                     and isinstance(text, str), f"Invalid {stream} event")
            changes.append((tick, stream, text))
            previous = tick

    changes.sort(key=lambda change: change[0])
    for tick, group in groupby(changes, key=lambda change: change[0]):
        due = tracker.due_sample
        if due is not None and due < tick:
            play = tracker.observe(due)
            if play:
                return play
        play = tracker.observe(tick, **{stream: text for _, stream, text in group})
        if play:
            return play
    due = tracker.due_sample
    if due is not None and due <= total_samples:
        return tracker.observe(due)
    return None


def classify(group, finish, last_onset, at):
    """Use the same first-play convention as the frozen A+B+C replay."""
    if group == "stress":
        return ("false" if at != "" else "silent"), ""
    if not finish:
        return ("untimed-play" if at != "" else "untimed-silent"), ""
    if at == "":
        return "miss", ""
    delay = Decimal(str(at)) - Decimal(str(finish))
    if delay < 0:
        label = "early" if Decimal(str(at)) < Decimal(str(last_onset)) else "overlap"
    else:
        label = "ok" if delay <= 2 else "miss-late"
    return label, float(delay * 1000)


def _add(row, arm, at):
    row[arm + "_s"] = at
    row[arm], row[arm + "_ms"] = classify(
        row["group"], row["finish"], row["last_onset"], at)


def _index(path):
    entries = _table(path)
    by_key = {(row["snr"], int(row["i"])): row for row in entries}
    _require(len(entries) == len(by_key) == 4239, f"Missing or duplicate rows in {path}")
    return by_key


def _inputs(folder):
    prior = _index(folder / "keen-room-2s/trials.csv")
    baseline = _index(folder / "pause-confirmation/trials.csv")
    for snr in LEVELS:
        room = folder / "room-eval"
        if snr != "15":
            room /= f"snr{snr}"
        jobs = _read(room / "jobs.json")
        gpu = _read(room / "gpu_jobs.json")
        _require(len(jobs) == len(gpu) == 1413, "Wrong room manifest size")
        for i, (job, source) in enumerate(zip(jobs, gpu)):
            key = f"{int(snr):02d}-{i:04d}"
            r, old = baseline[snr, i], prior[snr, i]
            cap = _read(folder / "keen-room-2s/paired" / f"{key}.json")
            nemo = _read(room / "streams" / f"{i:04d}.json")
            _require(cap["key"] == key and cap["rate"] == RATE
                     and cap["sha"] == job["sha"] == source["sha"] == nemo["sha"] == old["audio_sha256"]
                     and cap["cue"] == job["reference"] == r["reference"]
                     and cap["seconds"] == source["seconds"] and not source["pad"]
                     and old["check"] == cap["control"] and cap["listenOK"]
                     and not cap["unexpectedFinal"] and not cap["truncated"]
                     and cap["sameness"] == 1 and cap["alignment"] >= .999
                     and r["id"] == job["id"] == source["id"] == nemo["id"],
                     f"Capture mismatch on {key}")
            _require(all(old[k] == r[k] for k in ("id", "reference", "group", "reader",
                         "finish", "last_onset", "ABC", "ABC_s", "age", "path", "kind"))
                     and job["set"] == r["group"] and job["reader"] == r["reader"]
                     and job["first_end_s"] == (float(r["finish"]) if r["finish"] else None)
                     and job["first_last_word_onset_s"] ==
                     (float(r["last_onset"]) if r["last_onset"] else None),
                     f"Label or baseline mismatch on {key}")
            ke = [(tick, text) for tick, text, _ in cap["events"]]
            ne = []
            for t, full, short, final in nemo["history"]:
                _require(not final, f"Unexpected final transcript on {key}")
                ne.append((_sample(t), full))
            yield r, old, ke, ne, _sample(cap["seconds"])


def evaluate(folder):
    rows = []
    for src, old, ke, ne, length in _inputs(folder):
        cue = src["reference"]
        primary = replay(cue, ke, length)
        guard = replay(cue, ke, length, standby_events=ne)
        row = {k: src[k] for k in ("snr", "i", "id", "source", "group", "kind",
                                    "age", "reader", "reference", "finish", "last_onset")}
        row["audio_sha256"] = old["audio_sha256"]
        row["seconds"] = length / RATE
        row["partials"] = len(ke)
        for name, result in (("Keen", primary), ("Guard", guard)):
            _add(row, name, result.sample / RATE if result else "")
            row[name + "_candidate_s"] = result.candidate_sample / RATE if result else ""
            row[name + "_match"] = result.match if result else ""
        _require(guard is None or primary and guard.sample >= primary.sample,
                 "Standby must never originate or accelerate a play")
        for name, source, key in (("ABC", src, "ABC"), ("PreviousKeen", old, "Keen")):
            at = source[key + "_s"]
            _require(not at or _sample(at) <= length, "Decision outside capture")
            _add(row, name, at)
            _require(row[name] == source[key], "Saved result disagrees with scoring protocol")
        rows.append(row)
    _require(len({(r["snr"], r["id"]) for r in rows}) == 4239, "Expected 4,239 pairs")
    return rows


def percentile(values, q=.5):
    if not values:
        return ""
    data = sorted(values)
    h = (len(data) - 1) * q
    low = math.floor(h)
    return round(data[low] + (data[math.ceil(h)] - data[low]) * (h - low), 3)


def metrics(rows, arm):
    c = Counter(r[arm] for r in rows)
    n = sum(bool(r["finish"]) for r in rows)
    delays = [r[arm + "_ms"] for r in rows if r[arm] == "ok"]
    common = [r for r in rows if r["ABC"] == r[arm] == "ok"]
    premature = c["early"] + c["overlap"]
    misses = c["miss"] + c["miss-late"]
    controls = c["false"] + c["silent"]
    untimed = c["untimed-play"] + c["untimed-silent"]
    _require(n == len(delays) + premature + misses and len(rows) == n + controls + untimed,
             "Inconsistent timing or control counts")
    return dict(arm=arm, trials=len(rows), timed=n, hits=len(delays),
                hit_pct=round(100 * len(delays) / n, 2) if n else "",
                misses=misses, late=c["miss-late"], no_play=c["miss"],
                premature=premature, before_last=c["early"], during_last=c["overlap"],
                controls=controls, false=c["false"], untimed=untimed,
                untimed_plays=c["untimed-play"], median_ms=percentile(delays),
                p95_ms=percentile(delays, .95), common_hits=len(common),
                common_median_ms=percentile([r[arm + "_ms"] for r in common]),
                baseline_common_median_ms=percentile([r["ABC_ms"] for r in common]),
                paired_delta_ms=percentile([r[arm + "_ms"] - r["ABC_ms"] for r in common]))


def summarize(rows, arms=ARMS, *, splits=()):
    out = []
    for level in ("all", *LEVELS):
        v = [r for r in rows if level == "all" or r["snr"] == level]
        k = 3 if level == "all" else 1
        _require(Counter(r["group"] for r in v) == dict(main=963*k, extra=240*k, stress=210*k)
                 and sum(bool(r["finish"]) for r in v) == 1174*k, "Incomplete mix coverage")
        groups = {"all": v}
        for split in splits:
            groups[split] = [r for r in v if r["split"] == split]
        for group in ("main", "extra", "stress"):
            groups[group] = [r for r in v if r["group"] == group]
        for reader in ("child", "adult"):
            groups[reader] = [r for r in v if r["reader"] == reader and r["finish"]]
        groups["child 3-7"] = [r for r in groups["child"] if 3 <= int(r["age"]) <= 7]
        for age in range(5, 11):
            groups[f"age {age}"] = [r for r in groups["child"] if int(r["age"]) == age]
        for kind in sorted({r["kind"] for r in groups["stress"]}):
            groups["control " + kind] = [r for r in groups["stress"] if r["kind"] == kind]
        for group, subset in groups.items():
            out.extend(dict(snr=level, group=group, **metrics(subset, a)) for a in arms)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "output")
    parser.add_argument("--out", type=Path, default=ROOT / "output/keen-dedicated")
    args = parser.parse_args()
    rows = evaluate(args.data)
    summary = summarize(rows)
    args.out.mkdir(parents=True, exist_ok=True)
    _write(args.out / "trials.csv", rows)
    _write(args.out / "summary.csv", summary)
    render_report(args.out, summary, rows)
    for r in summary[:len(ARMS)]:
        print(r, flush=True)


if __name__ == "__main__":
    main()
