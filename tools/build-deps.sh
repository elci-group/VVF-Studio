#!/bin/sh
# Fetch the complete pinned graph before invoking Cargo, including path crates.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
deps="${STUDIO_DEPS_DIR:-$root/.studio-deps}"
mkdir -p -- "$deps"
deps=$(CDPATH= cd -- "$deps" && pwd)
if [ "${1:-}" = --fetch-only ]; then
    fetch_only=1
    shift
else
    fetch_only=0
fi
[ "$#" -eq 0 ] || { printf 'Usage: %s [--fetch-only]\n' "$0" >&2; exit 2; }
lock=$(python3 - "$root/runtime-lock.json" <<'PY'
import json,re,sys
data=json.load(open(sys.argv[1], encoding="utf-8"))
for key, directory in (("rugid","RUGID"),("vvf","vvf"),("goya","goya")):
    item=data[key]
    if not re.fullmatch(r"https://github\.com/elci-group/[A-Za-z0-9._-]+\.git",item["url"]):
        raise SystemExit(f"Invalid origin for {key}")
    if not re.fullmatch("[0-9a-f]{40}",item["rev"]):
        raise SystemExit(f"Invalid revision for {key}")
    if key == "rugid":
        package = binary = "-"
    else:
        package, binary = item["package"], item["binary"]
        if not all(re.fullmatch(r"[a-z0-9-]+", value) for value in (package, binary)):
            raise SystemExit(f"Invalid build target for {key}")
    before = after = "-"
    if "lock_patch" in item:
        if key != "goya":
            raise SystemExit("Only Goya may use the compatibility lock patch")
        before = item["lock_patch"]["before_sha256"]
        after = item["lock_patch"]["after_sha256"]
        if not all(re.fullmatch(r"[0-9a-f]{64}", value) for value in (before, after)):
            raise SystemExit("Invalid Goya lockfile checksum")
    print(directory,item["url"],item["rev"],package,binary,before,after)
PY
)
stage=
cleanup() { if [ -n "$stage" ]; then rm -rf -- "$stage"; fi; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
while read -r directory url rev package binary before after; do
    checkout="$deps/$directory"
    if [ ! -e "$checkout" ] && [ ! -L "$checkout" ]; then
        stage=$(mktemp -d "$deps/.checkout-$directory.XXXXXX")
        git init -q "$stage"
        git -C "$stage" -c fetch.fsckObjects=true fetch -q --no-tags --depth=1 "$url" "$rev"
        git -C "$stage" checkout -q --detach FETCH_HEAD
        [ "$(git -C "$stage" rev-parse HEAD)" = "$rev" ] || exit 1
        # Do not place a staging checkout inside a concurrent checkout.
        mv -T -- "$stage" "$checkout"
        stage=
    fi
    [ ! -L "$checkout" ] && [ -d "$checkout/.git" ] && [ "$(git -C "$checkout" rev-parse HEAD)" = "$rev" ] || {
        printf 'Wrong revision in %s; use a fresh STUDIO_DEPS_DIR.\n' "$checkout" >&2
        exit 1
    }
    [ -z "$(git -C "$checkout" status --porcelain --untracked-files=normal)" ] || {
        printf 'Local files changed in %s; refusing to build.\n' "$checkout" >&2
        exit 1
    }
done <<INPUT
$lock
INPUT
[ "$fetch_only" -eq 0 ] || exit 0
verify_lock() {
    if ! printf '%s  %s\n' "$1" "$2" | sha256sum --check --status; then
        printf 'Goya Cargo.lock checksum does not match the Studio pin: %s\n' "$2" >&2
        exit 1
    fi
}
while read -r directory url rev package binary before after; do
    [ "$package" != "-" ] || continue
    build_dir="$deps/$directory"
    if [ "$before" != "-" ]; then
        # The public RUGID source pinned by Studio differs from the original
        # Goya workspace lock. Use a digest-checked compatibility patch in a
        # temporary sibling checkout; do not unlock Cargo or mutate the pin.
        stage=$(mktemp -d "$deps/.build-$directory.XXXXXX")
        git -C "$build_dir" archive --format=tar --output="$stage/.source.tar" "$rev"
        tar -xf "$stage/.source.tar" -C "$stage"
        rm -- "$stage/.source.tar"
        verify_lock "$before" "$stage/Cargo.lock"
        patch --batch --forward --fuzz=0 -p1 -d "$stage" <"$root/tools/goya-rugid-lock.patch"
        verify_lock "$after" "$stage/Cargo.lock"
        patch --batch --forward --fuzz=0 -p1 -d "$stage" <"$root/tools/goya-studio-editorial.patch"
        verify_lock 9bbbe708cb374affd58c18a02eea1906c272aa1a49ddca3fae92839229ad59ef "$stage/Cargo.lock"
        cp -- "$root/tools/goya-studio-editorial.rs" "$stage/crates/goya-studio/src/studio_editorial.rs"
        patch --batch --forward --fuzz=0 -p1 -d "$stage" <"$root/tools/goya-studio-program.patch"
        verify_lock 11c18d6ea538ef6534673a783bb3e43c273aab34fa1190a4e022e14417ea0b4a "$stage/Cargo.lock"
        cp -- "$root/tools/goya-studio-program.rs" "$stage/crates/goya-studio/src/studio_program.rs"
        build_dir="$stage"
    fi
    (cd "$build_dir" && CARGO_TARGET_DIR="$deps/target-$directory" cargo build --locked --release -p "$package" --bin "$binary")
    cleanup
    stage=
done <<INPUT
$lock
INPUT
printf 'VVF_BIN=%s/target-vvf/release/vvf\nGOYA_STUDIO_BIN=%s/target-goya/release/goya-studio\n' "$deps" "$deps"
