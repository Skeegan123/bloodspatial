#!/bin/sh
# --focused FILE... checks Blood changes. --unit also builds and runs Python tests.
set -eu
cd "$(dirname "$0")/../.."

version=$(blood --version)
echo "$version"
case "$version" in
    "blood 0.0.26"|"blood 0.0.26 "*) ;;
    *) echo 'Expected Blood 0.0.26 as pinned in workspace.blood.' >&2; exit 1 ;;
esac
python3 --version
if [ "${1:-}" != --focused ]; then
    python3 -c 'import numpy, PIL, scipy'
fi
if [ "${1:-}" != --unit ] && [ "${1:-}" != --focused ] && ! ffmpeg -hide_banner -encoders | grep -F ' libx264 ' >/dev/null; then
    echo 'The generated video tests require FFmpeg with libx264.' >&2
    exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-ci.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
BLOOD_THREADS=$(python3 -c 'import os; print(min(4, os.cpu_count() or 1))')
export BLOOD_THREADS
echo "Testing with up to $BLOOD_THREADS CPU threads"

cp package.lock "$work/package.lock"
# A clean clone has no local provenance receipts. Fetch the locked packages
# once, check the lock byte-for-byte, then require the complete frozen set.
blood pkg fetch
cmp "$work/package.lock" package.lock
blood --frozen pkg fetch

# Offscreen Studio tests compile the Linux desktop adapter.
run_tests() (
    if [ "$(uname -s)" = Linux ]; then
        case "${BLOOD_CC:-}" in
            studio-gtk-clang|*/studio-gtk-clang) ;;
            *) export STUDIO_CC="${BLOOD_CC:-clang}" BLOOD_CC="$PWD/tools/studio-gtk-clang" ;;
        esac
    fi
    blood --db "$work/store" --frozen test "$@"
)

# A new store needs one accepted head before frozen verdicts can run.
blood --db "$work/store" check
if [ "${1:-}" = --focused ]; then
    shift
    test "$#" -gt 0
    if [ "${BS_CI_INSTALL_DEPS:-}" = 1 ]; then
        # Shared code can reach Studio. Skip APT only for a complete, nonempty
        # selection outside Studio. With no matches we run the full suite below.
        if command -v clang && command -v ld.lld && command -v pkg-config &&
            run_tests --all-reaching --list --json "$@" > "$work/selection" &&
            jq -es '
                length == 1 and (.[0] |
                    .route == "query-v2" and .scope == "Reaching" and .listing == true and
                    .ok == true and .exit_code == 0 and
                    .refused == 0 and .omitted == 0 and .listed == .picked and
                    .listed > 0 and .listed == (.choices | length) and
                    (.choices | type == "array") and all(.choices[]; .path |
                        test("^(apps|packages)/[a-zA-Z0-9_-]+/src/[a-zA-Z0-9_-]+[.]blood\\z") and
                        (startswith("apps/studio/") | not)))
            ' "$work/selection" > /dev/null; then
            echo 'No Studio tests selected. Using the installed build tools.'
        else
            sudo apt-get update
            sudo apt-get install -y --no-install-recommends clang lld libgtk-3-dev pkg-config
        fi
    fi
    status=0
    run_tests --all-reaching "$@" > "$work/tests" 2>&1 || status=$?
    cat "$work/tests"
    if [ "$status" -ne 0 ]; then
        # Blood 0.0.26 also uses status 2 for compiler refusals. Never mask one.
        if [ "$status" -ne 2 ] || ! grep -Fxq 'refused : no matching tests' "$work/tests"; then
            exit "$status"
        fi
        echo 'No matching tests. Running all Blood tests.'
        run_tests
    fi
    blood --db "$work/store" --frozen lint
    cmp "$work/package.lock" package.lock
    exit 0
fi
run_tests
blood --db "$work/store" --frozen lint
export PYTHONDONTWRITEBYTECODE=1
if [ "${1:-}" = --unit ]; then
    blood --db "$work/store" --frozen build bsfm.main -o "$work/bsfm"
    blood --db "$work/store" --frozen build bsplat.main -o "$work/bsplat"
    BSFM_VULKAN_LIBRARY='' "$work/bsfm" --devices
    BSPLAT_VULKAN_LIBRARY='' "$work/bsplat" --devices
    cmp "$work/package.lock" package.lock
    # NativeWalk skips when BSFM_BINARY is empty, even with a local bin/bsfm.
    BSFM_BINARY='' python3 -m unittest discover -s benchmarks
    exit 0
fi

# Build and test the release, even if the caller normally tests another binary.
blood --db "$work/store" --frozen build --release --opt 3 --lto full bsfm.main -o "$work/bsfm"
cmp "$work/package.lock" package.lock
BSFM_BINARY="$work/bsfm" python3 benchmarks/ci_smoke.py

# Release packaging can retain a tested binary in a new directory.
if [ "$#" -eq 1 ]; then
    mkdir "$1"
    cp "$work/bsfm" "$1/bsfm"
fi
