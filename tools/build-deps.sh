#!/bin/sh
# Build the pinned upstream command-line tools; neither upstream is vendored.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
deps="${STUDIO_DEPS_DIR:-$root/.studio-deps}"
mkdir -p -- "$deps"
deps=$(CDPATH= cd -- "$deps" && pwd)
for key in vvf goya; do
    fields=$(python3 - "$root/runtime-lock.json" "$key" <<'PY'
import json,re,sys
item=json.load(open(sys.argv[1]))[sys.argv[2]]
assert re.fullmatch(r"https://github\.com/elci-group/[A-Za-z0-9._-]+\.git",item["url"])
assert re.fullmatch("[0-9a-f]{40}",item["rev"])
assert all(re.fullmatch(r"[a-z0-9-]+",item[k]) for k in ("package","binary"))
print(item["url"],item["rev"],item["package"],item["binary"])
PY
    )
    read -r url rev package binary <<INPUT
$fields
INPUT
    checkout="$deps/$key"
    if [ ! -e "$checkout" ]; then
        git init -q "$checkout"
        git -C "$checkout" -c fetch.fsckObjects=true fetch -q --no-tags --depth=1 "$url" "$rev"
        git -C "$checkout" checkout -q --detach FETCH_HEAD
    fi
    [ "$(git -C "$checkout" rev-parse HEAD)" = "$rev" ] || {
        printf 'Wrong revision in %s; use a fresh STUDIO_DEPS_DIR.\n' "$checkout" >&2
        exit 1
    }
    [ -z "$(git -C "$checkout" status --porcelain --untracked-files=no)" ] || {
        printf 'Tracked files changed in %s; refusing to build.\n' "$checkout" >&2
        exit 1
    }
    (cd "$checkout" && CARGO_TARGET_DIR="$deps/target-$key" cargo build --locked --release -p "$package" --bin "$binary")
done
printf 'VVF_BIN=%s/target-vvf/release/vvf\nGOYA_STUDIO_BIN=%s/target-goya/release/goya-studio\n' "$deps" "$deps"
