#!/bin/sh
# Unpack the compiler beside its matching std-store into a new directory.
set -eu
: "${1:?usage: sh tools/ci/install-blood.sh NEW_DIRECTORY}"
version=0.0.22
platform=$(uname -sm)
case "$platform" in
    "Linux x86_64")
        target=linux-x86_64
        digest=f2189452575967f00d754e8a9c67dc6a915f9d8e8110b65514dcf52547e20b7b ;;
    "Darwin arm64")
        target=macos-arm64
        digest=c25990eff1787df0a1be04a66173f5f46c32d0c9c90766ec3b28a70d6f17d5c4 ;;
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
