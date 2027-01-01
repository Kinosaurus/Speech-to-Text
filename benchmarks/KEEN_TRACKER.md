# KeenASR cue tracker and room replay

Run the comparison from the repository root with the existing private captures.
It uses no microphone, SDK, audio playback, GPU inference or network access.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_keen*.py"
.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_tracker
```

The replay reads the following paths relative to `--data` (default `output`).

* `keen-room-2s/paired/*.json` contains the ordered KeenASR partial callbacks.
  `keen-room-2s/trials.csv` identifies the accepted captures and previous Keen results.
* `pause-confirmation/trials.csv` contains the saved [Nemotron and Pasketti A+B+C](PAUSE_CONFIRMATION.md)
  decision times. The replay scores the first decision again from its timestamp.
* `room-eval` contains the 15 dB inputs. Its `snr25` and `snr5` directories contain the
  other mixes. Each supplies the job manifests and the Nemotron streams for the
  optional comparison with standby confirmation.

The [final-word audio experiment](KEEN_ACOUSTIC.md) uses this replay as its
baseline and adds independent waveform and phonetic checks.

The output directory (`--out`, default `output/keen-dedicated`) receives an offline
`report.html`, a `summary.csv` by reader group and noise level, and a private
`trials.csv` with the individual results and cue text. Keep these files local.

## Live event contract

`books_to_life.matching.keen_tracker.KeenTracker` tracks one armed checkpoint.
It expects the same single-cue context as the saved oral-reading captures.
The live panel and recognizer selection remain unchanged.

1. Create a tracker for the current cue. Use a fresh transcript context at
   each cue boundary. Keep the session's cursor and already-played set outside
   the tracker, as in [TrialSession](keen_session.py).
2. Call `observe(sample, keen=text)` with the full replacement hypothesis.
   An empty string withdraws the text. A missing argument leaves it unchanged.
   Use integer samples from a shared 16 kHz clock and group changes at the same
   sample. The optional `require_standby=True` variant also consumes
   `standby=text` from the full-hint Nemotron stream. The standalone tracker
   sees only KeenASR.
3. Schedule `observe(tracker.due_sample)` on the audio clock whenever a deadline
   exists. Service it before later updates. Apply revisions at the exact deadline
   first. In a live integration use the actual dispatch sample if a tick runs
   late. Never extend a stream with silence or a synthetic final callback.
4. A `KeenDecision` is a one-shot request to play. Pass its cue and evidence
   time through the session gate. Close the old tracker on a skip, page change,
   handoff or reset. Discard late callbacks associated with the old tracker.

## Decision and evaluation rules

The tracker matches ordered words within one snapshot. It allows up to two
insertions for hesitations and, for cues of at least five words, one missing
interior word. The first and final two positions cannot be omitted. An
incomplete word can provide context within the uncertainty budget of one
position per four cue words. A final word marked `#INC` cannot complete a cue.
The tracker waits 320 ms for a revision, cancelling on withdrawal. An extension
that leaves the candidate intact keeps its deadline. No extra callback is needed.

The optional Guard arm requires the same ending in the full-hint Nemotron
transcript within 800 ms of the Keen candidate. For final words up to three
characters long it requires the preceding word too, if available. It can
only delay or withhold a play. Pasketti is used only by the ABC baseline.

Score the first play from the first reader's marked completion through 2 seconds
later inclusive as a hit. Keep earlier plays separate, and include later plays
in misses. Any play on a stress control is false. Unlabelled finishes have
separate counts. Only timed hits contribute to delay percentiles. Paired
delay differences use the same readings on each side. Keen uses callback
audio positions and ABC uses saved decision positions, which exclude GPU
inference time. Live end-to-end latency requires a separate measurement.

Each original example occurs at three noise levels. The same corpus informed
the design. New readers and continuous books are still needed for validation.
