# Reading Pod checklist for the other Windows PC

## Update the checkout

- [ ] End the experience, stop the panel in its terminal, then save and close MapMap. Keep the local project and calibration under `output/`.
- [ ] On an existing Windows installation, pull the update and **rebuild the operator panel** in PowerShell from the repository root. The microphone menu is compiled locally. This update leaves MapMap and the Nemotron model unchanged. For a fresh installation, follow the [Windows setup guide](READING_POD_SETUP.md).

  ```powershell
  git switch main
  git pull --ff-only origin main
  git rev-parse --short HEAD
  npm.cmd --prefix operator-panel ci
  npm.cmd --prefix operator-panel run build
  ```

- [ ] Check for the current private `recordings/library/stories/night_tiger/readers/night_tiger/checkpoints.json`. If missing or outdated, restore just that file from the private handoff ZIP at its archived path. Keep the manifest and the generated trigger sheet off GitHub.
- [ ] To get the printable trigger sheet and both PNG packs, run `.\.venv\Scripts\python.exe scripts\reading-pod\export-night-tiger.py`. Open `output/Night-Tiger-PNGs/Night-Tiger-Spoken-Triggers.html` locally. The sheet shows the intended pairings from the bundled project.

## Check the local assignments

- [ ] Launch **Start Reading Pod Panel.cmd** and select **The Night Tiger**. A new project includes 14 scenes. Older PCs can retain their previous assignments after a pull.
- [ ] If the project has older scenes, leave MapMap closed and choose **Preflight → Import scenes**. Under **Edit MapMap scenes**, match each page to the [14 scenes by name](../recordings/library/stories/night_tiger/README.md). Local source IDs may differ. Set pages 11, 16, 30 and 34 to **No MapMap scene**. Confirm Moonrise on 14 and Bedtime Purr on 33.

## Test the DJI microphone and projection

- [ ] Connect the DJI USB receiver and turn on the transmitter. Under **Microphone**, choose **Wireless Mic Rx**. Reopen the menu if you plugged it in after launch. Each mic should appear once alongside **System default**. If the old driver list appears, check that the build succeeded, restart the panel and refresh the tab with **Ctrl+F5**.
- [ ] Select **Nemotron · 160 ms**. In **Preflight**, start the recognition server if needed and wait for **Ready**. The panel picks a compatible 16 kHz interface automatically. This receiver used MME on the development PC.
- [ ] Select **Mila and the Sky Garden**. Set Windows to **Extend**, choose **Preflight → Open MapMap**, and verify the selected story loads on UDP 12346. Select the projector under **View → Output screen**, press **Ctrl+F** and check the grid. If alignment has changed, use **Fit output**, adjust all three walls, then **Save and apply to all scenes**.
- [ ] Click **Start experience**, wait for **Listening** and read [Mila's opening line](READING_POD_SETUP.md#start-and-check-the-pod). Check that the transcript updates and the Silver Seed video and chime each play once. Keep reading for at least 30 seconds to check for timeouts.
- [ ] Click **Reset experience**. Check that progress clears and the same mic resumes listening. Read the opening line again, then click **End experience**. Confirm the session ends promptly and the grid returns.

## Read The Night Tiger

- [ ] Switch back to **The Night Tiger**, confirm the selected project has loaded and start a new experience.
- [ ] Read *The Night Tiger* from the printed book. Check the 28 narration checkpoints, all 14 video and sound pairings, volume, crossfades and final grid reset. Check whether photos 15, 24 or 28 contain narration the scans missed.
- [ ] Retest projector lag with the same display settings and scrolling motion, first with MapMap closed and then showing the grid. Previously, CPU use measured 17.6% closed and 35.6% open, and unplugging the projector relieved the lag. Compare the connected conditions before changing the OSC timer.
