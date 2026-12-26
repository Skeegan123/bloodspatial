#!/bin/sh
# Unpack the compiler beside its matching std-store into a new directory.
set -eu
: "${1:?usage: sh tools/ci/install-blood.sh NEW_DIRECTORY}"
if [ "$(uname -sm)" != "Darwin arm64" ]; then
    echo 'This bootstrap is for Apple silicon macOS runners.' >&2
    exit 1
fi
version=0.0.22
archive="blood-$version-macos-arm64.tar.gz"
digest=c25990eff1787df0a1be04a66173f5f46c32d0c9c90766ec3b28a70d6f17d5c4
mkdir "$1"
cd "$1"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
    "https://github.com/anomalyco/blood/releases/download/v$version/$archive" -o "$archive"
printf '%s  %s\n' "$digest" "$archive" | shasum -a 256 -c -
tar -xzf "$archive"
rm "$archive"
test -s std-store/sysroot.k2
./blood --version | grep -F "blood $version "
