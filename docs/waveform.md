# Exact linked-audio waveform windows (ST-018)

Compute signed 16-bit minimum/maximum envelopes for each stereo channel
over the selected visible frame window. This uses Studio's existing A1
cut and sample mapping; picture overlays contribute no audio.

```sh
python3 studio_waveform.py ./my-edit --revision 12 --start 10 --end 100 --bins 160
```

The same JSON is available from the active editor's loopback host at
`GET /waveform?revision=12&start=10&end=100&bins=160`. As with the local
editor's protected calls, use the session cookie and `X-Studio-Token`;
foreign origins, arbitrary file paths, and stale revisions are refused.
One waveform request can read at a time per Workspace; a busy request
returns 409. This is an API preview, not a waveform already drawn in the
timeline.

Start frames are inclusive and end frames are exclusive. The bins also
give their exact sample coordinates at 48 kHz. Values are signed PCM
minima and maxima, not RMS or a lossy interpolated thumbnail. Bins mix
real zero samples into otherwise nonzero extrema where a cut requires
one rounding-pad sample, V1 contains media with no available PCM, or a
picture-only layer extends past A1. Source PCM reads use at most 64 KiB
per block, with no reads outside the requested overlapping ranges.
The requested view is limited to 512 bins and 4 MiB equivalent stereo
PCM (about 21.8 seconds). Requests beyond those limits are refused
rather than silently approximated.

Waveform integrity is a preview check: it verifies existing PCM sidecar
size and local file identity/timestamps before and after the read, not
the entire original picture and audio hashes. A missing sidecar appears
silent in the preview; a preservation export still performs its full
source-integrity verification and refuses a damaged asset. The response
reports the expected project revision and actual PCM bytes read so
callers can discard stale previews and measure the bounded work.

No long-view peak cache, independent audio tracks, timeline drawing,
or zoom/scroll latency qualification is claimed here.
