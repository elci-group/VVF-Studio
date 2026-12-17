# A2 mix experiment

A versioned, opt-in sidecar tests editing and mixing a second audio track
without affecting the Studio project. It references existing, authenticated
local 48 kHz stereo PCM assets. The sidecar stays bound to its project
revision and graph. Saving an edit creates a new sidecar; stale plans, changed
media and overlapping A2 clips are refused.

```sh
python3 studio_a2.py PROJECT new PLAN.json --revision 2
python3 studio_a2.py PROJECT edit PLAN.json NEW.json '{"op":"place","asset":"ASSET_ID","at":1,"in":1,"out":3}'
python3 studio_a2.py PROJECT render NEW.json MIX.wav
```

Timeline ranges are half-open in project frames. The mixer uses exact integer
sample boundaries, sums left and right independently, and saturates to
signed 16-bit. No gain, ducking or resampling is applied. Blank A2 output
must match canonical linked A1 byte for byte. Splitting at a fractional
frame-rate boundary must not change the rendered PCM.

This is a local command-line proof. It does not add a visible A2 track or
change regular playback, waveform, OTIO or export. Independent audio ingest,
mixer controls, automation, buses and multichannel delivery remain open.
