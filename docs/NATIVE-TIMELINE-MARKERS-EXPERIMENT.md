# Native timeline marker qualification (experimental)

## Contract

- Marker metadata belongs to the project editorial timeline. It is not a
  Source In/Out point, source/media marker, or rendered pixel annotation.
  A marker is an exact integer program frame, a stable local identifier,
  a bounded label, and a kind (comment, cue, or chapter).
- Anchors are absolute, zero-based **program frame positions** in the
  project timebase. Insert, overwrite, roll, slip, slide, and any other
  picture edit do not move markers automatically. A cut can change the
  footage underneath a marker. If an edit would leave a marker outside
  the new timeline, the edit is refused; explicitly move or remove that
  marker before shortening. The endpoint equal to duration is not a
  drawable frame and is refused.
- Authoring replaces the entire marker list with both the expected
  project revision and the canonical hash of the current list. It
  rejects stale lists, duplicate IDs, unsafe labels, out-of-range frames,
  and invalid list ordering. Exact intellectual origin is not inferred.
  Retrying the same command ID does not commit twice.
- Metadata belongs to the same committed SQLite history graph as the
  picture cuts. An edit, its marker list, the optimistic revision, and the
  history cursor are one transaction. Undo/Redo restores the corresponding
  snapshot; corrupted marker history cannot be falsely published through
  the cursor. A checkpoint keeps the editorial state and history; the
  media assets remain separate and unchanged.

## Compatibility and export boundaries

- Normal native projects still initialise as V2. Reading a V1 or V2
  project must not modify its schema or admit native marker metadata.
  Only explicit marker-project initialisation uses experimental V3.
  Older readers reject V3 up front, before an Undo branch can erase
  metadata they don't understand. A V2→V3 upgrade and a downgrade are
  **not** supplied by this slice; design an explicit recoverable copy
  operation and independently qualify old-project rollback before
  enabling this for existing projects.
- OTIO import already refuses marked source documents. OTIO conform must
  preserve valid existing program anchors or refuse the replacement if
  it shortens past them. OTIO export must refuse a current marked graph
  until it can faithfully carry IDs, kinds, ordering, and exact rational
  frame placement. Do not silently drop authored metadata.
- Ordinary RGBV/VVF/MP4 output is rendered media, not an editable project
  or a marker/chapter carrier. Marker metadata cannot be recovered from
  those outputs. The experiment has no marker UI, source proxy changes,
  subtitle mapping, chapter muxing, or cross-application parity claim.

## Evidence needed

1. Create a marker-enabled native project and reopen it. Verify exact
   integer boundaries at 30000/1001, an anchor beyond V1 but within an
   upper-layer extension, two independently identified markers at one
   frame, stale full-list/revision rejection, and no-op retry behavior.
2. Use real edits and Undo/Redo through the existing transaction path.
   Verify program-fixed anchors and refusal if the timeline becomes too
   short. Inject an interrupted write and malformed historic marker row;
   the current revision and marker set must remain intact.
3. Save a committed checkpoint, restore to a fresh destination, and
   compare marker list, graph and Undo/Redo history. Verify V1/V2 defaults
   and that the prior schema reader rejects V3.
4. Verify marked OTIO export refusal before any output is published,
   conform without marker loss, exact media reconstruction unaffected by
   adding a marker, and unchanged behavior of an unmarked normal project.

## Try it locally

```sh
python studio.py ./new-marked-project init --timeline-markers
# Import media and append a clip using the normal typed editing commands.
python studio.py ./new-marked-project markers
# Use the returned revision and before_sha256. Pass the entire ordered list.
python studio.py ./new-marked-project edit \
  '{"op":"set-markers","before_sha256":"HASH_FROM_MARKERS","markers":[{"id":"slate-1","frame":0,"label":"Slate","kind":"cue"}]}' \
  --revision CURRENT_REVISION --id add-slate
```

Run `VVF_STUDIO_TEST_VVF=/path/to/vvf python -m unittest discover -s tests -p test_native_timeline_markers.py -v`.

### Edit workspace opt-in

Open an already-created V3 project in the normal Goya Studio host and go to
**Edit → Markers**. The modal lists Program markers by frame and ID. Select a
marker label to seek to its current frame; no edit or history entry is written
by seeking. To add a comment marker, position the Program playhead on a picture
frame, open the dialog, enter a label, and choose **Add at frame …**. Remove
edits apply only to the explicitly selected marker. Both changes use the same
project Undo/Redo as a cut. The ordinary V1/V2 UI does not show the button,
and the end-of-timeline cursor cannot accept a new marker.

A dedicated authenticated request uses a 384 KiB cap to fit a legal full marker
list even with JSON escaping, without raising the ordinary edit endpoint's cap.
The native handler compares both revision and canonical list digest; stale
edits are refused and the refreshed list is shown without automatically
replaying the requested change. Markers are rendered as text and hold no
script, links or external requests. No native creation/migration UI, marker
types beyond comments when adding, on-ruler icons, marker metadata export,
or clip-relative marker behavior is implied. Test with
`GOYA_STUDIO_BIN=… VVF_STUDIO_TEST_VVF=… CHROMIUM=… python timeline_markers_browser_trial.py`.
