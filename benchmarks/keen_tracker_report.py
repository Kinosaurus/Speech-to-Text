"""Offline comparison of cue decisions. Only aggregates go into the HTML."""

from pathlib import Path


_ARMS = ("Keen", "ABC", "Guard")
_HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reading Pod · KeenASR tracker</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f6f7f4;color:#172e36;font:1rem/1.5 "Segoe UI",system-ui,sans-serif}
main{max-width:1100px;margin:auto;padding:3rem 4vw}
header{border-top:4px solid #166554;padding-top:1rem}
header b{color:#165e50;text-transform:uppercase;letter-spacing:.12em;font-size:.8rem}
h1,h2{letter-spacing:-.03em;line-height:1.15;margin:.6rem 0}
h1{font-size:clamp(2rem,5vw,3.4rem)}h2{margin-top:2.2rem;font-size:1.55rem}
p{max-width:84ch;margin:.6rem 0 1rem}
nav{display:flex;flex-wrap:wrap;gap:.45rem 1.3rem}
a{color:#105a50;text-underline-offset:.2em}
:focus-visible{outline:3px solid #994700;outline-offset:3px}
div{overflow:auto;border:1px solid #d2deda;border-radius:.65rem;background:white;margin:1rem 0}
table{width:100%;border-collapse:collapse;font-size:.95rem;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:.55rem .9rem;white-space:nowrap}
tr+tr{border-top:1px solid #e1e8e5}
th:first-child{text-align:left;white-space:normal}
thead{background:#203d42;color:#fff}
tbody th{font-weight:500}tbody tr:hover{background:#f1f6f4}
.compare th:first-child{width:31%}.compare td{width:23%}
.compare tr>:nth-child(2){background:#e6f4ed;color:#124f42}
.compare thead th:nth-child(2){background:#146453;color:#fff}
.compare em{font-style:normal;font-weight:700;color:#943919}
strong{font-size:1.2rem}small{display:block;color:#465b62;font-size:.84rem}
i{display:block;margin:.28rem 0;height:.36rem;background:#d6e0df;border-radius:.3rem;overflow:hidden}
i span{display:block;height:100%;background:#415f78}
td:nth-child(2) span{background:#17715d}td:nth-child(4) span{background:#705381}
@media(max-width:760px){th,td{padding:.5rem}main{padding:1.5rem 3vw}
table,small{font-size:.82rem}strong{font-size:1rem}}
@media print{body{background:white}main{padding:0}nav{display:none}div{overflow:visible}
thead,.compare thead th:nth-child(2){background:white;color:black}
tr{break-inside:avoid}h2{break-after:avoid}table,small{font-size:9pt}th,td{padding:4pt}}
</style></head><body><main>
<header><b>Reading Pod · Offline replay</b><h1>KeenASR tracker</h1>
<p><b>Keen</b> uses a dedicated KeenASR tracker. <b>ABC</b> is the Nemotron baseline with
Pasketti checks A+B+C. <b>Guard</b> adds optional Nemotron confirmation to Keen.</p>
<nav aria-label="Report sections"><a href="#paired">Shared hits</a><a href="#stress">Stress tests</a><a href="#noise">Noise</a>
<a href="#readers">Readers</a><a href="#method">Scoring</a>
<a href="summary.csv">Summary CSV</a><a href="trials.csv">Trials CSV</a></nav></header>"""

_METHOD = """<h2 id="method">How the replay works</h2>
<p>Each clip has one cue. Only the first play counts. A hit starts at the first reader’s
marked finish or up to 2 seconds later, including both endpoints. Earlier plays count as
premature. A later play or silence counts as a miss. Any play on a control is false.
Readings without a marked finish fall outside the hit rate.</p>
<p>Keen requires a matching ending without an incomplete-word marker and waits 320 ms
for revisions. Guard also requires a matching final word from the saved full Nemotron
stream, independent of Pasketti. For endings of three letters or fewer it checks the
preceding word too, when available.</p>
<p>The replay stops timers at the last available audio sample and never forces a final
transcript. Delays run from the marked finish to the decision on the audio clock.
Keen timestamps include browser callback scheduling. The baseline uses input positions
and omits GPU inference time. Neither measures microphone-to-projector latency.
A dash means no value was available.</p></main></body></html>"""


def _number(value):
    return f"{int(value):,}" if value != "" else "—"


def _delay(value):
    return f"{float(value):,.1f}".removesuffix(".0") + " ms" if value != "" else "—"


def _rate(row):
    pct = row["hit_pct"]
    if pct == "":
        return "—"
    return (f'<strong>{float(pct):.2f}%</strong>'
            f'<i aria-hidden="true"><span style="width:{float(pct)}%"></span></i>')


def _table(label, headings, rows):
    """Only accept static labels and numeric cells, never raw trial fields."""
    style = "compare" if headings[1:] == _ARMS else "paired"
    head = "".join(f'<th scope="col">{h}</th>' for h in headings)
    body = []
    for name, *values in rows:
        cells = "".join(f"<td>{v}</td>" for v in values)
        body.append(f'<tr><th scope="row">{name}</th>{cells}</tr>')
    return (f'<div role="region" aria-label="{label}" tabindex="0">'
            f'<table aria-label="{label}" class="{style}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def render_report(output_dir: Path, summary: list[dict], trials: list[dict]) -> None:
    """Write the aggregate report alongside summary.csv and trials.csv."""
    index = {(str(r["snr"]), r["group"], r["arm"]): r for r in summary}
    totals = [index["all", "all", arm] for arm in _ARMS]
    base = index["all", "all", "ABC"]
    parts = [_HEADER, '<h2>All mixes</h2>',
             f'<p>Each tracker faced {_number(base["trials"])} trials across repeated noise mixes. '
             f'The hit rate uses {_number(base["timed"])} timed readings. '
             'A hit means the tracker requested playback between the first reader’s finish and 2 seconds '
             'later, inclusive. Controls should stay silent.</p>']
    rows = [["Hit rate", *map(_rate, totals)]]
    if base["controls"] and int(base["controls"]):
        rows.append(["False play rate on controls",
                     *(f'<em>{int(r["false"]) / int(r["controls"]):.2%}</em>' for r in totals)])
    for label, key in (
        ("Hits", "hits"), ("Premature", "premature"),
        ("<small>Before the last word</small>", "before_last"),
        ("<small>During the last word</small>", "during_last"),
        ("Misses", "misses"), ("<small>Of those, played late</small>", "late"),
        (f'False plays / {_number(base["controls"])} controls', "false"),
        (f'Plays / {_number(base["untimed"])} untimed readings', "untimed_plays"),
        ("Median hit delay", "median_ms"), ("95th percentile hit delay", "p95_ms"),
    ):
        fmt = _delay if key.endswith("_ms") else _number
        rows.append([label, *(fmt(r[key]) for r in totals)])
    parts.append(_table("All mixes", ("Measure", *_ARMS), rows))

    parts.append("""<h2 id="paired">Shared hits</h2>
<p>Each row compares one tracker with ABC. Delay statistics use only trials where both
played on time. The shared trials can differ between rows.</p>""")
    headings = ["Tracker", "Tracker only", "ABC only", "Both hit", "Tracker median", "ABC median"]
    if "paired_delta_ms" in base:
        headings.append("Median difference")
        parts.append("<p>The median difference uses each trial’s tracker delay minus its ABC delay. "
                     "Positive values mean the tracker played later.</p>")
    pairs = []
    for arm in ("Keen", "Guard"):
        r = index["all", "all", arm]
        gained = sum(t[arm] == "ok" and t["ABC"] != "ok" for t in trials)
        lost = sum(t[arm] != "ok" and t["ABC"] == "ok" for t in trials)
        pairs.append([arm, _number(gained), _number(lost), _number(r["common_hits"]),
                      _delay(r["common_median_ms"]), _delay(r["baseline_common_median_ms"])])
        if "paired_delta_ms" in base:
            pairs[-1].append(_delay(r["paired_delta_ms"]))
    parts.append(_table("Paired comparison", headings, pairs))

    controls = [t for t in trials if t["group"] == "stress"]
    if controls:
        parts.append('<h2 id="stress">False plays on stress tests</h2>')
        rows = []
        for label, kinds in (
            ("Stopped before the last word", ("pre",)),
            ("Stopped during the last word", ("part",)),
            ("Extra clips cut during the last word", ("fresh-quiet", "fresh-noise")),
            ("Other cuts and noise bursts", ("late", "further", "quieter", "noise")),
            ("Different target sentence", ("swap",)),
        ):
            subset = [t for t in controls if t["kind"] in kinds]
            cells = [f'{sum(t[arm] == "false" for t in subset)} / {len(subset)}' for arm in _ARMS]
            rows.append([label, *cells])
        parts.append(_table("False plays by control type", ("Control", *_ARMS), rows))
        exact = sum(t["Keen"] == "false" and t["Keen_match"] == "exact" for t in controls)
        parts.append(f'<p>Of {_number(totals[0]["false"])} false Keen plays, {exact} followed '
                     'an exact, unmarked cue. The 320 ms wait catches some revisions. '
                     'It cannot confirm that the last sound was actually spoken.</p>')

    def breakdown(title, groups):
        rows = []
        for label, snr, group in groups:
            if (snr, group, "ABC") not in index:
                continue
            sub = [index[snr, group, arm] for arm in _ARMS]
            row = [f'{label}<small>{_number(sub[0]["timed"])} timed</small>']
            for r in sub:
                info = (f'{_number(r["hits"])} hits · {_number(r["premature"])} early'
                        f' · {_number(r["misses"])} misses')
                if r["controls"] and int(r["controls"]):
                    info += f'<br>{_number(r["false"])} false / {_number(r["controls"])} controls'
                if r["median_ms"] != "":
                    info += f'<br>{_delay(r["median_ms"])} median · {_delay(r["p95_ms"])} p95'
                row.append(f'{_rate(r)}<small>{info}</small>')
            rows.append(row)
        return _table(title, (title, *_ARMS), rows)

    parts.append("""<h2 id="noise">Room noise</h2>
<p>Higher signal-to-noise ratios mean clearer speech. Each bar spans 0 to 100% of timed readings.</p>""")
    parts.append(breakdown("Signal-to-noise ratio", [(f"{s} dB", s, "all") for s in ("25", "15", "5")]))
    parts.append("""<h2 id="readers">Recordings and readers</h2>
<p>These groups overlap across all noise mixes. Reader groups use whoever finished first.
The 3–7 group contains only ages 5–7. Only two speakers represent age 5.</p>""")
    groups = ["main", "extra", "adult", "child", "child 3-7"]
    ages = {int(g[4:]) for _, g, _ in index if g.startswith("age ") and g[4:].isdigit()}
    groups.extend(f"age {age}" for age in sorted(ages))
    parts.append(breakdown("Group", [(g.capitalize().replace("3-7", "3–7"), "all", g) for g in groups]))
    short = sum(bool(t["finish"]) and float(t["seconds"]) - float(t["finish"]) < 2 for t in trials)
    parts.append(f'<p>In {short:,} timed mixes the recording ends less than two seconds after '
                 'the first finish. Every tracker uses the same available audio. The corpus '
                 'informed development, so these results need confirmation on new readers.</p>')
    parts.append(_METHOD)
    (output_dir / "report.html").write_text("\n".join(parts), encoding="utf-8")
