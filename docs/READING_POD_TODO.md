# Reading Pod checklist for the other Windows PC

The panel defaults to **KeenASR Full E**. Nemotron and Pasketti cover each automatic KeenASR restart every 14 minutes. They stay active if KeenASR fails. Use **Restart KeenASR** to retry when available. See [Recognition mode](../operator-panel/README.md#recognition-mode) for the required local assets. For the private 219-recording ZIP, see [Run the Reading Pod test kit](READING_POD_TEST_KIT.md) for audio verification, fresh decoding and the Night Tiger simulations.

## Update the checkout

- [ ] End the experience, stop the panel in its terminal, then save and close MapMap. Keep the local project and calibration under `output/`.
- [ ] On an existing Windows installation, pull from the repository root in PowerShell. The [reading position, pronunciation and restart improvements](EFFECT_POLICIES.md) take effect when the Python panel restarts. Keep the existing Nemotron model and MapMap installation. For a fresh installation, follow the [Windows setup guide](READING_POD_SETUP.md).

  ```powershell
  git switch main
  git pull --ff-only origin main
  git rev-parse --short HEAD
  git rev-parse --short origin/main
  .\.venv\Scripts\python.exe -m pip install -r requirements\requirements-asr.txt
  .\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
  ```

- [ ] Confirm the two commit IDs match and the tests finish with **OK**. Some tests deliberately simulate server errors. Check the final test summary. Rebuild the frontend for the new **Recognition mode** selector, even if the page controls already work. Run the first command only if the panel dependencies are missing or have changed.

  ```powershell
  npm.cmd --prefix operator-panel ci
  npm.cmd --prefix operator-panel run build
  node --test operator-panel/tests/*.test.mjs
  ```

- [ ] Check for the current private `recordings/library/stories/night_tiger/readers/night_tiger/checkpoints.json`. If missing or outdated, restore just that file from the private handoff ZIP at its archived path. Keep the manifest and the generated trigger sheet off GitHub.
- [ ] To get the printable trigger sheet and both PNG packs, run `.\.venv\Scripts\python.exe scripts\reading-pod\export-night-tiger.py`. Open `output/Night-Tiger-PNGs/Night-Tiger-Spoken-Triggers.html` locally. The sheet shows the intended pairings from the bundled project.

## Prepare KeenASR and Pasketti

The Windows setup script installs the main Nemotron environment. The following two components need separate installation on a new PC. Skip the corresponding installation if **Check setup** already finds it and the recognizer runs successfully.

- [ ] Install the authorized KeenASR Web SDK folder under `vendor\keenasr` at the repository root, or set `KEENASR_SDK_DIR` to that folder before launching. Keep the English model archive intact inside its `models` subfolder. See the [six required files](../operator-panel/README.md#recognition-mode). Keep the SDK, model and private story files out of Git.
- [ ] Run `wsl.exe --list --verbose` in PowerShell. The Pasketti worker currently launches the distro named **Ubuntu**. Open it with `wsl.exe -d Ubuntu` from the repository root. Use a separate Python environment for Pasketti to keep NeMo's Transformers version intact.
- [ ] If the helper is missing, the following example uses Python 3.12 and the CUDA 11.8 build of PyTorch. Use a compatible CUDA build for the target GPU. Run these commands in Ubuntu with the panel closed. The model download is about 1.26 GB.

  ```bash
  python3 -m venv ~/.venvs/pod-pasketti-test
  py=~/.venvs/pod-pasketti-test/bin/python
  "$py" -m pip install torch==2.7.1 --index-url https://download.pytorch.org/whl/cu118
  "$py" -m pip install transformers==4.57.6 numpy==2.2.6 safetensors scipy soundfile
  "$py" -c 'import torch; assert torch.cuda.is_available(); print(torch.cuda.get_device_name())'
  "$py" -c 'from pathlib import Path; from huggingface_hub import snapshot_download; from books_to_life.runtime.pasketti_worker import REVISION; snapshot_download("drivendata/pasketti-phonetic", revision=REVISION, local_dir=Path.home()/".cache/pod-pasketti/phonetic"/REVISION, allow_patterns=["*.json","model.safetensors"])'
  "$py" -IBu books_to_life/runtime/pasketti_worker.py </dev/null
  ```

- [ ] Confirm **PASKETTI READY** and return to PowerShell with `exit`. If using a previously downloaded model, keep its entire revision folder in the [expected cache location](../operator-panel/README.md#recognition-mode). Nemotron can continue alone if Pasketti fails, so check the helper status explicitly.

## Check the local assignments

- [ ] Launch **Start Reading Pod Panel.cmd**. Refresh any existing tab with **Ctrl+F5**. Check that **Input level** appears below **Microphone** and reads **Off** while idle.
- [ ] Confirm **Recognition mode** is set to **KeenASR Full E**. The panel selects the Nemotron server automatically. Keep **Reading hints** on at **Medium**. While idle, click **Restart server** if the previous server is still running, or **Start recognition server** for a new server. Wait for **Ready**. An older server cannot confirm the requested mode.
- [ ] Select **The Night Tiger**. A new project includes 14 scenes. Older PCs can retain their previous assignments after a pull.
- [ ] If the project has older scenes, leave MapMap closed and choose **Preflight → Import scenes**. Under **Edit MapMap scenes**, match each page to the [14 scenes by name](../recordings/library/stories/night_tiger/README.md). Local source IDs may differ. Set pages 11, 16, 30 and 34 to **No MapMap scene**. Confirm Moonrise on 14 and Bedtime Purr on 33.
- [ ] Select the microphone and run **Check setup** at the top of the panel. Resolve problems with KeenASR, Nemotron, Pasketti, audio, scene files and MapMap. With the panel focused, scan the printed book QR while idle. Confirm the correct story and scenes load and listening starts. Scan a different book during the reading and verify that it is ignored, including after **End experience**.

## Check the automatic handover

The six-recording real-time rehearsal found no replays, but some cues were missed during handover. For normal operation, use a natural pause for a manual restart. During rehearsal, also read a cue across the switch in each direction and log any misses. Count triggers more than two seconds after the spoken finish as late misses.

- [ ] Start an experience. Keep the operator tab open and confirm the header shows **KeenASR Full E**, a countdown and eventually **Pasketti ready**. A manual page jump or reset must keep the original deadline.
- [ ] After a scene fires, click **Restart KeenASR** beside the countdown. Check that the scene stays on screen, reading continues and the countdown starts a fresh 14-minute cycle. Rereading the completed cue should have no effect.
- [ ] At 14 minutes confirm the header shows **Nemotron + Pasketti** and **Restarting KeenASR…**. Read the next cue. Watch for **KeenASR Full E** to return with a fresh countdown. Check that the page, microphone and current projection stay active and no effects repeat.
- [ ] Repeat the test across the second restart at 28 minutes. Reread a completed cue and then read the next one. Only the new cue should play.
- [ ] End the experience and start another. Confirm a fresh countdown and a clear transcript.

## Test the DJI microphone and projection

- [ ] Connect the DJI USB receiver and turn on the transmitter. Under **Microphone**, choose **Wireless Mic Rx**. Reopen the menu if you plugged it in after launch. Each mic should appear once alongside **System default**. The panel picks a compatible 16 kHz interface automatically. This receiver used MME on the development PC. If the old driver list appears, check that the build succeeded, restart the panel and refresh the tab with **Ctrl+F5**.
- [ ] Select **Mila and the Sky Garden**. Set Windows to **Extend**, choose **Preflight → Open MapMap**, and verify the selected story loads on UDP 12346. Select the projector under **View → Output screen**, press **Ctrl+F** and check the grid. If alignment has changed, use **Fit output**, adjust all three walls, then **Save and apply to all scenes**.
- [ ] Leave **Save recording** off. Click **Start experience**, wait for **Listening** and read [Mila's opening line](READING_POD_SETUP.md#start-and-check-the-pod). Confirm the meter moves with your voice, the transcript updates and the Silver Seed video and chime each play once. Keep reading for at least 30 seconds to check for timeouts.
- [ ] Pause, then speak again. **Very low input** appears after five seconds at or below −54 dBFS. Room noise may keep the level above that threshold. If the warning persists while speaking, check transmitter power, pairing and mute. If **Near clipping** appears, lower the mic gain.
- [ ] If **Waiting for audio** persists while listening, check the receiver connection and restart the panel. If the meter responds to speech but the transcript stays blank, check the recognition server in **Preflight**.
- [ ] Click **Reset experience**. Check that progress clears and the meter responds again on the same mic. Read the opening line again, then click **End experience**. Confirm the session ends promptly, the meter returns to **Off** and the grid returns.
- [ ] Change **Recognition mode** to **Nemotron · Original 1.3**. Start a new experience with the same mic and read the same line. Compare playback timing and **Match evidence**. End the experience and switch back to **KeenASR Full E** before testing the book. Changing [modes](../operator-panel/README.md#recognition-mode) does not require a server restart.

## Read The Night Tiger

- [ ] Switch back to **The Night Tiger** and confirm the selected project has loaded. Set **Start on page** to **Page 19**. Start the experience and wait for **Listening**. Check that earlier scenes stay silent and that reading the cue plays Cat Greeting once.
- [ ] While the tracker is on page 19, read page 17 aloud without touching the controls. The tracker should stay on page 19 and Night Tiger Reveal should stay silent.
- [ ] Choose **Page 17** and click **Jump to page**. Wait for **Listening**, read the complete page and check Night Tiger Reveal. Use **Jump to page** to return to page 19 and read it again. Cat Greeting should stay silent because it already played. Click **Reset experience** to clear played cues and return to the beginning.
- [ ] On page 6, say “don't say” followed by the complete cue and several conversational words without pausing. Red Dusk should play once. Repeat the cue and check that it stays silent. Reset and repeat with the final cue word omitted. The incomplete phrase should stay silent.
- [ ] After a reset, read a complete cue and continue straight into the next few words. Try substituting one word immediately after the cue, then resume the printed text. Check for one animation. If playback is withheld, note the page, the transcript around the cue and **Match evidence**. Speech recognition can group or revise words differently on each attempt. Use the automated check above for a repeatable test.
- [ ] Read *The Night Tiger* from the printed book at a natural pace. Check all 28 narration checkpoints. Watch the projection and listen for each of the 14 video and sound pairings. The panel can count a trigger even if MapMap is offline. Check volume, crossfades and final grid reset.
- [ ] Pay special attention to **11 (tracking only)**, **19 (Cat Greeting)**, **21 (Tiger Pounce)** and **34 (tracking only)**. Clean simulations reached all 28 checkpoints with one to six words per update. Larger batches can still miss scenes. Verify live timing with the actual mic. Read through the trigger into the next few words, then repeat with pauses and restarts. Note the page and speech model for any early, late, missed or duplicate cues.
- [ ] Check whether photos 15, 24 or 28 contain narration the scans missed.
- [ ] Retest projector lag with the same display settings and scrolling motion, first with MapMap closed and then showing the grid. Previously, CPU use measured 17.6% closed and 35.6% open, and unplugging the projector relieved the lag. Compare the connected conditions before changing the OSC timer.

## Rehearse pauses and restarts before the supervised pilot

Use the physical book, DJI mic and live projector. Start each separate attempt with **Reset experience** so a previous trigger cannot mask the result. The observations below came from simulated transcripts. Live recognition of Singaporean children aged 3–7 still needs testing.

- [ ] Pause for 10 seconds, then 30 seconds just before the final trigger word. Finish the word and check that the scene plays once. On pages 19 and 21 the 30-second simulation needed one extra word.
- [ ] Start the final word twice before finishing it. Watch for an early animation on the first syllable. In a simulated replay with repeated half-words, early scenes fell from 9 of 14 to 1 of 14. **29 (Skyward)** still fired early. Try a repeated word, “um” and a restart together on **8, 26, 29, 33 and 35**, which missed in that test.
- [ ] Skip one internal word on **17 (Night Tiger Reveal)**. A simulated reading with one middle word omitted per cue reached 13 of 14 scenes.
- [ ] On **35**, omit the last cue word and keep reading for three more words. Watch for an unwanted animation. This occurred in three simulated runs. Reset and repeat with the complete cue to confirm it can still play.
- [ ] Skip two adjacent words in the middle of each cue while reading the rest of the passage. Simulated word-by-word transcripts improved from 3 to 11 of 14 scenes. Pages **6, 14 and 17** still stayed silent. Repeat at other positions in the cue and check that stopping before the final word or restarting does not play a scene early.
- [ ] Test automatic recovery separately. Click **Reset experience** and read directly from page 19 without using the page controls. Check that the panel finds the page without playing skipped scenes. Have an adult and child alternate reading. Check that unrelated conversation and repeated lines cause no extra effects.
- [ ] Repeat a word, start the last word, then say it fully. Check that the scene plays only once. Try two similar lines in succession and check that the tracker waits for the words that distinguish them. Look at **Match evidence** if it chooses the wrong line.
- [ ] Measure the delay between the end of the spoken cue and the first visible animation on all three walls. Write down several timings, the page and any early or duplicate playback. Use an adult reader for this check before the supervised trial.
- [ ] For each problem, note the page, speech model, Recognition mode, what appeared in the transcript and whether the effect was early, late, missed, duplicated or on the wrong page. Accept close pronunciations when the intended scene plays at the right time. Keep children's audio and transcripts private. Disable **Save recording** unless permissions cover audio capture. The panel still saves transcripts locally.
