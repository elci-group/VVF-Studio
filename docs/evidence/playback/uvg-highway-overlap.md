# ST-003: exact native overlap reuse, experimental

This opt-in experiment reuses exact source frames across consecutive visible
timeline spans only when they use the same immutable VVF source and overlap.
It never decodes gaps to create a union. Each group admits at most four source
frames, 96 MiB of RGB payload, and four timeline spans. The native process
must exit successfully before any grouped frames are handed off; the original
source fingerprint is checked at start, after native exit and before each
batch is published. There are no persistent cache files and no bitstream,
decoder, verification or default-behaviour changes. An unedited continuous
span already uses the normal native stream and receives no benefit. The
first grouped handoff may wait longer.

## Fixture and reproduction

Use the held [UVG-VCM Highway View fixture](uvg-vcm-highway.md), licensed
CC BY 4.0, and the same pinned VVF build (two workers; default native
window and four-frame host batch). On the eight 4K60 frames, create six
base clips with half-open source intervals `[0,2), [1,3), [2,4), [4,6),
[5,7), [6,8)` in that order. Normal timeline resolution already merges
the contiguous two middle clips. Read the resulting 12-frame edit using
`TimelinePlayback.batches(reuse_overlaps=False)` and
`TimelinePlayback.batches(reuse_overlaps=True)`, recording when the first
batch is yielded and when the iterator ends. Compare a separate pass
byte-for-byte in timeline order against the independent normalized RGB8
source ranges, not another Studio output. Timing and stage audit are
separate. Native stage auditing uses each successful child’s shadow ledger
and sums its inclusive `decode` duration, not CPU cycles or parse-only time.

The project benchmark now exposes this opt-in path without changing
editor defaults. Pass a separately assembled reference of the same
12-frame edit, and omit the last flag to run the default control:

```sh
python3 bench_timeline.py --vvf "$VVF_BIN" --project ./overlap-project \
  --project-reference ./overlap-oracle.rgbv --batch 4 --repeats 1 --reuse-overlaps
```

The JSON receipt records the policy explicitly. Reference comparison is
a separate untimed pass; the CLI wall report is not the native stage audit.

Use `VVF_STUDIO_TEST_VVF="$VVF_BIN" python -m unittest discover -s tests -p test_playback.py -v`
for bounds, gaps, non-VVF and separate sources, clipped windows, drift after
a grouped read, and same-order exact N0 frames. All four passed with native VVF.

## Measured result on this edit

| Actual Studio policy | Native requests | Headless completion | First batch | Peak sampled host + active child RSS |
|---|---:|---:|---:|---:|
| Default | 5 | 53.128 s | 9.986 s | 151.5 MiB |
| Opt-in, before and after the default run | 3 | 34.496/32.349 s | 11.599/11.672 s | 172.7 MiB |

Both exactness passes matched ordered RGB8 SHA-256 `cac98d72a255b79df7aa27f3658ac02b38628aaf68cfb46baddb5e34275d433d`.
Inclusive native Decode summed **51.186 s → 32.133 s**
across separately instrumented passes. The matched untimed picture output
is unchanged; this represents less repeated work on the same bitstream,
not a faster decoder kernel. The median candidate headless completion
was 37.1% lower than the single interleaved
baseline. Sampled Linux process read characters in that baseline totalled
342,216,395; the two candidate runs totalled 205,329,837
and 205,329,837. These are sampling lower bounds, not physical
disk I/O, decompressed bytes, or parse attribution. RSS is sampled
simultaneously with the single native child; no unrelated process or GPU
memory is counted.

An earlier manual two-request experiment on the same edit explicitly
split an otherwise contiguous resolved span to pack more overlap. It is
labelled separately in the [raw evidence](uvg-highway-overlap.json), not
a claim about what the opt-in implementation does.

Two separate exact single-frame `Project.frame` seeks used
10.596 and 10.873 s end to end; the
native child and pipe accounted for 10.463 and
10.719 s. Existing identity checks accounted for
132 and 154 ms total.
Do not weaken source integrity to optimise a small share of this
workload. The next experiment should separate coded-brick load, parse
and sample evaluation in the existing native decoder before considering
a bounded parsed-brick worker.

This is 0.133 s of real source and a deliberate 0.2 s overlapping edit.
It contains no rendered display, audio, browser, proxy, or sustained
playback duration. Neither policy reaches real-time 4K or the 66% native
stage reduction requirement. ST-003 remains open.

A separate [CLI invocation receipt](uvg-highway-overlap-cli.json)
confirmed the exposed option returns the same independently assembled
12-frame RGB8 hash. It is an additional exactness check, not another
paired baseline or evidence that headless deadlines were met.
