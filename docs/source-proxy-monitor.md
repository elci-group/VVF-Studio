# Opt-in Source Monitor integration

Design and pass/fail gates, before shared-file changes:

- Compile the Source action in the real Edit GScene collection. Default
  Source seeks remain on the existing canonical route. Starting a proxy
  build is explicit, and using a prepared proxy requires a second explicit
  action. Switch back to original at any time. Proxy images carry a visible
  preview-only label and separate route; never silently relabel original.
- One session-owned child process for preparation, one bounded temporary
  asset cache and one proxy read slot. Background Linux work uses a
  one-frame native VVF window, one native VVF worker and nice +8 where
  available. This is separate from both existing exact video semaphores
  and never holds the Work lock. It is not a CPU reservation, and disk
  or CPU contention can still affect responsiveness.
- Require the selected immutable source identity on both routes. A failed
  cache shows an error and does not change canonical frames, frame numbers,
  source marks, project graph, revision or exports. Switching assets/
  disabling the proxy immediately makes the next Source request canonical.
  Terminate the owned process group on shutdown and clean its temporary
  cache, without touching sources or published outputs.
- Tests: authenticate both routes, compile the GScene, exercise initial
  original → prepare → original while preparing → still original after
  ready → explicit proxy → original again in Chromium. Independently
  verify graph and exact bytes/exports unchanged. A blocked or in-flight
  prepare must not hold either exact decode slot; shutdown must not leave
  a worker or temp directory. This is source scrubbing, not ST-003
  real-time timeline qualification.

## Use and verification

In **Edit**, choose a source, click **Prepare proxy**, then wait for
**Use proxy**. Preparation and availability do not change the Source
monitor mode. Click **Use proxy** to use the labelled cached preview.
Click **Use original** to return immediately to the canonical route.
A failed integrity check invalidates the cache and returns to a labelled
original frame; **Retry proxy** is an explicit rebuild option. The cache
is temporary and not used by Program, exact still requests, edit
commands, archive or delivery. Nothing is automatically prepared.

The Source proxy is one immutable-asset cache per Workspace. Its
session-owned process group is terminated on close, and its temporary
directory is removed. Native preparation is limited to 240 source
ticks, 2 GiB of decoded input work, 128 MiB of derived storage and a
180-second child deadline. The child uses one classic VVF worker and a
one-frame window; it is run at nice +8 on Linux if `nice` is available.
The worker, cache reads and exact slots are separate. Normal source
and program frame calls succeeded while a deliberately blocked
preparation child owned its live process group. This proves slot
availability, not isolation from hardware contention.

The actual Goya compiler validated all four scenes. The separate
`source_proxy_monitor_browser_trial.py` verification loaded the
Goya-compiled Edit scene in local Chromium. It observed canonical Source
reads before preparation, while preparation was active and while a
ready proxy remained unselected. The labelled proxy only loaded after
explicit use. Toggling off sent a canonical request immediately, and
a corrupted proxy was rejected and no longer displayed. Source tick
numbers and exact edited export bytes were unchanged. Four native/session tests use an owned synthetic fixture, not Chromium:
exact-slot and process-group isolation; ready preview and exact output;
one-seal/multiple-seek; and byte-identical replacements of either cached
or canonical paths (the latter checks are exercised independently).

Optional UI-only smoke: with **4× Chromium CPU emulation** and an
already ready tiny synthetic cache, three Source seek-and-paint
observations were 100.0, 130.1 and 86.2 ms. This included browser,
Playwright and local host overhead; this is not a real low-end
device measurement, 4K native playback or preparation speed.
[Chromium interaction receipt](evidence/playback/source-proxy-monitor-browser.json).
The independent real 4K standalone-cache evidence is recorded in
[the standalone source audition proof](source-proxy-proof.md).

## Warm-cache cost and verification boundaries

The first read of a ready session holds a descriptor after fully checking
the canonical identity and proxy payload, including source geometry/
timebase/count and active proxy path. Thereafter the separate reader
slot serializes access, replacement and close. A read checks the
active cache path and opened file inode/size/mtime/ctime and the current
canonical picture/audio binding and metadata before and after the
frame access. Byte-identical inode replacement is considered drift;
a failed seal or drift invalidates the descriptor and never returns a
proxy image. Standalone reopening still does a full seal. This is local
cache integrity, not authentication of externally supplied media.

A separate real 4K UVG **ready-cache fixture** exercise put an already
built 640×360 cache into a private monitor session (only in this test)
and measured the actual authenticated HTTP PNG route, not merely an
open file. In eight requests, the full seal ran exactly once. First
request including that seal took 282.2 ms; seven warm requests took
22.9–35.7 ms including HTTP and PNG encoding. This does not measure
real 4K browser playback, ingest, preparation, or low-end hardware.
[Ready HTTP route receipt](evidence/playback/source-proxy-monitor-ready-http.json).
