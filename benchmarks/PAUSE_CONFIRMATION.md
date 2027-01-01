# Confirming a cue at a speech pause

This single-sentence replay starts with Nemotron dual 160 ms, Pasketti-Phonetic
on existing speech pauses, and the abrupt-cutoff check from
[Pasketti checks](PASKETTI_CHECKS.md). The A, B and C labels below describe
the additions to that baseline.

* **A** accepts a whole normalized sentence agreed on by both Nemotron
  streams at a pause. A suffix alone cannot satisfy A.
* **B** requires the exact final word and ordered context in at least one
  Nemotron transcript at that pause. The final Pasketti word must have the
  expected pronunciation in broad phones.
* **C** also checks B on a later transcript update. Only the newest pause
  is eligible. Its original peak age plus the elapsed time in 20 ms frames
  must stay within the same 40-frame limit. C never schedules a timer.

## Integration in the offline replay

Create one `PauseConfirmation(sentence, expected_ending)` per cue. Set
`allow_revision=True` for A+B+C. Supply the final pronunciation from the
same dictionary as the phonetic matcher. Call `observe` at each change in
the paired transcripts or the pause evidence. Group simultaneous events
at their 16 kHz sample position. A pause contains the decoded final phones,
the one-based age of their last peak and at most eight seconds of immutable
mono PCM16 ending at that sample. Keep the buffer valid until the next
pause or close.

Give the original tracker priority at a tie. A successful check releases
once. Close the helper on a different release, skip, reset or manual jump.
The primary recognizer stays independent. A rejected check cannot veto it.

## Local evaluation

Run from the repository root with the private local replay scripts,
room mixes, paired histories, pronunciation resources and pause captures
available. These commands use the existing models' saved outputs.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_pause_confirmation.py
.\.venv\Scripts\python.exe -B output/pause-confirmation/replay.py
.\.venv\Scripts\python.exe -B output/pause-confirmation/stats.py
.\.venv\Scripts\python.exe -B output/pause-confirmation/report.py
```

The comparison verifies input fingerprints and current trigger timestamps.
The two-second rule applies only to scoring. Timely hits occur from the
first marked adult or child finish through two seconds later, inclusive.
Premature plays are separate from misses. Any play on a negative control
counts as false. The decision clock excludes computation and physical
output latency. These examples informed the design, so a fresh set is
needed to estimate performance on new readers.
