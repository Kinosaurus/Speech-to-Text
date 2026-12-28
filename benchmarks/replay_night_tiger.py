"""Exercise the private Night Tiger manifest with simulated transcript updates."""
import argparse
from collections import Counter
import json
from pathlib import Path

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


MANIFEST = Path("recordings/library/stories/night_tiger/readers/night_tiger/checkpoints.json")


def run(manifest, name, batch=1, *, omit=0, pause=0, fragment=False, repeat=False, combined=False,
        handoff=False, at=None, auto=False, omit_offset=0, negate=False, stop_short=False, speed=0.4):
    """Positions are indices in the unmodified full text, excluding unfinished fragments."""
    tracker = TimelyEvidenceMatcher(manifest)
    words = tracker.words
    id_page = {cp["id"]: cp["page"] for cp in tracker.checkpoints}
    visual = {cp["page"] for cp in tracker.checkpoints if cp["effect"].get("visual")}
    spans = {cp["page"]: span for cp, span in zip(tracker.checkpoints, tracker.checkpoint_ranges, strict=True)}
    if len(visual) != 14 or len(id_page) != 28 or len(spans) != 28:
        raise ValueError("Expected 28 checkpoints on distinct pages and 14 visual cues")
    start, stop = 0, len(words)
    if at:
        start, stop = tracker.page_ranges[at]
        if not auto:
            tracker.start_at_page(at)
    corpus = [(i + 1, [word], 0) for i, word in enumerate(words)]
    for page,(a, b) in spans.items():
        if page not in visual:
            continue
        if omit:
            middle = max(a + 1, min(b - 1 - omit, a + (b - a - omit) // 2 + omit_offset))
            for i in range(middle, middle + omit):
                corpus[i] = (i + 1, [], 0)
        if negate:
            corpus[a][1][:0] = ['do', 'not']
        if stop_short:
            corpus[b - 1] = (b, [], 0)
        if repeat or combined:
            i = (a + b) // 2
            corpus[i][1].append(words[i])
        if fragment or combined:
            last = words[b - 1]
            half = last[:max(1, len(last) // 2)]
            corpus[b - 1][1][:0] = [half, half] if fragment else ['um', half]
        if pause:
            corpus[b - 1] = (b, corpus[b - 1][1], pause)
    events = [(pos if index == len(tokens) - 1 else pos - 1, token, delay if index == 0 else 0)
              for pos, tokens, delay in corpus[start:stop] for index, token in enumerate(tokens)]
    fired = []
    previous = []
    time = 0
    segstart = 0
    for n in range(0, len(events), batch):
        packet = events[n:n + batch]
        pos = packet[-1][0]
        previous.extend(token for _, token, _ in packet)
        text = ' '.join(previous)
        time += speed * len(packet) + sum(delay for _, _, delay in packet)
        complete = n + batch >= len(events) or (handoff and any(pos == end for _, end in tracker.page_ranges.values()))
        u = tracker.process(text, [dict(text=text, start=segstart, end=round(time, 3), completed=complete)])
        if u.triggered:
            page = id_page[u.checkpoint_id]
            fired.append((page, pos - spans[page][1]))
        if complete:
            previous.clear()
            segstart = time
    target = visual if at is None else {at}
    hits = {page for page, _ in fired}
    counts = Counter(p for p, _ in fired if p in visual)
    summary = dict(checkpoints=len(hits), scenes=len(hits & visual),
                   missed=sorted(target - hits), early=[p for p, d in fired if d < 0 and p in visual],
                   words_after_endpoint={p: d for p, d in fired if d > 0 and p in visual},
                   duplicate_scenes=[p for p, c in counts.items() if c > 1],
                   unexpected_scenes=sorted((hits & visual) - target),
                   missed_checkpoints=sorted((set(id_page.values()) if at is None else {at}) - hits),
                   scene_order=[p for p, _ in fired if p in visual])
    print(name, {k: v for k, v in summary.items() if v and k != 'scene_order'}, flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Private kit or checkout with the manifest")
    parser.add_argument("--json-out", type=Path, help="Save aggregate results and page numbers")
    args = parser.parse_args()
    manifest = json.loads((args.root / MANIFEST).read_text(encoding="utf-8-sig"))
    cases = {f'clean_{n}': dict(batch=n) for n in (1, 2, 3, 4)}
    cases.update(skip_one=dict(omit=1), skip_two=dict(omit=2),
                 repeat_half=dict(fragment=True), pause_10=dict(pause=10), pause_30=dict(pause=30),
                 repeat_middle=dict(repeat=True), repeat_um_restart=dict(combined=True),
                 separate_page_segments=dict(handoff=True),
                 start_19=dict(at=19), start_17=dict(at=17), automatic_19=dict(at=19, auto=True))
    cases.update(skip_two_left=dict(omit=2, omit_offset=-1), skip_two_right=dict(omit=2, omit_offset=1),
                 skip_two_do_not=dict(omit=2, negate=True), skip_two_no_endpoint=dict(omit=2, stop_short=True),
                 skip_two_restarted=dict(omit=2, fragment=True), negated_full=dict(negate=True))
    results = {name: run(manifest, name, **options) for name, options in cases.items()}
    if args.json_out:
        args.json_out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for name, result in results.items():
        if result["duplicate_scenes"] or result["unexpected_scenes"]:
            raise SystemExit(f"Wrong or duplicate scene in {name}")
        if name.startswith("clean_") and (result["checkpoints"] != 28 or result["early"]):
            raise SystemExit(f"Incomplete or early clean reading in {name}")


if __name__ == "__main__":
    main()
