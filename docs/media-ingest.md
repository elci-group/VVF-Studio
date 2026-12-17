# Local conventional media import

Studio can import its supported local SDR RGB8 media from MP4, MOV, MKV,
WebM, and MXF. Use **Library → Import local media**, set the output frame
rate, and select the asset to add it to the sequence.

The verified MXF slice uses 8-bit MPEG-2 picture and one aligned PCM
stream. It normalises the decoded picture to RGB8 and audio to Studio's
48 kHz stereo. Source container bytes are left untouched. If an MXF
contains multiple sound streams, Studio refuses it rather than selecting
one without asking. **Discard audio** is an explicit picture-only option.
HDR, high bit depth, alpha and multiple picture streams are not covered.
Do not infer that every camera or MXF profile is supported.

Three tests compare the imported RGB and PCM bytes with an independent
FFmpeg decode and check multistream and malformed input. The browser
trial verifies import and timeline placement through the actual editor.

```sh
GOYA_STUDIO_BIN=/path/to/goya-studio CHROMIUM=/path/to/chromium python3 mxf_ingest_browser_trial.py
```

[FFmpeg's MXF implementation reference](https://www.ffmpeg.org/doxygen/trunk/mxfenc_8c.html)

## Numbered PNG sequence

```sh
python3 studio_image_sequence.py ./my-edit ./camera-frames \
  --prefix camera- --start 9 --count 3 --digits 3 --fps 24000/1001
```

This imports exactly `camera-009.png` through `camera-011.png`, in that
order, as one silent Studio clip. It retains the frame-by-frame RGB8
values and the explicit rational frame rate. A missing frame, different
dimensions, transparency, animation, CRC error, or symlink is rejected
instead of being dropped or resized. The images must be non-interlaced
opaque RGB8; image I/O is bounded and originals are never changed.
The PNG sequence currently uses the CLI; DPX/EXR and other precision or
colour-managed image sequences are not accepted by this path.

## Variable cadence and camera orientation

Studio normalises variable presentation timestamps to the selected
constant frame rate using FFmpeg's nearest-timestamp rule. This can
duplicate or drop frames; it is not optical-flow interpolation or an
original-cadence preservation export. Audio must still have a common
zero start and is conformed to the resulting frame boundaries.

A pure quarter-turn display rotation is applied to the pixels before
frame-rate normalisation. For 90° and 270° the stored dimensions swap.
Non-square-pixel, interlaced, flipped, scaled or translated display
metadata is refused rather than silently distorted. Normalise those
sources intentionally before importing them.

Tests verify a known timeline of VFR frame timestamps and a tagged RGB8
portrait fixture against independently assembled frame bytes. That
evidence does not qualify deinterlacing, arbitrary aspect conversion,
or automatic sync repair.

[FFmpeg rotation and filtering documentation](https://ffmpeg.org/ffmpeg.html)
