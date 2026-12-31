#!/bin/sh
# Run in a logged-in macOS session. The window test orders an invisible
# window and sends events only to its own process.
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-input.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
for test in desktop titlebar; do
    echo "Checking Studio $test events"
    clang -fobjc-arc -framework AppKit -framework CoreGraphics -framework CoreText \
        -framework QuartzCore -framework UniformTypeIdentifiers \
        "apps/studio/native/${test}_tests.m" -o "$work/$test"
    "$work/$test"
done
