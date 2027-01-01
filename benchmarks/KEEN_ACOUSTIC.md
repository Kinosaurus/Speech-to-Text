# Checking the final word of a KeenASR cue

This offline experiment extends the [dedicated KeenASR tracker](KEEN_TRACKER.md).
The operator panel, model weights and session handoff are unchanged. The
acoustic trackers never consume Nemotron text. The comparison uses the saved
Nemotron + Pasketti A+B+C decision times.

## Run locally

Use the client environment with NumPy, SciPy and cmudict installed. From
the repository root run

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_keen*.py"
.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_acoustic
```

In addition to the original [room replay inputs](KEEN_TRACKER.md), keep the
following private files under `output`.

* `keen-dedicated/trials.csv` supplies frozen labels and baseline times.
* `room-eval` contains the three sets of original mixed WAVs at their job paths
  and `vad/{snr}/plan.json` with speech pause positions.
* `pasketti-ab/phones{snr}.json` contains independent Pasketti-Phonetic pause
  predictions and last-phone ages for 25, 15 and 5 dB.

The replay checks PCM checksums, cue and job identity, segment times, baseline
decisions and mix coverage. It writes `report.html`, `summary.csv` and a private
`trials.csv` under `output/keen-acoustic`. Keep the private input and output
files local. No SDK, recording, network or fresh decoding is involved.

## Tracker contract

Create an `AcousticKeenTracker` per armed cue. Keep the cursor and already
played set in the session. Deliver updated Keen snapshots, phonetic results
and timer calls at increasing sample positions, combining events at the same
tick. Revisions precede releases. Pass the most recent five seconds of mono
16 kHz little-endian PCM16 through that tick, or the entire available history
if shorter. The clock starts at zero for the capture. A `PhoneWindow` carries
the end position of its input, the predicted IPA string and the age of the
last phone spike in 20 ms frames. Deliver it when inference completes.
Never use a later prediction to backdate a play. Close the tracker on a skip,
handoff, reset or change of cue.

All three modes start from a complete Keen cue that has survived the 320 ms
revision wait. They check the waveform near its last active frame for a
sustained abrupt drop in broadband or high-frequency energy. A silent
window or a cutoff vetoes that proposal even when a phone matches. The
phonetic check compares the last acoustic word with dictionary pronunciations
of the final cue word. A phone older than 800 ms is stale. A match can be a
full pronunciation or, for pronunciations with at least three sounds, a
matching final pair of sounds. This permits rhymes. A proper prefix cannot
qualify by matching a suffix.

* **Cutoff** runs the waveform check alone. Call the default tracker without
  phonetic windows. It can detect an abrupt end but cannot tell which sounds
  the reader pronounced.
* **Balanced** blocks a prefix and also blocks a differing pronunciation
  if the pause had already occurred when Keen proposed the word and audio
  stayed quiet throughout the revision window. Missing, stale or otherwise
  inconclusive evidence can pass. No additional wait is scheduled.
* **Strict** requires positive sound evidence. The latest release is 800 ms
  after the Keen proposal, up to 480 ms beyond the ordinary deadline.
  A revised or withdrawn hypothesis can still cancel the proposal.

The per-mix reason and evidence columns describe the last check for each arm.
An empty reason means that no proposal reached the check. A later revision
can create a fresh proposal. Only Keen can initiate a play.

## Interpretation

Only the first play counts. A timed hit falls between the first reader's
marked completion and two seconds later, inclusive. Earlier plays are
premature. Misses include silence and late plays. Stress controls count any
play as false. Unlabelled completions remain separate. Median and p95 delay
cover hits only and use the input clock. Columns ending in `_160` or `_320`
simulate that many milliseconds of extra delivery time for each phonetic
prediction. Actual decoder, hardware and animation delays require live tests.

A fixed SHA-256 partition of the source ID reserves one quarter of hash
buckets for development and the rest for checking. It keeps related cuts
and noise mixes together. The collection has been used for earlier tracker
experiments. The split does not guarantee independent speakers. Most stress
controls are artificial cuts. A sudden end in a WAV can be easier to detect
than a child naturally pausing in the middle of a word. Each mix has one
known target, so this replay cannot establish continuous storybook accuracy.
