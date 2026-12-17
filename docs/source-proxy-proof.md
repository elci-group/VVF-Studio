# Source-asset proxy audition proof

## Scope and design

Studio already has a separately labelled, revision-specific audible
timeline MP4. This proof instead caches bounded low-resolution frames
for **one immutable source asset**, then renders a standalone local
source-tick scrubber. It is an opt-in tool, not a new Studio mode or
native 4K performance feature. It has no audio and never changes the
project graph, edit timebase, exact frame endpoints or delivery.

A versioned fixed header binds source asset identity, original RGB geometry,
original rational timebase, discrete frame count, derived geometry and
proxy payload SHA-256. Source identity is independently checked through
Studio before build and before reading. Reopening rejects wrong identities,
inconsistent geometry/timebase/count, truncated/changed cache data and
unsafe paths. Tick indexing is one-to-one, with no interpolation,
rate conversion or implied replace-media semantics. A payload checksum
is not authentication; do not treat an untrusted cache as provenance. A fixed nearest
sampling kernel is intentionally simple; it is not an output-grade resize.

Cache writing uses one current native input frame, bounded classic VVF
requests and an atomic no-overwrite publication. HTML audition embeds only
a small range of low-resolution PNGs and labels every selection as a
**proxy**, including original and preview dimensions and the source tick
at the original timebase. It does not host a service, access the internet,
or replace the editor's exact frame. When source content changes, regenerate
by its new asset ID; an already exported standalone page is a labelled
snapshot, not a live project connection.

## Pass/fail checks

1. An independent patterned fixture must match the expected reduced pixel
   samples at selected source ticks; first, middle and last seeks must
   retain the original tick counts and rational timebase.
2. Same project graph, revision, exact still bytes and rendered export
   bytes with and without a built cache, including on an edited timeline.
3. Wrong asset plus altered header/timebase/count, truncated payload, altered
   bytes, unsafe links, source mutation and unsafe overwrite must fail closed.
4. A native VVF fixture (when the pinned binary is available) must have
   exactly one proxy frame per canonical tick without an RGBV intermediate.
5. The standalone page must remain labelled after moving the scrubber and
   must not fetch external assets. If an existing local 4K source can be
   reused cheaply, measure cache preparation and labelled preview separately;
   report neither as native playback or editor delivery.

## Use and evidence

From a Studio checkout with an existing project and canonical asset ID:

```sh
python3 studio_source_proxy.py --vvf "$VVF_BIN" PROJECT ASSET_ID build source.vsp
python3 studio_source_proxy.py PROJECT ASSET_ID audition source.vsp audition.html --start 0 --end 8
```

Open `audition.html` in a browser. The labelled source slider is a
preview-only snapshot. Both output paths refuse overwrite. Keep cache and
HTML outside the canonical media directory. Never use either at export.

Six native regression tests and a separate actual Chromium trial passed, including independent pixels, stale/corrupt caches, failed-build
cleanup, exact edited export, label persistence and no remote page requests.
Run the browser check separately with
`VVF_STUDIO_TEST_CHROMIUM=/path/to/chromium python3 source_proxy_browser_trial.py`.
For an independent real-footage control, this proof reused the
[official UVG-VCM Highway View excerpt](evidence/playback/uvg-vcm-highway.md)
and existing normalized RGB8 oracle. It did not download or re-encode
new source data. One eight-frame 3840×2160/60 source yielded a 5,529,696-byte
640×360 cache. The existing VVF import conformance check took 41.01 s;
separate cache generation 22.37 s; reopening and checking the local cache
and asset 63.0 ms; and packing the offline page 210 ms. Three selected
proxy indices (0, 3, 7) matched independent source sample positions.
With an already verified open cache those local index reads took
0.28 / 0.60 / 0.47 ms. Separately, local offline Chromium decoded the
displayed replacement PNGs in 1.8 / 23.3 / 23.8 ms. The timing receipt is
[separate](evidence/playback/source-proxy-audition.json).
This is an isolated source-audition proof, not integrated Source Monitor
playback, native 4K timeline playback, or export performance.
