# Studio timeline native decode window: first controlled 4K run

The opt-in native window separates reconstruction size from four-frame host
delivery batches. It does not change Studio's default or the VVF file.
The test used 16 generated 3840×2160 RGB8 frames at 24 fps and a single
resolved Studio V1 clip. Each comparison used the same 53,100-byte VVF source,
two decoding worker threads, and three measured repetitions.

| Native window | Median time | Median decoded fps | Frames late relative to UHD24 |
| --- | ---: | ---: | --- |
| 4 frames | 4.722 s | 3.388 | 12 / 12 / 12 |
| 8 frames | 3.019 s | 5.300 | 8 / 9 / 12 |

This was a 36.1% time reduction on one synthetic input. Both paths reconstructed
every RGB8 byte exactly in an untimed check against the generated clip. The
SHA-256 of pixel bytes is
`0ad67c923434d1b6f35fba4406547cc593f6d05a2a18fa32a3bbf774c413e490`.
This is not real-time playback, a renderer or audio qualification, or a
pass on the 66% time-reduction target. The 192 MiB cap applies to nominal
decoded-window bytes, not total process memory; the JSON reports separate
peak readings for the host and largest waited child, not joint peak RSS.

```sh
python3 tools/make-playback-fixture.py --vvf "$VVF_STUDIO_TEST_VVF" /tmp/studio-4k-control
for window in 4 8; do
  python3 bench_timeline.py --vvf "$VVF_STUDIO_TEST_VVF" \
    --project /tmp/studio-4k-control/edit --batch 4 --repeats 3 \
    --native-window "$window" --project-reference /tmp/studio-4k-control/uhd.rgbv
done
```

[Four-frame timing](classic-four.json) · [Eight-frame timing](tuned-eight.json)

## Later evidence and limits

- [Real 4K Highway qualification](uvg-vcm-highway.md) and
  [repeated decoder-stage control](uvg-highway-native-repeat.md) are
  results on one short fixed VVF source, not sustained playback.
- [Exact reuse across overlapping timeline spans](uvg-highway-overlap.md)
  is a benchmark-only opt-in. It reduced repeated decode on one edit
  while delaying the first handoff and increasing sampled memory.
- [Sampled live process-tree memory](../../headless-memory-sampling.md)
  measures the benchmark and native children together. It neither sums
  separate high-water marks nor proves a memory ceiling between samples.
- [Classic native stage attribution](uvg-highway-classic-stages.md)
  separates file reads, scene parsing and samples decode on the same
  immutable 4K stream. Even a single-frame seek re-parses 121 scenes.
