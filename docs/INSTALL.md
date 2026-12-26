# BloodSpatial for Apple silicon

This experimental archive contains five command-line executables for macOS.
Studio opens a native window when given a project. There is no system installer.
Keep the executables together. Studio looks for the solver beside it.

The binaries have ad hoc signatures. They lack a Developer ID signature and
Apple notarization. macOS may block downloaded executables. The
[source build](https://github.com/Skeegan123/bloodspatial#build) is available
if you prefer to build locally. No changes to system security settings are needed.

## Check the download

Download both files from the same [release](https://github.com/Skeegan123/bloodspatial/releases).
Run these commands in the download directory. Replace the tag with the
version you selected. Extract into a fresh directory.

```sh
(
  set -eu
  tag=v0.1.0-alpha
  name="bloodspatial-$tag-macos-arm64"
  actual=$(shasum -a 256 "$name.tar.gz")
  expected=$(cat "$name.tar.gz.sha256")
  if [ "$actual" != "$expected" ]; then
    echo 'Archive name or checksum mismatch.' >&2
    exit 1
  fi
  mkdir "$name-install"
  tar -xzf "$name.tar.gz" -C "$name-install"
  cd "$name-install/$name"
  bin/bsfm --help
)
```

## Choose a tool

Run the commands below from the extracted folder containing `bin/`.

- `bin/bsfm` estimates camera poses and reconstructs a sparse point cloud.
  Use `bin/bsfm walk --help` for 360° video. Video decoding needs FFmpeg on PATH.
- `bin/studio PROJECT` opens a saved project for inspection and editing.
- `bin/bmap PROJECT` inspects which images share tracks.
- `bin/bpack RUN` writes an offline HTML viewer. It embeds original images.
  Keep the output private unless you have permission to share those images.
- `bin/bsplat` trains or renders a Gaussian scene from a solved rig project.
  Metal acceleration requires compatible hardware.

See [workflows](https://github.com/Skeegan123/bloodspatial/blob/main/docs/workflows.md)
for inputs, flags and examples. The downloadable package contains executables,
licenses and build information. Example photos are downloaded separately.
Keep projects and captures outside the unpacked folder.
