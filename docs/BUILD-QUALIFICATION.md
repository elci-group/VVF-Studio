# Linux build qualification (ST-001)

Run from a fresh Studio checkout with Git, Rust, Python 3.12, FFmpeg,
FFprobe, GNU patch and the system libraries listed in the workflow.

```sh
export STUDIO_DEPS_DIR="$(mktemp -d)"
sh tools/build-deps.sh
export VVF_STUDIO_TEST_VVF="$STUDIO_DEPS_DIR/target-vvf/release/vvf"
export GOYA_STUDIO_BIN="$STUDIO_DEPS_DIR/target-goya/release/goya-studio"
python3 mnle/validate.py
python3 professional.py --check --goya "$GOYA_STUDIO_BIN"
python3 -m unittest discover -s tests -v
deliver --spec deliver.toml --strict
```

Studio pins the exact VVF, Goya and RUGID Git revisions. The public
RUGID revision's manifest differs from the original sibling checkout
used to produce Goya's lock. Studio therefore applies its reviewed
compatibility patch to a temporary Goya source archive only after
checking the original lock hash, and checks the resulting hash before
calling Cargo with `--locked`. The original Git checkout is not modified.
The patch removes stale packages while retaining existing dependency
versions and checksums; it adds one edge to an existing dependency.
Neither build uses an unlocked Cargo dependency resolution.

The frozen sources configured here built both native tools from an
empty dependency directory on Linux. Goya verified every Studio
workspace and the MNLE check accepted its 100 entries. Clean dependency
fetch and local compilation do not by themselves establish the hosted
CI result or real-time UHD playback.

## Verified 17 December 2026

[GitHub Actions 50036626355](https://github.com/elci-group/VVF-Studio/actions/runs/50036626355)
on the build-fix commit `06f8ead9b94166bad32e20150bf8983e0d8c93af`
passed the pinned Deliver ledger, clean VVF/Goya build, and the GScene,
native VVF, audio and delivery tests.

A real Chromium smoke test using those same pinned binaries on parity
commit `4951b2e68d0ae45e0e23b01ee26c1a817cf511aa`
imported clips, edited the graph, played the audible proxy, then produced
an MP4 and a master. All 60 master RGB8 frames and 120,000 PCM samples
per channel matched the independent reference byte for byte. It verified
an obsolete proxy returned HTTP 409 and a range seek returned HTTP 206.
This was 320×180 test footage, not 4K playback qualification.

Reproduce with Python Playwright, FFmpeg and Chromium with H.264/AAC
support after running the build above:

```sh
export STUDIO_EVIDENCE=/tmp/studio-av-evidence
CHROMIUM=/usr/bin/chromium python3 av_browser_trial.py
```
