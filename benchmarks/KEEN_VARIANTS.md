# KeenASR book tracker replay

Run from the repository root in the Python environment used for the Reading Pod benchmarks.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_keen*.py"
.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_variants
```

This offline experiment uses the existing private kit. It needs the continuous SEA captures, checks, book manifests, draft assignments and timing table under `output/sea-continuous`, the room manifests under `output/room-eval`, paired streaming captures under `output/keen-room-2s`, the prior `output/keen-acoustic/trials.csv` and the original WAVs at the manifest paths. It runs without a microphone, SDK session or GPU.

## Versions

- **Keen** uses the prior per-sentence tracker with the acoustic cutoff check and a shared forward cursor.
- **D** compares competing cues, requires their distinguishing words and tracks used token spans across revisions.
- **DAB** adds recovery for one interior gap with intact phrases on either side (A) and bounded interruptions or restarts (B).
- **DABC** adds recovery of a missing article or form of “be” in certain three- and four-word cues (C).

Recovery only applies to the next two candidate sentences. All versions use the same 320 ms confirmation interval. At a given input sample, the last revised text takes precedence over a scheduled confirmation. Only audio up to that sample is available. The end of the file never forces a decision.

## Scoring and limits

A hit requires the first play to fall from the first reader's annotated completion through exactly two seconds later. Earlier plays are premature. Silence and plays over two seconds are misses. Ground truth is available only to the scorer, so a late play may still be heard in a live installation. Delays use the audio clock and omit model processing and hardware. Median and p95 cover hits only.

Each SEA recording has one continuous pass with its own book and one with a different book. All 48 sentences advance reading position. The 18 draft effects are a subset. The six stories helped motivate these changes, so their results are development evidence. The 1,413 room examples repeat at 25, 15 and 5 dB SNR. They each have one cue and cannot assess competition between scenes. Controls and readings without reviewed end times are counted separately.

The replay checks audio hashes, capture metadata and prior baseline release times. Read `output/keen-variants/report.html` for the comparison. The aggregate data is in `summary.csv`. Keep `sea.csv` and `trials.csv` private because they include book text or recording identifiers. The operator panel does not enable these variants.

## E experiment

After generating the four-version baseline, run `.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_e` from the same directory. This also requires the frozen `output/pause-confirmation/trials.csv`, continuous SEA `captures`, `abc.py` adapter and its local phonetic matcher. See `output/keen-e/report.html` and the private `vetoes.csv` event log.

The decoder context retains all the words. Only multi-word checkpoints are armed in both trackers. The continuous replay preserves original line numbers and uses the filtered one-based cue order internally. The room replay verifies every current decision against the saved DABC baseline. All three arms use DABC with the existing acoustic cutoff check.

- **Current** runs without E.
- **Keen-only E** records the first appearance of an exact cue in a live hypothesis, including a proposal that was later withdrawn or failed its cutoff check.
- **Full E** also accepts a time-stamped completion from Nemotron + Pasketti A+B+C. The room replay uses saved release times. Continuous stories replay the helper from the saved updates and pauses with the same multi-word cue list.

E applies only to B. At the original release deadline, the guard checks for an earlier completion of that cue more than two seconds ago. The proposed opening must have been present in the unchanged prefix since that completion. E leaves other matches and newly started attempts eligible. The helper never triggers playback or delays a decision. The guard has no access to reader annotations.

The separate scoring deadline uses the first annotated finish. A blocked play may become silence or be followed by a later match, so inspect the final release as well as each veto. The replay cannot establish live compute cost, GPU contention or hardware latency.

## All 32 combinations

After the E experiment, run `.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_combinations` from the repository root. Open `output/keen-combinations/report.html` to compare any rule combination with Full E. The aggregate numbers are in `summary.csv`. Keep the individual trial, SEA and veto logs private.

Each run keeps the same original ordered matcher, 320 ms confirmation interval, forward cursor, acoustic cutoff check and multi-word cue list. The labels show the enabled rules in alphabetical order. **None** uses the base matcher. **ABCDE** is Full E. In this comparison E always uses the full guard, including the helper. E only acts on B recoveries, and D can only affect clips with competing cues or previously consumed speech. The replay executes even the redundant combinations and checks those equivalences on individual decisions.

The runner verifies the all-off baseline against the original per-cue detectors, and ABCD and ABCDE against saved multi-word decisions, including wrong-book releases. Gained and lost count changes in individual on-time hits relative to Full E. A late release turning into silence lowers the late count without adding a hit. Only on-time hits contribute to median and p95 latency.

### Reference results

Use `overview.csv` for all 32 rows. The six continuous recordings have 45 multi-word sentences, including 17 draft animation cues. Each recording also ran against a wrong book. The room set has 3,522 timed readings, 630 negative controls and 87 untimed readings across three noise levels.

All 32 configurations had zero late SEA releases and one wrong-book sentence release. The SEA and room medians below are in milliseconds for on-time sentences.

| Rules | SEA hits | Draft hits | SEA premature | SEA median | Room hits | Room late | Room premature | Room false | Room median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **ABCDE (Full E)** | 34 | 15 | 1 | 561 | 2,127 | 176 | 12 | 124 | 502 |
| None | 29 | 10 | 2 | 554 | 2,119 | 176 | 12 | 124 | 502 |
| A | 30 | 11 | 2 | 561 | 2,121 | 176 | 12 | 124 | 502 |
| B | 31 | 12 | 2 | 554 | 2,123 | 193 | 12 | 124 | 502 |
| C | 30 | 11 | 2 | 561 | 2,121 | 176 | 12 | 124 | 502 |
| D | 30 | 11 | 1 | 553 | 2,119 | 176 | 12 | 124 | 502 |
| E | 29 | 10 | 2 | 554 | 2,119 | 176 | 12 | 124 | 502 |
| AB | 32 | 13 | 2 | 561 | 2,125 | 193 | 12 | 124 | 502 |
| AC | 31 | 12 | 2 | 568 | 2,123 | 176 | 12 | 124 | 502 |
| AD | 31 | 12 | 1 | 554 | 2,121 | 176 | 12 | 124 | 502 |
| AE | 30 | 11 | 2 | 561 | 2,121 | 176 | 12 | 124 | 502 |
| BC | 32 | 13 | 2 | 561 | 2,125 | 193 | 12 | 124 | 502 |
| BD | 32 | 13 | 1 | 553 | 2,123 | 193 | 12 | 124 | 502 |
| BE | 31 | 12 | 2 | 554 | 2,123 | 176 | 12 | 124 | 502 |
| CD | 31 | 12 | 1 | 554 | 2,121 | 176 | 12 | 124 | 502 |
| CE | 30 | 11 | 2 | 561 | 2,121 | 176 | 12 | 124 | 502 |
| DE | 30 | 11 | 1 | 553 | 2,119 | 176 | 12 | 124 | 502 |
| ABC | 33 | 14 | 2 | 568 | 2,127 | 193 | 12 | 124 | 502 |
| ABD | 33 | 14 | 1 | 554 | 2,125 | 193 | 12 | 124 | 502 |
| ABE | 32 | 13 | 2 | 561 | 2,125 | 176 | 12 | 124 | 502 |
| ACD | 32 | 13 | 1 | 561 | 2,123 | 176 | 12 | 124 | 502 |
| ACE | 31 | 12 | 2 | 568 | 2,123 | 176 | 12 | 124 | 502 |
| ADE | 31 | 12 | 1 | 554 | 2,121 | 176 | 12 | 124 | 502 |
| BCD | 33 | 14 | 1 | 554 | 2,125 | 193 | 12 | 124 | 502 |
| BCE | 32 | 13 | 2 | 561 | 2,125 | 176 | 12 | 124 | 502 |
| BDE | 32 | 13 | 1 | 553 | 2,123 | 176 | 12 | 124 | 502 |
| CDE | 31 | 12 | 1 | 554 | 2,121 | 176 | 12 | 124 | 502 |
| ABCD | 34 | 15 | 1 | 561 | 2,127 | 193 | 12 | 124 | 502 |
| ABCE | 33 | 14 | 2 | 568 | 2,127 | 176 | 12 | 124 | 502 |
| ABDE | 33 | 14 | 1 | 554 | 2,125 | 176 | 12 | 124 | 502 |
| ACDE | 32 | 13 | 1 | 561 | 2,123 | 176 | 12 | 124 | 502 |
| BCDE | 33 | 14 | 1 | 554 | 2,125 | 176 | 12 | 124 | 502 |

Full E had one premature sentence and one wrong-book release on a line without a draft animation. The draft cues had no premature, late or false releases and a median delay of 584 ms. E suppressed 17 late adult releases with no change in on-time matches. The timed 3–7 group contains ages 5–7 only. It improved from 1,102 to 1,105 of 1,836 between the base matcher and Full E. These are replay measurements on the audio clock. The same audio appears at multiple noise levels, and these stories informed development.
