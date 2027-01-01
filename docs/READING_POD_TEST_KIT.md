# Run the Reading Pod test kit on another Windows PC

Use the private ZIP on your own authorized PC. Transfer it directly, preferably on an encrypted drive. It contains children's voices, transcripts and private book material. Keep the archive, extracted files, generated transcripts and playback report off GitHub and public file shares.

The kit contains 219 WAVs, including all three SEA readings, the saved decoder outputs, the 1,853 reviewed sentence checkpoints, the interactive report, six-file timing results and the Night Tiger checkpoint file. Git supplies the code and scene assets. Use the stock Nemotron model installed by setup. Training data, model adapters, WSL environments, local MapMap projects and calibration are deliberately separate.

## 1. Update and extract

End the experience, stop the panel in its terminal and save and close MapMap. For a new installation use [Windows setup](READING_POD_SETUP.md) first. On an existing installation, run the following in PowerShell from the repository. Rebuild the frontend to get the Recognition mode selector.

```powershell
git switch main
git pull --ff-only origin main
git rev-parse --short HEAD
npm.cmd --prefix operator-panel ci
npm.cmd --prefix operator-panel run build
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
```

Use a new, short, private directory outside the checkout. Replace the drive in the example with your USB drive. Compare the hash to the supplied SHA256 file before extraction. If the directory already exists, pick a different empty location.

```powershell
$zip = 'D:\Reading-Pod-219-private.zip'
$kit = Join-Path $HOME 'Pod219'
$python = '.\.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $kit) { throw 'Choose a new folder for $kit' }
if ((Get-FileHash -LiteralPath $zip).Hash -ne (Get-Content -LiteralPath "$zip.sha256" -Raw).Trim()) { throw 'Transfer checksum mismatch' }
Expand-Archive -LiteralPath $zip -DestinationPath $kit
```

## 2. Check the transfer and reproduce the results

These commands need no microphone, projector or GPU. Keep the same PowerShell window open. The first command recalculates the decisions from saved streams. The second reads all WAVs, checks their PCM hashes, replays both individual trackers and the paired panel tracker, then checks trigger times, confirmation sources and both hint windows. The third compares the paired tracker with and without the 800 ms opening check on the original audio. The last one tests the private Night Tiger manifest using simulated speech events.

```powershell
& $python -B -m benchmarks.replay_pod_dual --root $kit
& $python -B -m benchmarks.capture_pod_dual --root $kit --verify-only
& $python -B -m benchmarks.replay_short_opening --root $kit --books-only --out output/opening-800-books
& $python -B -m benchmarks.replay_night_tiger --root $kit
```

| Expected result | Original boost 1.3 | Dual | Dual with ending | Ending + A+B |
| --- | ---: | ---: | ---: | ---: |
| Hits out of 1,853 | 1,618 | 1,642 | 1,639 | 1,641 |
| Flagged early | 30 | 3 | 1 | 1 |
| SEA hits out of 27 | 26 | 25 | 24 | 26 |

The last column is computed from the same saved decoder streams. The short opening replay is separate and should preserve all 1,641 trigger times in this kit. Its local output contains the per-checkpoint comparison and summary. The original ZIP's HTML report covers the first three modes. To save the extra per-sentence results, add `--checkpoints-out output\ab-checkpoints.csv` to the replay command. Choose a new private file each time.

Check for 219 verified recordings and 28 checkpoints with 14 scenes on each clean Night Tiger run. Open `output\dual-219\results.html` inside the extracted kit for local playback. Keep the directory structure intact. Flags reflect the prior timing review. All 30 early baseline cases were in the 37 development recordings. See [the experiment notes](../benchmarks/POD_ASR_PILOT.md) for limitations.

## 3. Run fresh ASR from audio

Use the existing CUDA-enabled WSL NeMo installation and the stock 160 ms model. Leave the panel and its recognition server stopped to free GPU memory. If your WSL distribution has a different name, add e.g. `--distro Ubuntu-24.04`. Each output directory must be new. A full run includes the three SEA files. Skip the short test if you only want the full run.

```powershell
& $python -B -m benchmarks.capture_pod_dual --root $kit --ids 16 17 18 --out output\sea-fresh
& $python -B -m benchmarks.capture_pod_dual --root $kit --out output\all-219-fresh
```

The output includes local transcript streams and a new `checkpoints.csv`. The two independent passes use full phrases at 1.3 and short phrases at 1.0. Look for changed times and missed hits. Review any new timing marked `unreviewed` against its recording before counting early triggers. The saved latency sample came from a separate shared-encoder experiment. These offline audio offsets exclude computation and physical playback.

## 4. Restore the private book and rehearse

For the panel, install only the private Night Tiger file. The following copies it if missing and stops on any local difference. If it differs, back up the existing file and inspect it before choosing which one to keep. Leave the other PC's calibration in place.

```powershell
$rel = 'recordings\library\stories\night_tiger\readers\night_tiger\checkpoints.json'
$src = Join-Path $kit $rel
if (Test-Path -LiteralPath $rel) {
    if ((Get-FileHash $rel).Hash -ne (Get-FileHash $src).Hash) { throw 'Different local Night Tiger file. Compare before replacing.' }
} else {
    New-Item -ItemType Directory -Path (Split-Path $rel) -Force | Out-Null
    Copy-Item -LiteralPath $src -Destination $rel
}
& $python scripts\reading-pod\export-night-tiger.py
```

Start **Start Reading Pod Panel.cmd**, refresh with **Ctrl+F5** and follow the [hardware and book checklist](READING_POD_TODO.md#check-the-local-assignments). Restart the Nemotron recognition server once after updating. With **Reading hints** on, compare **Nemotron · Dual + ending + A+B** and **Nemotron · Original 1.3** under **Recognition mode**. End the experience before switching modes. Check the 14 assignments, three walls, microphone meter and transcript. Try the automatic and manual page 19 → 17 → 19 cases, pauses, restarts, skipped words, adult and child turns, reset and end. Measure actual time from spoken ending to visible animation. Keep recording disabled unless you have permission.
