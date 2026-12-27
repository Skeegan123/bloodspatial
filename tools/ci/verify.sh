#!/bin/sh
# Use --unit to skip the generated room and video integration tests.
set -eu
cd "$(dirname "$0")/../.."

version=$(blood --version)
echo "$version"
case "$version" in
    "blood 0.0.22"|"blood 0.0.22 "*) ;;
    *) echo 'Expected Blood 0.0.22 as pinned in workspace.blood.' >&2; exit 1 ;;
esac
python3 --version
python3 -c 'import numpy, PIL, scipy'
if [ "${1:-}" != --unit ] && ! ffmpeg -hide_banner -encoders | grep -F ' libx264 ' >/dev/null; then
    echo 'The generated video tests require FFmpeg with libx264.' >&2
    exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-ci.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
BLOOD_THREADS=$(python3 -c 'import os; print(min(4, os.cpu_count() or 1))')
export BLOOD_THREADS
# Let Blood schedule parallel work without a second pool for each BLAS call.
export OPENBLAS_NUM_THREADS=1
echo "Testing with up to $BLOOD_THREADS CPU threads"

cp package.lock "$work/package.lock"
# A clean clone has no local provenance receipts. Fetch the locked packages
# once, check the lock byte-for-byte, then require the complete frozen set.
blood pkg fetch
cmp "$work/package.lock" package.lock
blood --frozen pkg fetch

# A new store needs one accepted head before frozen verdicts can run.
blood --db "$work/store" check
blood --db "$work/store" --frozen test
blood --db "$work/store" --frozen lint
export PYTHONDONTWRITEBYTECODE=1
if [ "${1:-}" = --unit ]; then
    blood --db "$work/store" --frozen build bsfm.main -o "$work/bsfm"
    blood --db "$work/store" --frozen build bsplat.main -o "$work/bsplat"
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
