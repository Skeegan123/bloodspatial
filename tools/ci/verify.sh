#!/bin/sh
# Run from any directory with Blood, Python dependencies and FFmpeg on PATH.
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
if ! ffmpeg -hide_banner -encoders | grep -F ' libx264 ' >/dev/null; then
    echo 'The generated video tests require FFmpeg with libx264.' >&2
    exit 1
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-ci.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
export BLOOD_THREADS=4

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
mkdir -p bin
blood --db "$work/store" --frozen build --release --opt 3 --lto full bsfm.main -o bin/bsfm
cmp "$work/package.lock" package.lock

# Use the release just built, even if the caller normally tests another binary.
BSFM_BINARY="$PWD/bin/bsfm" PYTHONDONTWRITEBYTECODE=1 python3 benchmarks/ci_smoke.py
