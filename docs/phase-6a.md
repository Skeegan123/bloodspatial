# Spatial projects · Phase 6A

Phase 6A introduced a directory shared by the [Python project CLI](../apps/cli/spatial.py)
and [browser Studio](../apps/studio/README.md#python-and-browser-reference).
The setup and editing examples use those reference tools. For native commands see
[projects in the CLI and Studio](workflows.md#share-a-project-between-the-cli-and-studio)
and [project storage](project-storage.md).

A revision can hold an imported rig, a mask edit, an insertion or a complete solution. Source photos and video stay in place. Keep the project private along with the capture. Its records contain absolute paths, masks, measurements, camera poses and recognizable scene geometry.

## Start from a prepared rig

On macOS or Linux, [build the CLI](../README.md#build) and install Python
3.10+ with Pillow. Video requires FFmpeg 6+ and ffprobe. Phase 6A accepted
2–256 rig positions with separate working images per lens and optional
opaque grayscale or RGB PNG masks at lens resolution. Set `VIDEO` to the
original recording and use a new destination outside the source directories.

~~~sh
p=runs/scene
python3 apps/cli/spatial.py init "$p" runs/walk/rig.json runs/walk/frames \
  --video "$VIDEO" --run runs/walk/result --cache-mib 512
python3 apps/cli/spatial.py info "$p" --frame 1
python3 apps/studio/serve.py "$p" --revision 0 --open
~~~

Omit `--run` to start unsolved. New INSV preparations save exact source clocks in `source-frames.json` alongside the rig. Passing `--video` verifies that sidecar or recovers missing clocks from the original's presentation timestamps. Without either, the importer uses image identities and leaves unavailable clock fields null.

In this reference workflow, run one process per project. Exit browser Studio with Ctrl+C before using the CLI. Studio lists jobs from the selected insertion branch. Select **Edit mask**, save the brush revision, then choose **Reconstruct all**. A draft mask opens over the nearest ancestor solution in that frame set. Job numbers are session-local. Use the saved revision ID in **Jobs** or `history` for a later launch. In Phase 6A, automatic mask generation and local gap repair used the [legacy workflow](../apps/studio/README.md#open-a-legacy-local-project).

## Edit and compare

This 256-position example starts from revision 0 with no intervening edits or solves. The first solve fills the cache. The edit saves a new mask and the next two solves use that same input. Frames in commands start at one. Lenses, pixels, landmarks and revisions start at zero. The rectangle uses local lens pixels, with width and height after the top-left corner. White retains feature centers, black excludes them.

~~~sh
python3 apps/cli/spatial.py solve "$p" --threads 8 --window 5
python3 apps/cli/spatial.py mask "$p" --frame 129 --lens 0 --exclude 240 240 256 256
python3 apps/cli/spatial.py solve "$p" --revision 2
python3 apps/cli/spatial.py solve "$p" --revision 2 --fresh
python3 apps/cli/spatial.py history "$p"
python3 apps/cli/spatial.py clear-cache "$p"
python3 apps/cli/spatial.py verify "$p"
python3 apps/cli/spatial.py track "$p" 100 --revision 3
python3 apps/cli/spatial.py export "$p" runs/edited.json --revision 3
~~~

Use `--png PATH` in place of `--exclude` to supply a complete mask. The export regenerates a schema 2 JSON report outside the project. It omits previews and mask files. Use `verify --offline` to check stored data without the external images or video. Reading a track or exporting the geometry also works offline. Solving and seeing photos requires the prepared images.

For a shorter selection, Phase 6A accepted an ordered superset within 256 positions via `insert PROJECT NEW_RIG NEW_IMAGES --revision N`. Supply the original video again for timed captures without a sidecar. Earlier calibration, exposure IDs, clocks, image file hashes and order must agree. Existing edits follow the exposure IDs. New frames take the supplied masks. Another insertion from the same parent starts a separate branch.

## What survives a restart

- `project.json` is a version 1 index of immutable revision hashes and a retained cache budget. Each revision records the preceding published hash and its own input parent. Records and masks are content-addressed. The manifest is replaced atomically after writing the referenced objects. A failed solve cannot advance history. A hard interruption may leave unreferenced objects or scratch files. There is no automatic pruning of durable history.
- `records/` holds capture, constraint and revision records. Each INSV exposure ID covers the source fingerprint, zero-based display frame index, stream and lens. Stored integer PTS and a rational time base retain the clock exactly. Source identity samples five 64 KiB windows plus file size. Prepared image files and masks have full SHA-256 digests. Untimed images use names scoped to the capture. A legacy report can establish calibration, ordering and filenames only. Its pixel and mask provenance is marked unverified. Supply the correct original when backfilling old clocks.
- New solves record the executable SHA-256, feature and link schema versions, settings, seed, backend and reuse counters. The capture supplies the rig parameters and per-lens image hashes. The binary always rechecks geometric consistency after matching.
- `objects/` holds each solution index, including its pose table, pairs, stable exposure mapping and Studio summary. [The array reader](../apps/studio/arrays.py) reads one compressed measurement block and one geometry block for a single track. Blocks contain at most 1,024 points and 16,384 observations. Coordinates use little-endian double precision. Observations keep the original feature number and combined-image pixels, including lens offsets. Poses map world to rig, then rig to sensor. Units and scale are inherited unchanged from the run. Dense slots only have meaning with the solution's own exposure mapping.
- `masks/` stores each distinct PNG once. An initially unmasked frame gets a white sibling mask on its first edit. The cache treats fully permissive masks as absent. `cache/` stores per-lens features and ranked local descriptor matches before frame-wide ray indexing. A changed lens invalidates its feature set and incident local matches. The solver remaps cached links and repeats revisit matching, geometric verification, pose estimation and refinement.
- `--cache-mib` defaults to 512. A value of zero disables caching. The budget applies after a solve, evicting older files first. During a solve, cache use can temporarily exceed the budget. `scratch/` holds transient solver output and Studio logs. Neither directory is required to read a committed revision.

## Replay the storage check

The indoor X5 test used 256 positions sampled every 16 source frames.
The repository excludes the recording and prepared files. The public
[rendered walk example](../benchmarks/README.md#x5-preparation) exercises
the storage checks on generated data with synthetic clocks.

The [current harness](../benchmarks/project_replay.py) calls `bsfm spatial`.
For a matching capture, set `PREPARED` to the directory containing
`rig.json`, `frames/` and `result/run.json` from a CPU solve with window 5.
Set `VIDEO` to the original INSV and `OUT` to a new output path. The harness
expects frame indices `16 × i` and timestamps `16 × i × 1001` with a
`1/60000` time base, starting at `i = 0`.

~~~sh
python3 benchmarks/project_replay.py "$PREPARED" "$VIDEO" "$OUT" --binary bin/bsfm
~~~

The harness times each CLI invocation separately and verifies the project after eviction. It compares the original report parsed independently with every archived pose and ordered track, then compares the edited and fresh poses, pair tables and full point blocks. A difference fails the check. Equality measures reproducibility on the same inputs. It cannot establish real-world pose accuracy.

One Apple Silicon replay used 8 CPU threads, window 5 and the default detector. The original and the cache-populating solve had 256 registered positions, 130,024 landmarks and 517,616 observations. The edit excluded 16 previously observed feature centers in lens 0 of frame 129. It reused **511 of 512** lens feature sets and **2,520 of 2,530** local lens matches. The 109 revisit pairs were recomputed. Both edited solves registered all 256 positions with 130,020 identical landmarks and 517,587 observations. They rejected 77 tracks at projection and 99,817 at quality filtering. The baseline rejected 77 and 99,828 respectively.

| CLI operation | Wall seconds | Durable bytes after operation | Cache bytes | Peak scratch bytes |
|---|---:|---:|---:|---:|
| Import baseline | 4.504 | 30,965,656 | 0 | 0 |
| Populate cache | 9.489 | 31,422,214 | 332,848,092 | 102,498,006 |
| Save mask | 0.188 | 31,499,350 | 332,848,092 | 0 |
| Solve edit | 7.198 | 57,707,232 | 333,386,436 | 102,494,672 |
| Solve edit without cache | 9.030 | 58,129,850 | 333,386,436 | 102,460,620 |
| Clear cache | 0.298 | 58,129,850 | 0 | 0 |

Logical sizes count shared files once by device and inode. Scratch is sampled at roughly 20 ms intervals. The table excludes the harness logs, external video (1,309,331,810 bytes), prepared images (648,559,936 bytes) and original masks (4,554,000 bytes). The old run directory was 212,511,619 bytes including previews and PLY, of which the report was 93,520,788 bytes. The five-revision manifest was 400 bytes. The mask added 77,136 bytes. Saving both the edit and solution added 26,285,018 durable bytes over the populated baseline. Refinement changed enough tracks to rewrite most blocks. The matching clean solve shared the edited blocks.

Native solver peak RSS was 684,752,896 bytes for the cached edit and 678,887,424 for the clean edit. These figures exclude Python. Timings include source validation, a full solve and archiving. They are single observations on one walk. The 256-position limit applied to this single solve. [Phase 6B](phase-6b.md) connected overlapping sections for longer walks.
