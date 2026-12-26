#!/bin/sh
# Run from the workspace root. The core CLI and Studio never need a Wasm linker.
set -eu
if [ -z "${BLOOD_WASM_LD:-}" ]; then
    if command -v wasm-ld >/dev/null; then
        BLOOD_WASM_LD=$(command -v wasm-ld)
    elif command -v rustc >/dev/null; then
        host=$(rustc -vV | sed -n 's/^host: //p')
        BLOOD_WASM_LD="$(rustc --print sysroot)/lib/rustlib/$host/bin/gcc-ld/wasm-ld"
    fi
fi
if ! command -v "${BLOOD_WASM_LD:-}" >/dev/null; then
    echo 'Set BLOOD_WASM_LD to a wasm-ld executable.' >&2
    exit 1
fi
export BLOOD_WASM_LD
out=${1:-bin/bpack}
mkdir -p "$(dirname "$out")"
work=$(mktemp -d "$(dirname "$out")/.bpack.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
(
    # Keep the native build on its original compiler.
    if [ -n "${WASM_CC:-}" ]; then
        export BLOOD_CC="$WASM_CC"
    fi
    blood build --release --opt 3 viewer --target wasm32-unknown-unknown --emit cdylib -o "$work/viewer.wasm"
)
od -An -v -tx1 "$work/viewer.wasm" > "$work/bytes"
sed 's/ *\([0-9a-f][0-9a-f]\)/0x\1,/g' "$work/bytes" > "$work/viewer.inc"
mv "$work/viewer.inc" apps/pack/native/viewer.inc
blood build --release --opt 3 --lto full bpack.main -o "$work/bpack"
# Verify the actual embedded module before replacing a working executable.
"$work/bpack" --viewer-wasm > "$work/embedded.wasm"
cmp "$work/viewer.wasm" "$work/embedded.wasm"
mv "$work/bpack" "$out"
