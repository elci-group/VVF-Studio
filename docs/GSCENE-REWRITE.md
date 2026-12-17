# Studio GScene rewrite

Studio's editor should be authored in GScene, rather than drawing a Python or
JavaScript interface and treating the scenes as samples. The existing GGM
collection retains Library, Edit, Deliver and Operations. Project files,
media and exports use the same existing native services.

## Contract and sequencing

1. **Compile the real editor.** Move presentation geometry, static copy,
   control identities and button-to-command bindings into the checked-in
   GScene collection. The pinned Goya SDK resolves layout and runs the
   deterministic, input-free D1 bindings at startup, reducing them to a
   Studio view model. The local browser is a presentation adapter, not an
   alternate GScene parser. Invalid, clipped, ambiguous or unbound controls
   fail startup rather than silently becoming inert. No scene can introduce
   a filesystem, process, or network capability through a button.
2. **Move the dynamic editor UI.** Port modal workflows, keyboard maps and
   timeline/source/program surfaces to GScene contracts with typed
   input/output adapters. Inventory each browser widget and qualify its
   replacement with pointer, keyboard, and revision-change coverage before
   retiring it. Keep unsupported render features explicit.
3. **Qualify the native target.** Build and exercise native Goya presentation
   of the same collection plus monitor and timeline bindings. Supplying a
   scene file is not evidence that the native renderer presents it. Retire
   the browser presentation only after equivalent project, edit, recovery
   and delivery workflows pass in the replacement.

The project journal remains the authority for edits and revisions. Native
VVF remains the authority for decoding and encoding. Import, persistence,
audio, and delivery are host capabilities. A compiled action selects a
known Studio capability; it is never executed as shell, JS, arbitrary HTTP,
or direct project storage access. Preserve the exact-output, file-size,
bounded-range, recovery and pinned-build constraints in the parity directive.

## Acceptance for the first migration

- Build both pinned dependencies from the locked graph, without changing
  Sash/Neptune or the VVF bitstream.
- Load all four workspaces through the normal launcher. Test proportional
  placement, accessible input labels authored in GScene, refusal for unknown
  or missing actions, and a renamed/remapped button using the same host.
- Import, trim, undo and export via real UI and compare reconstructed RGB
  against a source-derived oracle. Run the full Deliver regression gate.
- Keep gap status unchanged until a full acceptance requirement passes.

## First migration evidence, 17 December 2026

`run-local.sh` built the four production workspace descriptions using Goya's
layout engine. Goya compiled and evaluated every button's D1 binding at
startup; the browser dispatches only the resulting admitted command ID.
The native Wayland control layout is also authored separately in
[`native-controls.gscene`](../scenes/native-controls.gscene). Its current host
does not yet present the four-workspace app or live pixel monitors.

The [Chromium receipt](evidence/gscene/editorial-runtime-20261217.json) covers a real
local launch, RGBV import, seek via the GScene-labelled input, trim,
undo and redo, Operations history, and re-decoding a delivered VVF to six
independently specified exact frames (3,480 RGBV bytes including the header).
A second launch modified only a copy of Edit's GScene: the existing Undo button
was relabelled and bound to Append. A real click appended the existing asset,
incrementing the revision and doubling its clip list. No browser code changed
in the copy. Neither run raised a page error. Run with Playwright and a local
Chromium, setting `CHROMIUM`, `VVF_BIN` and `GOYA_STUDIO_BIN`:

```sh
python3 gscene_rewrite_browser_trial.py
```

**Still on the browser side:** timeline drawing and drag/snap, modal edit
workflows, project state display, and Source/Program image/audio presentation.
Neither a native Wayland parity run nor a performance improvement follows
from these results.

### Trim workflow contract
Move Slip and Slide together: they share a revision-pinned frame-shift form,
but describe different edits. Each scene owns layout, copy, accessible
identity and Apply/Cancel bindings. The presenter provides native dialog
focus management, fills computed range/result slots, and submits only a
validated trim against the captured revision. These scenes must not gain
access to any other host action. Verify exact source selection, unchanged
upper layers and timeline duration, out-of-bounds refusal, undo/redo, and
rejection after a concurrent edit. Wayland presentation is a separate gate.

The trim scenes passed the existing Chromium Slip and Slide workflows,
including signed offsets, keyboard submission, Escape/focus restoration,
unchanged upper layers and history. The Slip trial also confirmed stale
revision rejection; Slide verified the original middle source range,
compensated neighbors and dialog fit at 390 px. Re-running the main workspace
trial still exported six exactly matched frames. Test commands:
`python3 slip_trim_browser_trial.py`, `python3 slide_trim_browser_trial.py`,
and `python3 gscene_rewrite_browser_trial.py`. The dialog is still presented
by the browser. This does not close ST-004.

### Timeline marker workflow

The opt-in V3 [marker dialog](../scenes/marker-dialog.gscene) now owns its
layout, labels, and Add, Seek, Remove and Close bindings. Goya compiles all
four actions; the host refuses mismatched actions and never passes a scene
string to the project journal as an operation. The browser repeats a pair
of compiled controls per row and supplies the selected marker ID and active
revision. It still handles DOM focus, scrolling and the live marker list.

Acceptance: use the actual marker and main editor browser trials. Existing
projects must keep markers hidden; changes belong only to marker metadata,
stale operations must refresh without committing, and Add/Seek/Remove,
undo/redo and closing an empty form must keep native picture bytes intact.

The Goya+Chromium marker trial passed: the V1/V2 control stays hidden,
revision conflicts reject marker writes and refresh the list, edits and
undo/redo leave the reference frame unchanged, and the GScene Close action
works with an empty label at 390 px. The independent six-frame VVF export
also matched again. Native display qualification is still open.

### Edit keyboard workflow contract

The [keyboard scene](../scenes/keyboard-dialog.gscene) owns shortcut scopes,
key chords, command bindings and help copy. Key rows compile as Goya buttons
with D1 commands; the presenter uses the compiled rows both for dispatch and
for accessible shortcut help. The presenter adapts platform key events,
focus, scrolling and native dialog semantics. A focused Source or Program
monitor cannot consume the other monitor's keys. Focused timeline clips have
their own navigation scope; text input, IME, modal and native button activation
take priority. Enter and Space selection on timeline clips remain native
button behavior rather than simulated edits.

Only bounded known chords and scope-specific commands are admitted. Reject
duplicates and unrecognized scope, chord or action at startup. A scene cannot
add a capability. Verify in Chromium that a change to the scene alone remaps a
key, updates help and applies the corresponding edit, and that mutating actions
still follow the journal and undo/redo. Check narrow dialog close/focus and
run the independent exact VVF export trial. Native display remains separate.

Test with `python3 keyboard_browser_trial.py` and
`python3 timeline_keyboard_browser_trial.py` with the pinned Goya build
and Chromium. The keyboard trial exercises focused Source/Program stepping,
a revisioned trim with undo/redo, and a second launch where only the GScene
changes: K replaces Right Arrow in Source and J replaces I for a Program trim.
Help and accessible key metadata reflect the remap at 390 px. The timeline trial checks directional focus across tracks
and confirms that navigation alone does not mutate the project.

### Native Program still: first Wayland presentation slice

Keep the regular editor launcher unchanged unless explicitly asked for a
native Program frame. The first native target is a **read-only still**:
GScene owns the native window's Program title, metadata row, picture pane
and backdrop. The host pins one journal revision and frame number, uses
the existing exact VVF source-range reader, then converts only that picture
to a bounded, aspect-preserving display sample. The Rust/Wayland renderer
takes a local binary input with a fixed header and one RGBA frame; no HTTP,
browser, temporary RGBV clip, or new codec. Source RGB, stored project data
and export remain unchanged. The title must identify the presented picture
as a snapshot, not follow a later edit or imply continuous playback.

Acceptance: verify independent exact pixel samples from real native VVF
media, compare base/layer resolution, refuse stale revisions and malformed
frames, require a real Wayland buffer commit even in headless-compositor
qualification, and fail cleanly when the display is unavailable. Resize
must not spill picture pixels outside the authored pane. A standalone
Program still is not completion of the native editor or real-time 4K.

On a Linux Wayland session, open timeline frame 12 at revision 4:

```sh
sh run-local.sh /path/to/project --native-program 12 --revision 4
```

Frame numbers are zero-based. Omit the revision to use the current one at
launch; the window stays on that snapshot. Exit by closing the window.
`tests/test_native_program.py` compares decoded N0 VVF base/layer
frames against an independently generated source, tests a concurrent edit
and checks the Rust packet rejects invalid lengths and dimensions. The
hosted Wayland trial additionally requires a real `wl_buffer` attachment
and commit from the normal launcher under Weston. It does not measure
playback speed or qualify other editing controls.

### Native Program review: keyboard frame stepping

Extend the still into a revision-pinned, read-only review session. A separate
GScene authors the title, keyboard help, status and picture pane. The native
adapter uses unmodified Left/Right for stepping and Escape to close. It
clears the previous picture when the user steps. The decoder runs away from
the Wayland loop; there is one decode in flight and at most one pending
request. Every reply carries its request number, revision and frame index.
Only the current matching reply can fill the pane. A concurrent edit makes
new decode requests fail closed without switching revisions. This is frame
review, not automatic playback, and does not replace the browser editor.

Open at the first frame of revision 4 with:

```sh
sh run-local.sh /path/to/project --native-review 0 --revision 4
```

Left/Right steps, Escape closes. After a project edit, reopen to review the
new revision. The hosted test uses the real Wayland path and triggers one
synthetic step through the same seek state transition; it does not pretend
to inject a physical keypress. It requires compositor buffer attachments
and committed frame reports for both frame 0 and frame 1.

### First native timeline edit: split at playhead

Explicit edit mode adds one GScene button with a D1 binding to the host's
split capability. It is disabled until the current picture has committed.
The pinned journal revision must still be current, and the playhead must
be strictly inside a base clip with no higher video layer covering it.
Split changes structure only: duration, pixels, upper layers and delivery
remain unchanged. Stale/ambiguous/boundary requests must write nothing.

Use `sh run-local.sh /path/to/project --native-edit 12 --revision 4` and
press **Split base clip** after the image appears. The monitor stays on the
same frame while the revision increases. The GScene D1 binding is checked
before the window opens. The hosted trial dispatches the same split
transition as the button, then checks the new SQLite revision and ranges.
Reopen to follow a peer edit.

### Native split history

Keep a narrow undo boundary for this window: Undo and Redo affect only
splits made here, not existing or peer editor history. The project journal
still owns revisions, storage and recovery. New splits discard this
window's redo branch. A stale revision cannot silently roll back a peer.
All three buttons are GScene D1 commands. History operations must not
change timeline duration, decoded picture bytes, or source media.

The hosted smoke now follows split → Undo → Redo in one native window and
requires four presentations of the same frame at increasing revisions.
Independent checks compare decoded pixels at each step and prove neither
older undo history nor a peer edit can be overwritten by the window.

### Hosted qualification diagnostics

Deliver's strict gate returns an exit code but does not include the captured
test transcript. The hosted workflow writes the suite transcript to a
fresh runner-local file and prints it on failure. It does not rerun tests,
suppress failures or skip the parity gate. Keep this output separate from
any project data and do not use it to admit a gap.

### Native timeline overview and point-seek

The edit GScene now authors a timeline pane and its legend. It shows the
base clip boundaries on the bottom, the union of upper video on top, and
a playhead. This is a navigation overview, not a fully editable multitrack
timeline. Upper overlaps are merged only for display; the journal and
exact export remain unchanged.

Each accepted Program frame and its bounded list of half-open intervals
comes from the same journal snapshot. No prior projection is shown while
a new seek or edit is pending. The renderer scales intervals to the pane
width; it never rounds the edit graph itself. An in-pane click maps directly
to a frame without an edit, including at the far left. The right edge is
exclusive. A peer edit still requires reopening at the new revision.

The hosted test clicks the authored pane through the same coordinate
mapping with a synthetic test input after Redo, checks the last seek leaves
the revision unchanged, and checks real compositor buffer commits.
Physical input injection, dragging, track editing and real-time playback
are outside this slice.
