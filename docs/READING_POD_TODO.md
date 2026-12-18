# Reading Pod checklist for the other Windows PC

## Update the checkout

- [ ] End the experience, stop the panel in its terminal, then save and close MapMap. Keep the local project and calibration under `output/`.
- [ ] Run the following in PowerShell from the checkout. A working installation on `b0792b7` or later needs no rebuild for the Night Tiger changes. For a fresh installation, follow the [Windows setup guide](READING_POD_SETUP.md).

  ```powershell
  git switch main
  git pull --ff-only origin main
  git rev-parse --short HEAD
  ```

- [ ] Check for the current private `recordings/library/stories/night_tiger/readers/night_tiger/checkpoints.json`. If missing or outdated, restore just that file from the private handoff ZIP at its archived path. Keep the manifest and the generated trigger sheet off GitHub.
- [ ] To get the printable trigger sheet and both PNG packs, run `.\.venv\Scripts\python.exe scripts\reading-pod\export-night-tiger.py`. Open `output/Night-Tiger-PNGs/Night-Tiger-Spoken-Triggers.html` locally. The sheet shows the intended pairings from the bundled project.

## Check the local assignments

- [ ] Launch **Start Reading Pod Panel.cmd** and select **The Night Tiger**. A new project includes 14 scenes. Older PCs can retain their previous assignments after a pull.
- [ ] If the project has older scenes, leave MapMap closed and choose **Preflight → Import scenes**. Under **Edit MapMap scenes**, match each page to the [14 scenes by name](../recordings/library/stories/night_tiger/README.md). Local source IDs may differ. Set pages 11, 16, 30 and 34 to **No MapMap scene**. Confirm Moonrise on 14 and Bedtime Purr on 33.

## Test in the room

- [ ] Set Windows to **Extend**, choose **Preflight → Open MapMap**, and verify the selected story loads on UDP 12346. Select the projector under **View → Output screen**, press **Ctrl+F** and check the grid. If alignment has changed, use **Fit output**, adjust all three walls, then **Save and apply to all scenes**.
- [ ] Start Nemotron, wait for **Ready**, and select the actual microphone. Test [Mila's opening line](READING_POD_SETUP.md#start-and-check-the-pod) and confirm the video and chime each play once. **End experience** should restore the grid.
- [ ] Read *The Night Tiger* from the printed book. Check the 28 narration checkpoints, all 14 video and sound pairings, volume, crossfades and final grid reset. Check whether photos 15, 24 or 28 contain narration the scans missed.
- [ ] Retest projector lag with the same display settings and scrolling motion, first with MapMap closed and then showing the grid. Previously, CPU use measured 17.6% closed and 35.6% open, and unplugging the projector relieved the lag. Compare the connected conditions before changing the OSC timer.
