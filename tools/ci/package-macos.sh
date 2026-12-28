#!/bin/sh
# Build only committed sources. The destination must be a new directory.
set -eu
if [ "$#" -ne 2 ] || [ "$(uname -sm)" != 'Darwin arm64' ]; then
    echo 'Usage on Apple silicon: sh tools/ci/package-macos.sh vX.Y.Z-alpha[.N] NEW_DIR' >&2
    exit 1
fi
tag=$1
case "$tag" in
    *[!a-z0-9.-]*|'') echo 'Invalid alpha tag' >&2; exit 1 ;;
esac
if ! printf '%s\n' "$tag" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+-alpha(\.[0-9]+)?$'; then
    echo 'Expected vX.Y.Z-alpha or vX.Y.Z-alpha.N' >&2
    exit 1
fi
if git show-ref --verify --quiet "refs/tags/$tag"; then
    echo 'This tag already exists. Choose a new version.' >&2
    exit 1
fi
if [ -e "$2" ] || [ -L "$2" ]; then
    echo 'The release destination must be new.' >&2
    exit 1
fi
dest="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
compiler=$(dirname "$(command -v blood)")
for file in LICENSE UNICODE-LICENSE.txt THIRD-PARTY-NOTICES.md; do
    if [ ! -s "$compiler/$file" ]; then
        echo 'Put the unpacked Blood distribution first on PATH for its license files.' >&2
        exit 1
    fi
done

revision=$(git rev-parse HEAD)
build=$(git rev-list --count "$revision")
sh tools/ci/check-public-files.sh
work=$(mktemp -d "${TMPDIR:-/tmp}/bloodspatial-alpha.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
name="bloodspatial-$tag-macos-arm64"
root="$work/$name"
mkdir "$work/source" "$root" "$root/blood"
git archive --output="$work/source.tar" "$revision"
tar -xf "$work/source.tar" -C "$work/source"
cd "$work/source"
sh tools/ci/verify.sh "$root/bin"
unset BLOOD_DB
blood check
for tool in bsplat bmap studio; do
    blood --frozen build --release --opt 3 --lto full "$tool.main" -o "$root/bin/$tool"
done
sh tools/build_pack.sh "$root/bin/bpack"
version=${tag#v}
STUDIO_BUILD_NUMBER="$build" \
    sh tools/macos/bundle.sh "$root/bin" "$root/BloodSpatial Studio.app" "${version%%-*}"

cp LICENSE "$root/"
cp docs/INSTALL.md "$root/"
for file in LICENSE UNICODE-LICENSE.txt THIRD-PARTY-NOTICES.md; do
    cp "$compiler/$file" "$root/blood/"
done
{
    printf 'BloodSpatial %s\nCommit %s\n' "$tag" "$revision"
    blood --version
    sw_vers
} > "$root/BUILD.txt"

# Exercise the actual archive from a different directory without a development PATH.
cd "$work"
export COPYFILE_DISABLE=1
tar -czf "$name.tar.gz" "$name"
mkdir "clean install"
tar -xzf "$name.tar.gz" -C "clean install"
cd "clean install/$name"
app="BloodSpatial Studio.app"
codesign --verify --deep --strict "$app"
for tool in studio bsfm bsplat; do
    PATH=/usr/bin:/bin "./$app/Contents/MacOS/$tool" --help > "$work/help" 2>&1
    test -s "$work/help"
done
for tool in bsfm bsplat bmap bpack studio; do
    path="bin/$tool"
    test -x "$path"
    test "$(lipo -archs "$path")" = arm64
    codesign --verify "$path"
    otool -L "$path" > "$work/libraries"
    if tail -n +2 "$work/libraries" | grep -Ev '^[[:space:]]+(/System/Library/|/usr/lib/)'; then
        echo "Unexpected runtime dependency in $path" >&2
        exit 1
    fi
    PATH=/usr/bin:/bin "./$path" --help > "$work/help" 2>&1
    test -s "$work/help"
done
./bin/bpack --viewer-wasm > "$work/viewer.wasm"
test -s "$work/viewer.wasm"
python3 "$work/source/benchmarks/ci_package.py" "$PWD/bin"
cd "$work"
shasum -a 256 "$name.tar.gz" > "$name.tar.gz.sha256"
shasum -a 256 -c "$name.tar.gz.sha256"
mkdir "$dest"
mv "$name.tar.gz" "$name.tar.gz.sha256" "$dest/"
