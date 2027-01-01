# Keeping a versioned project

Choose a private directory in `$HOME/BloodSpatial/Projects` for each project you
want to keep. Use [Experiments](../benchmarks/README.md#experiment-storage)
for temporary inputs and outputs. The project is the directory containing
`project.json`. For a walk, this is the `project` child of the walk output.

For a return visit, save a separate project and [compare the two walks](compare-visits.md)
using shared landmarks and independent checks.

On Windows, commands that take the project lock, including
`bsfm spatial verify`, need a writable project directory for the
stable `.project.lock` file. The file remains after close. Its presence
does not indicate an active lock. Leave it in place while a project
is open. BloodSplat reads the saved revision without taking this lock.

Use [`bsfm spatial clear-cache PROJECT --plan`](cache-plan.md) to compare
disposable cache files with retained data before clearing a walk's cache.

## Make prepared images portable

Close Studio and finish any writers first. Work on a private copy when relocating
an existing project. Keep the original and its prepared files available until
the copy has passed the checks below. The commands use the [native executables](../README.md#build).

~~~sh
project="$HOME/BloodSpatial/Projects/doorway"
bin/bsfm spatial localize "$project" --plan
bin/bsfm spatial localize "$project"
bin/bsfm spatial verify "$project"
bin/studio "$project"
~~~

`--plan` checks all revisions without creating media or publishing captures.
It counts published and unpublished captures. `staged_images` counts verified
files in unpublished captures. Only captures still missing files count toward
`captures_needing_source`, even when all the missing files would be hard links.
The command stops at a missing or changed required image and reports its path.

`would_localize` previews the usual JSON result. `existing` includes staged files,
`copied_bytes` counts each new image digest once and `linked` counts new hard
links. The plan does not test write access or hard-link support.
`external_video_referenced` means at least one capture references an original
recording. Neither command checks or copies that recording.

`localize` visits the **entire history**, including earlier selections and branches.
It checks the revision chain, capture records, lens identities, clocks, mask
bindings and stored masks. For each distinct capture it checks every recorded
image name and SHA-256 digest. It copies only required prepared images, making
new files independent of the original preparation. Repeated bytes share a hard
link within the project. Treat these files as immutable. Edit masks in Studio
or with `bsfm spatial mask`. Localization leaves the index, revisions, absolute
source paths, masks, measurements and solutions unchanged.

The JSON result gives capture and image counts, newly copied files and bytes,
hard links made and already present files. Repeating the command checks the
files again. A complete project without new captures should need zero copies
and zero new links. Run it again after `insert` or any change of frame set.
Mask edits and solves on an existing frame set reuse its local images.

Move or copy the **whole project**, including `media`, to a new private location.
Preserve hard links when copying to avoid using extra space. At the destination
repeat both commands, compare `spatial history` with the original and reopen a
saved solution and an earlier revision in Studio. Full verification audits the
saved tracks and geometry. `verify --offline` checks the archive and masks but
skips images and video. Run `localize` as well to check prepared files when
the recording is offline.

## What still lives outside the project

- Keep the original INSV at its recorded path. Localization does not embed video.
  When a capture links a recording, full verification and long-walk publication
  still check the video and clocks. Motion sampling and new frame extraction
  can need it too. A sidecar-only import has no linked recording.
- External reports, preparation metadata for future decoding, comparison data
  and raw inputs remain separate. A project can re-solve its stored frame sets
  without providing the original rig file.
- For a [guided walk](slam.md#check-a-return-on-an-x5-walk), keep the walk's
  `measurements.json`, `selected.json`, `keyframes.json` and any `revisits.json`
  and `revisits-before.json` beside the project. The last file preserves the
  original metric preview poses when a correction was accepted. Check its
  SHA-256 against `before_sha256` in `revisits.json`. Project verification
  does not cover these external reports.
- Legacy Studio sessions and earlier executables, including the Python reference,
  still use the recorded image paths. Compare them on separate copies while
  those paths exist. The new readers also open original, unlocalized projects.

## Restore and interruption

For a restore with no original preparation, stage each complete capture at
`PROJECT/media/<capture>/<filename>`. Use the full lowercase 64-character
`capture` digest from `spatial history` and the original basenames in that
capture's `hashes` map in `records/<capture>.json`. Include every filename,
even if several captures share the bytes. Use regular files in unlinked
directories. Leave all project records and masks intact. Run `localize` to check
the staged files and publish the capture. Do not create the markers by hand.

The project lock excludes other native writers. Missing files in an unmarked
capture can be filled from their original prepared images after digest checks.
Without that source, a missing file blocks publication. Existing files are
checked in place and never overwritten. After all captures pass, each new
`PROJECT/media/<capture>.ready` is published exclusively and atomically.
Its contents are the capture digest followed by a single newline.

Until that marker exists, readers use the original, digest-checked images.
After publication, the entire capture uses its local directory. A malformed
marker, a missing file or a digest mismatch fails the read even if the
original image is still available. Studio checks images as it displays them.
Solves validate the selected images before processing and again before
publishing a solution. If interrupted, leave any published captures intact
and rerun `localize` to finish the remaining ones. If a file is damaged,
restore a verified copy into a fresh project directory and repeat the checks.
A hard stop during a write may leave a hidden temporary file. It does not
select a capture. The command never removes unrelated files.

## Replay on a disposable copy

This example uses Python with NumPy, SciPy and Pillow only for the synthetic
doorway fixture. Run from the repository root with the native tools built.
The two exports should be byte-identical. The second solve creates a new
revision using the local images.

~~~sh
set -e
study=$(python3 benchmarks/experiments.py portable-01 --reserve-gib 1 --create)
python3 tools/evaluate/doorway.py "$study/frames"
bin/bsfm spatial init "$study/scene" "$study/frames/full.json" "$study/frames"
bin/bsfm spatial solve "$study/scene" --threads 2 --fresh
bin/bsfm spatial export "$study/scene" "$study/before.json"
bin/bsfm spatial localize "$study/scene"
mv "$study/frames" "$study/disconnected"
mv "$study/scene" "$study/moved"
bin/bsfm spatial verify "$study/moved"
bin/bsfm spatial export "$study/moved" "$study/after.json"
cmp "$study/before.json" "$study/after.json"
bin/bsfm spatial solve "$study/moved" --revision 0 --threads 2 --fresh
bin/studio "$study/moved" --smoke "$study/reopened"
~~~
