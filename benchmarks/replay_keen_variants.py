"""Offline paired replay of Keen book-matching variants. No GPU or SDK needed."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from benchmarks.capture_pod_dual import pcm_bytes
from benchmarks.replay_keen_tracker import (
    LEVELS, ROOT, _add, _index, _read, _require, _table, _write, percentile,
)
from books_to_life.matching.keen_acoustic import AcousticKeenTracker, HISTORY
from books_to_life.matching.keen_book import KeenBookTracker
from books_to_life.matching.keen_tracker import RATE


OUT = ROOT / "output"
DEST = OUT / "keen-variants"
ARMS = ("Keen", "D", "DAB", "DABC")
BOOKS = (16, 17, 18, 4, 5, 22)


def replay(sentences, pcm, events, arm, *, guard="off", shadow=(), blocked=None):
    """Use a single clock with revisions processed before timers due at that tick."""
    raw = memoryview(pcm)
    last = len(raw) // 2
    decisions = {}
    if arm == "Keen":
        baseline = {i: AcousticKeenTracker(s) for i, s in enumerate(sentences, 1)}
        tracker = None
    else:
        tracker = KeenBookTracker(sentences, version=arm, recovery_guard=guard)
    completions = {}
    for tick, index in shadow:
        _require(guard == "full" and 0 <= tick <= last, "Invalid shadow event")
        completions.setdefault(tick, []).append(index)

    def due():
        if tracker:
            return tracker.due_sample
        return min((c.due_sample for c in baseline.values() if c.due_sample is not None),
                   default=None)

    def step(t, text=None):
        tail = raw[2 * max(t - HISTORY, 0):2 * t]
        if tracker:
            for decision in tracker.observe(t, pcm=tail, keen=text,
                                            shadow_completed=completions.get(t, ())):
                decisions[decision.index] = (decision.sample, decision.match)
            return
        for i, detector in list(baseline.items()):
            if text is None and detector.due_sample != t:
                continue
            hit = detector.observe(t, pcm=tail, keen=text)
            if hit:
                decisions[i] = (hit.sample, hit.match)
                for k in [k for k in baseline if k <= i]:
                    baseline.pop(k).close()

    def advance(end):
        while (timer := due()) is not None and timer <= end:
            step(timer)

    snapshots = dict(events)
    for tick in sorted(snapshots.keys() | completions.keys()):
        _require(0 <= tick <= last, "Invalid clock tick")
        advance(tick - 1)
        step(tick, snapshots.get(tick))
    advance(last)
    if tracker and blocked is not None:
        blocked.extend(tracker.blocked_recoveries)
    _require(list(decisions) == sorted(decisions), "Backwards release")
    return decisions


def _validated_changes(cap, digest, cue, samples):
    _require(cap["rate"] == RATE and cap["sha"] == digest and cap["cue"] == cue
             and cap["seconds"] == samples / RATE and cap["listenOK"]
             and not cap["truncated"] and not cap["unexpectedFinal"]
             and cap["sameness"] == 1 and cap["alignment"] >= .999,
             "Keen capture validation failed")
    changes = [(t, text) for t, text, _ in cap["events"]]
    _require(all(a[0] <= b[0] for a, b in zip(changes, changes[1:])), "Unordered events")
    return changes


def _at(decisions, i):
    stamp, route = decisions.get(i, (None, ""))
    return (stamp / RATE if stamp is not None else "", route)


def sea():
    folder = OUT / "sea-continuous"
    frozen = _table(folder / "trials.csv")
    passages = {n: [r["cue"] for r in frozen if int(r["clip"]) == n] for n in BOOKS}
    results = {}
    for job in _read(folder / "books.json"):
        key = job["key"]
        audio, book = map(int, key.split("-"))
        pcm = pcm_bytes(ROOT, job)
        cap = _read(folder / "paired" / (key + ".json"))
        ctrl = _read(folder / "checks" / (cap["control"] + ".json"))
        _require(ctrl["passed"] and key in ctrl["group_keys"] and cap["key"] == key
                 and cap["maxTimeError"] <= .1, "Invalid continuous stream")
        sentences = passages[book]
        changes = _validated_changes(cap, job["sha"], " ".join(sentences), len(pcm) // 2)
        for a in ARMS:
            results[a, audio, book] = replay(sentences, pcm, changes, a)
    _require(len(results) == 12 * len(ARMS), "Incomplete book controls")
    draft = _read(folder / "draft_effects.json")
    rows = []
    for old in frozen:
        row = {k: old[k] for k in ("book", "effect", "start_s", "finish_s", "cue")}
        b, i, negative = (int(old[k]) for k in ("clip", "line", "negative_audio"))
        _require(draft[str(b)].get(str(i), "") == row["effect"], "Changed effect assignment")
        row.update(suite="sea", group="story", snr="all", clip=b, line=i,
                   negative_audio=negative, finish=old["finish_s"], last_onset=old["finish_s"])
        for a in ARMS:
            t, row[a + "_route"] = _at(results[a, b, b], i)
            _add(row, a, t)
            stamp, row[a + "_false_route"] = _at(results[a, negative, b], i)
            row[a + "_false_s"] = stamp
            row[a + "_false"] = int(stamp != "")
        _require(all(str(row["Keen" + s]) == old["Keen" + s] for s in ("_s", "_false_s")),
                 "Changed SEA baseline")
        rows.append(row)
    _require(len(rows) == 48 and sum(bool(r["effect"]) for r in rows) == 18,
             "Incomplete SEA labels")
    return rows


def _room_case(args):
    level, i, job, old = args
    key = f"{int(level):02d}-{i:04d}"
    cap = _read(OUT / "keen-room-2s/paired" / (key + ".json"))
    pcm = pcm_bytes(ROOT, job)
    _require(cap["key"] == key and job["sha"] == old["audio_sha256"]
             and job["id"] == old["id"] and not job["pad"], "Room manifest mismatch")
    changes = _validated_changes(cap, job["sha"], old["reference"], len(pcm) // 2)
    outcomes = {a: replay([old["reference"]], pcm, changes, a) for a in ARMS}
    row = {k: old[k] for k in ("snr", "i", "id", "source", "age", "reader", "group", "kind",
                             "finish", "last_onset", "audio_sha256", "split")}
    row.update(suite="room", cue=old["reference"])
    for a in ARMS:
        t, row[a + "_route"] = _at(outcomes[a], 1)
        _add(row, a, t)
    _require(row["Keen"] == old["Cutoff"] and str(row["Keen_s"]) == old["Cutoff_s"],
             f"Changed cutoff baseline at {key}")
    _require(outcomes["D"] == outcomes["Keen"], f"Isolated D drift at {key}")
    return row


def room():
    baseline = _index(OUT / "keen-acoustic/trials.csv")
    rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for snr in LEVELS:
            folder = OUT / "room-eval"
            if snr != "15":
                folder /= f"snr{snr}"
            jobs = _read(folder / "gpu_jobs.json")
            _require(len(jobs) == 1413, "Missing room jobs")
            cases = [(snr, i, j, baseline[snr, i]) for i, j in enumerate(jobs)]
            rows.extend(pool.map(_room_case, cases))
            print("Verified", snr, "dB", len(rows), "mixes total", flush=True)
    return rows


def metrics(rows, arm, reference=None):
    sea_set = rows[0]["suite"] == "sea" if rows else False
    c = Counter(r[arm] for r in rows)
    hits = [r[arm + "_ms"] for r in rows if r[arm] == "ok"]
    premature = c["early"] + c["overlap"]
    misses = c["miss"] + c["miss-late"]
    n = len(hits) + premature + misses
    controls = len(rows) if sea_set else c["false"] + c["silent"]
    false = sum(r[arm + "_false"] for r in rows) if sea_set else c["false"]
    _require(n == sum(bool(r["finish"]) for r in rows), "Timing coverage mismatch")
    paired = {}
    if reference:
        paired["gained"] = sum(r[arm] == "ok" and r[reference] != "ok" for r in rows)
        paired["lost"] = sum(r[arm] != "ok" and r[reference] == "ok" for r in rows)
    return dict(arm=arm, trials=len(rows), timed=n, hits=len(hits),
                hit_pct=round(100 * len(hits) / n, 2) if n else "", misses=misses, late=c["miss-late"],
                no_play=c["miss"], premature=premature, before_last="" if sea_set else c["early"],
                during_last="" if sea_set else c["overlap"], controls=controls, false=false,
                untimed=c["untimed-play"] + c["untimed-silent"], untimed_plays=c["untimed-play"],
                median_ms=percentile(hits), p95_ms=percentile(hits, .95), **paired)


def summarize(s, room_rows, arms=ARMS, reference=None):
    groups = {"Draft effects": [r for r in s if r["effect"]], "All sentences": s}
    for name, ids in (("Original three", BOOKS[:3]), ("Thomas", BOOKS[3:])):
        groups[name] = [r for r in s if r["clip"] in ids]
        groups["Effects · " + name] = [r for r in groups[name] if r["effect"]]
    for name in dict.fromkeys(r["book"] for r in s):
        groups[name] = [r for r in s if r["book"] == name]
    for group, subset in groups.items():
        for a in arms:
            yield dict(suite="sea", snr="all", group=group, **metrics(subset, a, reference))
    for level in ("all", *LEVELS):
        v = [r for r in room_rows if level == "all" or r["snr"] == level]
        groups = {"all": v}
        for g in ("main", "extra", "stress"):
            groups[g] = [r for r in v if r["group"] == g]
        for who in ("child", "adult"):
            groups[who] = [r for r in v if r["reader"] == who and r["finish"]]
        groups["child 3-7"] = [r for r in groups["child"] if 3 <= int(r["age"]) <= 7]
        for age in range(5, 11):
            groups[f"age {age}"] = [r for r in groups["child"] if int(r["age"]) == age]
        for kind in sorted({r["kind"] for r in groups["stress"]}):
            groups["control " + kind] = [r for r in groups["stress"] if r["kind"] == kind]
        for group, subset in groups.items():
            for a in arms:
                yield dict(suite="room", snr=level, group=group, **metrics(subset, a, reference))


def main():
    DEST.mkdir(exist_ok=True)
    s = sea()
    print("Matched frozen baseline on all 12 continuous captures", flush=True)
    _write(DEST / "sea.csv", s)
    r = room()
    summary = list(summarize(s, r))
    rows = s + r
    fields = dict.fromkeys([*s[0], *r[0]], "")
    _write(DEST / "trials.csv", [fields | row for row in rows])
    _write(DEST / "summary.csv", summary)
    from benchmarks.keen_variants_report import render_report
    render_report(DEST, summary, rows)
    for x in summary:
        if x["snr"] == "all" and x["group"] in ("Draft effects", "All sentences", "all"):
            print(*(x[k] for k in ("group", "arm", "hits", "premature", "misses", "false", "median_ms", "p95_ms")))


if __name__ == "__main__":
    main()
