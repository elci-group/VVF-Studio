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
