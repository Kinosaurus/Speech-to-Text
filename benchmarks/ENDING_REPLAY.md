# Reading Pod ending checks

This experiment adds optional ending checks to the existing Extra lenient
and acoustic replay. It has no effect
on the live panel. No private speech or model weights are included here.

## Reproduce the comparison

Run from the repository root with the private `output/room-eval` kit available.

```powershell
.\.venv\Scripts\python.exe -B -m benchmarks.replay_endings --pooled
```

The kit contains the timing and cue manifest in `jobs.json`, mixed mono 16 kHz
WAV files and their checksums in `gpu_jobs.json`, streaming Nemotron updates
in `streams`, and the original acoustic model outputs in `ctc.json` and
`ctc.npy`. The runner checks the audio hashes, recomputes pause windows,
replays confirmation and both candidate paths, and checks the original
timestamps against `results.json` if available. It writes per-clip attempts,
outcomes, group summaries and CPU timings under `endings`. Use `--out` to
keep runs separate.

The `--pooled` option treats all checkpoint texts, including the stress cues,
as one simulated book. The actual trials contain just one prompt per clip.
Use `--book PATH` with a JSON array of strings to provide a real checkpoint
list. Omit both flags for isolated cues. In the original comparison, `a_only` and
`ac_only` measure what happens with no competing lines available.

## Compare D and E across background levels

Use `--late` to run A+B against A+B+D+E with C disabled in both.
Supply the same checkpoint list at every level. Each mix needs its own
model captures. The private kit uses identical classroom noise excerpts
and speaker audio, changing only the relative level and applying a common
gain to prevent clipping.

```powershell
$kit = "output/room-eval"
foreach ($level in 5, 15, 25) {
    $source = if ($level -eq 15) { $kit } else { "$kit/snr$level" }
    .\.venv\Scripts\python.exe -B -m benchmarks.replay_endings --pooled --late --directory $source --out "$kit/sweep/$level"
    if ($LASTEXITCODE -ne 0) { throw "Replay failed at $level dB SNR" }
}
```

Smaller speech-to-background ratios mean a louder room. The `lost` and
`delayed` fields count changes to individual A+B hits for the late
comparison. The extra `current` row reproduces the original baseline for
quality control. Per-clip attempt logs retain rejected proposals as well
as eventual releases.

## Compare speech-aware pauses

The offline experiment keeps A+B+D+E and the dual Nemotron histories
fixed. It uses Silero v5 from the installed faster-whisper package
in `requirements/requirements-asr.txt`. All paths keep the 80 ms packet
clock and existing 160 ms hold on acoustic recoveries.

- **Before** uses the existing energy detector.
- **After** uses Silero speech probabilities on 32 ms frames. A score of
  0.5 enters speech and 0.35 maintains it. Four consecutive voiced frames
  arm the detector. After 200 ms without speech it submits a window on
  the next packet boundary. The first check is at or after 800 ms.
- **Hybrid** retains the energy checks and adds speech pauses more than
  320 ms after the previous check. It can request more acoustic inference.

Each input starts with empty recurrent state. The encoder batches
independent frames with 64 samples of preceding context. Scores are
consumed only after a frame arrives. Neither stream gets an end-of-file
flush. The planner compares a sample of schedules against packet-by-packet
inference before publishing them.

For each noise condition, use the corresponding private capture folder as
`--source`. For example, these commands describe the 15 dB run.

```powershell
.\.venv\Scripts\python.exe -B -m benchmarks.plan_speech_pauses --source output/room-eval --out output/room-eval/vad/15
```

Supply the source folder's `gpu_jobs.json` as `jobs.json` in the new
output folder and provide the same wav2vec2 weights used for the original
capture there. Run the capture step in the local PyTorch environment.

```powershell
python -m benchmarks.acoustic_capture --directory output/room-eval/vad/15 --plan output/room-eval/vad/15/plan.json
.\.venv\Scripts\python.exe -B -m benchmarks.replay_speech_pauses --level 15
```

The capture step computes only previously unseen window times. Never
overwrite the original acoustic capture with this partial one. The replay
checks the weights, hashes and schedules, combines both sets of windows
and verifies all baseline releases against the previous noise sweep.
For 5 and 25 dB use the corresponding numbered output folders and the
original `snr5` or `snr25` source. Compare first-reader results separately
because the age label belongs to the child even when the adult finished.

## Decision rules

- **Current** takes the first Extra lenient or relaxed acoustic release. The
  existing acoustic path already waits 160 ms after a qualifying pause.
- **A** measures a sudden drop near the most recent acoustic letter. It checks
  adjacent 10 ms windows within 40 ms of that letter, using only the audio
  already captured. The threshold is the larger of 15 dB and the recent
  95th-to-10th percentile level difference minus 3 dB. The level estimate
  uses 20 ms frames over at most five seconds. Ignore evidence older than
  two seconds.
- **B** checks lines of four or five words that differ only in their first
  word. Both Nemotron streams must agree on a weakly matching opening, and
  at least one must match the final three words. Reject a closer rival
  opening or a simultaneous conflict about the last word. The four observed
  wrong-sentence cases depend on alternatives supplied by the stress set.
- **C** compares the CTC probability of the full final word to proper
  prefixes of at least two letters. The most likely fragment must have
  probability at least 0.5 and odds of at least 100 to 1 against the full
  word. Known homophones are exempt. This tests acoustic letter evidence.
  It can confuse a child's pronunciation with a cutoff. No additional ASR
  model runs or lookahead are required.
- **D** checks for an ending added after at least 640 ms between
  transcript updates. Both preceding streams and the acoustic transcript
  must stop on the penultimate word. During the gap no complete 20 ms
  frame in the recent five seconds may exceed the 95th percentile level
  minus 6 dB.
- **E** requires a weak acoustic match to the last word and a delay from
  the latest acoustic letter to the first final-word update of at least
  800 ms for up to five words or 1,600 ms otherwise. Within 100 ms of
  that letter it compares the quietest of four 10 ms frames before a
  transition to the loudest of four after it. The full-band threshold is
  the larger of 10 dB and 40% of the recent level range. Above 1 kHz it
  is the larger of 15 dB and 50% of that range. Filtering uses SciPy.

D and E abstain if no acoustic snapshot is available or the last letter
is more than two seconds old. Check coverage alongside hit rates since
continuous room sound can prevent the detector from finding a pause.

A veto applies to both paths. A later proposal with new evidence can still
play. A rejection alone never creates a new timer or a new transcript.

## Scoring

Either reader can finish first. Successful hits are plays at or after the
estimated finish. The other timed categories are misses, plays before the
last word and plays during that word. Unknown finish times are reported
separately. Every play in a stress case counts as false.

Delay is the audio timestamp of a hit minus the estimated finish. The
stress cases lack a valid finish, so their times are measured from clip
start. CPU timings cover the check itself. They exclude model inference,
microphone capture, network transport and physical projection.

The 15 dB classroom mix was used to explore the rules. The other levels
measure sensitivity to noise on the same clips. The stress variants
also reuse source recordings. Use separate speakers, naturally unfinished words
and the actual book before drawing deployment conclusions.
