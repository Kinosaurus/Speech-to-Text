"""Replay the live 800 ms opening rule against synchronized, private Nemotron captures.

Run python -m benchmarks.replay_short_opening --root . --out output/opening-800
on a checkout with the private 219 kit and output/live-dual and output/short-cues.
Pass --books-only to use the 219 kit alone.
This is a CPU comparison using the original PCM for the activity check. Decision
times measure how much audio had arrived, excluding compute and physical playback.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import json
from pathlib import Path

import numpy as np

from benchmarks.capture_pod_dual import PACKET, RATE, pcm_bytes, setup
from benchmarks.replay_pod_dual import MODES, _distribution, _read, _stream, replay
from books_to_life.matching.checkpoint_matcher import normalize_text
from books_to_life.matching.dual_reading import DualReading
from books_to_life.matching.opening_activity import OpeningActivity, OpeningClock


def book_capture(root, job):
    """Merge changes without counting an unchanged decoder as another vote."""
    folder = root / "output"
    streams = (_stream(folder / "boost-4", job, "midpair", 1.3),
               _stream(folder / "dual-219", job, "short-v1", 1.0))
    events = {}
    for side, stream in enumerate(streams):
        for t, text, final in stream["events"]:
            if not final:
                events.setdefault(t, {})[side] = text
    pair = ["", ""]
    history = []
    for t, changes in sorted(events.items()):
        for side, text in changes.items():
            pair[side] = text
        history.append((t, *pair, False))
    history.append((job["seconds"], "", "", True))
    return history, [stream["hints"] for stream in streams]


def packets(history, samples, enabled):
    """Replay live changes and audio-only checks on the actual sample clock."""
    if not history or not history[-1][3] or history[-1][0] != len(samples) / RATE:
        raise ValueError("Capture duration or final flush does not match the PCM")
    energy = OpeningActivity() if enabled else None
    cursor = 0
    previous = ("", "")
    clock = OpeningClock() if enabled else None
    for t, a, b, final in history:
        at = round(t * RATE)
        if at < cursor or at > len(samples) or at / RATE != t:
            raise ValueError("Invalid transcript time")
        # A changed snapshot at exactly the scheduled check takes priority.
        # EOF itself cannot trigger, but a live packet can end at the same time.
        while True:
            tick = clock.next_sample if clock else None
            if tick is not None and (tick < at or (tick == at and final)):
                end, pair = tick, previous
            elif final:
                return
            else:
                end, pair = at, (a, b)
            changed = [v != old for v, old in zip(pair, previous)]
            parts = [[dict(start=0, end=end / RATE, text=v, completed=False)] for v in pair]
            if energy is not None:
                for start in range(cursor, end, PACKET):
                    energy.feed(samples[start:min(start + PACKET, end)])
                clock.observe(pair, end)
                if not clock.active:
                    energy = None
                else:
                    parts[0][0]["opening_activity"] = energy.snapshot()
            yield parts[0], parts[1], changed
            cursor, previous = end, pair
            if end == at:
                break


def track(job, history, samples, enabled):
    matcher, context = setup(job)
    reading = DualReading(matcher, context, short_opening=enabled)
    hints = [[[0, words]] for words in (context.hints.hotwords, reading.short_hotwords)]
    expected = normalize_text(job["sentences"][0])
    hits = {}
    first_exact = None
    for full, short, changed in packets(history, samples, reading.short_opening):
        t = full[0]["end"]
        if first_exact is None and normalize_text(full[0]["text"]) == expected == normalize_text(short[0]["text"]):
            first_exact = t
        result = reading.process(full, short, changed)
        if result.triggered:
            line = int(result.checkpoint_id)
            if hits and line <= max(hits):
                raise ValueError(f"Replayed or backwards checkpoint on {job['id']}")
            hits[line] = (t, result.confirmation_source)
        if reading.refresh():
            for changes, words in zip(hints, (context.hints.hotwords, reading.short_hotwords)):
                if changes[-1][1] != words:
                    changes.append([t, words])
    return hits, hints, first_exact


def ms(a, b):
    return round((a - b) * 1000, 2) if a is not None and b is not None else None


def _row(case, job, line, before, after, first_exact, review, duration):
    ref = job["sentences"][line - 1]
    t0, via0 = before.get(line, (None, ""))
    t1, via1 = after.get(line, (None, ""))
    end = float(review["review_end"]) if review and review["review_end"] else None
    if review and (t0, via0) != (review["improved_s"] or None, review["improved_via"]):
        raise ValueError(f"Before result changed for {job['id']} line {line}")

    def flag(t):
        if t is None:
            return ""
        if case.startswith("cut"):
            return "early"
        if review is None:
            return "untimed"
        # A prior listening judgement belongs only to this exact instant.
        return review["improved_flag"] if t == t0 else "unreviewed"

    return dict(case=case, group=job["group"], recording=job["id"], line=line,
                words=len(normalize_text(ref).split()), original_duration_s=duration,
                before_s=t0, after_s=t1, before_via=via0, after_via=via1,
                before_flag=flag(t0), after_flag=flag(t1), shift_ms=ms(t1, t0),
                reviewed_end_s=end, before_end_ms=ms(t0, end), after_end_ms=ms(t1, end),
                common_review=bool(review and end is not None and all(review[m] is not None for m in MODES)),
                from_first_exact_ms=ms(t1, first_exact) if line == 1 else None,
                from_clip_end_ms=ms(t1, duration) if len(job["sentences"]) == 1 else None)


def _run(task):
    root, job, case, capture, reviews, cut, padding = task
    pcm = pcm_bytes(root, job)
    if cut is not None:
        pcm = pcm[:2 * int(cut * RATE)]
    duration = len(pcm) / (2 * RATE)
    samples = np.frombuffer(pcm + bytes(2 * round(padding * RATE)), dtype="<i2").astype(np.float32) / 32768
    archived_hints = archived_hits = None
    if case == "books":
        history, archived_hints = book_capture(root, job)
    elif case in ("extra", "sea_recapture"):
        data = _read(capture)
        if (data["sha"], data["id"], data["mode"]) != (job["sha"], job["id"], "dual"):
            raise ValueError(f"Mismatched capture {job['id']}")
        history = data["history"]
        archived_hits = {int(line): (t, via) for line, t, via in data["fired"]}
    else:
        history = _read(capture)
    before, hints, _ = track(job, history, samples, False)
    after, updated, first_exact = track(job, history, samples, True)
    if archived_hits is not None and before != archived_hits:
        raise ValueError(f"Live baseline mismatch for {job['id']}")
    if hints != updated or (archived_hints is not None and hints != archived_hints):
        raise ValueError(f"Hint feedback changed for {job['id']}. Recapture the affected audio.")
    return [_row(case, job, i, before, after, first_exact, reviews.get(i), duration)
            for i in range(1, len(job["sentences"]) + 1)]


def tasks(root, *, books_only=False):
    data = root / "output"
    reviewed = []
    replay(root, rows_out=reviewed)
    index = {}
    for row in reviewed:
        index.setdefault(row["recording"], {})[int(row["line"])] = row
    books = _read(data / "dual-219/jobs.json")
    if (len(books), len(reviewed)) != (219, 1853):
        raise ValueError("Incomplete 219 test kit")
    for j in books:
        yield root, j, "books", None, index[j["id"]], None, 0
    if books_only:
        return

    live = data / "live-dual"
    short = data / "short-cues"
    extras = _read(live / "jobs.json")
    openings = _read(short / "jobs.json")
    sea = {j["sha"]: j for j in books if j["group"] == "sea"}
    raw = [j for j in extras if j["group"] != "sea"]
    selected = [j for j in raw if len(j["sentences"]) == 1
                and len(normalize_text(j["sentences"][0]).split()) in (4, 5)]
    if (len(extras), len(raw), len(openings)) != (148, 145, 82):
        raise ValueError("Incomplete local test kit")
    if selected != openings or {j["sha"]: j for j in extras if j["group"] == "sea"} != sea:
        raise ValueError("Opening or SEA manifests differ from the parent collections")
    if len({j["sha"] for j in books + raw}) != 364:
        raise ValueError("Duplicate audio in comparison")
    for j in extras:
        repeated = j["group"] == "sea"
        yield (root, j, "sea_recapture" if repeated else "extra", live / (j["sha"] + "-dual.json"),
               index[j["id"]] if repeated else {}, None, 0)
    for i, j in enumerate(openings):
        yield root, j, "pause", short / f"pad-{i:02}.json", {}, None, 1.28
    cuts = _read(short / "control-1.json") + _read(short / "control-2.json")
    if (len(cuts) != 62 or len({i for _, i, _ in cuts}) != 31
            or len({(kind, i) for kind, i, _ in cuts}) != len(cuts)):
        raise ValueError("Expected 31 pairs of unfinished recordings")
    for kind, i, at in cuts:
        if kind not in ("pre", "part") or not 0 <= i < len(openings) or not 0 < at < openings[i]["seconds"]:
            raise ValueError("Invalid unfinished recording")
        for name, delay in (("neg", 1.28), ("long", 2.56)):
            yield (root, openings[i], f"cut_{kind}_{delay}", short / f"{name}-{kind}-{i:02}.json",
                   {}, at, delay)


def summary(rows):
    both = [r for r in rows if r["shift_ms"] is not None]
    added = [r for r in rows if r["before_s"] is None and r["after_s"] is not None]
    result = dict(recordings=len({r["recording"] for r in rows}), checkpoints=len(rows),
                  added=len(added), lost=sum(r["after_s"] is None and r["before_s"] is not None for r in rows),
                  paired_shift_ms=_distribution([r["shift_ms"] for r in both]),
                  added_from_first_exact_ms=_distribution([r["from_first_exact_ms"] for r in added
                                                           if r["from_first_exact_ms"] is not None]),
                  added_from_clip_end_ms=_distribution([r["from_clip_end_ms"] for r in added
                                                        if r["from_clip_end_ms"] is not None]))
    untimed = any(r["case"] in ("extra", "pause") for r in rows)
    for mode in ("before", "after"):
        flags = [r[mode + "_flag"] for r in rows]
        result[mode] = dict(hits=sum(r[mode + "_s"] is not None for r in rows),
                            early=None if untimed else flags.count("early"),
                            review=flags.count("review"), unreviewed=flags.count("unreviewed"),
                            reviewed_end_ms=_distribution([r[mode + "_end_ms"] for r in both
                                                           if r["reviewed_end_s"] is not None]),
                            common_end_ms=_distribution([r[mode + "_end_ms"] for r in both if r["common_review"]]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Local checkout or full private kit")
    parser.add_argument("--out", type=Path, required=True, help="Private output directory")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--books-only", action="store_true", help="Use only the private 219 kit")
    args = parser.parse_args()
    cases = list(tasks(args.root.resolve(), books_only=args.books_only))
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, part in enumerate(pool.map(_run, cases), 1):
            rows.extend(part)
            if i % 50 == 0:
                print(f"Verified {i}/{len(cases)} streams", flush=True)
    books = [r for r in rows if r["case"] == "books"]
    extras = [r for r in rows if r["case"] == "extra"]
    groups = dict(books=books, sea=[r for r in books if r["group"] == "sea"], extra=extras,
                  short=[r for r in extras if r["words"] in (4, 5)],
                  cuts=[r for r in rows if r["case"].startswith("cut_")])
    for group in ("ocean", "sg", "plymouth"):
        groups[group] = [r for r in extras if r["group"].split("-")[0] == group]
    for name in sorted({r["case"] for r in rows} - set(groups)):
        groups[name] = [r for r in rows if r["case"] == name]
    results = {key: summary(group) for key, group in groups.items() if group}
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "checkpoints.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for name, data in results.items():
        print(name, data["before"]["hits"], data["after"]["hits"], data["checkpoints"])


if __name__ == "__main__":
    main()
