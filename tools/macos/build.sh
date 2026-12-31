#!/bin/sh
# Build a self-contained Studio executable set, including its two helpers.
set -eu
if [ "$(uname -sm)" != 'Darwin arm64' ] || [ "$#" -gt 1 ]; then
    echo 'Usage on Apple silicon: sh tools/macos/build.sh [NEW_APP.app]' >&2
    exit 1
fi
cd "$(dirname "$0")/../.."
mkdir -p bin
target=${1:-bin/BloodSpatial Studio.app}
if [ -e "$target" ] || [ -L "$target" ]; then
    echo 'Choose a new app destination. Existing installations stay untouched.' >&2
    exit 1
fi
case "$(blood --version)" in
    "blood 0.0.26"|"blood 0.0.26 "*) ;;
    *) echo 'Use Blood 0.0.26 as pinned in workspace.blood.' >&2; exit 1 ;;
esac
# A toolchain manager may put a thin launcher on PATH, separate from
# the compiler distribution and the license notices the app must carry.
if [ -z "${BLOOD_DISTRIBUTION:-}" ] && [ ! -f "$(dirname "$(command -v blood)")/UNICODE-LICENSE.txt" ]; then
    local_dist="$HOME/.blood/toolchains/v0.0.26"
    if [ -x "$local_dist/blood" ] && [ "$("$local_dist/blood" --version)" = "$(blood --version)" ]; then
        export BLOOD_DISTRIBUTION="$local_dist"
    fi
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-desktop.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
blood --frozen pkg fetch
blood check apps packages tools
for name in bsfm bsplat studio; do
    blood --frozen build --release --opt 3 --lto full "$name.main" -o "$work/$name"
done
sh tools/macos/bundle.sh "$work" "$target"
