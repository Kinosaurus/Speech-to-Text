"""Paired SEA replay. No recognition is allowed to use timing annotations."""

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import math
import time
import wave

import numpy as np

from benchmarks.keen_sea_infer import REVISION
from benchmarks.replay_keen_acoustic import replay_audio
from benchmarks.replay_keen_tracker import ROOT, _read, _require, _write, percentile
from books_to_life.matching.checkpoint_matcher import normalize_text
from books_to_life.matching.keen_probability import (
    SoundResult, SoundVerifier, verification_window,
)
from books_to_life.matching.keen_tracker import RATE
from books_to_life.matching.phonetic_endpoint import pronunciations


WORK = ROOT / "output/keen-sea"
ARMS = ("Cutoff", "Sound")


def cases(partial=False):
    jobs = _read(WORK / "manifest.json") + _read(WORK / "extra.json")
    _require(len({j["key"] for j in jobs}) == len(jobs) == 237, "Wrong manifest size")
    for j in jobs:
        capture = WORK / "paired" / (j["key"] + ".json")
        if partial and not capture.exists():
            continue
        if capture.exists():
            r = _read(capture)
            ctrl = _read(WORK / "checks" / (r["control"] + ".json"))
            _require(ctrl["passed"] and j["key"] in ctrl["group_keys"]
                     and r["drainOverhead"] <= 1., "Invalid capture control")
        else:
            # Keep a missing distractor out of the primary comparison. Its
            # first attempted capture is an explicitly flagged sensitivity case.
            attempts = sorted((WORK / "rejects").glob("*_" + j["key"] + ".json"))
            _require(j["kind"] == "distractor" and attempts, "Missing " + j["key"])
            r = _read(attempts[0])
            _require(r["drainOverhead"] > 1., "Unexpected exclusion reason")
            j = dict(j, kind="flagged")
        _require(r["listenOK"] and r["maxTimeError"] <= .1
                 and r["rate"] == RATE and r["sameness"] == 1 and r["alignment"] >= .999
                 and not r["truncated"] and not r["unexpectedFinal"]
                 and all(j[k] == r[k] for k in ("sha", "key", "cue", "seconds")),
                 "Failed stream validation " + j["key"])
        path = (ROOT / j["path"]).resolve()
        _require(path.is_relative_to(WORK / "wav"), "Unexpected recording path")
        with wave.open(str(path), "rb") as f:
            _require(f.getparams()[:3] == (1, 2, RATE), "Expected mono PCM")
            pcm = f.readframes(f.getnframes())
        _require(sha256(pcm).hexdigest() == j["sha"] and len(pcm) / (2 * RATE) == j["seconds"],
                 "PCM mismatch " + j["key"])
        events = [(t, words) for t, words, _ in r["events"]]
        _require(all(0 <= t <= len(pcm) // 2 for t, _ in events) and
                 all(x[0] <= y[0] for x, y in zip(events, events[1:])), "Invalid ticks")
        yield j, events, pcm


def window(pcm, candidate):
    start, end = verification_window(candidate)
    _require(0 <= start < end <= len(pcm) // 2, "Window extends past received audio")
    return dict(start=start, end=end, hash=sha256(pcm[2*start:2*end]).hexdigest())


def plan(partial):
    # Enumerate every candidate that could reach verification, even if an
    # earlier proposal might normally play. Future revisions only affect
    # which jobs we need to cache. Each input stops 80 ms after its proposal.
    work = {}
    seen = 0
    for j, events, pcm in cases(partial):
        def collect(decision):
            job = window(pcm, decision.candidate_sample)
            work[job["hash"]] = dict(path=j["path"], **job)
            return True

        replay_audio(j["cue"], events, pcm, [], probability_veto=collect)
        seen += 1
    (WORK / "windows.json").write_text(json.dumps(list(work.values())), encoding="utf8")
    print(seen, "verified streams,", len(work), "distinct candidate windows")


def label(kind, finish, play):
    if kind in ("cut", "distractor", "flagged"):
        return ("false" if play else "silent"), ""
    if not finish:
        return ("untimed-play" if play else "untimed-silent"), ""
    if play is None:
        return "miss", ""
    ms = (Decimal(play.sample) / RATE - Decimal(str(finish))) * 1000
    return ("early" if ms < 0 else "ok" if ms <= 2000 else "miss-late"), float(ms)


def evaluate(partial):
    verifier = SoundVerifier(_read(ROOT / "output/pasketti-ab/vocab.json"))
    pronunciations("warm")
    rows = []
    for j, events, pcm in cases(partial):
        cue = j["cue"]
        word = normalize_text(cue.replace("’", "'").replace("‘", "'")).split()[-1]
        base, original_reason, _ = replay_audio(cue, events, pcm, [])
        checks = []

        def veto(decision):
            start = decision.candidate_sample
            w = window(pcm, start)
            with np.load(WORK / "frames" / (w["hash"] + ".npz"), allow_pickle=False) as f:
                _require(str(f["revision"]) == REVISION and str(f["sha"]) == w["hash"],
                         "Stale posterior cache")
                frames, ms = f["logp"], float(f["ms"])
            tick = time.perf_counter()
            check = verifier.inspect(word, frames)
            ms += (time.perf_counter() - tick) * 1000.
            ready = w["end"] + math.ceil(ms * RATE / 1000)
            result = SoundResult(start, w["end"], ready, check)
            checks.append((result, ms, ready > decision.sample))
            return result.veto(decision)

        play, sound_reason, _ = replay_audio(cue, events, pcm, [], probability_veto=veto)
        _require(not play or base and play.sample >= base.sample, "Check initiated a play")
        row = {k: j[k] for k in ("key", "book", "clip", "idx", "kind", "finish", "cue", "sha")}
        for arm, decision in zip(ARMS, (base, play)):
            row[arm], row[arm + "_ms"] = label(j["kind"], j["finish"], decision)
            row[arm + "_s"] = decision.sample / RATE if decision else ""
        last, ms, late = checks[-1] if checks else (None, "", False)
        reason = ("late" if late else last.check.reason) if last else "no check"
        row.update(reason=reason, original_reason=original_reason, sound_reason=sound_reason,
                   checks=len(checks), compute_ms=round(ms, 3) if last else "",
                   prefix=last.check.prefix if last else "",
                   prefix_probability=last.check.partial_mass if last else "",
                   full_probability=last.check.full_mass if last else "")
        rows.append(row)
    return rows


def summary(rows):
    groups = {"Stories": [r for r in rows if r["kind"] == "reading"],
              "Original SEA": [r for r in rows if r["kind"] == "reading" and r["clip"] in (16,17,18)],
              "Thomas": [r for r in rows if r["kind"] == "reading" and r["clip"] in (4,5,22)]}
    for book in dict.fromkeys(r["book"] for r in rows):
        groups[book] = [r for r in rows if r["book"] == book and r["kind"] not in ("cut", "flagged")]
    for kind in ("cut", "distractor", "untimed", "flagged"):
        groups[kind] = [r for r in rows if r["kind"] == kind]
    for group, subset in groups.items():
        for a in ARMS:
            c = Counter(r[a] for r in subset)
            hits = [r[a + "_ms"] for r in subset if r[a] == "ok"]
            yield dict(group=group, arm=a, n=len(subset), hits=c["ok"], premature=c["early"],
                       misses=c["miss"] + c["miss-late"], late=c["miss-late"], false=c["false"],
                       untimed_plays=c["untimed-play"], median_ms=percentile(hits),
                       p95_ms=percentile(hits, .95))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    if args.plan:
        return plan(args.partial)
    rows = evaluate(args.partial)
    totals = list(summary(rows))
    for r in totals:
        if r["group"] in ("Stories", "Original SEA", "Thomas", "cut", "distractor",
                          "untimed", "Classroom"):
            print(*r.values())
    print("Evidence", Counter(r["reason"] for r in rows))
    if not args.partial:
        counts = Counter(r["kind"] for r in rows)
        _require(counts["reading"] == counts["cut"] == 48
                 and counts["distractor"] + counts["flagged"] == 48 and counts["flagged"] <= 1
                 and counts["untimed"] == 90 and counts["classroom"] == 3, "Incomplete coverage")
        _write(WORK / "trials.csv", rows)
        _write(WORK / "summary.csv", totals)
        from benchmarks.keen_sea_report import render_report
        render_report(WORK, rows)


if __name__ == "__main__":
    main()
