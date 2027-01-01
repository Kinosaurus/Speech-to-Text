# Pasketti pause checks

This experiment evaluates one target sentence per recording. It leaves the
panel and Nemotron release logic unchanged. The input to each check ends at
the existing pause tick. There is no look-ahead or additional inference.

## Comparing the three policies

Use the same Nemotron events, pause ticks and Pasketti outputs for each policy.
Only evaluate checks on proposals the existing phonetic matcher accepted.

| Policy | Reject a phonetic proposal when |
| --- | --- |
| Current | Never apply either additional check |
| A | `abrupt_cutoff(pcm).reject` is true |
| A+B | A rejects, or `PhonePrefixes.inspect(...).reject` is true |

Pass mono 16 kHz PCM16 ending on a complete 20 ms frame to A. It uses the
last active frame in up to eight seconds of audio and the existing
`ending_checks.level_change` to detect an abrupt drop.

Construct `PhonePrefixes` once with the decoder vocabulary and the pause
matcher's IPA-to-CMU mapping. Pass the expected final word's phones, the
same window's frame log probabilities, the ending match score and the age of
the last phone peak in frames. An age of one means the final frame. B
considers only inexact endings with that age. It compares complete and
partial pronunciations on identical frames after the last word boundary.
An unsupported or inconclusive result leaves the proposal eligible.

Call `release(primary, passed, proposals)` with the primary trigger time, the
time the primary tracker moved beyond this sentence, and chronological
`(time, rejected)` pairs. Missing primary events use `None`. A rejection
affects only that proposal. A later primary trigger still counts in a stress
test. Use the same time basis for all three arguments.

## Local replay

The local evaluation folder contains the private inputs and replay scripts.
From the repository root, with the original noisy corpus, Nemotron histories,
pause plans, model outputs and timing captures in place, run the following.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*_checks.py"
.\.venv\Scripts\python.exe -B output/pasketti-ab/checks.py
.\.venv\Scripts\python.exe -B output/pasketti-ab/profile.py
.\.venv\Scripts\python.exe -B output/pasketti-ab/verify.py
.\.venv\Scripts\python.exe -B output/pasketti-ab/report.py
```

The full replay uses audio timestamps. The paced sample combines measured
model timing with CPU replay costs. Neither measures the microphone,
transport or physical effect. The room mixes and stress variants share
source recordings. Use fresh natural hesitations for independent validation.
