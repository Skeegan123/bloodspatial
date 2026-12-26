# Offline report

`bpack` writes a saved run as one HTML page. The page opens from disk and needs no server, network connection or other file.

~~~sh
bin/bpack runs/walk/result --masks runs/walk/frames/masks
~~~

This writes `runs/walk/result/studio.html` and prints its path. Open the page in a current browser with WebAssembly. The page holds the full report, every point and observation, and all available photos, so treat it as private capture data. A mask does not redact the photo beneath it.

- **Input.** Use a directory with `run.json` from any perspective or rig run. `view-N.jpg` photos and `scores.json` are optional. `--masks DIR` embeds the PNG masks named in the report.
- **Output.** A new page replaces an earlier `studio.html` only once it is complete. If a report, mask or photo cannot be read, the earlier page stays. `bpack` never writes through a link.
- **Checks.** A current rig report passes the same landmark checks as Studio. Strict tracks and floor alignment need such a report. Older rig reports still open without them.

## Build

~~~sh
sh tools/build_pack.sh
~~~

Run this from the repository root with Blood 0.0.22. It builds the [viewer](../viewer) as WebAssembly, writes its bytes to `apps/pack/native/viewer.inc` and builds `bin/bpack`. The viewer needs a Clang with the `wasm32` target and a `wasm-ld` linker. The script finds the linker on PATH or in a Rust toolchain.

If `clang --print-targets` omits `wasm32`, select a second compiler for the viewer only. On macOS with Homebrew, run the following from the repository root.

~~~sh
brew install llvm lld
WASM_CC="$(brew --prefix llvm)/bin/clang" \
  BLOOD_WASM_LD="$(brew --prefix lld)/bin/wasm-ld" sh tools/build_pack.sh
~~~

Git ignores `viewer.inc`. Repeat the build after changing the viewer or the shared viewport. The script compares `bpack --viewer-wasm` with the new module before installing the executable. Without the include, the workspace still builds and `bpack` stops with a message that names the script. The finished `bpack` works on its own.

## Layout

- `run.blood` reads the report and `records.blood` encodes it for the viewer. `apps/viewer/src/scene.blood` documents the layout and reads it.
- `pack.blood` writes the page. Text from a report reaches it only as escaped JSON. The script writes that text with `textContent`.
- `page.blood`, `style.blood`, `report.blood` and `script.blood` hold the page source. Its content policy allows one script by hash, WebAssembly and embedded images.
