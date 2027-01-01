"""Offline three-way comparison for the Keen restart experiment."""

from pathlib import Path
from statistics import median

from benchmarks.keen_variants_report import (
    _BOOKS, _EARLY, _SCENES, _false, _ms, _outcome, _rate, _table,
)


_ARMS = ("Current", "KeenE", "FullE")
_TITLES = ("Current", "Keen-only E", "Full E")
_HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Reading Pod · Late playback after restarts</title>
<style>
*{box-sizing:border-box}
body{margin:0;color:#162f3f;background:#f5f6f2;font:16px/1.5 "Segoe UI",system-ui,sans-serif}
main{max-width:1150px;margin:auto;padding:36px 4vw 64px}
header{border-top:5px solid #147669;padding-top:20px}
h1,h2,h3{line-height:1.14;letter-spacing:-.03em;margin:.4em 0}
h1{font-size:clamp(2rem,5vw,3.3rem)}h2{font-size:1.85rem;margin-top:1.45em}
h3{font-size:1.2rem;margin-top:1.4em}p{max-width:90ch;margin:.6em 0 .9em}
.tag{font-weight:700;color:#0d645a;letter-spacing:.13em;font-size:.8rem;text-transform:uppercase}
nav{display:flex;flex-wrap:wrap;gap:.35em 1.25em}
a{color:#065c55;text-underline-offset:4px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:1px;margin:1.25em 0 .65em;
border-radius:12px;border:1px solid #c9dad7;background:#c9dad7;overflow:hidden}
.grid div{padding:14px;background:#ebf4f0;font-size:.9rem}
.grid b,small{display:block}.grid b{font-size:1.08rem;color:#075c53}
small{color:#4a5d6c;font-size:.85rem;font-weight:400}
.wrap{overflow:auto;background:white;border-radius:11px;border:1px solid #ccd9db;margin:1em 0}
table{width:100%;border-collapse:collapse;font-size:.94rem;font-variant-numeric:tabular-nums}
th,td{padding:.55rem .82rem;text-align:right;white-space:nowrap}
thead tr{background:#203e4c;color:white}tbody tr{background:white}
tbody tr+tr{border-top:1px solid #e0ebea}tbody th{font-weight:550}
th:first-child{position:sticky;left:0;text-align:left;background:inherit;
white-space:normal;min-width:8rem}tbody tr:hover{background:#edf6f3}
tr:has(> :last-child:nth-child(4)) td{width:23%}
strong{color:#006257;font-size:1.05rem}.warn{color:#973b0c}
.bar{display:block;background:#e5eeeb;height:5px;border-radius:5px;overflow:hidden;margin-top:.35em}
.bar span{display:block;height:100%;background:#19765f}
details{margin:1em 0}summary{cursor:pointer;color:#0d635d;font-weight:600}
:focus-visible{outline:3px solid #b65215;outline-offset:3px}
@media(max-width:720px){main{padding:14px 3vw 32px}.grid{grid-template-columns:1fr}
th,td{padding:.45em}table,small{font-size:.82rem}strong{font-size:.95rem}}
@media print{body{background:white}main{padding:0}nav,.bar{display:none}
table,small,strong{font-size:9pt}th:first-child{position:static}
th,td{padding:4pt}.wrap{overflow:visible}thead tr{background:white;color:black}
h2,h3{break-after:avoid}tr{break-inside:avoid}}
</style></head><body><main>
<header><div class="tag">Reading Pod · Saved streaming updates</div>
<h1>Late playback after restarts</h1>
<p>Can the tracker suppress late plays while keeping the same on-time hits?
All three versions replayed the same audio and KeenASR updates, with multi-word checkpoints only.</p>
<nav aria-label="Sections"><a href="#room">Room mixes</a><a href="#late">Late plays</a>
<a href="#stories">Stories</a><a href="#wrong">Wrong books</a><a href="#paired">Paired changes</a>
<a href="#ages">Reader ages</a><a href="summary.csv">Summary CSV</a>
<a href="trials.csv">Private trials CSV</a></nav></header>
<div class="grid">
<div><b>Current</b>D+A+B+C with the audio cutoff check. B allows restarts and interruptions.</div>
<div><b>Keen-only E</b>Checks whether an earlier Keen partial already contained the exact full cue.</div>
<div><b>Full E</b>Also checks saved Nemotron + Pasketti A+B+C decisions for the same cue.</div>
</div>
<p>E blocks a restart or interruption match if it reuses an opening from before an earlier
completion of that cue, and that completion is more than two seconds old. It never waits for
another result. A new attempt or a regular match can still play.</p>
<small>The scorer counts the first play from the annotated finish through +2 seconds as a hit.
Earlier plays are premature. Silence and plays after +2 seconds count as misses. The tracker
does not see the annotations. Latency uses the audio clock and includes scheduled waits.
Median and 95th percentile (p95) cover hits only. Live processing costs of running both recognisers,
microphone delay and projector delay remain unmeasured.</small>"""


def _compare(title, totals):
    rows = [["On time", *(_rate(int(r["hits"]), int(r["timed"])) for r in totals)]]
    for label, field in (("Premature", "premature"), ("Misses", "misses"),
                         ("<small>Late plays</small>", "late"),
                         ("<small>No play</small>", "no_play"),
                         ("Median latency", "median_ms"), ("p95 latency", "p95_ms")):
        rows.append([label, *(_ms(r[field]) if field.endswith("_ms") else f"{int(r[field]):,}"
                              for r in totals)])
    rows.append(["False plays on controls", *(f'{r["false"]}/{r["controls"]}' for r in totals)])
    if int(totals[0]["untimed"]):
        rows.append(["Plays on untimed readings",
                     *(f'{r["untimed_plays"]}/{r["untimed"]}' for r in totals)])
    return _table(title, rows, _TITLES)


def _detail(title, groups):
    def cell(r):
        controls = f'<br>{r["false"]}/{r["controls"]} false' if int(r["controls"]) else ""
        return (_rate(int(r["hits"]), int(r["timed"]))
                + f'<small>{r["premature"]} early · {r["late"]} late · {r["no_play"]} silent'
                  f'<br>{_ms(r["median_ms"])} · p95 {_ms(r["p95_ms"])}{controls}</small>')

    return _table(title, [[label, *map(cell, group)] for label, group in groups], _TITLES)


def _late(room):
    old = [r for r in room if r["DABC"] == "miss-late" and r["Keen"] == "miss"]
    late = [r for r in room if r["Current"] == "miss-late"]
    gained = [r for r in room if r["DABC"] == "ok" and r["Keen"] != "ok"]
    moved = [r for r in late if any(r[a] == "miss-late" and r[a + "_ms"] != r["Current_ms"]
                                    for a in _ARMS[1:])]
    changed = ""
    if moved:
        changed = ('<h3>Late plays whose timing changed</h3>'
                   '<p class="warn">Blocking a restart leaves the checkpoint available. '
                   'A subsequent ordinary match can play later. These delays are measured '
                   'from the first reader’s finish and fall outside the on-time latency statistics.</p>'
                   + _table("Mix and noise level",
                            [[f'Mix {int(r["i"])} · {int(r["snr"])} dB',
                              *(_outcome(r, a) for a in _ARMS)] for r in moved], _TITLES))

    def count(label, rows, status):
        return [label, *(f"{sum(r[a] == status for r in rows)}/{len(rows)}" for a in _ARMS)]

    metrics = [count("Targeted late plays → silent", old, "miss"),
               count("Targeted late plays → still late", old, "miss-late"),
               count("Prior additional hits kept", gained, "ok"),
               count("All current late plays → silent", late, "miss"),
               count("All current late plays → still late", late, "miss-late")]
    return (f'<h2 id="late">What happened to the {len(old)} extra late plays?</h2>'
            f'<p>These mixes were silent under the earlier Keen + cutoff tracker and late under '
            f'D+A+B+C. They represent {len({r["i"] for r in old})} source recordings. The earlier '
            f'comparison also found {len(gained)} additional on-time hits. Suppressing a late play '
            'prevents an effect while leaving the result a miss.</p>'
            + _table("Room comparison", metrics, _TITLES)
            + '<details><summary>Inspect each targeted mix</summary>'
            + _table("Mix and noise level",
                     [[f'Mix {int(r["i"])} · {int(r["snr"])} dB',
                       *(_outcome(r, a) for a in _ARMS)] for r in old], _TITLES)
            + '</details>' + changed)


def _wrong_books(sea):
    data = []
    for clip, book in _BOOKS.items():
        lines = [r for r in sea if int(r["clip"]) == clip]
        if not lines:
            continue
        row = [f'{_BOOKS[int(lines[0]["negative_audio"])]} → {book}']
        for a in _ARMS:
            plays = []
            for r in lines:
                if _false(r, a):
                    i = int(r["line"])
                    role = _SCENES.get((clip, i), "Animation") if r["effect"] else "Progress only"
                    plays.append(f'<span class="warn">{role} · line {i}</span>'
                                 f'<small>{float(r[a + "_false_s"]):.3f} s</small>')
            row.append("".join(plays) or "Silent")
        data.append(row)
    return _table("Audio → selected book", data, _TITLES)


def _paired(label, rows):
    data = []
    for i, j in ((0, 1), (0, 2), (1, 2)):
        a, b = _ARMS[i], _ARMS[j]

        def delta(test):
            pairs = [(test(r, a), test(r, b)) for r in rows]
            return f'+{pairs.count((False, True))} / −{pairs.count((True, False))}'

        shifts = [float(r[b + "_ms"]) - float(r[a + "_ms"]) for r in rows
                  if r[a] == r[b] == "ok"]
        data.append([f'{_TITLES[j]}<small>vs {_TITLES[i]}</small>',
                     delta(lambda r, arm: r[arm] == "ok"),
                     delta(lambda r, arm: r[arm] in _EARLY),
                     delta(lambda r, arm: r[arm] == "miss-late"), delta(_false),
                     len(shifts), sum(d > 0 for d in shifts), _ms(median(shifts) if shifts else "")])
    return _table(label, data, ("On time", "Early", "Late", "False", "Shared hits", "Slower", "Median shift"))


def render_report(out: Path, summary: list[dict], rows: list[dict]) -> None:
    """Write an offline report without including trial text or speaker identifiers."""
    idx = {(r["suite"], str(r["snr"]), r["group"], r["arm"]): r for r in summary}

    def totals(suite, group, snr="all"):
        return [idx[suite, snr, group, arm] for arm in _ARMS]

    room = [r for r in rows if r["suite"] == "room"]
    sea = [r for r in rows if r["suite"] == "sea"]
    effects = [r for r in sea if r["effect"]]
    overview = totals("room", "all")
    base = overview[0]
    parts = [_HEAD, f'<h2 id="room">{len(room):,} room mixes</h2>',
             f'<p>Each recording appears at three noise levels. The hit rate uses '
             f'{int(base["timed"]):,} timed readings. The {base["controls"]} stress controls '
             f'and {base["untimed"]} readings without a reviewed finish are separate. '
             'Each mix has one checkpoint.</p>',
             _compare("Room mixes", overview), _late(room),
             '<h3>Room noise</h3><p>Higher signal-to-noise ratios indicate clearer speech.</p>',
             _detail("Signal to noise", [(s + " dB", totals("room", "all", s))
                                         for s in ("25", "15", "5")])]
    controls = []
    for key, label in (("pre", "Cut before final word"), ("part", "Cut during final word"),
                       ("fresh-quiet", "Extra cut in quiet"), ("fresh-noise", "Extra cut in noise"),
                       ("late", "Late cut"), ("further", "Other cut positions"),
                       ("noise", "Cut with noise burst"), ("quieter", "Quieter burst"),
                       ("swap", "Different sentence")):
        group = "control " + key
        if ("room", "all", group, "Current") in idx:
            controls.append([label, *(f'{r["false"]}/{r["controls"]}' for r in totals("room", group))])
    books = ("Original three", "Pie story", "The Tortoise and the Hare", "A Scary Night",
             "Thomas", "Thomas 04", "Thomas 05", "Thomas 22")
    scenes = []
    for r in effects:
        clip, line = int(r["clip"]), int(r["line"])
        label = f'{_BOOKS[clip]} · {line}<small>{_SCENES.get((clip, line), "Draft effect")}</small>'
        scenes.append([label, *(_outcome(r, a) for a in _ARMS)])

    parts.extend(['<details><summary>False plays by stress control</summary>'
                  '<p>Most controls contain deliberately cut speech. False play rates here '
                  'cannot predict how often the live pod will misfire.</p>',
                  _table("False plays", controls, _TITLES), '</details>',
                  '<h2 id="stories">Six continuous SEA readings</h2>',
                  f'<p>Three one-word lines remain in the recognition text but cannot trigger. '
                  f'The {len(effects)} draft animations are a subset of the {len(sea)} '
                  'multi-word checkpoints. The same material informed the design of these changes. '
                  'Sentence finish times are estimates.</p>',
                  _compare("Draft animations", totals("sea", "Draft effects")),
                  _compare("All eligible checkpoints", totals("sea", "All sentences")),
                  '<h3>Checkpoints by recording</h3>',
                  _detail("Book", [(b, totals("sea", b)) for b in books
                                   if ("sea", "all", b, "Current") in idx]),
                  '<details><summary>Timing of each draft animation</summary>',
                  _table("Original line", scenes, _TITLES), '</details>',
                  '<h2 id="wrong">Wrong-book controls</h2>',
                  '<p>Each row pairs one complete reading with another book. Any trigger is false. '
                  'Times start at the beginning of the recording. Progress-only checkpoints have '
                  'no animation.</p>', _wrong_books(sea),
                  '<h2 id="paired">Paired changes</h2>',
                  '<p>Each row compares the same trials. Plus counts added events and minus counts '
                  'removed events. Shared hits were on time in both versions. Slower counts those '
                  'whose latency increased. The median shift is the median of individual changes.</p>',
                  _paired("Draft effects", effects), _paired("All eligible checkpoints", sea),
                  _paired("Room mixes", room)])
    readers = ("main", "extra", "adult", "child", "child 3-7", *(f"age {i}" for i in range(5, 11)))
    parts.extend(['<h2 id="ages">Room mixes by reader</h2>',
                  '<p>The first reader to finish determines the reader group. Groups overlap. '
                  'Timed child readings begin at age five in these mixes.</p>',
                  _detail("Reader or set", [(g.capitalize().replace("3-7", "5–7"), totals("room", g))
                                            for g in readers if ("room", "all", g, "Current") in idx]),
                  '</main></body></html>'])
    (out / "report.html").write_text("\n".join(parts), encoding="utf-8")
