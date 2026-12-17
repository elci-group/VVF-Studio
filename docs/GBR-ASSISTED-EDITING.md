# GBR-assisted editing on constrained devices

## Product contract

Evaluate an **opt-in exact preview assist** for slow devices. The edit
graph remains frame-accurate and deterministic. GBR can propose a way
to draw an eligible region; it cannot change the edit, choose the source,
alter audio, or publish a master. A wrong or unavailable proposal must
leave the regular VVF route usable without waiting for a model or worker.

Use existing [VVF GBR research](https://github.com/elci-group/vvf/blob/d2952b888ff1514dff94440f4a8607f3b94240ad/docs/research/gbr-003/playback.md)
and [economic accounting](https://github.com/elci-group/vvf/blob/d2952b888ff1514dff94440f4a8607f3b94240ad/docs/research/gbr-003/economic.md)
as the baseline. The existing independent verifier reconstructs and
checks the candidate. A single uncached request cannot assume it avoids
local decoder work; that cost must be measured, not hidden.

## First implementation boundary

- Preview off by default. Scope each recipe to one committed project
  revision, exact source span and file fingerprints, display raster
  geometry and timebase. Revision changes, source mismatch or verification
  failures invalidate it. A recipe that has not passed verification is not
  usable, even if it is small or visually plausible.
- Begin with bounded deterministic candidate forms: exact repeated frames
  or simple analytically reconstructable picture regions. Count the cost
  of acquiring a canonical reference, proposing the recipe, verification,
  rendering the recipe, and inspecting its provenance. Avoid implicit
  remote inference and never execute arbitrary generated code.
- Low-performance clients must get the same edit state and operations as
  the native path. Report the first-use cost, preview delivery and cold
  seek separately from verified reuse. Export and original audio are not
  affected. No claim about native TV, iOS or Android performance without
  those device tests. An exact fallback may still be slow.

## Admission checklist

1. Independently compare every preview byte against the decoded reference
   for the same graph, revision, frame interval and raster.
2. Test an edited revision, changing source, intrinsic bounds, corrupt
   candidate, unsupported case and failed or unavailable producer. In
   each case the native route must remain correct and responsive.
3. Compare with native cold rendering, repeated scrubbing, and an
   equally bounded exact raster cache. Include setup plus verification
   in the effective cost, count retained bytes, and reject a purported
   efficiency win if it merely shifts the cost off the recorded clock.
4. Keep VVF bitstream, audio mapping, original media and export path
   untouched. Material source paths and candidate inputs stay local
   unless there is separate permission and documented for that workflow.
5. The experimental gate can verify a local mechanism while leaving
   practical admission red. A device rollout requires representative
   real footage, timed browser editing on a named low-performance device
   and no regression of exactness, native fallback or total memory.

## Local opt-in experiment

Launch your existing project explicitly with `sh run-local.sh PROJECT --gbr-preview`.
Set the playhead in Edit, open Operations and choose **Verify reusable
preview frames**. Studio verifies a small range once; still preview can
then reuse exact recipes for that revision. If the range is unsuitable,
the preview stays native. An edit invalidates the proof. Project files,
delivery and the default launch are unchanged. The local host restricts
preparation to at most eight visible source files and 128 MiB of
compressed source bytes across those files, and at most 64 MiB of
canonical RGB in the requested preview range.

The browser proof below uses the real Goya workspace and a VVF file. It
requires Chromium plus Python Playwright and Pillow. It
compares the recipe-returned PNG pixels to the expected native samples,
checks an unsigned request is refused, and proves an edit invalidates
the old preview while canonical decode still delivers the right frame.

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio VVF_STUDIO_TEST_VVF=/path/to/vvf \
  CHROMIUM=/path/to/chromium python3 gbr_preview_browser_trial.py
python3 bench_gbr_preview.py --vvf /path/to/vvf --out benchmark.json
```

[Measured one-core synthetic results](evidence/gbr-preview/single-core-synthetic.json):
eight structured replays took **77 ms including verification**, versus
**264 ms** native, with roughly **3.8 KB of recipe seed data** versus
**389 KB of raw frame data** (payload only). An ordinary in-memory raster
cache was faster at **37 ms**. Mixed content produced no hits and the
experimental route was slower once proof work was counted. These timings
are not results from an actual low-power client.

This feature uses deterministic GBR-style recipes, not a model or the
research Rust verifier on the live path. The audited upstream GBR-E
contract tests passed in a separate offline dependency resolution, not
against the exact official dependency lock, and are not an adoption gate.

## Real 4K check

[UVG-VCM Highway View results](evidence/gbr-preview/uvg-highway-4k.md)
([machine-readable receipt](evidence/gbr-preview/uvg-highway-4k.json)):
neither tested frame had an exact eligible recipe. On a single CPU,
two pair replays took **95.62 s** via GBR (including proof and native
fallback) versus **85.15 s** natively. An exact raster cache, including
population, took **36.41 s** and retained about **47.5 MiB** of RGB.
Every frame matched the normalized RGB8 reference exactly. This is a
limited host test, not a result on low-end hardware. Keep GBR opt-in;
use exact caching or editing proxies for ordinary footage before
considering broader GBR admission.

Run the fixture benchmark by passing the work directory used by
the Highway View playback test (containing `edit/` and `highway.rgbv`),
the pinned native VVF executable, and an output receipt path:

```sh
python3 bench_gbr_real.py UVG_WORKDIR /path/to/vvf benchmark-uvg4k.json
```
