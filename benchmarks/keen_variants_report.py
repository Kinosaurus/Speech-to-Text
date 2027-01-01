"""Local comparison of the four Keen tracker variants. Never render trial text."""

from pathlib import Path
from statistics import median


_ARMS = ("Keen", "D", "DAB", "DABC")
_HEADINGS = ("Keen + cutoff", "D", "D+A+B", "D+A+B+C")
_EARLY = {"early", "overlap"}
_BOOKS = {16: "Pie", 17: "Hare", 18: "Scary Night", 4: "Thomas 04",
          5: "Thomas 05", 22: "Thomas 22"}
# Use short display labels for the draft scenes. Keep the references, recordings,
# speaker IDs, decoded speech and all untrusted strings out of the HTML.
_SCENES = {
    (16, 1): "Apples", (16, 2): "Blueberries", (16, 3): "Giant pie",
    (17, 5): "Race", (17, 7): "Nap", (17, 9): "Victory",
    (18, 2): "Twig", (18, 6): "Shadow", (18, 11): "Raccoon",
    (4, 3): "Bubbles", (4, 5): "Percy arrives", (4, 9): "Departure",
    (5, 2): "Speed", (5, 4): "Bubbles in eyes", (5, 6): "Crash",
    (22, 1): "Station", (22, 3): "Rear engine", (22, 4): "Sadness",
}
_HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reading Pod · Four KeenASR trackers</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#193339;background:#f5f6f2;
font:16px/1.5 "Segoe UI",system-ui,sans-serif}main{max-width:1140px;padding:36px 4vw 64px;margin:auto}
header{border-top:5px solid #106454;padding:20px 0 6px}
h1,h2,h3{line-height:1.15;letter-spacing:-.03em;margin:.4em 0}
h1{font-size:clamp(2rem,5vw,3.4rem)}h2{font-size:1.8rem;margin-top:1.6em}
h3{font-size:1.25rem;margin-top:1.3em}p{max-width:88ch;margin:.65em 0 1em}
.tag{font-weight:700;color:#0c6457;letter-spacing:.12em;font-size:.81rem;text-transform:uppercase}
nav{display:flex;gap:.4em 1.3em;flex-wrap:wrap}a{color:#075d51;text-underline-offset:4px}
.key{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:#c7d9d3;
border:1px solid #c7d9d3;border-radius:12px;overflow:hidden;margin:20px 0}
.key div{background:#ebf3ef;padding:14px;font-size:.92rem}
.key b,small{display:block}.key b{color:#0b5d51;margin-bottom:.25em}
small{color:#48616a;font-size:.84rem;font-weight:400}details{margin:1.1em 0}
summary{cursor:pointer;font-weight:600;color:#155c52}
:focus-visible{outline:3px solid #a94f16;outline-offset:3px}
.wrap{margin:.85em 0;overflow:auto;background:white;border-radius:11px;border:1px solid #d0ddd8}
table{width:100%;border-collapse:collapse;font-size:.95rem;font-variant-numeric:tabular-nums}
th,td{padding:.57rem .85rem;text-align:right;white-space:nowrap}
thead tr{background:#203e43;color:white}tbody tr{background:white}
tbody th{font-weight:550}tbody tr+tr{border-top:1px solid #e1eae7}
tbody tr:hover{background:#eef5f2}th:first-child{text-align:left;background:inherit;
position:sticky;left:0;white-space:normal;min-width:8rem}
.wide td{width:18%}strong{font-size:1.05rem;color:#06604d}.warn{color:#973b0c}
.bar{display:block;height:6px;border-radius:4px;overflow:hidden;background:#e6efeb;margin-top:.36em}
.bar span{display:block;background:#19765f;height:100%}
@media(max-width:760px){main{padding:16px 3vw 36px}.key{grid-template-columns:1fr 1fr}
th,td{padding:.48em}table,small{font-size:.81rem}strong{font-size:.94rem}}
@media print{main{padding:0}body{background:white}nav,.bar{display:none}
.wrap{overflow:visible}thead tr{background:white;color:black}
table,small{font-size:9pt}th,td{padding:4pt}th:first-child{position:static}
h2,h3{break-after:avoid}tr{break-inside:avoid}details>*{display:block}}
</style></head><body><main>
<header><div class="tag">Reading Pod · Local audio replay</div>
<h1>Four KeenASR trackers</h1>
<p>Each version sees the same saved speech updates and waveform. The first play counts.
A hit falls between the marked finish and two seconds later, inclusive. Premature plays
precede the finish. Misses include both silence and late plays.</p>
<nav aria-label="Sections"><a href="#stories">Stories</a><a href="#scenes">Draft effects</a>
<a href="#wrong">Wrong books</a>
<a href="#room">Room mixes</a><a href="#ages">Reader ages</a>
<a href="#paired">Paired changes</a><a href="summary.csv">Summary CSV</a>
<a href="trials.csv">Private trials CSV</a></nav></header>
<div class="key"><div><b>Keen + cutoff</b>Existing tracker with the waveform check.</div>
<div><b>D</b>Distinguishes similar cues and guards against reusing the same speech.</div>
<div><b>D+A+B</b>A allows a short internal gap between matching phrases. B handles restarts and interruptions.</div>
<div><b>D+A+B+C</b>C allows one missing article or form of “be” between strong words in a short sentence.</div></div>
<small>Latency uses the input audio clock and includes scheduled waits. Only timely plays
contribute to the median and 95th percentile (p95). Model processing, microphone and
projector delays are excluded. A dash indicates no estimate.</small>"""


def _ms(value):
    if value in (None, ""):
        return "—"
    return f"{float(value):,.1f}".removesuffix(".0") + " ms"


def _rate(hits, total):
    if not total:
        return "—"
    pct = 100 * hits / total
    return (f"<strong>{hits:,}/{total:,}</strong> · {pct:.1f}%"
            f'<span class="bar" aria-hidden="true"><span style="width:{pct:.2f}%"></span></span>')


def _table(title, data, headings=_HEADINGS):
    head = "".join(f'<th scope="col">{s}</th>' for s in (title, *headings))
    body = []
    for label, *vals in data:
        cells = "".join(f"<td>{x}</td>" for x in vals)
        body.append(f'<tr><th scope="row">{label}</th>{cells}</tr>')
    style = "wide" if headings == _HEADINGS else "compact"
    return (f'<div class="wrap" role="region" aria-label="{title}" tabindex="0">'
            f'<table class="{style}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def _false(row, arm):
    if row["suite"] == "sea":
        return bool(int(row[arm + "_false"]))
    return row[arm] == "false"


def _comparison(title, totals, trials):
    controls = len(trials) if trials[0]["suite"] == "sea" else int(totals[0]["controls"])
    lines = [["Timely plays", *(_rate(int(r["hits"]), int(r["timed"])) for r in totals)]]
    for label, key in (("Premature plays", "premature"), ("Misses", "misses"),
                       ("<small>Of which late</small>", "late"),
                       ("Median delay", "median_ms"), ("p95 delay", "p95_ms")):
        lines.append([label, *(_ms(t[key]) if key.endswith("_ms") else f"{int(t[key]):,}"
                               for t in totals)])
    lines.append(["False plays on controls",
                  *(f'{sum(_false(r, arm) for r in trials):,}/{controls:,}' for arm in _ARMS)])
    return _table(title, lines)


def _paired(group, rows):
    """Compare both the cumulative changes and each individual addition."""
    table = []
    for i, arm in enumerate(_ARMS[1:], 1):
        for old in dict.fromkeys(("Keen", _ARMS[i-1])):
            gains = losses = new_early = prevented_early = new_false = prevented_false = 0
            new_late = prevented_late = 0
            shifts = []
            for r in rows:
                gains += r[arm] == "ok" and r[old] != "ok"
                losses += r[arm] != "ok" and r[old] == "ok"
                new_early += r[arm] in _EARLY and r[old] not in _EARLY
                prevented_early += r[arm] not in _EARLY and r[old] in _EARLY
                new_false += _false(r, arm) and not _false(r, old)
                prevented_false += not _false(r, arm) and _false(r, old)
                new_late += r[arm] == "miss-late" and r[old] != "miss-late"
                prevented_late += r[arm] != "miss-late" and r[old] == "miss-late"
                if r[arm] == r[old] == "ok":
                    shifts.append(float(r[arm + "_ms"]) - float(r[old + "_ms"]))
            table.append([f'{_HEADINGS[i]}<small>vs {_HEADINGS[_ARMS.index(old)]}</small>',
                          f"+{gains} / −{losses}", f"+{new_early} / −{prevented_early}",
                          f"+{new_false} / −{prevented_false}", f"+{new_late} / −{prevented_late}",
                          len(shifts),
                          sum(v > 0 for v in shifts), _ms(median(shifts) if shifts else "")])
    return _table(group, table, ("Hits", "Early", "False", "Late", "Shared hits", "Slower", "Median shift"))


def _wrong_books(sea):
    """Group by audio session, distinguishing assigned scenes from progress only."""
    data = []
    for clip in _BOOKS:
        selected = [r for r in sea if int(r["clip"]) == clip]
        if not selected:
            continue
        source = _BOOKS[int(selected[0]["negative_audio"])]
        row = [f"{source} → {_BOOKS[clip]}"]
        for arm in _ARMS:
            plays = []
            for r in selected:
                if _false(r, arm):
                    scene = _SCENES.get((clip, int(r["line"])), "Progress only")
                    plays.append(f'<span class="warn">{scene} · line {int(r["line"])}</span>'
                                 f'<small>{float(r[arm + "_false_s"]):.3f} s</small>')
            row.append("".join(plays) or "Silent")
        data.append(row)
    return _table("Audio → selected book", data)


def _late_note(room):
    late = [r for r in room if r["Keen"] == "miss" and r["DABC"] == "miss-late"]
    if not late:
        return ""
    times = [float(r["DABC_ms"]) / 1000 for r in late]
    adults = sum(r["reader"] == "adult" for r in late)
    return (f'<p class="warn">The full tracker played on {len(late)} mixes where the baseline '
            f'stayed silent, {min(times):.2f}–{max(times):.2f} seconds after the first reader '
            f'finished. An adult finished first in {adults} of these mixes. These plays count '
            'as misses. The two-second rule uses reviewed timestamps for scoring. '
            'The tracker cannot use those timestamps to suppress a late play in the pod.</p>')


def _outcome(r, a):
    label = r[a]
    delay = r[a + "_ms"]
    if label == "ok":
        value = f'<strong>{_ms(delay)}</strong>'
    elif label in _EARLY:
        value = f'<span class="warn">{_ms(abs(float(delay)))} early</span>'
    elif label == "miss-late":
        value = f'<span class="warn">Late · {_ms(delay)}</span>'
    else:
        value = "No play"
    if _false(r, a):
        value += '<small class="warn">Wrong book fired</small>'
    return value


def _scene_rows(stories):
    for r in stories:
        clip, line = int(r["clip"]), int(r["line"])
        scene = _SCENES.get((clip, line), "Draft effect")
        label = f'{_BOOKS[clip]} · {line}<small>{scene}</small>'
        yield [label, *(_outcome(r, a) for a in _ARMS)]


def _breakdown(title, groups):
    out = []
    for label, totals in groups:
        row = [label]
        for t in totals:
            cell = _rate(int(t["hits"]), int(t["timed"]))
            cell += (f'<small>{int(t["premature"])} early · {int(t["misses"])} misses'
                     f'<br>{_ms(t["median_ms"])} · p95 {_ms(t["p95_ms"])}')
            if int(t["controls"]):
                cell += f'<br>{int(t["false"])} false / {int(t["controls"])}'
            row.append(cell + "</small>")
        out.append(row)
    return _table(title, out)


def render_report(out: Path, summary: list[dict], rows: list[dict]) -> None:
    """Write report.html next to the local CSVs, with no external resources."""
    idx = {(r["suite"], str(r["snr"]), r["group"], r["arm"]): r for r in summary}

    def totals(suite, group, level="all"):
        return [idx[suite, level, group, a] for a in _ARMS]

    sea = [r for r in rows if r["suite"] == "sea"]
    scenes = [r for r in sea if r["effect"]]
    room = [r for r in rows if r["suite"] == "room"]
    base = totals("room", "all")[0]
    parts = [_HEAD, '<h2 id="stories">Continuous stories</h2>',
             """<p>The six Southeast Asian recordings helped identify these matching problems.
These replays test the changes on familiar material. The draft effects form a subset
of the sentence results. Their timings are estimates. For each wrong-book control,
the same audio runs with a different story selected. Any play counts as false.</p>""",
             _comparison("Draft effects", totals("sea", "Draft effects"), scenes),
             _comparison("All sentences", totals("sea", "All sentences"), sea),
             '<h3>Sentence results by recording</h3>']
    books = ("Original three", "Pie story", "The Tortoise and the Hare", "A Scary Night",
             "Thomas", "Thomas 04", "Thomas 05", "Thomas 22")
    parts.append(_breakdown("Story", [(b, totals("sea", b)) for b in books
                                      if ("sea", "all", b, "Keen") in idx]))
    parts.extend(['<h2 id="scenes">Draft animation moments</h2>',
                  """<p>The table shows each hit delay or reason for missing the target window.
The wrong-book label describes a separate control replay.</p>""",
                  _table("Story and line", _scene_rows(scenes))])
    fruit = [r for r in scenes if int(r["clip"]) == 16 and int(r["line"]) in (1, 2)]
    if len(fruit) == 2:
        parts.append("<h3>Did the fruit cues play separately?</h3>"
                     "<p>Absolute decision times from the start of the recording.</p>")
        parts.append(_table("Pie story", [[_SCENES[16, int(r["line"])],
                       *(f'{float(r[a + "_s"]):.3f} s' if r[a + "_s"] not in ("", None)
                         else "No play" for a in _ARMS)] for r in fruit]))
    parts.extend(['<h2 id="wrong">Wrong-book controls</h2>',
                  '<p>Each row is one complete reading with a different book selected. '
                  'Times start at the beginning of the recording. A progress cue can fire '
                  'without an assigned animation.</p>', _wrong_books(sea),
                  f'<h2 id="room">{len(room):,} room mixes</h2>',
                  f'<p>The hit rate uses {int(base["timed"]):,} timed readings. '
                  f'{int(base["controls"]):,} stress controls and {int(base["untimed"]):,} '
                  'untimed readings are separate. The same source appears at three noise levels. '
                  'Each example has a single cue, so these mixes cannot test D’s protection '
                  'against competing cues or reuse across a book.</p>',
                  _comparison("Room mixes", totals("room", "all"), room),
                  _late_note(room),
                  '<h3>Noise levels</h3><p>A higher signal-to-noise ratio means clearer speech.</p>',
                  _breakdown("Signal to noise", [(s + " dB", totals("room", "all", s))
                              for s in ("25", "15", "5") if ("room", s, "all", "Keen") in idx])])
    controls = []
    for key, label in (("pre", "Cut before final word"), ("part", "Cut during final word"),
                       ("fresh-quiet", "Extra cut in quiet"), ("fresh-noise", "Extra cut in noise"),
                       ("late", "Late cut"), ("further", "Other cut positions"),
                       ("noise", "Cut with noise burst"), ("quieter", "Quieter burst"),
                       ("swap", "Different sentence")):
        group = "control " + key
        if ("room", "all", group, "Keen") in idx:
            controls.append([label, *(f'{int(t["false"])}/{int(t["controls"])}'
                                      for t in totals("room", group))])
    if controls:
        parts.extend(["<h3>Stress controls</h3><p>Most controls are artificial cuts. "
                      "False play counts on these examples do not predict how frequently "
                      "a live session will misfire.</p>", _table("False plays", controls)])
    readers = ("main", "extra", "adult", "child", "child 3-7", *(f"age {a}" for a in range(5, 11)))
    parts.extend(['<h2 id="ages">Room mixes by reader</h2>',
                  '<p>Reader groups overlap and reflect the first reader to finish. '
                  'The target age group in this corpus contains only ages five through seven.</p>',
                  _breakdown("Group", [(g.capitalize().replace("3-7", "5–7"), totals("room", g))
                              for g in readers if ("room", "all", g, "Keen") in idx]),
                  '<h2 id="paired">Paired changes</h2>',
                  """<p>Each pair compares the same examples. For hits, early, false and late plays,
the first number counts additions and the second counts removals. Shared hits were on time
with both versions. Slower counts those that took longer with the new version. The median
shift uses the individual differences across all shared hits. Positive values mean later plays.</p>""",
                  _paired("Draft effects", scenes), _paired("All sentences", sea),
                  _paired("Room mixes", room), "</main></body></html>"])
    (out / "report.html").write_text("\n".join(parts), encoding="utf-8")
