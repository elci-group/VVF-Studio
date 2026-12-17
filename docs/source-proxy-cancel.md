# Source Monitor cancellation

The active Source Monitor button offers Cancel proxy only on the current asset
while preparation is running; a separate status announces preparation,
cancellation and completion without replacing the image or exact-source label.
Cancellation is a session-authenticated command with asset and opaque build ID.
A cancelled or stale command is never allowed to signal a replacement run, even
if that run uses the same asset. The running job and ID are checked under the
session mutex. Stop only that worker's owned POSIX process group and let the
existing waiter reap it and dispose of its private working directory before
allowing a replacement. Start no work automatically. Never cancel Program work,
original decode, export, or canonical media, and write nothing to project state.

Acceptance: a real sleeping child spawns its own descendant and writes a partial
file; wrong-asset, wrong-ID and previously valid stale requests must not stop
it. A valid cancellation must stop the process group, reap the child, remove
partial output, and preserve canonical frames and project/export bytes. A
Goya-compiled Chromium run must demonstrate the status and original frame,
button-driven authenticated cancellation, no automatic retry, a manual retry
with a new ID, stale-request rejection, and use of the ready proxy thereafter.
Native process cleanup is qualified on Linux only.

## Verification

Run the five process, lifecycle and exactness checks from the Studio root:

```sh
python -m unittest discover -s tests -p test_source_proxy_session.py -v
python source_proxy_monitor_browser_trial.py \\
  --goya /path/to/goya-studio --chromium /path/to/chromium --cpu-throttle 4
```

The Chromium trial compiles the Goya collection, uses the authenticated local
HTTP host, and shows that a blocked preparation is cancellable without changing
the canonical frame. It rejects unauthenticated cancellation and stale tokens,
removes the private build store, never auto-retries, and keeps exact export bytes
unchanged. The loopback test uses a small RGBV source, not a 4K native playback
qualification. Optional 4× Chromium emulation is not a physical low-end device.

A [separate Linux run on the fixed real 4K excerpt](evidence/playback/source-proxy-cancel-native-uvg.json)
observed the actual nested native VVF decode child and confirmed the
owned worker group and partial cache were removed. Opening the original
after cancellation still produced the same preview pixels as the
canonical normalized RGB8 oracle. This is one local cancellation
check, not a playback or device-performance benchmark.
