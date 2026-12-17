# ST-003: Where the classic native 4K decoder spends its time

**Question.** Would caching parsed bricks remove the bottleneck in Studio’s
exact Program Monitor? The earlier overlap test showed repeat work but could
not distinguish file access from decoding.

**Test.** Use the unchanged [UVG-VCM Highway View fixture](uvg-vcm-highway.md):
eight 3840×2160 RGB8 frames from one actual clip, native 60 fps, exact decode
from the same 68,425,900-byte bitstream. Compare two stock timings bracketing
one instrumented run for each interval. Both builds use the same compiler and
locked VVF revision; the patch only adds timers. Every run streams RGBV via a
pipe and checks the header, output length and complete pixel SHA-256 against
the corresponding range from the independent normalized source. No complete
decoded output file is generated. A separate tiny smoke test accepted the
original reference and rejected a one-byte change.

The instrumented build times brick reads (including allocation and OS-buffered
I/O), ordinary scene parsing, and the coded-samples path’s setup, explicit
segment checks/restarts, per-frame entropy and predictor work, and output
callback. Some integrity work may occur in setup. Thread times are summed
across both workers, so they cannot be added to or subtracted from process
wall time. Callback time includes frame-lock wait and tile placement.
Process wall timings include the independent streaming output hash. No cache
flush, real-time claims, or change to Studio’s pinned binaries or defaults.

## Reproduce

Use a disposable checkout of VVF at
`d2952b888ff1514dff94440f4a8607f3b94240ad`. Build and save the control
before applying [the instrumentation patch](classic-stage-probe.patch).
Use the same compiler and `cargo build --release --locked -p vvf-cli --bin vvf`
for both. This was run on Linux 6.18.64, AMD EPYC 9V74 (nine logical CPUs
available), Rust 1.100.1, classic range mode with two workers and explicit
`--decode-n 0`.

```sh
python3 tools/profile-classic-stages.py highway.rgbv highway.vvf \
  /path/to/unmodified-vvf /path/to/instrumented-vvf
```

## Result

| Exact request | Native window | Median control wall | Instrumented wall | Brick reads (calls; thread time) | Scene parses (calls; thread time) | Sample frame coding (calls; thread time) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Frames 0–7 | 4 | 19.109 s | 18.796 s | 270; 44 ms | 242; 33.238 s | 112; 1.188 s |
| Frames 0–7 | 8 | 10.987 s | 11.392 s | 135; 37 ms | 121; 18.394 s | 112; 1.284 s |
| Frame 0 | 4 | 9.580 s | 9.101 s | 135; 29 ms | 121; 16.703 s | 14; 163 ms |
| Frame 7 | 4 | 9.928 s | 10.388 s | 135; 35 ms | 121; 19.214 s | 28; 304 ms |

[Machine-readable timings and pixel hashes](uvg-highway-classic-stages.json).
All 12 decodes matched the independent output for their interval.

- **This fixture overwhelmingly spends its measured stage time in ordinary
  scene parsing, not OS-buffered reads.** Each single-frame seek parsed
  121 scenes just like the full eight-frame request. The scene parser may
  decode compressed programme payloads as it builds a scene; “parse” is not
  just header validation. Programme evaluation after the parser returned
  was not timed independently and is not included in the sample column.
- The eight-frame window halves repeated scene parses and lowered stock
  process wall time by **42.5%** at the same two workers on this input. The
  number of sample frame-coding calls was unchanged. This does not isolate
  a kernel gain, change defaults, or pass the standalone 66% target.
- **Next experiment:** measure retained size and cold/warm latency for a
  bounded native cache of validated programme scenes. Keep exact verification,
  charge actual live memory (including decoded frames), invalidate on source
  change and avoid holding an entire UHD window by default. Compare
  identical forward, backward and cross-window requests against the stock
  decoder on material with both mostly programme and mostly samples bricks.
  Keep cold-start latency, peak process memory and steady-state timeline
  drops separate. Do not infer a benefit from cached file bytes alone.

ST-003 remains partial. No display, audio, weak-device test, sustained
UHD playback or universal speedup is demonstrated here.
