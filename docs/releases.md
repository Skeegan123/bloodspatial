# Preparing a macOS alpha

Use [Prepare an alpha](https://github.com/Skeegan123/bloodspatial/actions/workflows/prerelease.yml)
after the intended changes have landed on protected `main`. A release is a
separate decision from merging a PR. There is no scheduled publishing.

1. Choose **Run workflow**, select `main` and enter a new version such as
   `v0.1.0-alpha` or `v0.1.0-alpha.2`. Verify the run's commit is the one to
   ship. Reusing a tag or release is an error.
2. The macOS job downloads the pinned toolchain, checks the source, runs the
   full CPU reconstruction and rejection tests, and builds the other
   four executables and the embedded WebAssembly viewer. It also creates
   **BloodSpatial Studio.app** from the same Studio, solver and trainer
   binaries. It checks the extracted signature, launches all three executables
   with a minimal search path and tests the archive in a path with spaces.
   A generated 24-position room exercises reconstruction, map and HTML export,
   headless Studio, a four-step Detail fit using the app's bundled trainer
   and a separate CPU training and replay. The check verifies that the
   saved project stays unchanged. It does not evaluate splat quality.
3. A separate job with release permission verifies the archive checksum and
   creates a **draft prerelease**. It never runs the downloaded programs.
   Pull requests do not trigger this workflow.
4. Download both assets from the draft. Follow [the install instructions](INSTALL.md)
   on an Apple silicon Mac. Reproduce the [Fountain example](../README.md#reproduce-the-five-photo-run)
   with the extracted solver. Verify the source commit in `BUILD.txt` and list
   the shipped tools, tested macOS versions and known limitations in the notes.
5. Check license notices, open a project with Studio and exercise an export.
   Disclose any skipped checks. Publish only after maintainer signoff. Keep
   the prerelease flag enabled. Before publishing, confirm the draft targets the
   tested commit and the tag is still unused. If a published version needs a fix, make a
   new version.

The binaries use ad hoc signatures. This pipeline has no Apple signing
secrets and does not notarize the bundle. The package contains no compiler,
Python environment, FFmpeg, datasets, models or recordings.

## Local rehearsal

Run from a clean Git checkout on Apple silicon with Xcode Command Line
Tools, [a WebAssembly compiler and linker](../apps/pack/README.md#build), and the
[Python and FFmpeg test prerequisites](../CONTRIBUTING.md#run-the-checks).
If your default Clang lacks `wasm32`, export `WASM_CC` with the path to a
compatible Clang before running the package script.
The bootstrap unpacks Blood and its license notices into a new folder.

```sh
work=$(mktemp -d)
sh tools/ci/install-blood.sh "$work/blood"
PATH="$work/blood:$PATH" sh tools/ci/package-macos.sh v0.1.0-alpha.0 "$work/dist"
```

The script reads the committed source at `HEAD`. It refuses existing output
directories. The result is an archive plus its SHA-256 file. Rehearsal
creates no Git tag or GitHub release. Keep the verification files private
if they contain local paths.
