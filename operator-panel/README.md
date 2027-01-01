# Reading Pod operator panel

For the complete Windows pod, follow the [setup guide](../docs/READING_POD_SETUP.md).
The commands below also support standalone and legacy projector installations.

From the Speech-to-Text repository root in PowerShell, build the React app and start the local panel server.

```powershell
npm.cmd --prefix operator-panel ci
npm.cmd --prefix operator-panel run build
.\.venv\Scripts\python.exe -m books_to_life.cli.operator_panel
```

Open [the operator panel](http://127.0.0.1:8765) manually. The Windows pod launcher
opens this address for you. At the top of **Reading session**, use **Start recognition server**
for the installed WSL NeMo environment and **Open MapMap** for the configured
renderer. For other models, follow the [runtime instructions](../docs/RUNNING.md).

| Model | Default port | Reading hints |
| --- | --- | --- |
| Parakeet NeMo | 9097 | Upcoming checkpoint phrases |
| Nemotron · 160 ms | 9097 (shared with Parakeet) | Upcoming checkpoint phrases |
| Whisper Base, Tiny, Medium (English) | 9090 | Upcoming checkpoint phrases and passage text |
| Parakeet ONNX or Moonshine | 9091 | Unavailable |

Use `--nemo-port`, `--whisper-port`, or `--native-port` when your recognition server uses a different port.

## Check setup

Select a passage, starting page, recognition mode and microphone. While idle, click **Check setup** at the top of **Reading session**. The report lists problems first. Expand **Technical details** for device names, logs or individual scene checks. The service badges show live status. Run the check again after fixing a problem.

The checks follow the selected mode. For KeenASR Full E, they inspect local SDK files, browser support, Pasketti dependencies and the Nemotron standby server. The NeMo test sends 640 ms of synthetic silence when connected. It does not record audio, start a KeenASR trial or play effects. For a projected book the panel also checks assignments, the first frame of each assigned video, saved wall geometry and the MapMap listener.

Before welcoming readers, test the printed QR while idle. This starts a real reading. Speak into the selected microphone, watch the meter and transcript, and read a cue to check sound, timing and alignment across the walls.

## Start a reading by scanning a book

1. Use a **2D QR scanner** connected to the pod PC in USB or Bluetooth keyboard mode. Configure it to send the QR text followed by **Enter**. Disable any device prefix. A Tab suffix also works.
2. In **Reading session → Book QR labels**, print one label or the full set. Attach the matching label to each physical book. These labels identify installed passages.
3. Select the microphone, hint settings and recording preference. Keep the operator tab focused outside text entry fields. For a faster start, warm Nemotron and open MapMap at the top of the panel before the first family arrives.
4. Scan the book once. The panel selects its first page, starts Nemotron if necessary, loads the saved scene assignments, opens MapMap for assigned projections and starts **KeenASR Full E**. Wait for **Listening**. KeenASR restarts automatically every 14 minutes. If projection setup fails, check the displayed error, fix the issue and scan again.
5. Choose **End experience** before scanning another book. Scans during preparation, reading, jumps, resets and shutdown are discarded. They never wait in a queue. Ending the experience also cancels a pending scan while the services warm up.

To test without a scanner, copy the printed code below a book QR and paste it into the focused panel outside a text field. This starts a real session and uses the selected microphone. Changing a title or scene assignment leaves the label valid. Reprint it if the installed passage ID changes.

## Recognition mode

Choose one option under **Session setup → Recognition mode**. The default is **KeenASR Full E**. This mode and both Nemotron modes automatically use the **Nemotron · 160 ms** server. Start it beside **Check setup** and wait for **Ready** before starting the experience. Leave **Reading hints** on at **Medium** for the tested settings.

| Mode | How a checkpoint fires |
| --- | --- |
| **KeenASR Full E** (default) | KeenASR follows the full book in the browser. The tracker checks multi-word cues against the shared audio stream. Nemotron and Pasketti cover each 14-minute restart and take over if KeenASR fails. |
| **Nemotron · Dual + ending + A+B** | Nemotron decodes the audio twice, with full phrases at boost 1.3 and shorter phrases at 1.0. A short-hint match can fire directly. A full-hint match needs supporting evidence from the second transcript. A and B can recover a one-word cue or a partially pronounced final word. |
| **Nemotron · Original 1.3** | One decoder uses full phrases at boost 1.3. The tracker can fire without waiting for a second transcript. |

For **KeenASR Full E**, keep one operator tab open in Chrome or Edge on the pod PC. Use the local panel address above. The panel sends the selected microphone's audio to both recognizers. The browser never needs a separate microphone selection. If prompted by the panel, click **Enable KeenASR audio**. Wait for **Listening** and check the active recognizer and Pasketti status in the header.

Every 14 minutes the panel replaces the KeenASR browser session. The header shows **Restarting KeenASR…** while Nemotron and Pasketti handle checkpoints. The same microphone stream, reading position and record of played and skipped cues stay active. The panel resumes **KeenASR Full E** when the new recognizer is listening and its audio clock is running. The live transcript follows the active engine, so the displayed text may change at the switch.

During a reading, click **Restart KeenASR** beside the countdown to restart early. The button starts a fresh 14-minute countdown and disappears while the backup covers the restart. **End & restart server** ends the reading and restarts the NeMo server.

Page jumps and resets keep the current countdown. **Reset experience** deliberately clears reading progress and played effects. If the restart fails, takes more than 45 seconds, or the active tab is closed or refreshed, the backup keeps following the book. When **Restart KeenASR** is available, you can retry without ending the experience. If Pasketti is unavailable, Nemotron can continue alone. The NeMo server's separate one-hour default limit still applies to the whole microphone stream. **End experience** releases the recognizer. Choose **Start experience** for a fresh KeenASR session with the next family.

The proprietary KeenASR Web SDK and English model are installed separately. Use an authorized SDK for the intended deployment. The panel looks for the SDK in `vendor/keenasr` and then in the existing local test installation under `output/keen-corpus-21750e9/public/vendor/keenasr`. Set `KEENASR_SDK_DIR` to the folder containing `keenasr-web.js`, `KeenASRCore.js`, `KeenASRCore.wasm`, `KeenASRCore.aw.js`, `KeenASRCore.ww.js` and `models/keenAK3m-nnet3chain-en-us.tgz` before launching the panel. Keep the model archive intact and the SDK outside the React source and build directories.

The Pasketti helper uses the local Python environment in Ubuntu WSL at `~/.venvs/pod-pasketti-test/bin/python` and the cached Pasketti-Phonetic model under `~/.cache/pod-pasketti/phonetic/675dfe392a2af7050f1374eeab4458cb1f003b3e`. The Windows client needs the Silero assets from `faster-whisper` and `onnxruntime` in `requirements/requirements-asr.txt`. Each client restart, including a page jump, warms the helper again. Nemotron remains available while it loads. In this mode the panel shows the active transcript. The saved SRT comes from the continuous Nemotron stream.

For a four- or five-word cue at the very start of a reading or a selected page, Dual can also recognize a short opening. Both decoders must hear the line through its penultimate word, then the whole line exactly. The extra check looks for recent speech in the previous 800 ms and 160 ms of quiet. If the pause is already audible, the cue can play immediately. Otherwise there are two more checks, 160 ms apart. Ordinary matches still play at their usual time. Ending a session cannot play a pending cue. **Nemotron · Original 1.3** does not use this rule.

**Checking ending** means the tracker is waiting for more evidence. Open **Match evidence** to see how the cue was confirmed or why playback was withheld. A high alignment score alone does not guarantee playback.

**Jump to page** and **Reset experience** keep the selected mode. To switch modes, click **End experience**, change **Recognition mode** and start again.

**Hint strength** changes how far ahead Nemotron looks. Low uses the next checkpoint, Medium includes up to two more, and High includes up to four more, subject to the model's hint limits. Turning off **Reading hints** removes Nemotron phrase boosts. In Dual, both decoders then hear the same unprompted speech, limiting the benefit of a second transcript. KeenASR still uses the full book. The server's `--boost` setting applies to Parakeet NeMo and requests without an explicit Recognition mode. Whisper also uses a passage prompt.

After updating from an older version, end the experience and stop the panel with **Ctrl+C** in its terminal. Rebuild the React app using the npm commands above. Relaunch **Start Reading Pod Panel.cmd**, refresh the tab with **Ctrl+F5**, then use **Restart server** if the previous server is still running. Otherwise select **Start recognition server**. Wait for **Ready**. An older server may recognize speech but cannot confirm support for the new modes.

## Recognition server

For a custom NeMo environment, use `--nemo-distro`, `--nemo-python` and
`--nemo-model`. The default Python lives in the selected WSL user's home directory.

Switching between Nemotron and Parakeet loads the selected checkpoint on the
shared NeMo port. End the active
experience before switching. Live transcripts, reading hints, the tracker, sound
effects and MapMap use the same panel controls for either model.

The installed NeMo WSL environment supports both models. On a fresh PC, run
`python -m books_to_life.cli.prepare_nemotron_model` from that environment to
download the pinned checkpoint into `model-cache/nemotron-nemo`. The panel also
searches parent folders for the cache. Use `--nemotron-model` for a custom path.

Choose the passage and model, configure hints and recording, then select **Start experience**. Wait for **Listening** before reading. The panel marks each checkpoint the matcher fires. **End experience** stops capture.

### Starting or resuming on a page

- Before a session, choose **Start on page** or leave **From the beginning** selected. Only pages in the selected book appear.
- During reading, select a page and click **Jump to page**. The panel restores the grid and reconnects the mic with the same settings. Wait for **Listening** before speaking. The tracker and reading hints start at the selected page. Earlier scenes stay silent.
- The tracker only jumps forward automatically. To play a skipped cue on an earlier page, use **Jump to page** and read it again. Cues that already played stay silent. **Reset experience** starts at the beginning and allows all cues to play again.
- A parent or child can trigger the cue. Words like “don't say” or “please repeat” before the phrase do not block playback. Extra words in the same recognition update can follow the ending.

Each start, jump or reset creates a separate folder in `output/operator-sessions` for the local transcript and an optional WAV when **Save recording** is on.

## Projection and calibration

The Windows launcher prepares a selected-story project and opens it in MapMap
from **Open MapMap**. It loads only the selected book's scenes, and
MapMap confirms the first video frame before the panel crossfades to the scene.
**Edit MapMap scenes** assigns scenes to checkpoints. **Projection controls → Import scenes**
adds new media from the [scenes folder](../scenes/README.md) to the master project
when MapMap is closed. Use the **Output layout** controls to fit the fullscreen
canvas, preview the three-wall geometry, and save it across all scenes.

## Legacy Sky Garden handoff

Open **Start MapMap.cmd** from the handoff yourself. When the Sky Garden spoken-cue project is open, launch the panel with the path to the bundled bridge. For the handoff extracted under this checkout, use:

```powershell
.\.venv\Scripts\python.exe -m books_to_life.cli.operator_panel --mapmap-bridge '.\output\mapmap-other-pc\MapMap-Reading-Pod-Handoff\Reading Pod MapMap\Sky Garden\play_cue.py'
```

Start **Mila and the Sky Garden** and read the first checkpoint. When `seed_found` fires, MapMap receives the Silver Seed video and soundtrack by default. The beginning and end of each session send the calibration reset. Other passages start with checkpoint tracking and any local sound effects configured in their manifests. Set `--osc-port` if you started MapMap on a port other than 12345.

While the panel is idle, choose a passage and open **Edit MapMap scenes** above its checkpoints. Choose a scene to assign it, or select **No MapMap scene** to restore the checkpoint’s ordinary local playback. Assignments save under `output/operator-mapmap` for the current project. A video with a soundtrack replaces the checkpoint’s local sound. Stills and silent videos keep it.

Set **Scene transition** under **Projection controls** to change the default 450 ms crossfade or select **Cut**. This setting saves with the project’s assignments. With the Reading Pod launcher, each video opens when needed. The panel preloads the next expected video silently. If a reader skips ahead, it prepares the later scene, holds the current scene until MapMap confirms the first frame, and crossfades. Afterward it releases the old decoder and prepares the next expected video. The legacy MapMap path uses a short seek and decode lead-in. Replaying the same source keeps it visible while it restarts. Start, end, and manual reset restore the calibration grid.

With MapMap fullscreen on Windows, **Projection controls → Output layout → Fit output** uses the current MapMap canvas size each time you click it. The wall editor uses the detected output dimensions and reopens with the latest Fit or wall-preview coordinates sent by this panel to the same MapMap process. Fit and wall previews apply a complete set of corners in one confirmed renderer operation. This avoids per-corner anti-folding constraints clipping a wall during a large move. Temporary previews leave both project files unchanged. **Reset draft** restores the saved master geometry. A new story load or MapMap process starts from its saved layout. Use **Manual dimensions** for a specific size or **Restore original** to apply the saved destination coordinates. Choose the physical monitor in MapMap under **View → Output screen**.

Use **Projection controls → Output layout → Edit wall layout** to edit the calibration corners directly in the panel. Drag inside a wall shape to select and move the entire wall, preserving its shape. Drag a corner or nudge it with arrow keys to reshape it. **Ctrl+Z** undoes a drag or nudge, and **Ctrl+Y** or **Ctrl+Shift+Z** redoes it. Undo and Redo buttons are also available. Each drag is one undo step, and history lasts for the current editor session. The projector preview updates automatically after a 250 ms pause in dragging or arrow-key nudging. You can keep editing while a preview is sent. **Preview on projector** resends the current draft when needed. Click **Save and apply to all scenes** to save the shared master and update the open selected-story project in the same MapMap window. MapMap applies only destination vertices, keeps the current scene loaded, and confirms the coordinates before the panel reports success. Its selected-story file is updated too. An older renderer needs one launch through **Open MapMap** to install the live-layout update. If a live update fails after saving, the panel keeps the new master revision and shows a retry message. The editor updates compatible three-wall meshes and keeps media, source crops, and checkpoint assignments.

**Reset to default** loads the bundled Reading Pod wall coordinates into the draft. You can undo the reset or use **Save and apply to all scenes** to make it permanent.

To import a batch, drop media into the shared [scenes folder](../scenes/README.md), save and close MapMap, then choose **Projection controls → Import scenes**. The panel saves the updated project and refreshes its scene lists. You can assign scenes immediately and reopen the same project in MapMap when ready to project.

For a custom layout, add local image or video sources with visible mapping layers in MapMap. Set each scene source’s opacity to zero and video volume to zero before saving. Restart the panel after saving the project to refresh the scene list. To use a different saved project, open it in MapMap and start the panel with `--mapmap-project` set to that file as well as `--mapmap-bridge`.
