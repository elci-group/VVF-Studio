# VVF Studio workflows

Start with the [local launch instructions](../README.md#run-it). The captures below show the actual browser presenter with generated test footage. The written steps cover the same actions without relying on motion or colour in the GIFs.

## 1. Import two clips and cut the sequence

![Import two local clips, append the first to V1, trim it and place the second on a higher video track.](media/ingest-edit.gif)

1. In **Library**, click **Import local media**. Choose a supported local video and set the intended frame rate. Leave **Discard audio** unchecked if you want to retain supported audio.
2. Select the first asset and click **Append to sequence**. Open **Edit**. V1 contains the picture cut and A1 displays the linked audio.
3. Seek to the desired timeline frame. Use **Set start here**, **Keep through here**, or **Split at frame** on the base clip. Use **Undo** to reverse an edit.
4. Select the second asset, choose the overlay track in the placement controls, seek to the intended position and click **Place at frame**. Upper video tracks cover the picture underneath where they overlap; they don't change A1.

![Edit workspace showing an edited base sequence, an overlapping picture-only cutaway, and the linked audio lane.](media/edit.png)

Picture layers require matching normalised dimensions and frame rate. This preview doesn't mix arbitrary frame rates or resize clips implicitly. Supported conventional input is normalised to SDR RGB8 and, when retained, one aligned audio stream becomes 48 kHz stereo PCM. If Studio rejects the input, use an explicitly normalised source or discard audio only if you intend a silent clip.

## 2. Hear the edited sequence and make deliverables

![Build the current revision’s audible proxy, play it, then use Deliver to make the MP4 and verified master.](media/preview-deliver.gif)

1. In **Edit**, choose **Build audible preview**. When Studio reports that it's ready, click **Play with audio**.
2. Check both the picture cut and the A1 timing. The prepared proxy plays in the browser. Frame inspection is separate; an edit invalidates the old proxy, so rebuild it after a change.
3. Open **Deliver** and enter an output name. Click **Export MP4** to make a shareable H.264/AAC copy.
4. Click **Export master** to make a ZIP containing `video.vvf`, `audio.wav` and `manifest.json`. Wait for verification, then use the corresponding **Download** links. **Export silent VVF** is available when you only need picture.

![Deliver workspace showing the selected sequence, export choices and download links for the completed MP4 and master ZIP.](media/deliver.png)

| Output | Use it for | Fidelity |
| --- | --- | --- |
| MP4 | Review and ordinary playback | Lossy H.264 picture and AAC sound |
| Master ZIP | An exact copy of the edited timeline | N0 VVF picture and rendered PCM samples, with hashes in the manifest |
| Silent VVF | Picture-only output | N0 VVF picture, without audio |

The proxy is bounded to 30 seconds or 1 GiB of streamed RGB input, whichever comes first, and is at most 1280×720. Fast playback *after preparation* does not mean Studio can decode 4K in real time. Standard exports and master verification can use significant temporary disk space. See [the AV trial](../VVF-STUDIO-EDITORIAL-AV-003.md#evidence) for measured results and qualification limits.

## Reproduce the AV workflow test

With the [runtime binaries](../README.md#development-checks) set, FFmpeg/FFprobe and Python Playwright installed, run the browser test from the repository root. Set `CHROMIUM` to a locally installed Chromium executable that plays H.264/AAC if the default path differs.

```sh
STUDIO_EVIDENCE=/tmp/studio-av-evidence \
CHROMIUM=/usr/bin/chromium \
python3 av_browser_trial.py
```

It creates its own local clips, exercises the presenter over loopback, and checks MP4 delivery and the exact master. It saves evidence to `STUDIO_EVIDENCE`; it doesn't require personal footage.

### Edit with the keyboard

Open **Keyboard shortcuts** beside the timeline controls for the command list.
Tab to the **Source monitor** to step source frames with the arrow keys and
mark In or Out with **I** or **O**. Tab to the **Program monitor** to move
the timeline playhead with the arrow keys, trim the selected clip with
**I** or **O**, or play/pause with **Space**. **Shift+I** and **Shift+O**
mark the source from elsewhere in Edit. The seek fields still behave like
text inputs. Press **Escape** to close help and return to the shortcut button.

This adds focus-sensitive controls to the existing editor; it does not add
roll, slip or slide tools. To exercise the keyboard workflow through the
local host and Chromium, install Python Playwright, build Goya Studio and run:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python keyboard_browser_trial.py
```

Omit `CHROMIUM` to use Playwright's installed headless browser. Set
`STUDIO_KEYBOARD_SCREENSHOT` to a path to save the tested help dialog.

### Check a source edit before committing

After setting Source In and Out, move the Program playhead to the V1
destination. The Edit workspace shows the exact inclusive destination
range. **Insert on V1** previews the new base-track duration and counts
upper clips that shift or split. **Overwrite on V1** shows how many base
frames it replaces or adds at the end and leaves upper clips in position.
An unmarked source or a playhead beyond V1 disables both actions.

Exercise this impact preview against the committed project graph with
`python edit_preflight_browser_trial.py`. Use the same `GOYA_STUDIO_BIN`
and `CHROMIUM` settings as for the keyboard trial. To record the tested
workspace, set `STUDIO_PREFLIGHT_SCREENSHOT` to an output path.

### Browse and select timeline clips without a mouse

Tab to a timeline clip, then use **Left/Right** to browse the current
track or **Home/End** for its first or last clip. **Up/Down** moves to the
nearest-time clip on the adjacent track that has clips. A warm outline
shows keyboard focus; browsing alone leaves the selected clip and
playhead untouched. Each clip exposes its track, inclusive timeline
frames, and inclusive source frames. Press **Enter** or **Space** to
select the focused clip and move the playhead to its start.

Run `python timeline_keyboard_browser_trial.py` with the same
`GOYA_STUDIO_BIN` and `CHROMIUM` settings as for the keyboard trial.
Set `STUDIO_TIMELINE_KEYBOARD_SCREENSHOT` to capture focus separately from
selection in the tested workspace.

### Roll a cut without changing timeline duration

Select the V1 clip on the right side of the cut so the playhead is at its
start. The timeline toolbar shows how many frames the cut can move earlier
or later based on the source footage on each side. **Roll earlier** or
**Roll later** moves it one frame in that direction. One clip gains the
frame and the other loses it. The V1 duration and the position of upper
tracks do not change; the linked A1 audio follows the new cut. Undo or redo
each roll as a single operation.

Only cuts between adjacent V1 clips are supported. The same operation is
available through `studio.py PROJECT edit --revision REV --id ID` with
`{"op":"roll","right":1,"delta":-1}` as its command JSON. The right clip
index is zero-based, and a negative delta moves the cut earlier. Invalid
moves do not change the edit history.

Run `python roll_trim_browser_trial.py` with the same `GOYA_STUDIO_BIN`
and `CHROMIUM` settings as for the keyboard trial, optionally setting
`STUDIO_ROLL_SCREENSHOT`.

### Slip a clip without moving it

Select a V1 clip that has unused footage on either side and open **Slip V1 clip**.
Enter a positive or negative number of frames. The dialog shows the available
shift and the new inclusive source range before you apply it. The clip does
not move or change length, upper tracks do not move, and linked A1 audio
follows the new source frames. The current Program playhead is retained.
Cancel leaves the edit unchanged; Undo or Redo treats the slip as one edit.

To do the same via the CLI, pass `{"op":"slip","clip":1,"delta":-2}` as the
edit command JSON. The V1 clip index is zero-based. The browser test is
`python slip_trim_browser_trial.py`, with the same `GOYA_STUDIO_BIN` and
`CHROMIUM` settings as for the keyboard trial.

### Slide a clip while preserving its source

Select a V1 clip with one neighbor on each side and open **Slide V1 clip**.
Set a signed frame shift. Studio shows the available movement and previews
the clip's new inclusive timeline range. The selected clip keeps its exact
source frames, duration and linked audio. One neighbor gets longer and the
other shorter, so the overall timeline duration and upper tracks stay fixed.
The Program playhead remains at the same timeline position. Undo or Redo
treats the slide as one edit.

The CLI command JSON is `{"op":"slide","clip":1,"delta":2}`. The V1 clip
index is zero-based. Run `python slide_trim_browser_trial.py` with the same
`GOYA_STUDIO_BIN` and `CHROMIUM` settings as for the keyboard trial.

### Snap a scrub to a nearby edit

With **Snap on**, drag in the frame ruler or an empty picture lane. Within
10 screen pixels, the nearest V1 cut or upper clip boundary gets a warm
guide and exact target frame; an exact tie goes to the earlier boundary.
Hold **Shift** during the drag to temporarily use the raw frame, or switch
**Snap off** for all scrubbing. Releasing moves the Program playhead.
A preview does not edit the project or add anything to Undo. Keyboard
frame stepping, direct frame entry and clip selection remain exact.

Run `python timeline_snap_browser_trial.py` with the same `GOYA_STUDIO_BIN`
and `CHROMIUM` settings as for the keyboard trial.

### Snap an Insert or Overwrite to an edit point

Mark your source range, then drag **Insert on V1** or **Overwrite on V1**
onto the frame ruler. Studio previews the exact destination using the same
nearest-boundary snapping as scrub. Dropping on a valid ruler position
commits one edit at the guide frame. The project revision and source range
are captured when you start the drag; an intervening edit is rejected
instead of placing material at an unintended position. Use **Shift** to
bypass, **Escape** to cancel, or drop away from the ruler. A normal click
on either button still edits at the current Program playhead.

Run `python edit_snap_browser_trial.py` with the same
`GOYA_STUDIO_BIN` and `CHROMIUM` settings as for the keyboard trial.

### Overwrite a chosen upper picture track

Mark a Source range, choose a track from **V2** through **V32** with its
timeline track header or **Next track**, then seek the Program playhead
to the destination. **Overwrite Vn** shows the target frames and how many
clips the edit affects. It inserts the marked picture on that track,
trimming, splitting, or removing only overlapping clips on the target.
The edit never shifts other clips or replaces linked A1 audio.

The full range must fit inside V1. Resolve any existing overlapping
clips on the target track before patching; other tracks are untouched.
Undo or Redo treats the entire patch as one edit. For automation, pass
`{"op":"overwrite-layer-range","asset":"ASSET_ID","track":2,"at":4,"in":1,"out":5}`
as CLI edit command JSON: track 2 means V3 and source Out is exclusive.
Run `python track_patch_browser_trial.py` with the same `GOYA_STUDIO_BIN`
and `CHROMIUM` settings as for the keyboard trial.
