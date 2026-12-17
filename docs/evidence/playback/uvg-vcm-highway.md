# ST-003: Native 4K footage check, UVG-VCM Highway View

This is a short, source-backed exactness and performance probe, **not**
sustained playback qualification. It isolates the pinned VVF decoder and
the real Studio timeline handoff. No display, Goya rendering, audio,
proxy generation, or viewer buffering is measured.

## Source and licence

**Highway View** by the Ultra Video Group at Tampere University, from
[UVG-VCM](https://ultravideo.fi/UVG-VCM/index.html), licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The
[publisher's download](https://ultravideo.fi/UVG-VCM/HighwayView/HighwayView_3840x2160_60fps_yuv444_16bits_600.yuv)
is 3840×2160 60fps planar 16-bit YUV 4:4:4, 600 frames. Cite T. Partanen,
M. Anttila, R. Kortelahti, G. Gautier, A. Mercat and J. Vanne,
“UVG-VCM: Benchmarking dataset for machine-oriented visual data compression,”
QoMEX, 2026 ([publisher's source and citation](https://ultravideo.fi/UVG-VCM/index.html)).

Only frames [0,8) were fetched. A complete raw frame is
`3840*2160*3*2 = 49,766,400 bytes`; eight separate HTTP byte ranges
totalled 398,131,200 bytes. Each returned an exact expected Content-Range
against a 29,859,840,000-byte source and the same ETag
`"6f3c90000-655272bd92300"`. No whole asset was downloaded.

Reference normalization: FFmpeg 7.1.6, planar `yuv444p16le` to packed
`rgb24`, using explicit full-range BT.709 matrix coefficients for a
deterministic benchmark representation. This is a declared conversion,
not a claim about publisher-specified colour metadata. Original 4K
dimensions, frame order and native 1/60 s timebase are preserved.
Exactness applies only **after** this 16-bit YUV → RGB8 conversion,
not to original YUV sample values. All tests consumed one unchanged
lossless VVF encode of that RGB8 oracle.

## Reproduction details

Use the pinned VVF CLI from Studio's runtime lock. Store generated
material only in dedicated, disk-backed work space. Download each frame
with `curl --range "$first-$last" --max-filesize 49766400` and check its
headers and exact body length; do not download all 600 frames.
Concatenate eight frames in index order and apply this transform
(the source data is not redistributed with the measurements):

```sh
python3 -c 'import struct,sys; sys.stdout.buffer.write(struct.pack("<4s5I", b"RGBV", 3840, 2160, 1, 60, 8))' > highway.rgbv
cat frame-[0-7].yuv | ffmpeg -hide_banner -loglevel error -nostdin -threads 1 -filter_threads 1 \
  -f rawvideo -pixel_format yuv444p16le -video_size 3840x2160 -framerate 60 -i pipe:0 \
  -vf 'scale=in_color_matrix=bt709:in_range=pc:out_range=pc:flags=bitexact+accurate_rnd,format=rgb24' \
  -frames:v 8 -f rawvideo pipe:1 >> highway.rgbv
"$VVF_BIN" encode highway.rgbv -o highway.vvf --max-error 0 --max-output-bytes 1073741824 \
  --tiled --tile-edge 256 --window-frames 8 --workers 6 --block-samples --copy-blocks
```

Using the same VVF file, compare native processes with
`tools/profile-native-window.py HIGHWAY.vvf HIGHWAY.rgbv --vvf "$VVF_BIN" --window 4 8 --workers 2 4 --repeats 1`.
For Studio, import the VVF without re-encoding and append all eight
frames. Benchmark `--fps 60 --batch 4 --repeats 3 --project-reference HIGHWAY.rgbv`
with the existing default, then with `--native-window 8 --native-workers 4`.
Timing and later exact verification are separate. Do not equate any
result on 0.133 s of source with a ten-minute 4K24 acceptance run.

## Exact source fingerprints and Studio results

Pinned VVF revision: `d2952b888ff1514dff94440f4a8607f3b94240ad`.
Test binary SHA-256:
`7a2122d430b49589e8cbb128083fc25748d47d10ab2095f70589a41c46a29c41`.
Input/range and normalized SHA-256:

| Bytes | SHA-256 |
|---|---|
| 398,131,200 aggregate official YUV bytes | `3b5777ed1fa079565cba23f11e873c0044442453303f3c576ccb8550a26ce696` |
| 199,065,624 normalized RGBV bytes (header included) | `10a8e2beba2048d3fc98c48027e1aecd12a4f9bbdfeedd2145932df277e685f1` |
| 68,425,900 fixed tiled VVF bytes | `b0b174a1fe62fb2664beb5232bcca7a2440c3f9155d7f7c095ebd8d1fda6ca28` |
| 199,065,600 normalized pixel bytes without RGBV header | `eeb8bd856892b7c7cd0638d7fee6c5c9daff94fd5a4a83d46284e8107af4a329` |

Studio's headless project timeline read the already-imported VVF. An
untimed comparison against the independently normalized timeline file
matched every RGB byte in each policy. Both read the same VVF file
with four-frame host delivery batches.

| Native window / workers | Wall times, three runs | Median | First batch, median | Median throughput | Host / largest waited child peak RSS |
|---|---|---:|---:|---:|---:|
| 4 / 2 (default) | 23.602 / 22.265 / 20.361 s | 22.265 s | 10.992 s | 0.359 fps | 210.68 / 210.68 MiB |
| 8 / 4 (opt-in) | 6.482 / 5.645 / 5.563 s | 5.645 s | 5.455 s | 1.417 fps | 210.55 / 237.89 MiB |

This is a **74.6% median headless handoff wall-time reduction on one
short excerpt**, not a decoder-stage claim. Four out of eight frames
were late in each run, and neither policy qualifies native playback.
The six runs were sequential on a shared AMD EPYC 9V74 Linux runner with
9 eligible CPUs; the host and largest waited child figures are separate
resource counters, not a simultaneous, additive or GPU memory budget.

Receipts: [default Studio handoff](uvg-highway-studio-classic.json) and
[opt-in Studio handoff](uvg-highway-studio-tuned.json).

## Native CPU timing and separate decoder-stage attribution

Same fixed VVF, decoder CLI only. Each cell has one uninstrumented full
process timing and one separate exact audit using the VVF shadow ledger.
The audit's Decode stage is inclusive reconstruction wall time, not
CPU cycles or standalone entropy/parse time. The entire native run,
startup and application handoff are distinct measurements.

| Native window / workers | First RGB frame | Native process wall | Native Decode stage, separately audited | Decode calls | Decoder first-ready RSS / sampled HWM | Process read chars |
|---|---:|---:|---:|---:|---:|---:|
| 4 / 2 | 9.972 s | 20.262 s | 18.822 s | 2 | 99.2 / 123.1 MiB | 136,867,991 |
| 4 / 4 | 5.538 s | 11.179 s | 10.374 s | 2 | 96.4 / 147.4 MiB | 136,867,991 |
| 8 / 2 | 10.508 s | 10.684 s | 11.335 s | 1 | 189.4 / 217.3 MiB | 68,443,235 |
| 8 / 4 | 5.086 s | 5.223 s | 5.603 s | 1 | 195.9 / 230.7 MiB | 68,443,235 |

The wider window halves requests over this single coded-brick window
and the native process read-char count is nearly halved. This Linux
counter includes all read characters in the process and is not physical
disk I/O, cache misses, or individually attributed parsing cost.
One intermediate worker/window combination increased first-frame
latency despite cutting total native time. Child RSS is Linux procfs,
sampled for observed child HWM; it excludes host/presenter/system
memory and does not guarantee a ceiling on other inputs.

For this **single** real excerpt, the opt-in combination lowered native
process wall time 74.2% and the separately audited native Decode stage
70.2% from the default, with matching independent exact RGB digest for
all four settings and no change to coded bytes. The measured decoder
reduction exceeds the 66% target on this case only. The heavier synthetic
programme control fell below it, and there is no representative or
repeated decoder-stage qualification. Neither the 1.417 fps Studio speed
nor the 0.133 s source length qualifies sustained 4K24, UHD60, or a
different platform. Default policies remain unchanged.

[Native CPU receipts and exact audit](uvg-highway-native-screen.json).
