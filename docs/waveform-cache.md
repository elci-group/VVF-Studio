# Exact peak reuse for repeated A1 windows

The local waveform worker retains exact per-channel minima and maxima
for 64-sample aligned source blocks. It reuses a block only when it is
wholly within the requested source span **and** the current waveform bin.
Partial blocks are always read exactly. The request keeps the existing
visible-window cap and never reads extra source bytes to fill a cache.

A cache belongs to one Workspace's serialized waveform worker. Its
generation includes the project identity and revision. Within that
generation, each page is keyed by the asset and its local file identity,
size, mtime and ctime. The worker rechecks local signatures before and
after reading samples; changed sidecars cannot reuse old blocks. This is
still a preview stat check, not an independent full asset hash.

The LRU retains at most 256 pages of 128 blocks, or 256 KiB of int16
extrema payload per worker. The response includes application PCM bytes
read, full-block hits/misses, current payload and estimated retained
Python cache memory. Those numbers do not include process RSS or the
operating system's file cache. A caller that exceeds the cooperative
1.25-second deadline receives a retryable refusal, not an approximate
or partial waveform. A blocking operating-system read cannot be preempted;
the worker checks the deadline before and after each bounded read and
before returning a result.

## Controlled measurement

```sh
python3 studio_waveform_cache_bench.py --repeats 3
```

A generated 60-second, 24 fps stereo fixture was used to verify exact
peaks against an independent PCM oracle. Each request covers 20 seconds.
The nearby request moves by half a second and changes the bin count
from 320 to 307. Median local stage times, not browser/paint latencies:

| Application cache | Wall time | PCM bytes read |
|---|---:|---:|
| Disabled (updated exact scanner) | 120.8 ms | 3,840,000 |
| Empty cache | 165.8 ms | 3,840,000 |
| Repeated identical window | 32.6 ms | 71,680 |
| Nearby window, different bins | 48.4 ms | 240,384 |

Peak retained cache estimate was 167,881 bytes, including 123,904 bytes
of extrema payload. A cold fill costs more than disabling reuse in the
updated scanner. Repeated and nearby views reuse most of the work. Cold
means an empty application cache; no filesystem caches were dropped.
These are synthetic local results, not a sustained latency guarantee,
a disk-bandwidth measurement, or an exact overview for very long timelines.

The [same-fixture baseline comparison](evidence/waveform/waveform-cache-production-comparison.json)
includes the earlier production scanner (431 ms), the new cold route
(141 ms), and repeat and nearby windows (28 and 33 ms). This compares
the joint scanner and cache change; the
[cache-only isolation run](evidence/waveform/waveform-cache-bench.json)
above shows the new scanner can be faster than a cold fill. The real
Goya/Chromium workflow also passed, but its timings are not represented
by these local scanner measurements.
