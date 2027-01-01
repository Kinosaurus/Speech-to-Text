"""Self-contained comparison of the 32 KeenASR rule combinations."""

from itertools import combinations
import json


def render_report(dest, summary):
    """Publish only aggregate numbers and group names, never cue text or audio."""
    fields = ("trials", "timed", "controls", "untimed", "untimed_plays", "hits",
              "gained", "lost", "premature", "late", "no_play", "false", "median_ms", "p95_ms")
    arms = {"".join(c) or "None" for n in range(6) for c in combinations("ABCDE", n)}
    data = {}
    for row in summary:
        groups = data.setdefault(row["suite"], {}).setdefault(str(row["snr"]), {})
        values = groups.setdefault(row["group"], {})
        if row["arm"] in values:
            raise ValueError("Duplicate combination in summary")
        values[row["arm"]] = {f: None if row[f] in ("", None) else float(row[f]) for f in fields}
    for suite in data.values():
        for groups in suite.values():
            if any(set(values) != arms for values in groups.values()):
                raise ValueError("Expected 32 combinations per group")
    encoded = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    (dest / "report.html").write_text(_PAGE.replace("__DATA__", encoded), encoding="utf-8")


_PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>KeenASR | 32 tracker combinations</title>
<style>
*{box-sizing:border-box}
:root{--ink:#182e33;--muted:#47626b;--teal:#006455;--line:#d6e1e0;--mint:#e0f2ed}
body{margin:0;color:var(--ink);font:15px/1.5 "Segoe UI",system-ui,sans-serif;background:#f5f8f7}
main{max-width:1480px;margin:auto;padding:26px clamp(12px,3vw,46px)}
header{display:flex;align-items:center;justify-content:space-between;gap:1em;flex-wrap:wrap}
h1{font-size:clamp(25px,3.5vw,36px);line-height:1.2;letter-spacing:-.03em;margin:5px 0}
p{margin:6px 0}small{color:var(--teal);text-transform:uppercase;font-weight:700;letter-spacing:.13em}
a{color:var(--teal);font-weight:600;text-underline-offset:3px}
details{margin:14px 0;background:white;border:1px solid var(--line);border-radius:10px;padding:12px 16px}
summary{cursor:pointer;font-weight:600;color:var(--teal)}
.guide{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:10px 26px;color:var(--muted)}
.guide b{color:var(--ink)}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:20px 0 10px}
button,select{font:inherit;color:inherit;background:white;border:1px solid var(--line);border-radius:6px;padding:7px 12px;cursor:pointer}
button:hover,select:hover{border-color:var(--teal)}
button[aria-pressed=true]{background:var(--teal);color:white;border-color:var(--teal)}
.filters{display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap;font-size:14px}
select{max-width:100%;margin-left:5px}
#scope{font-size:14px;color:var(--muted);margin:12px 0}
.frame{border:1px solid var(--line);border-radius:10px;background:white;overflow:auto;max-height:75vh}
table{font-size:14px;text-align:right;font-variant-numeric:tabular-nums;border-collapse:separate;border-spacing:0;width:100%;white-space:nowrap}
th,td{padding:7px 12px;border-bottom:1px solid #e5edeb}
th{text-align:left}
thead th{background:#233e47;color:white;height:34px;padding:0 10px;text-align:right}
thead tr:first-child th{text-align:center;background:#153038;font-size:13px}
thead th:first-child{text-align:left!important}
thead button{background:none;border:0;color:inherit;padding:0;font-size:13px;font-weight:600}
thead button:hover{text-decoration:underline}
thead th[aria-sort]{color:#a6f2db}
thead{position:sticky;top:0;z-index:3}
tr>:first-child{position:sticky;left:0;z-index:1}
tbody tr{background:white}
tbody tr:nth-child(2n){background:#f6f9f9}
tbody tr:hover{background:#e8efee}
tbody th{background:inherit}
tbody tr.base{background:var(--mint);color:#044c43;font-weight:700;position:sticky;top:68px;z-index:2}
.split{border-left:1px solid #bacccb}
.plus{color:#00694e;background:#e3f5ec;font-weight:600}
.minus{color:#9a4217;background:#fef0e7;font-weight:600}
footer{color:var(--muted);font-size:13px;margin-top:10px}
@media print{.frame{overflow:visible;max-height:none}main{padding:0}th,td,thead th{padding:3px}
table,thead button,thead tr:first-child th{font-size:9pt}nav,.filters,details,header a{display:none}
thead th{color:var(--ink)!important;background:#eee}thead,tbody tr.base,tr>:first-child{position:static}}
</style></head>
<body><main>
<header><div><small>Reading Pod &nbsp; / &nbsp; Offline replay</small>
<h1>KeenASR tracker comparison</h1>
<p>32 combinations &nbsp;·&nbsp; 6 continuous SEA readings &nbsp;·&nbsp; 4,239 room mixes &nbsp;·&nbsp; 2 s deadline</p></div>
<a download href="summary.csv">Download summary CSV</a></header>
<details><summary>What the rules and scores mean</summary>
<div class="guide"><div>
<p><b>None</b> keeps the original ordered matcher, acoustic cutoff check and 320 ms confirmation window. Each letter enables one additional rule.</p>
<p><b>A</b> allows a short gap inside a longer sentence.<br>
<b>B</b> allows a longer interruption or a restart.<br>
<b>C</b> allows a missing article or form of “be” in some short cues.<br>
<b>D</b> separates similar cues and prevents reuse of speech.<br>
<b>E</b> rejects stale B matches using earlier KeenASR or Nemotron + Pasketti completion evidence. It only acts when B is enabled.</p>
<p><b>Full E</b> uses all five rules. Each room mix has one cue, so only continuous readings can test competition between cues.</p>
</div><div>
<p><b>On time</b> means the first play fell between the first reader’s annotated finish and 2 seconds later, inclusive. A premature play came before the finish. A late play counts as a miss. No play means the checkpoint stayed silent.</p>
<p><b>False</b> counts releases on separate wrong-book controls for SEA and negative stress tests for room mixes. Untimed readings are excluded from timing scores. The draft animations are a subset of the SEA sentences.</p>
<p><b>Latency</b> measures time from the annotated finish to an on-time decision using the audio clock. The median and 95th percentile exclude live processing, projection and equipment delays.</p>
<p>The replay uses saved streaming updates and multi-word checkpoints. Each room example repeats at three noise levels. The six SEA stories informed development, so results may differ on new books or readers.</p>
</div></div></details>
<nav aria-label="Comparison views">
<button data-view="overview">Overview</button><button data-view="sea">SEA sentences</button>
<button data-view="effects">Draft animations</button><button data-view="room">Room mixes</button>
</nav>
<div class="filters">
<label hidden>Group<select id="group"></select></label><label hidden>Signal-to-noise ratio<select id="level"></select></label>
<label><input type="checkbox" id="diff"> Show changes from Full E</label>
</div>
<p id="scope" aria-live="polite"></p>
<div class="frame" tabindex="0" role="region" aria-label="Scrollable results">
<table aria-label="Rule combinations compared with Full E"><thead></thead><tbody></tbody></table>
</div>
<footer>Choose a column heading to sort. Full E stays at the top with its original values.
Green marks a better value and amber a worse one. A dash means the metric does not apply.
Latency is in milliseconds. Gained and lost count individual on-time checkpoints compared with Full E.</footer>
</main>
<script>
const data = __DATA__;
const $ = s => document.querySelector(s);
const group = $('#group'), level = $('#level'), delta = $('#diff'), full = 'ABCDE';
const format = n => n.toLocaleString('en-US',{maximumFractionDigits:2});
const names = {all:'All mixes',main:'Main recordings',extra:'Extra clips',stress:'Stress tests',
 child:'Children',adult:'Adults','child 3-7':'Children 3–7'};
const labels = {hits:'On time',premature:'Premature',late:'Late',false:'False',median_ms:'Median',
 p95_ms:'P95',no_play:'No play',gained:'Gained',lost:'Lost',untimed_plays:'Untimed plays'};
const positive = k => ['hits','gained'].includes(k);
const relative = k => ['gained','lost'].includes(k);
let view, sort, direction;
function options(select, keys, label) {
 select.replaceChildren(...keys.map(key => new Option(label(key),key)));
 select.parentElement.hidden = keys.length < 2;
}
function reset() {
 sort = -1; direction = 1;
 render();
 $('.frame').scrollTo(0,0);
}
function choose(next) {
 view = next;
 document.querySelectorAll('nav button').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.view===next)));
 const keys = Object.keys(data.sea.all), effects = key => key.startsWith('Effects') || key==='Draft effects';
 const groups = next==='room'?Object.keys(data.room.all):keys.filter(k=>effects(k)===(next==='effects'));
 options(group,next==='overview'?[]:groups,k=>names[k]||k);
 options(level,next==='room'?['all',...Object.keys(data.room).filter(k=>k!=='all').sort((a,b)=>b-a)]:[],
  k=>k==='all'?'All levels':k+' dB');
 reset();
}
function render() {
 const sea = data.sea.all, room = data.room.all.all;
 const overview = view==='overview', columns = [];
 const header = $('thead'), body = $('tbody');
 header.replaceChildren(); body.replaceChildren();
 const sections = header.insertRow(), titles = header.insertRow();
 function head(row, text, width=1) {
  const th = document.createElement('th');
  th.colSpan=width; th.textContent=text; th.scope=width>1?'colgroup':'col'; row.append(th);
  return th;
 }
 head(sections,'Rules');
 function block(name, values, keys) {
  head(sections,name,keys.length).className='split';
  keys.forEach((k,i)=>columns.push({k,values,split:i===0}));
 }
 if (overview) {
  const keys=['hits','late','premature','false','median_ms'];
  block('SEA sentences · '+sea['All sentences'][full].timed,sea['All sentences'],keys);
  block('Draft cues · '+sea['Draft effects'][full].timed,sea['Draft effects'],['hits','premature','false']);
  block('Room mixes · '+format(room[full].timed)+' timed',room,keys);
  $('#scope').textContent='SEA counts include separate wrong-book checks. The room tests include '+
   format(room[full].controls)+' negative controls and '+format(room[full].untimed)+' untimed readings. Select a view above for the full breakdown.';
 } else {
  const values=view==='room'?data.room[level.value][group.value]:sea[group.value];
  const f=values[full], title=names[group.value]||group.value;
  $('#scope').textContent=title+'  ·  '+format(f.timed)+' timed  ·  '+format(f.controls)+
   (view==='room'?' negative controls':' wrong-book checks')+'  ·  '+format(f.untimed)+' untimed';
  if (f.timed) {
   block('Timed readings',values,['hits','premature','late','no_play']);
   block('On time vs Full E',values,['gained','lost']);
  }
  if (f.controls) block('Controls',values,['false']);
  if (f.untimed) block('Unscored',values,['untimed_plays']);
  if (f.timed) block('Latency (ms)',values,['median_ms','p95_ms']);
 }
 function button(th,index,label) {
  const b=document.createElement('button');
  if (sort===index) th.setAttribute('aria-sort',direction===1?'ascending':'descending');
  b.textContent=label+(sort===index?(direction===1?' ↑':' ↓'):'');
  b.onclick=()=>{
   direction=sort===index?-direction:(index>=0 && positive(columns[index].k)?-1:1);
   sort=index; render(); $('.frame').scrollTop=0;
   $('thead').rows[1].cells[index+1].firstChild.focus();
  };
  th.append(b);
 }
 button(head(titles,''),-1,'Enabled');
 columns.forEach(({k,split},i)=>{
  const th=head(titles,''); if(split) th.className='split';
  button(th,i,labels[k]);
 });
 const arms = Object.keys(room).filter(a=>a!==full);
 const size = a=>a==='None'?0:a.length;
 const byName = (a,b)=>size(a)-size(b)||a.localeCompare(b);
 arms.sort((a,b)=>{
  if(sort===-1) return direction*byName(a,b);
  const {k,values}=columns[sort], av=values[a][k], bv=values[b][k];
  if(av===null||bv===null) return (av===null)-(bv===null);
  return direction*(av-bv)||byName(a,b);
 });
 for(const a of [full,...arms]) {
  const tr=body.insertRow(), base=a===full;
  if(base) tr.className='base';
  head(tr,base?'ABCDE · Full E':a).scope='row';
  for(const {k,values,split} of columns) {
   const cell=tr.insertCell(), v=values[a][k], ref=values[full][k];
   if(split) cell.className='split';
   if(v===null) {cell.textContent='—'; continue;}
   const change=v-ref, diff=delta.checked&&!base&&!relative(k)&&ref!==null;
   cell.textContent=diff?((change>0?'+':'')+format(change)):format(v);
   if(!base && ref!==null && change && k!=='untimed_plays') {
    cell.classList.add((change>0)===positive(k)?'plus':'minus');
   }
  }
 }
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>choose(b.dataset.view));
level.onchange=()=>{
 const chosen=group.value, keys=Object.keys(data.room[level.value]);
 options(group,keys,k=>names[k]||k);
 if(keys.includes(chosen)) group.value=chosen;
 reset();
};
group.onchange=reset; delta.onchange=render;
choose('overview');
</script></body></html>"""
