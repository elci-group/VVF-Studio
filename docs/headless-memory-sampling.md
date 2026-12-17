# Studio headless benchmark: sampled live process-tree memory

## Design and pass/fail gates

This is an opt-in Linux instrument outside the Studio edit host and
codec. It launches the benchmark in a dedicated local process group,
then samples the benchmark process plus its live descendants. It does
not change the command's stdout or count the observer's own memory.
The independent JSON report covers the complete observed invocation,
including setup and untimed verification unless the benchmark itself
omits that work.

Use proportional set size (PSS) by default. It apportions shared pages
instead of counting every mapping in full. RSS is an explicit fallback
mode whose sum can count shared pages more than once. We do not add
per-process high-water marks or mix them with the sampled results.
A sweep reads processes serially, so it is not an atomic snapshot and
can miss a short-lived process or combine nearby, non-simultaneous values.
Never treat it as the true peak, an upper bound or a certification of a
memory ceiling between samples.

Acceptance requires:
- On Linux, show a higher measured group peak for two owned processes
  deliberately holding allocations together than when they hold them
  in separate phases. Their individual allocation sizes are the same.
- Account for incomplete sweeps separately and omit them from reported
  peaks. Expose the sampling cadence, elapsed collection time, and
  process/thread budgets. Refuse to report zero as a valid empty run.
- Root exit, interruption and timeout must clean up ordinary inherited
  process-group descendants. Never signal unrelated processes.
- Run the tool around the unmodified Studio benchmark on a verified
  native fixture and keep exact RGB proof and timing in the benchmark's
  own output, separate from the memory report.

Sample timing and scanning impose observer overhead. Compare timings
from uninstrumented runs when evaluating playback throughput. The
instrument does not qualify browser rendering, audio or real-time
playback and is not required for normal editing.

## Run it

```sh
python3 tools/bench_tree_memory.py --report ./tree-memory.json --mode pss \
  --interval-ms 200 --timeout-s 120 -- \
  python3 bench_timeline.py --vvf /path/to/vvf \
  --clip /path/to/source.vvf:0:8 --reference /path/to/source.rgbv \
  --batch 2 --repeats 1 > ./headless-timing.json
```

The report must not already exist. PSS needs access to the owned
processes' `smaps_rollup`; use `--mode rss` only if you accept the
different metric and shared-page caveat. The sampler does not switch
metrics silently. It queries group membership for bounded numeric PID
candidates before reading any benchmark memory. Only the dedicated
group and session contribute. Ordinary inherited children are reaped;
a subprocess deliberately detaching from the group is outside scope.
SIGINT/SIGTERM and timeout are covered; uncatchable wrapper termination
or a blocked kernel read are not.

The peak record includes the benchmark process contribution, descendants'
contribution, and the number of processes in that same sweep. Reported
missing or discarded sweeps and overrun cadence ticks are part of the
measurement, not reasons to substitute per-process high-water marks.

```sh
python3 tools/bench_tree_memory_trial.py
```

The owned fixture gives each of two processes the same 44 MiB allocation.
In a representative 50 ms PSS run, their simultaneous peak was 99,193 KiB
and the staggered peak was 54,125 KiB. It also checked the explicit RSS
caveat and cleanup after ordinary exit, timeout and SIGTERM.

## Exact real-footage control

The unmodified classic, headless clip command ran on the existing
[eight-frame UVG-VCM Highway View fixture](evidence/playback/uvg-vcm-highway.md),
with the same VVF and normalized RGB8 exact-reference comparison. This
is a direct clip range, not the Studio project timeline or Goya app.
Across 827 complete sweeps at 100 ms cadence, sampled combined peak
PSS was **155,320 KiB (151.68 MiB)**. The same sweep measured 84,395 KiB
for the host and 70,925 KiB for one active native child. This is not
a sum of unrelated peaks. Descendants were observed in 820 sweeps.
The longest sweep was 62.5 ms; sweep time totalled 3.26 s during the
82.70 s observed invocation, which includes the separate exact
verification. The observer run does not provide an uninstrumented
latency comparison. It is not a guarantee of a memory ceiling or
evidence that the ten-minute native playback gate passed.

See the [sampler receipt](evidence/playback/uvg-highway-headless-tree-pss.json)
and [independent benchmark receipt](evidence/playback/uvg-highway-headless-tree-timing.json).
