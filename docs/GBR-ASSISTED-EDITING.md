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
