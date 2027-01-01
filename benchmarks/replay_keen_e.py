"""Paired, multi-word only E replay on the existing private stream captures."""

from concurrent.futures import ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location

from benchmarks.capture_pod_dual import pcm_bytes
from benchmarks.replay_keen_tracker import (
    LEVELS, ROOT, _add, _index, _read, _require, _sample, _table, _write,
)
from benchmarks.replay_keen_variants import (
    BOOKS, OUT, _at, _validated_changes, replay, summarize,
)
from books_to_life.matching.keen_tracker import RATE, _words


DEST = OUT / "keen-e"
GUARDS = {"Current": ("DABC", "off"), "KeenE": ("DABC", "keen"), "FullE": ("DABC", "full")}


def compare(key, cues, pcm, changes, shadow, arms=GUARDS):
    """Deliver a completion only on its original availability tick."""
    _require(cues and all(len(_words(c)) >= 2 for c in cues), "Single-word cue")
    _require(all(0 <= t <= len(pcm) // 2 and 1 <= i <= len(cues)
                 for i, (t, _) in shadow.items()), "Invalid advisory clock or cue")
    results, log = {}, []
    for arm, (version, mode) in arms.items():
        blocked = []
        events = [(t, i) for i, (t, _) in shadow.items()] if mode == "full" else ()
        results[arm] = replay(cues, pcm, changes, version, guard=mode,
                              shadow=events, blocked=blocked)
        for veto in blocked:
            p = veto.proposal
            _require(p.match in ("restart", "interruption") and
                     p.sample - veto.completed_at > 2 * RATE, "Invalid veto")
            log.append(dict(key=key, arm=arm, ordinal=p.index, route=p.match,
                            source=veto.source, prior_s=veto.completed_at / RATE,
                            veto_s=p.sample / RATE,
                            final_s=_at(results[arm], p.index)[0]))
    return results, log


def sea(arms=GUARDS):
    folder = OUT / "sea-continuous"
    spec = spec_from_file_location("sea_abc", folder / "abc.py")
    abc = module_from_spec(spec)
    spec.loader.exec_module(abc)
    original = _table(folder / "trials.csv")
    draft = _read(folder / "draft_effects.json")
    full = {b: [r for r in original if int(r["clip"]) == b] for b in BOOKS}
    eligible = {b: [r for r in rs if len(_words(r["cue"])) >= 2] for b, rs in full.items()}
    sessions, log = {}, []
    for job in _read(folder / "books.json"):
        key = job["key"]
        audio, book = map(int, key.split("-"))
        pcm = pcm_bytes(ROOT, job)
        cap = _read(folder / "paired" / (key + ".json"))
        ctrl = _read(folder / "checks" / (cap["control"] + ".json"))
        _require(ctrl["passed"] and key in ctrl["group_keys"] and cap["key"] == key
                 and cap["maxTimeError"] <= .1, "Invalid continuous stream")
        # Decode context includes the entire book. Neither tracker arms single words.
        passage = [r["cue"] for r in full[book]]
        changes = _validated_changes(cap, job["sha"], " ".join(passage), len(pcm) // 2)
        nb = _read(folder / "captures" / (key + ".json"))
        _require(nb["audio_sha256"] == job["sha"] and nb["samples"] == len(pcm) // 2
                 and nb["reference"] == passage, "Mismatched continuous shadow data")
        cues = [r["cue"] for r in eligible[book]]
        shadow = abc.run(cues, pcm, nb["history"], nb["pauses"])
        results, blocked = compare("sea-" + key, cues, pcm, changes, shadow, arms)
        if "None" in arms:
            _require(results["None"] == replay(cues, pcm, changes, "Keen"),
                     f"Original per-cue baseline drift at {key}")
        sessions[audio, book] = results, shadow
        log.extend(blocked)
    _require(len(sessions) == 12, "Missing SEA controls")
    rows = []
    for b, lines in eligible.items():
        for ordinal, old in enumerate(lines, 1):
            row = {k: old[k] for k in ("book", "effect", "start_s", "finish_s", "cue")}
            line, neg = int(old["line"]), int(old["negative_audio"])
            _require(draft[str(b)].get(str(line), "") == row["effect"], "Changed effects")
            results, shadow = sessions[b, b]
            controls, wrong_shadow = sessions[neg, b]
            row.update(suite="sea", group="story", snr="all", clip=b, line=line,
                       ordinal=ordinal, negative_audio=neg, finish=old["finish_s"],
                       last_onset=old["finish_s"], shadow_s=_at(shadow, ordinal)[0],
                       shadow_false_s=_at(wrong_shadow, ordinal)[0])
            for a in arms:
                t, row[a + "_route"] = _at(results[a], ordinal)
                _add(row, a, t)
                stamp, row[a + "_false_route"] = _at(controls[a], ordinal)
                row[a + "_false_s"] = stamp
                row[a + "_false"] = int(stamp != "")
            rows.append(row)
    _require(len(rows) == 45 and sum(bool(r["effect"]) for r in rows) == 17,
             "Wrong number of SEA cues")
    return rows, log


def _room_case(args):
    level, i, job, old, source, advisory, arms, baseline_arm = args
    key = f"{int(level):02d}-{i:04d}"
    cap = _read(OUT / "keen-room-2s/paired" / (key + ".json"))
    pcm = pcm_bytes(ROOT, job)
    _require(cap["key"] == key and not job["pad"]
             and job["sha"] == old["audio_sha256"] == source["audio_sha256"]
             and job["id"] == old["id"] == source["id"] == advisory["id"]
             and old["cue"] == source["reference"] == advisory["reference"]
             and source["ABC_s"] == advisory["ABC_s"], f"Input mismatch at {key}")
    changes = _validated_changes(cap, job["sha"], old["cue"], len(pcm) // 2)
    # Only the saved independent tracker's release time is an input. Never use
    # whether it passed the scoring window or how far it was from human labels.
    stamp = advisory["ABC_s"]
    shadow = {1: (_sample(stamp), advisory["ABC_route"])} if stamp else {}
    results, blocked = compare("room-" + key, [old["cue"]], pcm, changes, shadow, arms)
    row = {k: old[k] for k in ("snr", "i", "id", "source", "age", "reader", "group",
                              "kind", "finish", "last_onset", "audio_sha256", "split",
                              "cue", "Keen", "Keen_s", "DABC", "DABC_s")}
    row.update(suite="room", ordinal=1, shadow_s=stamp)
    for arm in arms:
        t, row[arm + "_route"] = _at(results[arm], 1)
        _add(row, arm, t)
    _require(row[baseline_arm] == old["DABC"] and str(row[baseline_arm + "_s"]) == old["DABC_s"]
             and row[baseline_arm + "_route"] == old["DABC_route"], f"Baseline drift at {key}")
    return row, blocked


def room(arms=GUARDS, baseline_arm="Current"):
    baseline = {(r["snr"], int(r["i"])): r for r in _table(OUT / "keen-variants/trials.csv")
                if r["suite"] == "room"}
    _require(len(baseline) == 4239, "Incomplete DABC baseline")
    source = _index(OUT / "keen-acoustic/trials.csv")
    advisory = _index(OUT / "pause-confirmation/trials.csv")
    rows, log = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for snr in LEVELS:
            root = OUT / "room-eval"
            if snr != "15":
                root /= f"snr{snr}"
            jobs = _read(root / "gpu_jobs.json")
            _require(len(jobs) == 1413, "Missing room inputs")
            cases = [(snr, i, j, baseline[snr, i], source[snr, i], advisory[snr, i], arms, baseline_arm)
                     for i, j in enumerate(jobs)]
            for row, blocked in pool.map(_room_case, cases):
                rows.append(row)
                log.extend(blocked)
            print("Matched current DABC at", snr, "dB on", len(jobs), "mixes", flush=True)
    return rows, log


def main():
    DEST.mkdir(exist_ok=True)
    stories, log = sea()
    _write(DEST / "sea.csv", stories)
    print("Replayed six readings and six wrong books", flush=True)
    mixes, blocked = room()
    log.extend(blocked)
    rows = stories + mixes
    summary = list(summarize(stories, mixes, arms=GUARDS))
    fields = dict.fromkeys([*stories[0], *mixes[0]], "")
    _write(DEST / "trials.csv", [fields | row for row in rows])
    _write(DEST / "summary.csv", summary)
    _write(DEST / "vetoes.csv", log)
    for r in summary:
        if r["snr"] == "all" and r["group"] in ("Draft effects", "All sentences", "all"):
            print(*(r[k] for k in ("group", "arm", "hits", "premature", "misses",
                                   "late", "false", "median_ms", "p95_ms")), flush=True)
    from benchmarks.keen_e_report import render_report
    render_report(DEST, summary, rows)


if __name__ == "__main__":
    main()
