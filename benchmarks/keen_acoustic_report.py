"""Render the one-cue acoustic replay as a local, aggregate-only report."""

from pathlib import Path
from statistics import median


_ARMS = ("Keen", "Cutoff", "Balanced", "Strict", "ABC")
_HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reading Pod · KeenASR acoustic checks</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f4f6f4;color:#182f37;font:1rem/1.5 "Segoe UI",system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:2.5rem 4vw}
header{border-top:4px solid #176955;padding-top:1rem}
header small{color:#12614f;text-transform:uppercase;letter-spacing:.13em;font-weight:700}
h1,h2{letter-spacing:-.03em;line-height:1.12;margin:.5rem 0}
h1{font-size:clamp(2rem,5vw,3.25rem)}h2{margin-top:2.25rem;font-size:1.6rem}
p{max-width:87ch;margin:.6rem 0 1rem}
nav{display:flex;flex-wrap:wrap;gap:.4rem 1.2rem}
a{color:#105c50;text-underline-offset:.2em}
:focus-visible{outline:3px solid #a24006;outline-offset:3px}
div{overflow:auto;border:1px solid #cfdbd9;border-radius:.7rem;background:white;margin:1rem 0}
table{width:100%;border-collapse:collapse;font-size:.95rem;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:.52rem .9rem;white-space:nowrap}
th:first-child{text-align:left;position:sticky;left:0;white-space:normal;background:inherit}
thead tr{background:#203d42;color:white}
tbody tr{background:white}tbody th{font-weight:500}
tbody tr+tr{border-top:1px solid #e2e9e7}tbody tr:hover{background:#f0f6f4}
.compare th:first-child{width:20%}.compare td{width:16%}
small{display:block;color:#455c65;font-size:.84rem}
strong{font-size:1.12rem;color:#105b4a}
i{display:block;height:.4rem;border-radius:.25rem;background:#dfe8e5;margin:.22rem 0;overflow:hidden}
i span{display:block;height:100%;background:#19725e}
.false{color:#953e13}.false span{background:#b35624}
@media(max-width:740px){main{padding:1.5rem 3vw}th,td{padding:.5rem}
table,small{font-size:.82rem}strong{font-size:1rem}th:first-child{min-width:7rem}}
@media print{body{background:white}main{padding:0}nav,i{display:none}div{overflow:visible}
thead tr{background:white;color:black}tr{break-inside:avoid}h2{break-after:avoid}
table,small{font-size:9pt}th,td{padding:4pt}th:first-child{position:static}}
</style></head><body><main>
<header><small>Reading Pod · Offline replay</small><h1>KeenASR acoustic checks</h1>
<p><b>Keen</b> uses the existing dedicated tracker. <b>Cutoff</b> checks the waveform alone.
<b>Balanced</b> adds a phonetic veto
and allows the cue through when the evidence is inconclusive. <b>Strict</b> requires
phonetic confirmation of the ending. <b>ABC</b> is the Nemotron baseline with
Pasketti checks A+B+C.</p>
<nav aria-label="Report sections"><a href="#paired">Changes from Keen</a>
<a href="#controls">Controls</a><a href="#timing">Sound prediction delay</a>
<a href="#noise">Noise</a><a href="#readers">Readers</a>
<a href="#split">Source split</a><a href="summary.csv">Summary CSV</a>
<a href="trials.csv">Private trials CSV</a></nav></header>"""


def _number(value):
    return f"{int(value):,}"


def _delay(value):
    return f"{float(value):,.1f}".removesuffix(".0") + " ms" if value != "" else "—"


def _rate(row, *, false=False):
    if false:
        if not int(row["controls"]):
            return "—"
        pct = 100 * int(row["false"]) / int(row["controls"])
    elif row["hit_pct"] != "":
        pct = float(row["hit_pct"])
    else:
        return "—"
    style = ' class="false"' if false else ""
    return (f'<strong{style}>{pct:.2f}%</strong>'
            f'<i{style} aria-hidden="true"><span style="width:{pct:.2f}%"></span></i>')


def _table(label, rows, headings=_ARMS):
    """Only format fixed labels and aggregate numbers, never raw trial text."""
    style = "compare" if headings == _ARMS else "paired"
    head = "".join(f'<th scope="col">{h}</th>' for h in (label, *headings))
    body = []
    for name, *values in rows:
        cells = "".join(f"<td>{v}</td>" for v in values)
        body.append(f'<tr><th scope="row">{name}</th>{cells}</tr>')
    return (f'<div role="region" aria-label="{label}" tabindex="0">'
            f'<table class="{style}" aria-label="{label}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def _changes(trials):
    rows = []
    for arm in _ARMS[1:]:
        gained = lost = prevented = added = 0
        delays = []
        for t in trials:
            old, new = t["Keen"], t[arm]
            gained += old != "ok" and new == "ok"
            lost += old == "ok" and new != "ok"
            prevented += old == "false" and new == "silent"
            added += old == "silent" and new == "false"
            if old == new == "ok":
                delays.append(float(t[arm + "_ms"]) - float(t["Keen_ms"]))
        rows.append([arm, *map(_number, (gained, lost, prevented, added, len(delays))),
                     _delay(median(delays) if delays else "")])
    return _table("Compared with Keen", rows, ("Hits gained", "Hits lost", "False plays<br>avoided",
                                              "False plays<br>added", "Shared hits", "Median shift"))


def render_report(output_dir: Path, summary: list[dict], trials: list[dict]) -> None:
    """Write report.html alongside the replay's summary.csv and private trials.csv."""
    index = {(str(r["snr"]), r["group"], r["arm"]): r for r in summary}
    totals = [index["all", "all", arm] for arm in _ARMS]
    base = totals[0]
    parts = [_HEADER, f'<h2>{_number(base["trials"])} saved mixes</h2>',
             f'<p>Each mix has one cue. Only the first play counts. A hit falls between the '
             f'first marked finish and 2 seconds later, inclusive. The hit rate uses '
             f'{_number(base["timed"])} timed readings. The {_number(base["untimed"])} '
             f'untimed readings and {_number(base["controls"])} stress controls are separate.</p>']
    rows = [["Hit rate", *map(_rate, totals)],
            ["False play rate on controls", *(_rate(r, false=True) for r in totals)]]
    for label, key in (
        ("Hits", "hits"), ("Premature plays", "premature"),
        ("<small>Before the last word</small>", "before_last"),
        ("<small>During the last word</small>", "during_last"),
        ("Misses", "misses"), ("<small>Played late</small>", "late"),
        ("<small>No play</small>", "no_play"), ("False plays on controls", "false"),
        ("Plays on untimed readings", "untimed_plays"),
        ("Median hit delay", "median_ms"), ("95th percentile hit delay", "p95_ms"),
    ):
        fmt = _delay if key.endswith("_ms") else _number
        rows.append([label, *(fmt(r[key]) for r in totals)])
    parts.append(_table("All mixes", rows))
    parts.append("""<p>Premature plays precede the finish. Misses include late plays and silence.
Delay runs from the finish to the playback decision on the audio clock for hits only.
It includes scheduled waits and excludes computation and hardware latency. A dash means
no estimate is available. Bars run from 0 to 100%.</p>
<h2 id="paired">Changes from Keen</h2>
<p>Each comparison uses the same mixes on both sides. The median shift is the median of
the individual delay differences on shared hits. Positive values mean a later play.</p>""")
    parts.append(_changes(trials))

    parts.append("""<h2 id="controls">False plays on stress controls</h2>
<p>Any play counts as false. The 630 controls come from 78 sources and include 612 synthetic
cuts. The counts below show false plays out of all mixes of each type.</p>""")
    rows = []
    for kind, label in (
        ("pre", "Cut before the last word"), ("part", "Cut during the last word"),
        ("fresh-quiet", "Extra cut, quiet"), ("fresh-noise", "Extra cut, noise"),
        ("late", "Late cut"), ("further", "Other cut positions"),
        ("noise", "Cut with noise burst"), ("quieter", "Cut with quieter burst"),
        ("swap", "Different target sentence"),
    ):
        group = "control " + kind
        if ("all", group, "Keen") in index:
            sub = [index["all", group, arm] for arm in _ARMS]
            rows.append([label, *(f'{_number(r["false"])} / {_number(r["controls"])}' for r in sub)])
    parts.append(_table("Control type", rows))

    parts.append("""<h2 id="timing">What if sound predictions arrive late?</h2>
<p>The main replay makes each phonetic result available when its audio window ends.
Here we add a fixed processing delay to every phonetic result. Keen callbacks
and the audio clock stay unchanged. These scenarios estimate sensitivity to processing
time. They do not measure live hardware performance.</p>""")
    rows = []
    for arm in ("Balanced", "Strict"):
        for lag in (0, 160, 320):
            name = f"{arm}_{lag}" if lag else arm
            r = index.get(("all", "all", name))
            if r:
                rows.append([arm, f"{lag} ms", *(_number(r[k]) for k in
                             ("hits", "premature", "false")), _delay(r["median_ms"]),
                             _delay(r["p95_ms"])])
    parts.append(_table("Mode", rows, ("Added time", "Hits", "Premature", "False plays",
                                        "Median", "p95")))
    parts.append("""<p>Both options reject a sustained abrupt drop in the audio.
Balanced also blocks a partial pronunciation or an unsupported word reported after
a pause. When sound evidence is missing it keeps the original 320 ms wait.
Strict waits up to 800 ms total for a matching pronunciation or ending.
For longer words the last two matching sounds can count, so a rhyme can pass.</p>""")

    def breakdown(title, groups):
        rows = []
        for label, level, group in groups:
            if (level, group, "Keen") not in index:
                continue
            sub = [index[level, group, arm] for arm in _ARMS]
            row = [f'{label}<small>{_number(sub[0]["timed"])} timed</small>']
            for r in sub:
                info = (f'{_number(r["hits"])} hits · {_number(r["premature"])} early'
                        f'<br>{_number(r["misses"])} misses ({_number(r["late"])} late)'
                        f'<br>{_delay(r["median_ms"])} · p95 {_delay(r["p95_ms"])}')
                if int(r["controls"]):
                    info += f'<br>{_number(r["false"])} false / {_number(r["controls"])} controls'
                row.append(f'{_rate(r)}<small>{info}</small>')
            rows.append(row)
        return _table(title, rows)

    parts.append("""<h2 id="noise">Room noise</h2>
<p>Higher signal-to-noise ratios mean clearer speech. Each example appears at all three levels.
The tables below show the median and 95th percentile (p95) of hit delays.</p>""")
    parts.append(breakdown("Signal-to-noise ratio", [(f"{s} dB", s, "all") for s in ("25", "15", "5")]))
    parts.append("""<h2 id="readers">Recordings and readers</h2>
<p>These groups overlap. Reader groups follow the first reader to finish.
The 3–7 group contains only ages 5–7.</p>""")
    groups = ["main", "extra", "adult", "child", "child 3-7", *(f"age {a}" for a in range(5, 11))]
    parts.append(breakdown("Group", [(g.capitalize().replace("3-7", "3–7"), "all", g) for g in groups]))
    parts.append("""<h2 id="split">Development and check sets</h2>
<p>A fixed hash of each source ID keeps related mixes together. Both sets come from the
same collection. This split cannot establish how well the trackers perform with new
readers or continuous books.</p>""")
    parts.append(breakdown("Source split", [("Development", "all", "development"),
                                            ("Check", "all", "check")]))
    parts.append("</main></body></html>")
    (output_dir / "report.html").write_text("\n".join(parts), encoding="utf-8")
