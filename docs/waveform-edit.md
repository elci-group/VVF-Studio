# View the A1 waveform in Studio Edit

Open **Edit** on a project with an A1-linked sequence. The A1 track has a
stereo peak strip beneath the existing clip blocks. The two traces show
the exact signed PCM minima and maxima of the displayed bins, not RMS.
The accessible status names the frame range and overall extrema. A
truly silent display window, a stale revision, and an unavailable
request have distinct captions; none is presented as process completion.

For a short sequence the strip covers the entire sequence. On a longer
sequence it shows only the **playhead window**, up to about 21.8 seconds
and no more than 320 display bins. The visible frame range explains
which part of the edit is shown. Move the Program playhead to another
window to inspect it. This strip is a preview detail view, not a fully
zoomable or scrollable all-sequence waveform, and its horizontal scale
can differ from the clip blocks above.

When the timeline revision or playhead window changes, old requests
are cancelled and results are checked against the new window before
drawing. The existing browser session authenticates the requests. Waveform
drawing does not edit the project or decode any picture frames itself.
For byte limits and source integrity constraints, see [waveform API](waveform.md).

## Real-browser qualification

The standalone trial requires Playwright, Chromium and the pinned Goya
Studio compiler. It uses generated local PCM rather than a production
project:

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/usr/bin/chromium \
  python3 studio_waveform_browser_trial.py
```

It checks browser-rendered peaks against an independent PCM oracle,
removing a linked clip to reveal silence, capped playhead jumps, actual
cancellation of a pending window, stale versus unavailable status and
component containment at 1440 and 980 px. This is not a full editor zoom,
continuous waveform cache, phone layout, or interactive latency sign-off.
