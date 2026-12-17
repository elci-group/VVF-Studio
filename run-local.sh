#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
deps="${STUDIO_DEPS_DIR:-$root/.studio-deps}"
goya="${GOYA_STUDIO_BIN:-$deps/target-goya/release/goya-studio}"
codec="${VVF_BIN:-$deps/target-vvf/release/vvf}"
if [ "$#" -eq 0 ]; then
    printf 'Usage: %s PROJECT_DIRECTORY [--create] [--port PORT] or PROJECT_DIRECTORY --native-program FRAME [--revision REV]\n' "$0" >&2
    exit 2
fi
if [ ! -x "$goya" ] || [ ! -x "$codec" ]; then
    printf 'Run sh tools/build-deps.sh first, or set VVF_BIN and GOYA_STUDIO_BIN.\n' >&2
    exit 2
fi
for arg do
    case "$arg" in
        --native-program|--native-program=*|--native-review|--native-review=*|--native-edit|--native-edit=*)
            exec python3 "$root/native_program.py" --goya "$goya" --codec "$codec" "$@" ;;
    esac
done
exec python3 "$root/professional.py" --goya "$goya" --codec "$codec" "$@"
