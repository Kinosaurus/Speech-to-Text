"""Full factorial replay on the same multi-word inputs as the E experiment."""

from itertools import combinations

from benchmarks.replay_keen_e import DEST as FROZEN, room, sea
from benchmarks.replay_keen_tracker import _require, _table, _write
from benchmarks.replay_keen_variants import DEST as ORIGINAL, OUT, summarize

DEST = OUT / "keen-combinations"
FULL = "ABCDE"
ARMS = {
    "".join(rules) or "None": ("".join(c for c in rules if c != "E"),
                               "full" if "E" in rules else "off")
    for count in range(6) for rules in combinations(FULL, count)
}


def key(row):
    if row["suite"] == "sea":
        return "sea", int(row["clip"]), int(row["line"])
    return "room", row["snr"], int(row["i"])


def verify(rows):
    saved = {key(r): r for r in _table(FROZEN / "trials.csv")}
    initial = {key(r): r for r in _table(ORIGINAL / "trials.csv") if r["suite"] == "room"}
    _require(len(rows) == len(saved) == 4284 and {key(r) for r in rows} == set(saved),
             "Input set changed")
    for r in rows:
        k = key(r)
        sea_row = r["suite"] == "sea"
        columns = ("", "_s", "_route", "_ms")
        if sea_row:
            columns += ("_false_s", "_false", "_false_route")
        for field in ("cue", "finish", "shadow_s", "shadow_false_s" if sea_row else "audio_sha256"):
            _require(str(r[field]) == saved[k][field], f"{k} changed {field}")

        def check(arm, baseline, other):
            for suffix in columns:
                _require(str(r[arm + suffix]) == str(baseline[other + suffix]),
                         f"{k} mismatch {arm} vs {other} on {suffix or 'status'}")

        check(FULL, saved[k], "FullE")
        check("ABCD", saved[k], "Current")
        if not sea_row:
            for arm, old in [("None", "Keen"), ("D", "D"), ("ABD", "DAB")]:
                check(arm, initial[k], old)
        for arm, (flags, guard) in ARMS.items():
            # These are independent replay runs. Check the expected invariants
            # on each trigger, including its delivery time and wrong-book play.
            if guard == "full" and "B" not in flags:
                check(arm, r, flags or "None")
            if not sea_row and "D" in flags:
                check(arm, r, arm.replace("D", "") or "None")


def overview(summary):
    """One spreadsheet row per combination, with Full E first."""
    index = {(r["suite"], r["group"], r["arm"]): r for r in summary if r["snr"] == "all"}
    for arm in [FULL, *(a for a in ARMS if a != FULL)]:
        row = {"rules": arm, "preset": "Full E" if arm == FULL else ""}
        for prefix, suite, group in [("sea", "sea", "All sentences"),
                                     ("effects", "sea", "Draft effects"),
                                     ("room", "room", "all")]:
            metrics = index[suite, group, arm]
            for field in ("hits", "timed", "late", "premature", "no_play", "false", "controls",
                          "median_ms", "p95_ms", "gained", "lost"):
                row[f"{prefix}_{field}"] = metrics[field]
        yield row


def main():
    DEST.mkdir(exist_ok=True)
    stories, log = sea(ARMS)
    _write(DEST / "sea.csv", stories)
    print("Finished 32 runs per story and wrong-book control", flush=True)
    mixes, blocked = room(ARMS, baseline_arm="ABCD")
    rows = stories + mixes
    fields = dict.fromkeys([*stories[0], *mixes[0]], "")
    _write(DEST / "trials.csv", [fields | r for r in rows])
    _write(DEST / "vetoes.csv", log + blocked)
    verify(rows)
    print("Verified individual releases against saved baselines and paired invariants", flush=True)
    summary = list(summarize(stories, mixes, arms=ARMS, reference=FULL))
    _write(DEST / "summary.csv", summary)
    _write(DEST / "overview.csv", list(overview(summary)))
    from benchmarks.keen_combinations_report import render_report
    render_report(DEST, summary)
    print("Report ready", flush=True)


if __name__ == "__main__":
    main()
