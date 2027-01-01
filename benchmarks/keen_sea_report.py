"""Local SEA checkpoint comparison. The HTML never includes cue or transcript text."""

from collections import Counter
from html import escape
from pathlib import Path
from statistics import median

from benchmarks.replay_keen_tracker import percentile


ARMS = ("Cutoff", "Sound")
TITLES = ("Keen + cutoff", "Keen + cutoff + sound probabilities")
KINDS = {"reading": "Story", "cut": "Cut", "distractor": "Unrelated", "flagged": "Excluded",
         "untimed": "Adult", "classroom": "Classroom"}
LABELS = {"ok": "Hit", "early": "Premature", "miss-late": "Late", "miss": "Miss",
          "false": "False play", "silent": "Silent", "untimed-play": "Play",
          "untimed-silent": "Silent"}

HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reading Pod · Southeast Asian recordings</title>
<style>
*{box-sizing:border-box}
body{background:#f4f6f3;color:#182f37;font:1rem/1.5 "Segoe UI",system-ui,sans-serif;margin:0}
main{max-width:1120px;margin:auto;padding:2.25rem 4vw}
header{border-top:4px solid #135d53;padding-top:1rem}
header small{color:#12604f;letter-spacing:.13em;text-transform:uppercase;font-weight:700}
h1,h2{letter-spacing:-.03em;line-height:1.15;margin:.55rem 0}
h1{font-size:clamp(2rem,5vw,3rem)}h2{margin-top:2.1rem;font-size:1.55rem}
p{max-width:88ch;margin:.6rem 0 1rem}nav{display:flex;gap:.4rem 1.2rem;flex-wrap:wrap}
a{color:#105c50}a:focus-visible{outline:3px solid #a24006;outline-offset:3px}
.wrap{overflow:auto;border:1px solid #cfdbd9;border-radius:.7rem;background:white;margin:1rem 0}
table{width:100%;border-collapse:collapse;font-size:.95rem;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:.55rem .9rem;white-space:nowrap}
th:first-child{text-align:left;position:sticky;left:0;white-space:normal;background:inherit}
thead tr{background:#203d42;color:white}tbody tr{background:white}tbody th{font-weight:500}
tbody tr+tr{border-top:1px solid #e2e9e7}tbody tr:hover{background:#eff6f3}
small{display:block;color:#465c65;font-size:.86rem}
strong{font-size:1.1rem;color:#105b4a}
.bar{display:block;height:.4rem;border-radius:.25rem;background:#dfe8e5;margin:.28rem 0;overflow:hidden}
.bar span{display:block;height:100%;background:#19725e}
.risk strong{color:#953e13}.risk .bar span{background:#b35624}
.summary td{width:32%}.summary thead th{white-space:normal}
@media(max-width:740px){main{padding:1.5rem .8rem}th,td{padding:.5rem}
table,small{font-size:.82rem}strong{font-size:1rem}th:first-child{min-width:7rem}}
@media print{body{background:white}main{padding:0}nav,.bar{display:none}.wrap{overflow:visible}
thead tr{background:white;color:black}tr{break-inside:avoid}h2{break-after:avoid}
table,small{font-size:9pt}th,td{padding:4pt}th:first-child{position:static}}
</style></head><body><main>
<header><small>Reading Pod · Private offline replay</small>
<h1>Southeast Asian recordings</h1>
<p>Both trackers start with the same KeenASR sentence proposals and check the waveform
for an abrupt cutoff. The second also uses sound probabilities to check the end of
the last word. Each case tests one known target. Only the first play counts.</p>
<nav><a href="#books">By recording</a><a href="#controls">False triggers</a>
<a href="#other">Other speech</a><a href="#changes">Changed decisions</a>
<a href="summary.csv">Summary CSV</a><a href="trials.csv">Private trials CSV</a></nav></header>"""


def _table(label, rows, headings=TITLES):
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in (label, *headings))
    body = "".join(f'<tr><th scope="row">{escape(str(name))}</th>'
                   + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"
                   for name, *cells in rows)
    style = "summary" if headings == TITLES else "detail"
    return (f'<div class="wrap" tabindex="0" role="region" aria-label="{escape(label)}">'
            f'<table class="{style}" aria-label="{escape(label)}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def _ms(n):
    return "—" if n in ("", None) else f"{float(n):,.1f}".removesuffix(".0") + " ms"


def _rate(n, total, risk=False):
    if not total:
        return "—"
    pct = 100 * n / total
    return (f'<div class="{"risk" if risk else "rate"}"><strong>{n} / {total}</strong>'
            f' · {pct:.1f}%<span class="bar" aria-hidden="true">'
            f'<span style="width:{pct:.2f}%"></span></span></div>')


def _stats(rows, arm):
    counts = Counter(r[arm] for r in rows)
    delays = [float(r[arm + "_ms"]) for r in rows if r[arm] == "ok"]
    return [_rate(counts["ok"], len(rows)), counts["early"], counts["miss"] + counts["miss-late"],
            counts["miss-late"], _ms(percentile(delays)), _ms(percentile(delays, .95))]


def _timed(rows):
    labels = ("Timely hits", "Premature plays", "Misses", "Of which late", "Median hit delay",
              "95th percentile hit delay")
    return _table("Timed cases", zip(labels, *(_stats(rows, arm) for arm in ARMS)))


def _by_book(rows):
    for book in dict.fromkeys(r["book"] for r in rows):
        yield book, [r for r in rows if r["book"] == book]


def _recording(rows, arm):
    hit, early, missed, late, mid, tail = _stats(rows, arm)
    return (f"{hit}<small>{early} premature · {missed} missed ({late} late)"
            f"<br>Median {mid} · p95 {tail}</small>")


def _result(r, arm):
    label = LABELS[r[arm]]
    if r[arm + "_ms"] not in ("", None):
        label += " · " + _ms(r[arm + "_ms"])
    return label


def render_report(out: Path, rows: list[dict]) -> None:
    """Render all paired outcomes without exporting reference or hypothesis text."""
    stories = [r for r in rows if r["kind"] == "reading"]
    shared = [float(r["Sound_ms"]) - float(r["Cutoff_ms"]) for r in stories
              if r["Cutoff"] == r["Sound"] == "ok"]
    lost = sum(r["Cutoff"] == "ok" and r["Sound"] != "ok" for r in stories)
    gained = sum(r["Cutoff"] != "ok" and r["Sound"] == "ok" for r in stories)
    parts = [HEADER, f"<h2>{len(stories)} story checkpoints</h2>",
             """<p>A timely play falls between the estimated sentence finish and two seconds
later, inclusive. Anything earlier is premature. Silence and later plays count as misses.
Latency covers timely hits only and uses the input sample clock. It includes scheduled
waits. Live computing, microphone and projection delays remain unmeasured.</p>""",
             _timed(stories),
             f"<p>The additional check gained <b>{gained}</b> timely hits and lost <b>{lost}</b>. "
             f"Median delay change on {len(shared)} shared hits was "
             f"<b>{_ms(median(shared) if shared else '')}</b>. A dash means no estimate.</p>",
             '<h2 id="books">By recording</h2>',
             _table("Story", ([name, *(_recording(group, a) for a in ARMS)]
                              for name, group in _by_book(stories))),
             """<p>The original three clips carry regional labels. Thomas 04 and 05 share
a reader and session, with reference wording estimated by listening. Thomas 22 has
five visible sentences. Adult help and uncertain word boundaries limit conclusions
about independent readers. These trials do not test progression through a whole book.</p>
<h2 id="controls">False triggers</h2>
<p>Any play on a control counts as false. Artificial cuts test unfinished sentences.
They may be easier to detect than natural hesitation. Nonoverlapping excerpts from
two other recordings test unrelated storytelling and picture naming. The excerpts
share sources and cannot establish a false trigger rate per live session.</p>"""]
    controls = []
    for kind, label in (("cut", "Synthetic cuts"), ("distractor", "Unrelated speech")):
        subset = [r for r in rows if r["kind"] == kind]
        for name, group in [(label, subset), *_by_book(subset)]:
            controls.append([name, *(_rate(sum(r[a] == "false" for r in group), len(group), True)
                                      for a in ARMS)])
    parts.append(_table("False plays", controls))
    excluded = [r for r in rows if r["kind"] == "flagged"]
    if excluded:
        parts.append("<p>One unrelated segment exceeded the recognizer shutdown limit. "
                     "It is excluded above. Including the first attempt would give "
                     + " and ".join(f'{sum(r[a] == "false" for r in rows if r["kind"] in ("distractor", "flagged"))}/48'
                                    for a in ARMS) + " false plays respectively.</p>")
    parts.append("""<h2 id="other">Other Singapore speech</h2>
<p>These separate checks cover adult scripted prompts and classroom conversation.
Adult prompts have no verified finish time, so only plays are counted. The classroom
turns share one source. Their timing comes from transcript boundaries.</p>""")
    adults = [r for r in rows if r["kind"] == "untimed"]
    parts.append(_table("Adult plays", ([book, *(_rate(sum(r[a] == "untimed-play" for r in group),
                                                     len(group)) for a in ARMS)]
                                        for book, group in _by_book(adults))))
    classroom = [r for r in rows if r["kind"] == "classroom"]
    parts.extend([f"<h3>Classroom conversation · {len(classroom)} turns</h3>", _timed(classroom)])
    parts.extend(["""<h2>When the sound check could act</h2>
<p>The extra model sees up to three seconds of audio ending 80 ms after Keen proposes
the sentence. The remaining 240 ms of the usual wait is the processing budget.
The check blocks a play only if an unfinished version of the last word contains
at least two sounds, has at least 50% probability on that segment and is at least
100 times as likely as the complete word. Late or uncertain evidence leaves
the original decision alone.</p>"""])
    activity = []
    for kind, label in (("reading", "Stories"), ("cut", "Synthetic cuts"),
                        ("distractor", "Unrelated speech"), ("untimed", "Adult reading"),
                        ("classroom", "Classroom")):
        attempts = [r for r in rows if r["kind"] == kind and r["reason"] != "no check"]
        counts = Counter(r["reason"] for r in attempts)
        other = len(attempts) - sum(counts[k] for k in ("supported", "partial", "late"))
        activity.append([label, len(attempts), counts["supported"], counts["partial"],
                         other, counts["late"]])
    parts.append(_table("Input", activity, ("Checked", "Supported", "Blocked",
                                           "Inconclusive", "Late result")))
    failed = [r for r in rows if r["kind"] == "cut" and r["Sound"] == "false"]
    if failed and "prefix_probability" in failed[0]:
        def mass(r, key):
            value = r[key]
            if value == "" or (key == "prefix_probability" and r["reason"] == "too short"):
                return "—"
            return "&lt;0.01%" if float(value) < .0001 else f"{float(value):.2%}"
        parts.append("""<h3>Unfinished sentences that still played</h3>
<p>These numbers are probabilities of particular sound sequences on the final
segment. They do not estimate the chance that a child finished the sentence.
Very short words lack a two-sound unfinished form.</p>""")
        parts.append(_table("Recording and sentence", [
            [f'{escape(str(r["book"]))} · {r["idx"]}', mass(r, "prefix_probability"),
             mass(r, "full_probability"), escape(str(r["reason"]))] for r in failed],
            ("Best unfinished form", "Full word", "Result")))
    changes = []
    for r in rows:
        if r["Cutoff"] != r["Sound"] or r["Cutoff_ms"] != r["Sound_ms"]:
            changes.append([f'{KINDS[r["kind"]]} · {r["book"]} · {r["idx"]}',
                            *(_result(r, a) for a in ARMS), escape(str(r["reason"]))])
    parts.append(f'<h2 id="changes">Changed decisions · {len(changes)}</h2>')
    if changes:
        parts.append(_table("Case", changes, (*TITLES, "Sound check")))
    else:
        parts.append("<p>All outcome labels and recorded delays were the same.</p>")
    parts.append("</main></body></html>")
    (out / "report.html").write_text("\n".join(parts), encoding="utf-8")
