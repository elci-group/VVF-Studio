# Program preview revision isolation (ST-004)

Program displays a still only for the current timeline revision and
seek frame. During a new request it shows a loading state instead of
leaving superseded pixels under the now-current program position. A
failed attempt is not cached as a rendered frame: reseek the same
position to retry.

The presenter binds each request to the revision, frame and current
monitor. A late reply cannot paint after an edit, reseek or Workspace
change. The native renderer and existing exact VVF decode were not
changed.

## Controlled real-editor trial

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio VVF_STUDIO_TEST_VVF=/path/to/vvf \
  CHROMIUM=/path/to/chromium python3 studio_program_revision_trial.py
```

The trial uses two generated RGB8 clips encoded as native N0 VVF. It
holds the actual old-revision Program response, deletes the first clip
through the editor, holds the new-revision response, then delivers them
out of order. Chromium must not paint superseded pixels during either
pending request or after the old result arrives. The trial compares
decompressed browser RGB with the source pictures, not just frame
labels. It injects one ordinary renderer error, repeats the same seek,
and checks that a fresh Workspace server returns the same exact PNG and
native RGB from the committed revision.

The original presenter already discarded the late old-revision reply,
but kept previous pixels visible during the request and prevented a
same-frame retry after a non-busy error. The trial's `--observe` mode
records that original behavior without failing on those two defects.

This is still-frame evidence in the Goya-compiled Chromium presenter.
It is not full proxy playback recovery, real-time 4K qualification,
a complete native Goya edit-runtime handoff, or a claim that existing
in-flight native decode work is cancelled by a reseek.

Compare the [original presenter receipt](evidence/playback/program-preview-before.json)
with the [qualified patch receipt](evidence/playback/program-preview-after.json).
Both reconstructed the same committed PNG after restart.
