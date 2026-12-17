# ST-003: Native decoder attribution and worker-count experiment

**Not a parity close.** This isolates the existing CPU decoder from
Studio batching, proxy creation, Goya, presentation and audio. It
measures launch-to-first-RGB-frame and full decode through a pipe.
VVF shadow-ledger time is measured in a separate audit run, not mixed
into the uninstrumented timing. It is inclusive wall time inside the
decoder's reconstruction stage, not CPU cycles or isolated parse time.
An independent RGBV input digest is compared against a separate decoded
digest for each native configuration.

## Controlled source and method

A seeded 3840×2160 RGB8, 24 fps, 16-frame texture control combines
scrolling grain, a moving independent textured region and intermittent
high-entropy noise. It is synthetic, not a production workload. The
existing VVF CLI produced one exact 16-frame tiled window containing
135 programme bricks. A single 334,448,098-byte VVF source was used
unaltered for every run. VVF SHA-256:
`5ef78e37c365f7766d275ebf1b6d78f10ab2ff7c10e73409740abd49c830979f`.
Exact pixel digest (no RGBV header):
`2da22621265a9e7d2672c17dc3aab6d5f9a7185ebd2caff5ad79ca156a050b80`.
This requires no alternate encode, output cache, or full reconstructed
timeline. Source verification, independent output hashing and telemetry
are not timed together with the uninstrumented screening passes.

On the shared AMD EPYC 9V74 Linux runner with 9 eligible CPUs:

| Window / workers | First RGB frame | Whole process | Native Decode stage, separately audited | Decode stage invocations | Decoder first-ready RSS / sampled HWM |
|---|---:|---:|---:|---:|---:|
| 4 / 2 | 25.708 s | 100.651 s | 97.691 s | 4 | 98.1 / 136.8 MiB |
| 4 / 4 | 13.391 s | 50.381 s | 49.785 s | 4 | 110.3 / 169.9 MiB |
| 8 / 2 | 25.736 s | 50.158 s | 49.738 s | 2 | 202.7 / 231.6 MiB |
| 8 / 4 | 18.004 s | 34.962 s | 35.803 s | 2 | 207.8 / 246.3 MiB |

This is one uninstrumented screening pass plus one exact audited pass
per combination. The native decoder schedules the source window's 135
bricks for each overlapping decode request, so four-to-two invocations
halve nominal brick visits (540 to 270, excluding possible internal
retry work). The shadow ledger establishes less elapsed time inside
decoding, not just fewer Studio calls. It does not instrument programme
parsing and reconstruction independently. The independent timings for
the whole process and shadow stages must not be subtracted as if sampled
in one run. The RSS figures cover the native child only, sampled through
Linux procfs; they are not total application or GPU memory.

The fastest full run lowered wall time 65.3% and the separately audited
native stage 63.3%. Neither clears the 66% time-reduction requirement.
It delivered just 0.46 fps. The fastest start (4/4) is not the fastest
full job. This is a material workload-dependent tradeoff, so neither the
worker count nor the default decode window changes.

For comparison, a three-run alternating-order **flat** 4K native-only
control held the 8-frame window fixed. 2→4 workers reduced median total
3.606→2.127 s (41.0%) and median first frame 1.672→0.833 s. Both
matched the unchanged source's exact pixel digest with two native Decode
stage invocations each. The largest sampled child HWM was 198.1→203.3 MiB.
The resource accounting is separate from application memory.

Raw observations: [textured screen](textured-native-screen.json) and
[flat worker comparison](flat-native-worker-ablation.json), and [flat Studio four-worker headless verification](flat-studio-four-workers.json).

Through the actual Studio project benchmark, the four-worker / eight-window
setting delivered each 16-frame flat run at 3.939, 6.096 and 6.382 fps,
with 12, 12 and 9 late frames respectively. Every RGB byte matched in
a separate Studio verification pass. This was not contemporaneous with
the earlier two-worker Studio comparison, and the exposed option does
not change display, audio or proxy behaviour.

## Commands

Use the verified VVF binary from the runtime lock. The textured fixture
generator needs NumPy and around 1.1 GiB of working disk; the flat control
does not require NumPy. Neither generated fixture is checked into Git.

```sh
python3 tools/make-playback-fixture.py --vvf "$VVF_BIN" --pattern textured /tmp/vvf-textured-4k
python3 tools/profile-native-window.py /tmp/vvf-textured-4k/uhd.vvf /tmp/vvf-textured-4k/uhd.rgbv \
  --vvf "$VVF_BIN" --window 4 8 --workers 2 4 --repeats 1
```

The optional Studio benchmark/API worker count is bounded to 1–4 and
leaves the two-worker default intact; the diagnostic native-only tool
can screen up to eight workers separately. Frames remain exact N0 and
host batch/window bounds do not increase when choosing more workers.
Rendering, sustained playback, in-timeline seeking, audio timing, long
runtimes and representative licensed footage still require qualification.
