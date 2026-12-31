#!/bin/sh
# Assemble an app from the same release binaries as the command-line kit.
# The optional identity signs local builds. No key is imported or exported.
set -eu
if [ "$(uname -s)" != Darwin ] || [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "Usage: sh tools/macos/bundle.sh BIN_DIR NEW_APP.app [X.Y.Z]" >&2
    exit 1
fi
bin="$(cd "$1" && pwd)"
parent=$(cd "$(dirname "$2")" && pwd)
target="$parent/$(basename "$2")"
case "$target" in
    *.app) ;;
    *) echo "Destination must end in .app" >&2; exit 1 ;;
esac
if [ -e "$target" ] || [ -L "$target" ]; then
    echo "Choose a new app destination" >&2
    exit 1
fi
cd "$(dirname "$0")/../.."
version=${3:-0.1.0}
build=${STUDIO_BUILD_NUMBER:-1}
identity=${STUDIO_SIGN_IDENTITY:--}
printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'
printf '%s\n' "$build" | grep -Eq '^[1-9][0-9]*$'
compiler=${BLOOD_DISTRIBUTION:-$(dirname "$(command -v blood)")}
case "$(blood --version)" in
    "blood 0.0.26"|"blood 0.0.26 "*) ;;
    *) echo "Expected the pinned Blood toolchain" >&2; exit 1 ;;
esac
for name in studio bsfm bsplat; do
    test -f "$bin/$name" && test -x "$bin/$name" || {
        echo "Missing executable: $name" >&2
        exit 1
    }
done
work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-bundle.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
app="$work/BloodSpatial Studio.app"
resources="$app/Contents/Resources"
mac="$app/Contents/MacOS"
icons="$work/Studio.iconset"
mkdir -p "$mac" "$resources/Licenses/Blood" "$icons"
cp LICENSE "$resources/Licenses/BloodSpatial.txt"
cp licenses/Smear.txt "$resources/Licenses/"
for file in LICENSE UNICODE-LICENSE.txt THIRD-PARTY-NOTICES.md; do
    test -s "$compiler/$file" || {
        echo "Set BLOOD_DISTRIBUTION to the unpacked toolchain with license files" >&2
        exit 1
    }
    cp "$compiler/$file" "$resources/Licenses/Blood/"
done
plist="$app/Contents/Info.plist"
cp tools/macos/Info.plist "$plist"
plutil -replace CFBundleShortVersionString -string "$version" "$plist"
plutil -replace CFBundleVersion -string "$build" "$plist"
plutil -lint "$plist"

blood --frozen build studio.packaging.main -o "$work/icon"
"$work/icon" "$work/studio.png"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$work/studio.png" --out "$icons/icon_${size}x${size}.png" >/dev/null
    twice=$((size*2))
    sips -z "$twice" "$twice" "$work/studio.png" --out "$icons/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$icons" -o "$resources/Studio.icns"
for name in studio bsfm bsplat; do
    install -m 755 "$bin/$name" "$mac/$name"
done
# Sign nested helpers before sealing the bundle. Never reuse a keychain
# identity by default and never modify the input command-line binaries.
for name in bsfm bsplat; do
    codesign --force --sign "$identity" --timestamp=none --options runtime \
        --identifier "com.bloodspatial.studio.$name" "$mac/$name"
done
codesign --force --sign "$identity" --timestamp=none --options runtime "$app"
codesign --verify --deep --strict "$app"
for name in studio bsfm bsplat; do
    PATH=/usr/bin:/bin "$mac/$name" --help > "$work/help" 2>&1
    test -s "$work/help"
done
mkdir "$target"
ditto "$app" "$target"
codesign --verify --deep --strict "$target"
printf 'Created %s\n' "$target"
