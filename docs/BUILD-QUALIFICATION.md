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
