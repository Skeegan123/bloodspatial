#!/bin/sh
# Unpack the compiler beside its matching std-store into a new directory.
set -eu
: "${1:?usage: sh tools/ci/install-blood.sh NEW_DIRECTORY}"
version=0.0.26
platform=$(uname -sm)
case "$platform" in
    "Linux x86_64")
        target=linux-x86_64
        digest=48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6 ;;
    "Darwin arm64")
        target=macos-arm64
        digest=d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028 ;;
    *)
        echo "Unsupported Blood CI platform: $platform" >&2
        exit 1 ;;
esac
archive="blood-$version-$target.tar.gz"
mkdir "$1"
cd "$1"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
    "https://github.com/anomalyco/blood/releases/download/v$version/$archive" -o "$archive"
printf '%s  %s\n' "$digest" "$archive" | shasum -a 256 -c -
tar -xzf "$archive"
rm "$archive"
test -s std-store/sysroot.k2
./blood --version | grep -F "blood $version "
