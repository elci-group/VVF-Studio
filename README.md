# VVF Studio

VVF Studio is an early desktop editing application built around the
[VVF codec](https://github.com/elci-group/vvf) and a
[Goya](https://github.com/elci-group/goya)-compiled GScene workspace.
This repository owns the editor, tests, and interface; the codec and
scene compiler stay in their respective upstream repositories.

The current Linux preview supports frame-accurate source and timeline
edits, opaque video layers, linked stereo audio on the base track, a
revision-pinned playback proxy, H.264/AAC MP4 delivery, and a verified
VVF-picture + PCM-audio master. The optional hybrid VVF exporter can
reuse intact compressed blocks and re-encode a bounded cut boundary
without growing the result relative to a conventional export when both
are compared. Real-time exact 4K playback and advanced audio mixing
are not qualified.

## Run locally

Requires Git, a Rust toolchain, Python 3.12, FFmpeg and FFprobe on a
Linux workstation. From this checkout:

```sh
sh tools/build-deps.sh
sh run-local.sh ./my-edit --create
```

Open the loopback address printed by the launcher. Omit `--create`
to reopen an existing project. To use compatible binaries placed
elsewhere set `VVF_BIN` and `GOYA_STUDIO_BIN` instead of building
them again. See [the workflow guide](VVF-STUDIO-EDITORIAL-AV-003.md)
and [CLI reference](STUDIO-CLI.md).

## Validate

```sh
export VVF_STUDIO_TEST_VVF="$PWD/.studio-deps/target-vvf/release/vvf"
export GOYA_STUDIO_BIN="$PWD/.studio-deps/target-goya/release/goya-studio"
python3 professional.py --check --goya "$GOYA_STUDIO_BIN"
python3 mnle/validate.py
python3 -m unittest discover -s tests -v
```

`runtime-lock.json` pins the VVF and Goya source revisions. No binaries,
media fixtures from users, project databases or build output are tracked.

## Provenance

Migrated from
[VVF’s Studio tree at d2952b8](https://github.com/elci-group/vvf/tree/d2952b888ff1514dff94440f4a8607f3b94240ad/apps/vvf-studio).
The original Git history remains in VVF. Native codecs and the exact
range/splice commands are upstream dependencies, not copied or forked
here. Existing Studio project format is unchanged.

Studio source is distributed under the [MIT license](LICENSE).
