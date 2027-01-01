# SEA final-word probability experiment

The [cutoff tracker](KEEN_ACOUSTIC.md) and the optional sound veto see the same
KeenASR oral-reading callbacks. Each test arms one known sentence in isolation.
The live panel and ASR model weights are unchanged.

## Reproduce with the local evaluation kit

The private kit in `output/keen-sea` holds the two manifests, validated
capture groups, PCM files and cached model outputs. The replay verifies the
PCM checksums, positions, original cues and the result of the independent
recognizer liveness check for each included stream. The kit also includes the local
capture helpers and audio preparation scripts. Do not publish the private kit.

```powershell
.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_sea --plan
wsl.exe -d Ubuntu --exec bash -c 'exec ~/.venvs/pod-pasketti-test/bin/python -Bu benchmarks/keen_sea_infer.py'
.\.venv\Scripts\python.exe -B -m benchmarks.replay_keen_sea
```

The middle command is only needed for missing posterior files. It uses local
Pasketti-Phonetic weights, offline mode and one window per GPU call. The
comparison needs the corresponding `output/pasketti-ab/vocab.json`. It writes
an aggregate HTML report, a CSV summary and a private CSV of paired trials.
Running the last step again remeasures the CPU alignment time.

## Data and scoring

* The 27 marked sentences from the three original SEA readings use existing
  sentence boundaries and reviewed finish times. The 21 Thomas sentences use
  the three local recording timelines. Thomas references include listening
  estimates. The recordings do not represent independent speakers. One Pie
  sentence ends within 10 ms of the source file ending.
* Each reading starts at its stored start time. Include the next two seconds
  of the source if present. There is no synthetic final hypothesis, extra
  silence or special release at the end of an original story. A trigger from
  the marked finish through two seconds later is a hit. Earlier plays are
  premature. Late or absent plays count as misses.
* Each story sentence also has one synthetic unfinished version. Thomas cuts
  occur halfway through the annotated last word. The other three books have
  no last-word starts, so cuts use the earlier portion ending 400 ms before
  completion or one third of a sentence before completion for very short
  examples. Fade the last 80 ms and append two seconds of silence. These
  are stress tests. They cannot establish accuracy on natural hesitations.
* Two unrelated recordings, storytelling and picture naming, are split into
  7 and 41 nonoverlapping segments, respectively. Each segment is paired with
  a different one of the 48 story cues. Any play on either control set is false.
  One segment exceeded the one-second shutdown overhead check on every
  attempt. It is excluded from the primary comparison. The first attempt
  appears as a separate flagged row to check the effect of that exclusion.
* Singapore adult prompts include 18 test and 72 pilot training prompts.
  Add two seconds of silence to allow a trigger. Unverified finish times
  exclude these from the timing and accuracy denominators. Three classroom
  turns use the original transcript boundaries and remain separate.

## Sound check

Use `pending_verification(tracker, now)` to schedule a single job for the
current Keen candidate. Process up to three seconds ending 80 ms after its
arrival. Compare the Pasketti CTC probabilities of the latest word segment
against dictionary pronunciations. The forward pass sums equivalent frame
alignments for the full pronunciation and each prefix. Compare the strongest
unfinished and complete paths, including alternative pronunciations. The
existing Pasketti standard requires at least two sounds in the partial word,
at least 0.5 probability for that prefix and a likelihood ratio of at least
100 to 1 over the full word. These are sequence probabilities on one audio
segment. They are not calibrated estimates of whether a sentence is done.

Feed `SoundResult.veto` through the optional `probability_veto` callback.
Use the delivery time on the input clock and discard obsolete jobs after a
revision or reset. Only evidence that arrives at or before the existing
320 ms deadline can block a play. The replay enumerates all proposals that
could reach verification and caches only their audio prefixes. No finish
labels, control labels or subsequent audio enter the verifier.

The measured warm inference and alignment durations determine whether
the result fits the remaining 240 ms budget. The decision latency is the
difference between the input sample clock at release and the marked finish.
The two recognizers were run separately. This does not measure simultaneous
live contention, microphone hardware, cold startup or projector latency.
