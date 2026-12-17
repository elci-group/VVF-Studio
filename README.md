# VVF Studio

A Linux editing preview built around [VVF](https://github.com/elci-group/vvf). Import video, cut it at exact frame boundaries, layer a cutaway, and export a shareable MP4 or a verified VVF master. [Goya](https://github.com/elci-group/goya) compiles the four GScene workspaces and their button-to-command bindings. The local browser presents the compiled layout and hosts the interactive media surfaces.

![Edit workspace with the program monitor above the picture timeline and its linked audio lane.](docs/media/edit.png)

[**Follow the recorded workflows**](docs/workflows.md) · [CLI reference](STUDIO-CLI.md) · [Technical evidence](VVF-STUDIO-EDITORIAL-AV-003.md)

## Run it

On Linux, install Git, Rust, Python 3.12, FFmpeg, FFprobe, and GNU patch. From this checkout:

```sh
sh tools/build-deps.sh
sh run-local.sh ./my-edit --create
```

Open the loopback address printed in the terminal. Omit `--create` to reopen a project. With existing compatible binaries, set `VVF_BIN` and `GOYA_STUDIO_BIN` before launching. The upstream versions are pinned in [runtime-lock.json](runtime-lock.json). The Studio build adds a Goya editorial projection command, so an older stock Goya Studio binary is not interchangeable. See the [GScene rewrite directive](docs/GSCENE-REWRITE.md) for the remaining migration.

## Make a first edit

1. **Library:** choose **Import local media**, confirm the timeline frame rate, then **Append to sequence**.
2. **Edit:** seek to a frame and set a new start or end. To add a cutaway, choose a second compatible source and **Place at frame** on a higher video track.
3. **Preview:** choose **Build audible preview**, then **Play with audio**. After you change the cut, rebuild the preview for that revision.
4. **Deliver:** enter an output name. Choose **Export MP4** for a normal playback copy, or **Export master** for exact edited VVF picture plus PCM audio.

## What this preview supports

| Area | Available now |
| --- | --- |
| Picture | Immutable RGBV and supported VVF sources, bounded native VVF frame ranges, supported SDR media normalisation, frame edits, undo/redo and opaque video layers |
| Sound | One aligned input audio stream, normalised to 48 kHz stereo; A1 follows V1 edits while upper video tracks remain picture-only |
| Playback | Exact frame inspection and a revision-pinned proxy with sound; proxy build time is separate from playback performance |
| Delivery | H.264/AAC MP4, verified VVF + PCM master ZIP, and picture-only VVF |

This is a local preview, not a fully native Goya editor or a real-time exact 4K qualification. Independent audio tracks, advanced mixing and HDR are outside this build. The verified master preserves the **edited, normalised** picture and PCM, not the original camera container. The MP4 is lossy.

## Development checks

```sh
export VVF_STUDIO_TEST_VVF="$PWD/.studio-deps/target-vvf/release/vvf"
export GOYA_STUDIO_BIN="$PWD/.studio-deps/target-goya/release/goya-studio"
python3 professional.py --check --goya "$GOYA_STUDIO_BIN"
python3 mnle/validate.py
python3 -m unittest discover -s tests -v
```

For the native control bridge, see [Native Goya](NATIVE-GOYA.md). For exact splice experiments and performance limits, see [integration evidence](STUDIO-INTEGRATION.md) and [the hybrid slice](VVFS-MNLE-001-P1.md).

Studio was migrated from [VVF at d2952b8](https://github.com/elci-group/vvf/tree/d2952b888ff1514dff94440f4a8607f3b94240ad/apps/vvf-studio). Codec and compiler source stay upstream; this repository contains the editing application and its tests. The project format is unchanged by the migration. [MIT license](LICENSE).
