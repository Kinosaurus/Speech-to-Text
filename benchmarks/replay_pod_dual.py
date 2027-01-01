"""Reproduce the dual-confirmation comparison from two synchronized ASR captures.

Run python -m benchmarks.replay_pod_dual --root PATH from the checkout.
PATH contains output/dual-219 and output/boost-4. This replay needs neither
audio nor a GPU. It checks each live trigger against the reviewed CSV before
using any of its early flags. Recovery can reuse a review only at the exact
same time on the same sentence. Times refer to available audio, excluding compute.
"""
import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import re

from benchmarks.pod_asr_hints import corroborated_hits


REVIEWED_MODES = ("stock", "agree", "ending")
MODES = (*REVIEWED_MODES, "improved")
COLLECTIONS = {
    ("mps", "print"): "MPS", ("ocsc", "print"): "OCSC",
    ("ocsc", "derived"): "Transcript-derived", ("ocsc", "provisional"): "Provisional",
    ("original", "print"): "Original", ("original", "provisional"): "Provisional",
    ("sea", "sea"): "SEA",
}


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _seconds(value, duration):
    return type(value) in (int, float) and 0 <= value <= duration


def _stream(folder, job, run, boost):
    data = _read(folder / "streams" / (job["id"] + ".json"))
    expected = dict(run=run, id=job["id"], sha=job["sha"], seconds=job["seconds"],
                    chunk_ms=160, packet_ms=80, batch=1)
    if any(data[field] != value for field, value in expected.items()):
        raise ValueError(f"{run} capture does not match the manifest or streaming settings")
    stream = data[str(boost)]
    if stream["boost"] != boost or not stream["events"]:
        raise ValueError(f"Wrong boost or empty capture for {run}")
    duration = job["seconds"]
    updates = set()
    previous = -1
    for i, (time, text, final) in enumerate(stream["events"]):
        # The final flush may share the very last packet's timestamp.
        last = i == len(stream["events"]) - 1
        if (not _seconds(time, duration) or not isinstance(text, str)
                or final is not last or (last and time != duration)
                or (not last and time <= previous)):
            raise ValueError(f"Invalid transcript sequence for {run}")
        updates.add((time, final))
        previous = time
    previous, last_index = -1, 0
    for index, time, final in stream["fired"]:
        if (type(index) is not int or not last_index < index <= len(job["sentences"])
                or type(final) is not bool or (time, final) not in updates
                or (time <= previous and not final)):
            raise ValueError(f"Invalid checkpoint sequence for {run}")
        previous, last_index = time, index
    return stream


def _hits(job, dual, baseline):
    full = _stream(baseline, job, "midpair", 1.3)
    short = _stream(dual, job, "short-v1", 1.0)
    if full["steps"] != short["steps"] or full["steps"] < 1:
        raise ValueError("Encoder step counts disagree")
    return compare_hits(job["sentences"], full, short)


def compare_hits(sentences, full, short):
    """Run the same decision policies on archived and freshly decoded streams."""
    hits = {"stock": {n: (t, "full") for n, t, final in full["fired"] if not final}}
    for mode in ("agree", "ending", "improved"):
        events = corroborated_hits(full, short, sentences, require_ending=mode != "agree",
                                   recover=mode == "improved")
        hits[mode] = {index: (time, via) for index, time, via in events}
    return hits


def _check_line(row, line, job, hits):
    if row["reference"] != job["sentences"][line - 1]:
        raise ValueError(f"Reference changed on line {line}")
    times = {}
    for mode in REVIEWED_MODES:
        actual = hits[mode].get(line, (None, ""))
        value = row[mode + "_s"]
        reviewed = float(value) if value else None
        if actual != (reviewed, row[mode + "_via"]):
            raise ValueError(f"{mode} trigger changed on line {line}. Review timing before scoring.")
        flag = row[mode + "_flag"]
        if flag not in ("", "early", "review", "unread", "omitted ending") or (flag and not value):
            raise ValueError(f"Invalid {mode} flag on line {line}")
        times[mode] = None if reviewed is None else round(actual[0] * 1000)
    if row["review_end"]:
        end = float(row["review_end"])
        if not _seconds(end, job["seconds"]):
            raise ValueError(f"Invalid reviewed ending on line {line}")
        times["end"] = round(1000 * end)
    result = dict(row, **times)
    t, source = hits["improved"].get(line, (None, ""))
    value = None if t is None else round(t * 1000)
    flag = ""
    if t is not None:
        # Labels belong to a particular recording, line and audio instant.
        # Never infer timing quality from a close or later hit.
        flags = {row[m + "_flag"] for m in REVIEWED_MODES
                 if row[m + "_s"] and float(row[m + "_s"]) == t}
        flag = flags.pop() if len(flags) == 1 else "unreviewed"
    result.update(improved=value, improved_s=t if t is not None else "",
                  improved_via=source, improved_flag=flag,
                  improved_end_ms=value - times["end"] if value is not None and "end" in times else "",
                  improved_shift_ms=value - times["stock"]
                  if value is not None and times["stock"] is not None else "")
    return result


def _distribution(samples):
    if not samples:
        return None
    samples.sort()

    def quantile(fraction):
        index = (len(samples) - 1) * fraction
        weight = index - int(index)
        return round((1 - weight) * samples[int(index)] + weight * samples[math.ceil(index)], 1)

    return dict(n=len(samples), median=quantile(.5), p95=quantile(.95),
                earlier=sum(x < 0 for x in samples), same=samples.count(0),
                later=sum(x > 0 for x in samples))


def _summary(rows):
    result = dict(recordings=len({r["recording"] for r in rows}), n=len(rows))
    timed = [r for r in rows if "end" in r and all(r[m] is not None for m in MODES)]
    for mode in MODES:
        live = [r for r in rows if r[mode] is not None]
        early = sum(r[mode + "_flag"] == "early" for r in live)
        stats = dict(live=len(live), miss=len(rows) - len(live), early=early,
                     review=sum(r[mode + "_flag"] == "review" for r in live),
                     common_end=_distribution([r[mode] - r["end"] for r in timed]))
        if mode == "improved":
            stats["unreviewed"] = sum(r["improved_flag"] == "unreviewed" for r in live)
            stats["changed"] = sum(r["improved"] != r["ending"] for r in rows)
            for source in ("single", "phonetic"):
                stats[source] = sum(r["improved_via"] == source for r in live)
        if mode != "stock":
            shifts = [r[mode] - r["stock"] for r in live if r["stock"] is not None]
            stats["shift"] = _distribution(shifts)
        result[mode] = stats
    return result


def replay(root, *, rows_out=None):
    dual = Path(root) / "output" / "dual-219"
    baseline = dual.parent / "boost-4"
    jobs = _read(dual / "jobs.json")
    if not jobs:
        raise ValueError("Empty manifest")
    indexed = {}
    with (dual / "checkpoints.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            key = row["recording"], int(row["line"])
            if key in indexed:
                raise ValueError("Duplicate checkpoint in review table")
            indexed[key] = row

    groups = defaultdict(list)
    seen = set()
    for number, job in enumerate(jobs, 1):
        name = job["id"]
        if (not re.fullmatch(r"[\w-]+", name) or name in seen or not job["sentences"]
                or not re.fullmatch(r"[0-9a-f]{64}", job["sha"])
                or not math.isfinite(job["seconds"]) or job["seconds"] <= 0):
            raise ValueError(f"Invalid or duplicate manifest entry {number}")
        seen.add(name)
        try:
            hits = _hits(job, dual, baseline)
            rows = [_check_line(indexed.pop((name, i)), i, job, hits)
                    for i in range(1, len(job["sentences"]) + 1)]
        except KeyError as exc:
            raise ValueError(f"Missing checkpoint or capture field in recording {number}") from exc
        except ValueError as exc:
            raise ValueError(f"Recording {number}. {exc}") from exc
        collection = rows[0]["collection"]
        development = rows[0]["development"]
        if (development not in ("True", "False")
                or collection != COLLECTIONS.get((job["group"], job["kind"]))
                or any((r["collection"], r["development"]) != (collection, development) for r in rows)):
            raise ValueError(f"Inconsistent group labels in recording {number}")
        groups["All"].extend(rows)
        groups["Development" if development == "True" else "Other"].extend(rows)
        groups[collection].extend(rows)
        if collection == "SEA":
            groups[name].extend(rows)
    if indexed:
        raise ValueError("Extra reviewed checkpoints outside the manifest")
    if "Other" in groups:
        count = len({row["recording"] for row in groups["Other"]})
        groups[f"Other {count}"] = groups.pop("Other")
    if rows_out is not None:
        rows_out.extend(groups["All"])
    return {group: _summary(rows) for group, rows in groups.items()}


def _print(summary):
    print("Verified live times and trigger sources against the saved review.")
    print("Each column shows live hits / previously flagged early triggers.")
    print(f"{'Set':<20}{'Files':>6}{'Lines':>7}{'Stock 1.3':>13}{'Dual':>13}{'Dual+ending':>13}{'Ending+A+B':>13}")
    for group, stats in summary.items():
        cells = [f"{stats[m]['live']} / {stats[m]['early']}" for m in MODES]
        print(f"{group:<20}{stats['recordings']:>6}{stats['n']:>7}" + "".join(x.rjust(13) for x in cells))
    improved = summary["All"]["improved"]
    print(f"A+B changed {improved['changed']} times or hits. Single-word {improved['single']}, "
          f"phonetic {improved['phonetic']}, unreviewed {improved['unreviewed']}.")
    print("\nAudio time in ms, excluding processing and hardware latency")
    for m in MODES:
        for metric, label in (("common_end", "after estimated end"), ("shift", "change vs stock")):
            dist = summary["All"][m].get(metric)
            if dist:
                print(f"{m:<7} {label:<21} n={dist['n']:<5} median={dist['median']} p95={dist['p95']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Folder containing output/")
    parser.add_argument("--json-out", type=Path, help="Write aggregate results as JSON")
    parser.add_argument("--checkpoints-out", type=Path, help="Write a new private per-sentence CSV")
    args = parser.parse_args()
    try:
        if (args.json_out and args.checkpoints_out
                and args.json_out.resolve() == args.checkpoints_out.resolve()):
            raise ValueError("Choose separate output paths for the CSV and JSON")
        rows = []
        summary = replay(args.root, rows_out=rows)
        if (summary["All"]["recordings"], summary["All"]["n"]) != (219, 1853):
            raise ValueError("Expected 219 recordings and 1,853 reviewed checkpoints")
        if args.checkpoints_out:
            fields = [key for key in rows[0] if key not in (*MODES, "end")]
            with args.checkpoints_out.open("x", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
        if args.json_out:
            args.json_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError, TypeError, KeyError, IndexError, OverflowError, csv.Error) as exc:
        parser.error(str(exc))
    _print(summary)


if __name__ == "__main__":
    main()
