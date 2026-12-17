# ST-003: repeat exact native audit on the 8-frame UVG control

This is a new bounded replication, not an update to the original
[Highway View experiment](uvg-vcm-highway.md). The same fixed
68,425,900-byte UVG-VCM-derived VVF file was hashed before and after the
experiment; its SHA-256 remained `b0b174a1fe62fb2664beb5232bcca7a2440c3f9155d7f7c095ebd8d1fda6ca28`.
All six decoded outputs separately matched the independent normalized
RGB8 oracle `eeb8bd856892b7c7cd0638d7fee6c5c9daff94fd5a4a83d46284e8107af4a329`. Original footage and licence provenance
remain in the linked experiment.

The runner executed three paired trials per setting, in order
baseline/tuned, tuned/baseline, baseline/tuned. Each included an exact
hash and native VVF shadow-ledger audit; the process-wall numbers below
are **instrumented audit wall times**, not the earlier uninstrumented
timing pass. Native Decode stage is decoder-reported inclusive wall
time, not CPU cycles, not application presentation, and not a
parser-only measurement. HWM is a sampled Linux child-process high-water
mark, not combined host, GPU or total system memory.

| Trial | Native setting | Native Decode stage | Audited wall | First RGB frame | Child HWM |
|---:|---|---:|---:|---:|---:|
| 1 | 4 frames / 2 workers | 21.302 s | 21.832 s | 11.013 s | 124.7 MiB |
| 2 | 4 frames / 2 workers | 22.323 s | 22.758 s | 11.373 s | 123.2 MiB |
| 3 | 4 frames / 2 workers | 23.004 s | 23.528 s | 12.243 s | 124.6 MiB |
| 1 | 8 frames / 4 workers | 6.517 s | 7.067 s | 6.559 s | 232.8 MiB |
| 2 | 8 frames / 4 workers | 5.772 s | 6.371 s | 5.852 s | 234.2 MiB |
| 3 | 8 frames / 4 workers | 5.959 s | 6.343 s | 6.036 s | 237.0 MiB |

The median Decode stage was **22.323 → 5.959 s**, a
**73.30% decrease on this same eight-frame excerpt only**.
This does not qualify an entire corpus or sustained 4K. The source is
0.133 s long, and even the opt-in still takes seconds to decode all eight
frames. The original Studio test missed the 60 fps target on both
settings; no policy default changed.

The attempted adjacent 16-frame test is not represented here. Official
byte-range acquisition verified adjacent source frames [8,12), but
the request for frame 12 (bytes 597196800–646963199) was blocked by the
execution environment's network policy. No further remote request,
16-frame normalization, encode, or benchmark was performed. This repeat
uses only the intact pre-existing eight-frame encoded/reference pair.

[Raw repeated native audit](uvg-highway-native-repeat-audit.json).
