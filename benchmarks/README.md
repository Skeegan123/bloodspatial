# Calibrated 360° rig comparisons

Run from the repository root. The [full walk measurement](#measure-a-full-walk)
starts with video. The prepared-image harness measures reconstruction from prepared
lens images through a saved sparse model. It leaves video demuxing, image
extraction, mask generation, camera fitting, scoring and viewer packing outside
the timer. Use [the capture instructions](../docs/workflows.md#insta360-x5) to prepare
your own data. No private capture, correspondence archive or solver is bundled.

The scripts never import the application. They run the native `bsfm` executable
and read projects, reports and external models with their own small readers.
A copy of this directory next to `bin/bsfm` is enough to run everything except the
few commands under `tools/evaluate/`. Links into `docs/` need the full checkout.
`project_reader.py` takes a shared lock and never writes to a project. Close
Studio and other commands using that project first. Reading a damaged object fails.
Two scripts supply inputs without private media. `room.py` renders a known room, and
`external_model.py` rewrites a solved project in Spirula's file format to check the
comparison readers. Such a copy is no evidence about Spirula itself.

## Experiment storage

Keep projects in [`$HOME/BloodSpatial/Projects`](../docs/project-storage.md). Use
`$HOME/BloodSpatial/Experiments` for fresh benchmark outputs. In older examples
below, substitute a new experiment directory for each output prefix `runs/`.
Keep original inputs separate. On macOS and Linux the standard-library helper
shows current usage and plans a reservation without writing anything by default.

~~~sh
python3 benchmarks/experiments.py
python3 benchmarks/experiments.py doorway-01 --reserve-gib 2
study=$(python3 benchmarks/experiments.py doorway-01 --reserve-gib 2 --create) || exit 1
python3 benchmarks/room.py --prefix 24 --clock --generate "$study/frames"
python3 benchmarks/walk_replay.py "$study/frames" "$study/replay" --binary bin/bsfm
~~~

Use a new name for each experiment. Reserve the estimated peak including
preparation, retries, temporary files and exports. The defaults allow 32 GiB
across experiments and leave 80 GiB free on the volume. Set `--budget-gib`
and `--keep-free-gib` consistently for a different machine. Creation takes a
directory lock, checks both limits and refuses an existing name. It prints
only the new directory path to standard output. Pass fresh child paths to solvers.
An existing name or reservations alone can rule out a request before scanning
the files. Run without arguments for the full report. Every request that could
fit still checks current file sizes before approval.

Each directory counts against the budget for as long as it exists. The charge
is the greater of its `.reserve-gib` amount and its current logical file sizes.
Hard links count once within each experiment. Shared files across experiments
count in each, and filesystem clones may use less physical space. Unreserved
entries also count. The free-space check allows for unused reservations.
This is a preflight check. It cannot stop a running process from writing more.

Review usage after every run, including failures. Keep the small measurements,
settings and replay instructions. Before retiring a directory manually, verify
any [projects](../docs/project-storage.md) and comparisons you want to retain
outside it. The helper never deletes, replaces or expires data. If a check fails,
inspect the saved runs before starting another.

## Compare the X5 decoders

With the [release CLI](../docs/workflows.md#build), the Python test dependencies
and FFmpeg with libx265, libx264 and ffprobe, run this manual check in a fresh
experiment. It generates a calibrated HEVC/AAC/HEVC file, checks edited display
times and converted pixels, tests a late seek and cache reuse, and exercises
the packed FFmpeg path and rejection cases. Native runs have an empty search
path. On a hardware-capable Mac, repeat with a new directory and
`--decoder smear-videotoolbox`.

~~~sh
study=$(python3 benchmarks/experiments.py smear-pair --reserve-gib 1 --create) || exit 1
BLOOD_THREADS=8 python3 benchmarks/smear.py bin/bsfm "$study/check"
~~~

## Replay a global SLAM correction

This independent Python reference uses separate X5 lens PNGs. For the automatic native route and its decision log, see [the walk guide](../docs/slam.md#check-the-global-route-before-mapping). It reads a prepared
selection and its matching tracking log. Use a copy with the original tracking
poses, before any return correction. A saved reconstruction is unnecessary.
The Python experiment requires OpenCV with SIFT, NumPy and SciPy. It does
not change the native pipeline, Studio or the input project.

~~~sh
study=$(python3 benchmarks/experiments.py global-route-01 --reserve-gib 1 --create) || exit 1
export OMP_NUM_THREADS=1
python3 benchmarks/global_slam.py "$walk/prepared" "$walk/keyframes.json" "$study/global.json"
~~~

Set `walk` to the directory containing both inputs. The replay computes
RootSIFT descriptors separately per lens. It looks across the entire walk
in both lens orders. Within a tracking span, the source images used to
estimate the two depths must be disjoint. One neighbor is selected just
by appearance. A detour relative to straight-line distance increases the
priority of other matches. Different spans are eligible even if they have
unrelated origins. A single camera pair cannot join two spans.

Each landmark pair constrains a joint fit of smoothly varying position,
rotation and scale corrections. The fit uses only measured intervals and
keeps the lens calibration fixed. The JSON contains world-to-rig poses
(`r` row-major, `t` in nominal meters, center `-r.T @ t`) with original
frame IDs. Compare coordinates only within a common `origin`. Unposed or
unscaled frames remain omitted. `used_pairs` lists two exposure IDs and
their supported feature count per lens match. Count distinct exposure pairs
separately from loops. Multiple matches may describe the same visit.

The defaults sample every other eligible exposure, retrieve four candidates
per lens, request 650 features per 640-pixel-wide lens and place adjustment
knots about 24 selected views apart. See `--help` for the budgets. There is
no elapsed-time minimum by default. For a controlled comparison, rerun with
`--hold-every 5` to exclude every fifth exposure from image matching, then
add `--min-interval-s 60` to discard shorter pairs after verification.
This filter checks the recording and both prepared lens clocks against
`keyframes.json` before extraction. Each `bridges` entry gives the two
source IDs of a pair supporting the span alignment and its scale factor.
Use `--exclude` with source IDs to reserve additional evaluation images.
The original tracker still saw these images. Score the same views in each
run and report missing poses. This comparison measures consistency with a
reference, and cannot establish surveyed scale. Feature memory grows with
the number of images and signature search is quadratic. This prototype
does not model moving objects or use project masks during retrieval.

To test initialization, pick a continuous, calibrated slice supported by the
native mapper. The following example uses selected indices 10 through 73.
Use the masks beside the prepared images. Saved projects rename masks by
content digest, so their names differ from those in the prepared rig.
Add `--relative` to the exporter only for a solver that accepts relative
position priors.

~~~sh
python3 benchmarks/global_section.py "$walk/prepared" "$walk/keyframes.json" \
  "$study/global.json" "$study/section" 10 74
for route in raw corrected; do
  bin/bsfm rig "$study/section/rig.json" "$walk/prepared/frames" "$study/$route" \
    --window 5 --backend cpu --project-masks "$walk/prepared/frames/masks" \
    --slam-route "$study/section/$route.json" || {
      status=$?
      [ "$status" = 3 ] && [ -f "$study/$route/run.json" ] || exit "$status"
      echo "$route returned a partial registration"
    }
done
~~~

Inspect `slam_route.initialization` in each `run.json`. A mapper can register
every view after declining the proposed start. Compare rejected tracks and
angular errors as well as the initialization decision.

### Probe a rejected relative start

Use the current `bin/bsfm` for this opt-in experiment. Older metric-only
solvers lack relative position priors and joint diagnostics. Use the study
directory from the global replay with fresh output paths. Set `source` to
the original X5 recording and `size` to its prepared lens width. This example
uses a pilot prepared with `--mask-mode x5` and the CPU decoder. Match the
pilot's decoder, mask mode and padding on the retry. Omit `--mask-mode x5`
for an unmasked pilot. Adding exposures requires prepared masks for every
image or none. Keep calibration and feature settings fixed.

~~~sh
set -e
solver=bin/bsfm
solve_section() {
  output=$3
  "$solver" rig "$@" --window 5 --backend cpu --project-masks "$2/masks" --cache "$study/cache" || {
    status=$?
    [ "$status" = 3 ] && [ -f "$output/run.json" ] || exit "$status"
    echo "Partial registration in $output" >&2
  }
}
python3 benchmarks/global_section.py "$walk/prepared" "$walk/keyframes.json" \
  "$study/global.json" "$study/pilot" 10 74 --relative --roll
solve_section "$study/pilot/rig.json" "$walk/prepared/frames" "$study/first" \
  --slam-route "$study/pilot/corrected.json"
python3 benchmarks/global_start.py "$study/pilot" "$study/first/run.json" "$study/retry"
if [ -f "$study/retry/indices.json" ]; then
  "$solver" x5 prepare "$source" "$study/images" --indices "$study/retry/indices.json" \
    --size "$size" --decoder cpu --mask-mode x5 --reuse "$walk/prepared"
  for route in control candidate; do
    solve_section "$study/retry/rig.json" "$study/images/frames" "$study/$route" \
      --slam-route "$study/retry/$route.json"
  done
fi
~~~

The pilot lets the native matcher try rotated descriptors on weak nearby
pairs. The planner uses the pilot's source IDs, route digest, camera models
and image names to check correspondence. Use the matching pilot report and
original media. A rejected pilot must show a rotated matching attempt.
The report alone cannot prove the image contents or settings.
A successful start or a rejection without an actionable diagnostic produces
no retry directory.

The plan records source frame numbers in `decision.json`. For each contiguous
group of weak cuts, request one real midpoint at the weakest depth cut if
possible, otherwise in the widest available gap. If the start fails before
adjustment on weak geometry, probe the weakest training cut instead.
When that gap separates registered and missing cameras, also probe the
neighboring gap on each side to support both ends of the bridge. Check mask
coverage for new frames. A disputed outer pivot can defer the endpoint's position to
landmark resection. All original images remain, along with their supplied
orientations. The control drops all position priors. Neither run invents
poses for new images or changes solver acceptance criteria. Inspect
`slam_route.initialization.seeded` against the new frame order and compare
final geometry on the original exposures. Include preparation and the pilot
in retry costs. A shared warm cache cannot measure cold speedups.

## Measure a full walk

`measure_walk.py` times `bsfm walk` from launch through exit, including failed
attempts. It then times project verification separately. This example renders
269 positions so the solver must join sections. Use matching release builds,
the same input and flags, and a fresh directory for each run. Set `BASELINE`
and `CANDIDATE` to the two CLI paths. The example needs FFmpeg with libx264,
eight CPU threads, `ps` and, on Linux, GNU time.

~~~sh
study=$(python3 benchmarks/experiments.py walk-memory-01 --reserve-gib 6 --create) || exit 1
export BLOOD_THREADS=8
PYTHONPATH=benchmarks python3 - "$study" <<'PY'
from pathlib import Path
import sys
import room, room_video
root = Path(sys.argv[1])
room.generate(root/"frames", count=269, clock=True)
room_video.make(root/"loop.insv", root/"frames", range(269))
PY
for build in before after; do
    binary=$BASELINE
    if [ "$build" = after ]; then binary=$CANDIDATE; fi
    python3 benchmarks/measure_walk.py --binary "$binary" --interval .1 --disk-interval 1 \
        "$study/loop.insv" "$study/$build" --step 1 --backend cpu --decoder cpu \
        --mask none --imu off --threads 8 --loops --retries 0 --strict || exit 1
done
~~~

Read `resources.json` next to each `walk/` directory. Compare `walk/measurements.json`
and the saved cameras, pairs and tracks before interpreting time or memory.
The generated video has no gyro. Exercise the global graph separately on a
recording with motion data and verified returns.

- `sampled_tree_bytes` sums simultaneous resident sizes of the CLI and its
  descendants, including a waiting parent. Shared pages can count twice.
  macOS RSS excludes compressed pages. Use an otherwise idle machine and
  check physical footprint separately under memory pressure.
  `peak_process_bytes` is the largest single-process high-water mark. Never
  sum individual high-water marks.
- Each stage shows the largest and last observed totals, parent bytes,
  process count and elapsed time. Progress messages and the final fusion
  request label samples. Work overlaps, brief stages can go unobserved and
  a boundary sample can fall on either side of the transition.
- Disk figures count logical bytes once per file identity inside `walk/`.
  The scratch peak and retained project size are subsets measured separately.
  The video, sampling logs and verification are outside this tree. Both
  samplers can miss short peaks. The intervals are targets in seconds.
  Check `sample_errors` before comparing peaks. Alternate build order across
  repeated trials to check sensitivity to caching and background load.

## Harness checks

~~~sh
python3 benchmarks/test_experiments.py   # budget, competing requests and refusal cases
python3 benchmarks/test_measure_walk.py  # process trees and failed measurements
python3 benchmarks/test_harness.py       # readers, scorers and a cached lens edit
python3 benchmarks/check_fusion.py       # fuse and archive 4,097 positions
python3 benchmarks/check_fusion.py --graph  # rejoin a split track and reject a conflict
~~~

These use `bin/bsfm`. Pass `--binary PATH` to `check_fusion.py`, or set
`BSFM_BINARY=PATH` for the tests, to use another build. Without an executable the
native test cases report that they were skipped. The [video selection check](../docs/slam.md#select-before-extraction)
uses FFmpeg with libx264 to encode two synthetic lens streams. It skips when
that encoder is unavailable.

### Ordered track extensions

Use matching release builds on macOS or Linux. This replay needs Pillow and
about 100 MiB of temporary space. Linux also needs GNU time. It builds two
overlapping sections of a 240-position walk. Each of 16,384 three-view
landmarks gains ten observations on the return trip. Every new observation
after the first uses the previous addition as its anchor.

~~~sh
python3 benchmarks/check_extensions.py --baseline "$BASELINE" --binary "$CANDIDATE" --threads 8 --repeat 5
~~~

The script checks a single-worker reference against known coordinates and
measurement IDs. It alternates the two builds and compares every output file
with that reference. Each row measures one native fusion process from launch
to exit, excluding input generation and scoring. The graph search and image
patch checks need separate timing on real recordings. Use the same section
solutions, detector rows and settings. Count graph time once inside return
processing, then check the saved camera poses and landmark chunks.

### X5 preparation

To measure X5 preparation separately, use a fresh destination for each run.
This example uses VideoToolbox and Apple Vision on macOS.

~~~sh
bin/bsfm x5 inspect "$VIDEO" --step 19 --size 1024
bin/bsfm x5 prepare "$VIDEO" runs/cold --step 19 --size 1024 \
  --decoder videotoolbox --mask-mode x5 --mask-padding 14
bin/bsfm x5 prepare "$VIDEO" runs/replay --step 19 --size 1024 \
  --decoder videotoolbox --mask-mode x5 --mask-padding 14 --reuse runs/cold
~~~

Time each preparation from process start through exit. Compare both lenses'
source timestamps, decoded pixels and binary mask decisions before comparing
times. Report reuse separately and count shared files once for disk use.
For a public check without a video, `python3 tools/evaluate/insp.py --compare-raw`
in a full checkout renders a room and measures camera and wall errors at both X5
photo resolutions.

To isolate X5 prefetch on macOS, use two release CLIs and a new directory.
The [worker check](check_prefetch.py) renders 257 positions, resizes each lens
to 1,024 pixels, and makes every image available before timing the child.

~~~sh
study=$(python3 benchmarks/experiments.py prefetch-01 --reserve-gib 4 --create) || exit 1
python3 benchmarks/check_prefetch.py "$study/metal" --control "$BASELINE" --binary bin/bsfm
python3 benchmarks/check_prefetch.py "$study/cpu" --control "$BASELINE" --binary bin/bsfm --backend cpu
~~~

The four alternating runs include process startup, Vision and all cache writes.
Each output records wall time, peak RSS, physical footprint and logical bytes.
The check compares every pinned image, mask, cache entry, coverage decision
and pair count across runs, then removes one input from the second batch of a
private copy. The worker must fail without publishing a receipt. Use a full
video walk to measure time through save with a live decoder.

For the separate [project storage replay](../docs/phase-6a.md#replay-the-storage-check), use
`project_replay.py` with the original 256-position house preparation, its INSV and a
new destination. Build `bsfm.main` first or pass `--binary PATH`. Each timed stage
runs `bsfm spatial` as a new process. The report records binary size, elapsed time,
process peak RSS, scratch sampled every 20 ms and retained bytes. Python reads the
result independently after cache eviction to compare the exact geometry and check
that editing one lens invalidated only its affected cache entries. Keep this check
outside the timer. Process peak RSS and simultaneous memory across a process tree
measure different things.

The expected cache counts follow from the number of positions and a window of 5.
To replay a rendered walk, use `-` for the video and rely on its synthetic clocks.

~~~sh
python3 benchmarks/room.py --prefix 24 --clock --generate runs/edit/frames
cp runs/edit/frames/rig.json runs/edit/frames/source-frames.json runs/edit/
BLOOD_THREADS=8 bin/bsfm rig runs/edit/rig.json runs/edit/frames runs/edit/result --backend cpu --window 5
python3 benchmarks/project_replay.py runs/edit - runs/edit-replay
~~~

For [long-walk scaling and held-out scoring](../docs/phase-6b.md), run
`python3 benchmarks/walk_replay.py PREPARED OUT --binary bin/bsfm` from the
repository root. Supply a fresh destination. Each timed step runs the named
`bsfm spatial` executable. The CPU solve uses all sections. The harness also
times initialization, queries, verification and export separately. An
independent reader checks the camera table and every exported observation
outside the timer. Use `--limit N` for a prefix of the prepared rig, or
`--no-export` to skip the derived report and its verification. These times
exclude the earlier frame selection and preparation.

The [6B.2 protocol](../docs/phase-6b2.md) counts all distinct measured positions
used by targeted selection, including scouting. `walk_replay.py --windows-from`
can preserve successful source intervals after inserting new frames. Use
`--loops` for a separate revisit trial. Report selection and failed attempts
in addition to the final cold replay. Use `walk_density.py ORIGINAL A B` to
restrict both solutions' track counts to the same original exposures and masks.

For a [full end-to-end benchmark](../docs/phase-6b3.md), run
`bin/bsfm walk "$VIDEO" runs/trial --step 19 --threads 8 --loops --retries 8`
in a fresh destination. Count wall time from process launch through exit,
including frame selection, decoding, masking, failed attempts and publication.
Record the actual backend, mask and decoder. Keep a run that reuses a prior
preparation separate from a cold run. The walk's `--limit` counts source
frames, unlike the prepared replay's limit on rig positions.
For [performance changes that should preserve geometry](../docs/phase-6b7.md),
compare the saved array hashes and the frame and mask identities as well as counts.
Record simultaneous process memory separately from individual high-water marks.
Keep video, profile, mask settings, sensor settings, binary and machine fixed.
The [pair comparison](../docs/match-comparison.md) distinguishes matches,
geometric inliers and observations in the final saved cloud.
For long X5 captures, [compare with Spirula](../docs/phase-6b4-comparison.md)
from the original video and separately with identical input images and masks.
`spirula_walk.py` uses `bsfm x5 inspect` to read the factory calibration and check the
source clocks. That binary takes no part in the timed reconstruction. The `--video` mode
also needs FFprobe on `PATH`.
For repeated visits, check the [long-range match comparison](../docs/phase-6b6-comparison.md).
Report both the number of connected pairs and the number of distinct landmarks supporting them.
With a separate reference export, `compare_walks.py --reference-pixels` also
[predicts a third sighting](../docs/match-comparison.md#predict-a-return-from-a-local-pair).
Report the number of eligible landmarks, failed fits and test positions alongside the angles.

### Time Windows masking and training

Use the same release CLI, model weights, native libraries and source video in
fresh study directories. First unset `BSFM_SAM_PIPELINE`. Then repeat with
`BSFM_SAM_PIPELINE=1` to test concurrent NVDEC, DirectML SAM and descriptor
matching. This trades higher peak host and GPU memory for less waiting. The
ordinary schedule remains the default. A sparse gyro-assisted grid of 32 to
256 candidates, 1024-pixel lenses, padding 14, step at least 8, at least four
threads and sufficient scratch space are required for this experiment.
Check `keyframes.json` for the actual `prefetch.sam` receipt.

In the concurrent run, `masking.json` reports retained images separately from
`candidate_images`. Detector retries, encoded images, box counts and masking
time include speculative work. Selection, masking and matching overlap.
Use elapsed process time for totals. Compare exposure IDs, mask hashes,
geometry and measurement chunks, then compare vertex payloads and held-out
renders at the same seed and training budget.

To break down training, set `BSPLAT_VULKAN_PROFILE=1` on a separate run
against the same saved project. Capture stderr for timestamp samples and
peak logical buffer bytes. Measure dedicated GPU memory and the process
tree's working set separately. Keep profiling off in wall-time comparisons.

### Check the dual-lens calibration

Run this manual check with a release build and a new directory under a
[reserved study](#experiment-storage). It uses the room generator and
the same Python scoring dependencies as the geometry checks.

~~~sh
python3 benchmarks/check_lenses.py bin/bsfm "$study/lenses"
~~~

The generated room has 81 known positions and a 35 mm separation between
the lenses. The test biases both principal points and the common focal
scale, then compares the fixed and refined cameras on identical frames.
It checks the recovered principal points, physical separation, scale,
pose and landmark support. A second pair of solves hides the entire
overlap and requires unchanged cameras, views and points. No reference
pose is passed to the solver. This fixture cannot verify the physical
dimensions of a real camera.

### Check equivalent tracking work

For a speed change, run [the same walk command](../docs/slam-handoff.md#repeat-the-measurement)
with the previous and candidate release builds. Use a fresh directory each time.
Keep the recording, decoder, backend, thread count, masks, IMU, revisit and
coverage options fixed. Alternate the order when repeating a short run.

~~~sh
"$BEFORE" spatial verify "$OLD/project"
"$AFTER" spatial verify "$NEW/project"
python3 benchmarks/check_tracking.py "$OLD" "$NEW"
~~~

The check also accepts two successful `--preview-only` runs. It compares each
exposure, including both lens clocks, support and active landmark counts,
candidate decisions, scale windows, return witnesses and rejected trials.
For saved projects it also compares the effective masks, detector keys, cameras,
pairs and landmark chunk digests. Worker grouping, receipt digests that depend
on grouping, timers, binary identities, raw scratch bounds and preview GPU job
counts may differ. Inspect those costs separately. Measure the whole process
tree and [include temporary files](../docs/slam-handoff.md#repeat-the-measurement).

To generate the short video used by the integration tests, choose a fresh
`$study` as in [experiment storage](#experiment-storage). The output directory
of each solve must also be new.

~~~sh
PYTHONPATH=benchmarks python3 - "$study" <<'PY'
from pathlib import Path
import sys
import room, room_video

root = Path(sys.argv[1])
room.generate(root/"frames", prefix=24, clock=True)
route = list(range(24)) + list(range(22, 12, -1))
room_video.make(root/"curved.insv", root/"frames", route)
PY
BLOOD_THREADS=8 "$AFTER" walk "$study/curved.insv" "$NEW" \
  --step 1 --threads 8 --backend cpu --decoder cpu --mask none --imu off \
  --loops --retries 0 --slam --keyframes --track-step 1
~~~

The original room poses stay with the scorer. Compare the same binary's
accelerated backend with CPU separately. A backend change intentionally fails
the matched-settings check.

### Compare raw camera tracks

Use a complete metric X5 walk with one continuous span and a Spirula v4
camera track from the same recording. Pass a dataset directory or ZIP with
`tracks/images.track` and `sparse/0`, or supply a bare track and optionally a
separate adjusted dataset.

~~~sh
python3 benchmarks/compare_tracking.py "$NEW" "$REFERENCE" --video "$VIDEO"
python3 benchmarks/compare_tracking.py "$NEW" "$TRACK" --video "$VIDEO" --adjusted "$REFERENCE"
~~~

The scorer checks raw shutter ticks and calibrated exposure centres against the
video. Without `--video` the selected clocks must differ by a constant offset.
At 60 Hz a track may only sample even display indices. Interpolated, bridged
and unsupported rows never count as measurements. The centre is the midpoint
of the two optical centres, with world-to-lens-zero rotation. A similarity
fitted on alternating common frames maps each trajectory to the reference.
The other frames measure disagreement. Report the scale factor, missing views
and split digest. `with_saved` scores the previews and saved cameras on one
intersection. Neither raw nor adjusted cameras establish ground truth.

To test a [change in SLAM keyframe selection](../docs/slam-handoff.md), verify both projects and run
`python3 benchmarks/compare_walks.py "$NEW_PROJECT" "$REFERENCE" --baseline-project "$OLD_PROJECT"`.
The reference is an independent reconstruction with numeric source frame names.
The comparison checks calibration and the shared lens records, image and mask identities and detector keys.
It reports how many positions occur in just one project. Both trajectories use the same alternating
fit and test split on the exact source frames common to all three models.

For [additions at fixed poses](../docs/phase-6b13.md#replay), verify both projects first.
Use `bsfm spatial verify PROJECT`. Then run `python3 benchmarks/revisit_score.py PREVIOUS_PROJECT CURRENT_PROJECT` to compare
detector ownership, predict the opposite visit from each side and withhold original
measurements on extended tracks. This requires identical inputs, detector keys and cameras.

Two optional native executables inspect saved results without Python. `bmap PROJECT`
writes the pair and support map as JSON, or as an offline page with `--html FILE`.
`bpack RUN [--masks DIR]` packs a run for viewing. No benchmark depends on them.

### Check a section repair

On macOS or Linux, choose a new output directory inside a reserved
experiment. The command generates a clocked room with 269 positions.
To repeat with the same images, add `--scene "$study/repair/render"`
and choose a different output directory.

~~~sh
python3 benchmarks/check_section_repair.py "$study/repair" --binary bin/bsfm --threads 8 --failures
~~~

The starting capture omits six paired exposures. The replay checks
`spatial solve --plan --cut 54` before and after a lens edit and insertion.
It verifies both endpoints, the section edits and local support against
the accepted tracks and checks the default weakest cut. The comparison
uses incremental and fresh results from the same edited parent and
covers camera values, pairs, landmark shard hashes,
timestamps, lens IDs and mask bindings. Cache lookup keys are optional
in a fresh result. The comparison checks the resulting feature digests.

`comparison.json` records elapsed time per command, peak process RSS,
sampled scratch bytes, the reuse decision and held-out agreement with
the renderer. Rendering and independent scoring are outside those timers.
Center RMS is a percentage of the path span after similarity alignment.
Local support counts three-view tracks with a measured step of at most
12 slots. `insertion_support` counts tracks with a step between an inserted
slot and an inherited slot on either side. A track that skips the entire
edit can support a cut without supporting the repair. `minimum` is the
lowest support on either side of an inserted slot and `weakest` identifies
that slot. `local_errors` scores the inserted cameras and six neighbors
on each side. All three groups are held out of the same similarity fit
to the renderer. The maximum center error must stay below 0.1% of path
span and the maximum rotation error below 0.1° in each group.

`--failures` uses separate copies for a wrong interval, a wrong interval
with genuine endpoints, a failed section join and a worker killed during
a landmark write. The join fixture replays both fitted section reports
with the second section's overlapping poses reversed. Both sections
register locally, but the shared interval must fail even after both retries.
Each case checks that the manifest stays unchanged, scratch is clean and
the prior revision still verifies. Another copy checks that masks on
an inserted camera appear in the plan before acceptance and that a
later edit retains the support checks.

## Run

Use Python 3.10+ on Linux or macOS with NumPy and Pillow. On Linux, install GNU
time at `/usr/bin/time` (`sudo apt-get install time` on Ubuntu). The walk comparisons and
`room.py` also need SciPy. Comparing either
external engine also needs SciPy and pycolmap to fit cameras and read the
exported models. Tested on macOS with Python 3.13, NumPy 2.3.3, Pillow 11.3,
SciPy 1.16.2, pycolmap and COLMAP 4.2.1, and Spirula 2026.11.12 and 2026.12.15.
The installed Spirula CLI needs a working GPU device. On macOS its Vulkan
runtime uses Metal through MoltenVK.

Start with a small contiguous sample. Supply a new destination for every run.

~~~sh
python3 benchmarks/rig.py --help
for name in quality match_compare revisit_score spirula_walk; do
  python3 "benchmarks/test_$name.py"
done
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/check-01 \
  --binary bin/bsfm --start 0 --count 16 --threads 8 --timeout 120
~~~

Compare all engines on the full walk. Use the exact executable paths for your
machine. Omit `--backend` for a Blood binary predating backend selection.

~~~sh
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/matched-01 \
  --engines blood colmap spirula --binary bin/bsfm --backend cpu \
  --colmap "$COLMAP" --spirula "$SPIRULA" --protocol matched --window 5 \
  --threads 8 --warmup 1 --repeat 3 --label "release, quiet machine"
~~~

Pass multiple `--binary PATH` or `--backend cpu --backend metal` options to run
each combination. The backend choices also include `auto` and `vulkan`. A named
GPU must report accelerated pairs and zero fallbacks. Automatic dispatch may
choose CPU. To include a CPU-only reference from before backend selection,
pass `--legacy-cpu bin/phase5` alongside `--binary bin/bsfm --backend cpu`.
The new build gets the explicit backend. The reference runs once per round
without that flag. Compare `blood-legacy` and `blood-cpu` in the summary.
The harness rejects a modern executable in the legacy slot. Additional Blood options use one token per `--extra-arg=TOKEN`.
Do not override the backend, window or feature cache this way.

The harness checks that Blood ran with the requested thread count. It also
compares an exact digest of ordered poses, points and lens observations
across repetitions and backends of each Blood binary, including warmups.
A mismatch fails the run and leaves both trial directories for inspection.
The optional Vulkan plugin is recorded separately from executable size.

Inputs use `layout: separate` with two calibrated Mei sensors, explicit
sensor-from-rig rotations and translations, and 3–256 ordered frames. Each
frame has a unique name and two native-size PNG filenames. Optional masks
must cover every image and be binary grayscale PNGs in `frames/masks/` with
black excluded and white allowed. The harness checks dimensions, hashes the
selected manifest and media bytes, and copies identical pixels into external
engine layouts. It never passes an evaluation archive to a solver.

## Freeze additional pose checks

Use the same dependencies as the COLMAP comparison. Build an archive once,
before tuning, from a full ordered capture. Keep the archive and its working
directory private. The original images, calibration and optional masks are
used for matching. No sparse reconstruction is involved in creating it.

~~~sh
python3 benchmarks/prepare_pairs.py runs/walk/rig.json runs/walk/frames runs/pairs \
  --colmap "$COLMAP" --threads 8
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/pose-check \
  --archive runs/pairs/bearings.npz --backend cpu --threads 8 --protocol recommended
~~~

The generator checks the same lens at offsets 7 and 12. For frames sampled
every eight positions it checks every lens combination at offsets of 24 or
more. It fits lens models independently and uses a private COLMAP database.
Keep only inliers within 450 pixels of each principal point at 1024 pixels
per side, scaled to the input resolution, with both unit rays' forward
components above 0.05. Each pair needs 40 surviving matches.

The benchmark checks the image bytes and calibration for the selected range.
Different masks may be compared against one frozen reference. Legacy archives
only check image names and sensor order. Look at `archive_binding` in the new
summaries. Inspect the remaining short and long pair counts after exclusions.
These visual correspondences favor textured regions, may share COLMAP's
feature biases, and give no independent measurement of physical scale.

## Inspect saved results

Create a standalone, interactive HTML report from one or more completed
summaries. Open it locally and choose a measurement. Every suite has its own
scale, inputs and pairing rules. Hover over a bar with a spread to see its
minimum and maximum. Times use seconds, process memory and file sizes use
MiB, and the pose comparison uses degrees.

~~~sh
python3 benchmarks/report.py --out runs/comparison.html \
  --suite "Walk · local pairs" runs/matched-01/summary.json \
  --suite "Known room" runs/room-comparison/summary.json
~~~

The report uses only the standard library. It embeds the titles you enter
and numeric aggregates. It omits media, paths, command lines, hashes and the
original run labels. Choose titles accordingly. Multiple Blood binaries use
their one-based order from the benchmark command. Keep the private JSON
summaries for detailed provenance and checking budgets.

For a portable record of the plotted medians and ranges, use the same
`--suite` arguments with an output name ending in `.json`. The snapshot
is sufficient to rebuild the chart on a machine without the original data.
The second command turns that snapshot into an offline report.
A snapshot omits the input identifiers and
trial records required by `compare.py`.

~~~sh
python3 benchmarks/report.py --out runs/comparison.json \
  --suite "Walk · local pairs" runs/matched-01/summary.json
python3 benchmarks/report.py --snapshot runs/comparison.json --out runs/recorded.html
~~~

## Check a change against a budget

Measure a baseline and a candidate in one invocation so that every solver
is scored on exactly the same pairs. Compare their median results with
`compare.py`. This example asks for a 5% speedup while preserving strict
tracks and keeping the long-gap p90 within 5% of the reference. These are
example allowances for an experiment. Choose costs and tolerances before
running a change.

~~~sh
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/ab-01 \
  --binary bin/reference --binary bin/bsfm --backend cpu --threads 8 \
  --archive runs/walk/bearings.npz --protocol recommended --repeat 3
python3 benchmarks/compare.py runs/ab-01/summary.json blood-1-cpu blood-2-cpu \
  --max wall_seconds=0.95x --min strict=1x --max long_p90_deg=1.05x --max masked=0
~~~

With no bounds the comparison prints all metric names and ratios in JSON.
A number without `x` is an absolute limit, e.g. `--max rss_mib=750` or
`--max center_rmse_mm=2`. Exit codes are 0 for success, 1 for missed
targets and 2 for invalid or incompatible input. Blood comparisons
also expose shared stage timings in milliseconds. For example, use
`--max match_ms=0.9x` to check a matcher speedup together with a
whole-run wall budget. The harness omits mapping and verification
timings when an older build combined those stages. A budget on an
unavailable stage fails. The report also offers compatible timings
under **Blood stages**.

`--candidate-summary`
accepts a separate summary only for the same host and settings, input
hashes and evaluation rows. Equal numbers of bearing pairs alone do not
make two pose scores comparable. A different pairing schedule may require
a joint run. Review the minimum and maximum timings and trial counts in
the original summary before attributing a small change to the code.

## Measure against known geometry

The generated six-meter room has two cameras, textured and low-contrast
surfaces, a closed path and known sensor poses. Use the same options for
external solvers as on a real capture. The render requires SciPy.

~~~sh
python3 benchmarks/room.py --generate runs/room
python3 benchmarks/room.py --truth runs/room-truth.npz
python3 benchmarks/rig.py runs/room/rig.json runs/room runs/room-comparison \
  --truth runs/room-truth.npz --backend cpu --window 5
~~~

For a separate check, add `--variant oblique` to **both** renderer commands
and choose fresh directories and reference filenames. This changes the path,
roll, pitch, texture seed, exposure and pixel noise. The original loop and
the oblique route normally have different image names so a mismatched truth file fails.
Both variants reproduce the pixels of the earlier `tools/evaluate/loop.py` fixture.

With `--clock`, both routes use X5 filenames. Keep the generated
`source-frames.json` with the images and pass `--clock` to both renderer
commands. Regenerate older clocked truth archives to include the recording
ID, which binds the route and full trajectory length. For direct scoring,
use `--clock --score RUN_JSON --source-frames DIR/source-frames.json`.
Omit `--source-frames` when the sidecar sits beside the report.

To check how the long-walk solver joins sections, render once and replay the
full loop and an open prefix. The prefix ends about 1.125 m from the start.
Both inputs cross the 256-position boundary. Use fresh output directories.

~~~sh
python3 benchmarks/room.py --variant oblique --positions 289 --generate runs/room-long
for n in 289 257; do
  python3 benchmarks/walk_replay.py runs/room-long "runs/room-$n" --limit "$n" --loops
  python3 benchmarks/room.py --variant oblique --positions 289 --prefix "$n" \
    --score "runs/room-$n/run.json"
done
~~~

The scorer fits one similarity to all rig centers. `closure_cm` is the
reconstructed endpoint separation. `endpoint_error_cm` measures the error in
the displacement vector against the rendered path, including its direction.
Check it alongside the position, rotation and surface errors. A small
endpoint separation alone would reward a false closure on the open route.

`--truth` takes a NumPy archive with ordered `images` (times × lenses),
world-to-sensor `rotations` (times × lenses × 3 × 3), and world `centers_m`
(times × lenses × 3). An optional `room_half_extent_m` vector describes an
axis-aligned box centered at the origin. The harness fits one rotation,
translation and uniform positive scale to all estimated sensor centers.
It uses that same transform for camera attitudes and every landmark. The
reported scale is meters per reconstruction unit. A good aligned result
alone does not validate the native scale.

`center_rmse_mm` measures the path of the mean sensor center per time.
`sensor_rmse_mm` also captures errors in the separation of the lenses.
`endpoint_error_mm` measures error in the displacement from start to end.
Surface distances are measured to the closest face, edge or corner. Compare
the median and 90th percentile together with the counts within 1 and 10 cm.
Use `surface2` for points seen at exactly two times, `surface3` and
`surface5` for at least three and five times respectively, and
`surface_strict` for the stricter 0.15° subset of the three-view points.
The last two groups can overlap. Measure both the count and distance
before deciding whether a filter earns its loss of coverage. A point on a
correct surface can score well even if it has the wrong texture association.

## Protocols

| Engine | `--protocol matched` (default) | `--protocol recommended` |
| --- | --- | --- |
| Blood | Local window, revisits off | Same window, manifest revisit policy (normally on) |
| COLMAP CPU | Explicit same-lens pairs | Sequential matcher defaults, including rig expansion and quadratic overlap |
| Spirula | Sequential overlap, no loop closure or extra rig pairs | Automatic pairing for the installed version or explicit sequential video pairing |

The window counts sampled rig frames. Both lenses use the same time order.
The matched protocol checks Blood's reported frame pairs, COLMAP's database
pairs and Spirula's reported sequential policy and pair count. Spirula does
not expose every attempted pair identity. Recommended runs compare practical
configurations with different search budgets. Use separate destinations and
keep the protocol labels with any published numbers.

For ordered video, also try `--protocol recommended --spirula-pairs sequential`.
This keeps Spirula's own overlap, loop closure and camera refinement settings.
With loop closure, Spirula can still score all potential image partners
before matching. Check its logged pairing and count. Include the pairing
policy with published timings.

Blood uses the native Mei geometry. The external adapters fit one
THIN_PRISM_FISHEYE camera per sensor on a forward angular grid. A separate
offset grid checks through 89.9° or the smaller calibrated limit. The harness
rejects fits above 0.5 px at p95 and records the measured errors. Agreement
behind that grid remains uncertain. COLMAP fixes the fitted intrinsics. Its
[rig poses](https://colmap.github.io/rigs.html) are fixed for matched runs
and refined for recommended runs. Use `--colmap-rig both` to run both choices
on the same schedule with separate databases. This matters when a scene's
scale is weakly constrained and the lens spacing is small.
Spirula starts with the measured relative rotation and zero offset, with axial
rig refinement and focal adjustment allowed. It uses high quality and a video
preset where available. Matched runs also disable final principal point and
extra parameter refinement. Feature extraction, mask sampling, bundle
adjustment, output files and accelerators still differ. Blood and COLMAP use
seed 3571. Spirula controls its own stochastic behavior.

## Read the result

Treat only a zero exit and a complete `summary.json` as a comparison. Its
`results[variant]` contains per-trial records and median, minimum and maximum
values across measured rounds. The manifest includes executable hashes,
settings, versions, fixture identifiers and checkout state. The workspace
toolchain pin describes the checkout. Record binary build flags and revision
with `--label` when comparing prebuilt binaries.

- Runs are serial. The first variant rotates each round. Warmups are validated
  and excluded from summaries. Each trial gets fresh solver outputs and
  feature state. OS file caches and GPU driver caches remain uncontrolled.
  Keep unrelated workloads idle and use multiple rounds for performance claims.
- `wall_seconds` sums wall time from launch through exit of each solver stage.
  `cpu_seconds` sums user and system time. `peak_rss_bytes` is the largest
  per-stage process RSS. macOS uses `wait4` directly. Linux launches each stage
  through GNU time so the scorer's resident pages at fork cannot inflate the
  solver peak. Wall and CPU times include the wrapper. Earlier Linux runs can
  overstate RSS, especially when comparing external engines. `compare.py`
  rejects summaries with different RSS methods. Measurements omit separate
  GPU allocations. `binary_bytes` measures only the executable.
  Shared libraries, application bundles, model weights and distribution sizes
  need separate accounting. Blood now reports verification and mapping
  separately. Phase 5 folded verification into `map_ms`.
- `tracks3` counts points observed at three or more distinct times. Two lenses
  at one time count once. Extra observations of the same point in a single
  lens image are counted in `extra_lens_observations` and never increase
  temporal support. `median3_deg` and `p95_3_deg` use all observations
  on those tracks, independently unprojected from measured pixels into the
  solved cameras. `grid3` counts occupied 32 × 32 pixel cells per lens image.
  `strict["0.15"]` and `strict["0.30"]` require 2–178° first-to-last parallax
  and every angular residual below or equal to that limit. `masked` counts
  observations falling on excluded pixels using floor coordinates. Strict
  `unmasked` counts tracks without any such hit. Pixels missing from the mask
  cannot be detected by this audit.
- Every lens image needs a registered pose, every rig time needs observations
  and both lenses must contribute across the sequence. A temporarily blank
  lens is counted in `unsupported_lens_images`. Partial models, a suspect
  Blood scale, invalid geometry and failed stages abort the comparison.
- Add `--archive FILE.npz` for fixed, independently matched bearings. `images`
  lists times × lenses in manifest order. `pairs` indexes that flattened table.
  `offsets` has one more entry than `pairs` and delimits each pair's rows in `left`
  and `right`, which hold unit rays in the respective sensor's coordinates.
  Match independently before tuning and freeze one archive for the full
  manifest in its original order. A sample uses only pairs inside the selected
  range. The scorer excludes all lens combinations of each frame pair in the
  union of measured runs' known training schedules. It reports median and
  p90 of per-pair median angular Sampson errors for 7–12 and 24+ frame gaps.
  See [the original sampling method](../docs/phase-4.6.md#reproduce).
  Automatic Spirula search hides some attempts, so those comparisons carry
  `pose_evidence: consistency_only_opaque_auto_pairs`. Do not call them
  held-out. Check the remaining pair counts and archive hashes before comparing
  separate invocations. Neither these residuals nor point counts establish
  absolute geometric accuracy or physical scale.

The default timeout is 1,800 seconds per reconstruction across all stages.
On interruption or timeout the harness kills its active solver process group
and preserves partial results for diagnosis. Read `failure.json`, the trial's
`commands.json` and per-stage logs. Fix the cause and use a new directory.
Keep **all** run artifacts private. They can contain copies of the images,
masks, local paths, camera poses and point clouds.

## BloodSplat check

Use Python with NumPy, SciPy and Pillow for this independent fixture. Build
`bsfm` and `bsplat` using the [workspace instructions](../README.md#build).
Choose `--metal` or `--vulkan` to compare a GPU against the CPU in the
same executable. Omit both to exercise CPU alone. For Vulkan,
[build and select the plugin](../docs/bloodsplat.md#vulkan-on-windows-and-linux)
first. With the five checksum-pinned
[Fountain images](../datasets/fountain-p11.json) in `datasets/local/images`,
append `--fountain` to include the public control. The harness reads
local images only and does not fetch them.

~~~sh
study=$(python3 benchmarks/experiments.py splat-room --reserve-gib 1 --create) || exit 1
python3 benchmarks/check_splat.py "$study/check" --metal
~~~

The [check](check_splat.py) creates a 24-position masked room, solves it
and trains on a fixed split. It compares exact validity maps, per-backend
model hashes with and without a resident target cache, replayed PNGs,
parameter updates and independently scored 8-bit images. Test both the
standard and `--detail` objectives. Require at least 1 dB pooled
improvement, agreement with the
floating-point report within 0.03 dB and CPU versus GPU within 0.02 dB.
The GPU check also exercises a dense tile with 2,053 equal-depth seeds
and refusal above the tile limit. The harness interrupts its own CPU job
after the first spilled target is read and verifies that no temporary
targets, final model or completion record remain. It also attempts a
changed unsampled image, a pending edit, a damaged PLY, an existing
destination and undersized budgets. It touches only the
fixture it creates. See [BloodSplat](../docs/bloodsplat.md) for the
camera and PLY conventions.

The optional Fountain check halves the images and intrinsics, solves a
single pinhole-equivalent Mei rig, and scores the fifth image after 32
steps at 120 × 80. It compares both PLY replays with the original renders,
then uses synthetic wide footprints at 648 × 432 to exercise the higher
reference ceiling. Both backends must accept 3,061,800 references and
refuse 4,374,000.

Append `--adaptive` to check the optional growth path. With `--fountain`
this also exercises a perspective fit. Start with 1,024 seeds and allow
1,150 Gaussians at 1,000 steps. Check each update against the pre-step
active count, require growth at steps 500, 600 and 700 and exact image
and mask replay. For these longer fits require at least 1 dB improvement
and CPU versus Metal within 0.25 dB. Check every shuffled epoch in the
room, the two PLY counts and the smaller-cap and budget refusals. A
separate synthetic 1,000,001-vertex PLY exercises the large reader on
each backend. A second model covers more than 2³² tile references
at 500 pixels. The backend must reject the view even if the low
32 bits would fit into a larger buffer. Both models use repeated
vertices and supply no evidence about image quality.

For performance measurements keep the same accepted revision, seed,
landmark count, image size and split. Use a fresh output directory per
trial. For the paired 256-position control the training flags are
`--size 256 --steps 256 --limit 129601 --holdout 8 --offset 4 --seed 3571 --backend metal`.
Time the whole process, including setup and both scored exports. On macOS
use `/usr/bin/time -l` to record peak RSS and physical footprint separately.
Record output bytes and `temporary_target_bytes` as well. Compare per-view
PSNR and SSIM from saved images using the same masks, with each lens and
the lowest decile inspected separately. For the standard 256-step control
require at least 16.70 dB mean PSNR and mean SSIM within 0.005 of 0.54817.
Repeat at 1,024 steps and at 512 pixels. Report the optional detail mode
separately because it changes initialization, loss and rates.

For the [adaptive house control](../docs/bloodsplat.md#adaptive-training),
keep the same 129,601 seeds and 448 training views. Use 15,000 steps at
1,024 pixels with detail mode on both runs. Add `--max-splats 1000000`
only for the adaptive run. Compare the same held-out views and report
the active count, first step at the cap, replacements after reaching it
and maximum per-image tile references. When comparing with a trainer
that masks different pixels, use the intersection for all methods and
report the common pixel count. Keep the native pooled metric separate.

## Translated-view geometry

Use a separate experiment and the same dependencies as the BloodSplat
check. The [geometry fixture](check_splat_geometry.py) uses no private
media.

~~~sh
study=$(python3 benchmarks/experiments.py translated-room --reserve-gib 1 --create) || exit 1
python3 benchmarks/check_splat_geometry.py "$study/check" --backend metal
~~~

To test the optional surface constraints, repeat the command in a fresh
output directory with `--surface`. This changes only the geometry arm.
Both modes use the same acceptance thresholds. The test checks the
reported policy, rejects surface training without geometry and rejects
training flags on replay.

For the clearance comparison use `--surface --clearance`. The long
test then fits four models with the same schedule. The detail,
nearest-range and surface controls precede the clearance fit. In
addition to the ordinary geometry checks, require lower translated
depth cost than the surface control. Allow at most 0.2 percentage
points more early opacity, 0.5 points more uncovered area or holes
and 0.25 dB less translated PSNR. Reconcile unique supported and
unsupported pixels with the valid count in the scheduled photographs.
Both groups remain in the training set.

Append `--compare-classic` to train the previous adaptive detail recipe
alongside each arm. The check requires identical initial PLYs, solution
and revision hashes, training order, photos, masks and valid pixel count.
Use `--fine` to inspect the six translated views at 384 px. The report
counts bright and dark islands with at least 0.042 luma contrast to a
two-pixel ring. It ignores an island near a same-sign reference peak
above 0.017 within three pixels in x and y. A clustered island has at
least two other unmatched islands within 20 pixels in each direction.
Rates are per million interior pixels after a six-pixel border exclusion.
Check these against detail in the reference, opacity and translated
error. A blurred image can have a low island count.

To check real capture lenses, train `--detail` twice at the source
resolution with the same project, options and seed. Add `--classic-detail`
to the first command. Keep the original prepared capture and both
output directories. Run the comparison manually with

```sh
python benchmarks/compare_splat_detail.py PREPARED CLASSIC REGULARIZED
```

The script checks the training schedules, initial models, photo hashes
and held-out masks. It scores the unfiltered final PNGs against the raw
photos in `PREPARED/frames` using `PREPARED/rig.json`. For fits using
`--training-images`, pass that higher-resolution preparation as `PREPARED`.
A second pass on
3×3 area averages catches larger, softer islands. Every sample in each
block must be valid. Its rates use the corresponding area in original
pixels. Inspect the per-view counts as well as the aggregate. Keep the
two scales separate since they can detect the same island. Edge agreement
gives partial credit for matching direction and strength within one
pixel. On straight rendered edges, compare fine contrast along the edge
with contrast across it. High values along an edge can indicate streaks
or a ragged contour. A drop in both values can also mean lost detail.
Check the edge sample count and agreement with the photo.

On smooth areas of the photo, `stroke_fraction` measures the fraction
of pixels with extra directional contrast. `diagonal_fraction` counts
only orientations within 10 degrees of either diagonal, using the same
denominator. Both are null if no smooth pixels qualify. The comparison
excludes dark or saturated values, a 22-pixel margin around invalid
samples and areas with local luma deviation at least 4.5 levels out of
255. It requires three times the strongest fine gradient energy in the
surrounding 5 × 5 reference patch. Motion or registration errors can
also increase these fractions. Inspect the reported slot and lens in
each run's `final` directory
and check displaced views as well. The held-out photos can still have
contributed to poses or sparse landmarks.

Use `--backend cpu` for CPU only. With `--backend metal` or
`--backend vulkan` the shorter fits also compare against CPU.
First, divide every camera translation,
lens baseline and landmark by 16. The mean absolute change in opacity
logits after eight training steps must be below 0.0001. This catches
using a squared depth sort key in place of lens distance.

Withhold all photos at positions 8 through 13 in the 24-position room
and verify that no training step or range sample uses that block. On a
copy, keep the solved poses, XYZ and seed colors. Replace those 12
photographs and change the measured
feature coordinates in just that block. Require identical training
history and final vertices despite a change in withheld error. This
tests the trainer after SfM initialization. Require exact mask and PNG
replay and backend agreement within 0.25 dB. Reject empty or wrapping intervals
and a fit without enough triangulated landmarks.

For the longer comparisons, solve the room once. Keep identical photographs,
seed selection, shuffle, masks and 3,500-step budget. Enable adaptive
detail training throughout, adding `--geometry` after the first run.
Fit one similarity from the solved camera centers to the known route.
Never align a model to the walls. Render the two PLYs independently
from six pinhole cameras at two positions away from the walk. All
six use a 96 × 96 image, a 76.8-pixel focal length and pixel centers
at half-integers. Include centers inside the pinhole frustum, project
their 3D covariances with a 0.3 pixel² low-pass variance and composite
out to three standard deviations in center-depth order against black.
Ray trace the actual room textures at nine subpixel
samples per pixel for the color reference.

For each pixel compare the forward depth of every contributing center
to the analytic wall intersection. Weight absolute errors by compositing
weight and clip each at one metre. Charge the remaining transmittance a
full metre. Require a 25% reduction in the mean cost, lower opacity
more than 15 cm in front of the walls and higher translated PSNR. Mean
uncovered fraction and the fraction of pixels below 80% opacity may
increase by at most one percentage point. These checks measure
single-surface room geometry. They make no assumption of a correct
reference depth for the real house.

### Fine translated views

Append `--fine` to the geometry check to score the same six cameras at
384 × 384 as well. The original 96 × 96 scores and acceptance tests still
apply. Training stays at 200 × 200. The new views use a 307.2-pixel focal
length, the same field of view and the same world-space model. The scorer
recomputes wall depth at each half-integer pixel center, traces nine fresh
color rays per pixel and projects the splats again. The 0.3 pixel² variance
stays fixed in output pixels as in BloodSplat, so it covers a smaller area
of the wall at 4×. Both scores use forward depth order and composite all layers.
BloodSplat orders by radial distance and stops below 0.0001 transmittance.

Inspect `baseline-fine.png`, `geometry-fine.png` and any other arm's
`*-fine.png` in the check directory at full size. Each row shows the
96-pixel render enlarged by nearest neighbor, the native 384-pixel render,
the fine wall reference, excess contrast at 10× gain and a map of opacity.
Red marks visible mass more than 15 cm in front of the wall, blue more than
15 cm behind it and green the uncovered fraction. Only the display clips
the colors. The fine scores include all 884,736 pixels, even empty rays.

At each size, the scorer reports the fraction of pixels touching a horizontal
or vertical edge whose absolute jump in any RGB channel exceeds the reference
jump at that edge by more than 0.1 on a unit scale. Count each pixel once. This
highlights dots and thin ridges while allowing sharp detail at the correct
location. A shifted texture can also trigger it, and a uniformly blurred
or empty render can score zero. Compare models at each resolution alongside
depth, gaps and PSNR. These diagnostics have no pass threshold.

To rescore an existing generated room without retraining, set `study` to
the original experiment above and choose a fresh output directory.

~~~sh
PYTHONPATH=benchmarks python3 - "$study/check" "$study/fine" <<'PY'
import json, sys
from pathlib import Path
from check_splat_geometry import alignment, score
root, output = map(Path, sys.argv[1:])
transform = alignment(json.loads((root/'room.json').read_bytes()))
output.mkdir()
for arm in ('baseline', 'geometry'):
    score(root/arm/'model.ply', transform, output/f'{arm}-fine.png')
PY
~~~

The [analytic controls](test_splat_geometry.py) run without training.

~~~sh
python3 -m unittest discover -s benchmarks -p test_splat_geometry.py
~~~

One control puts 98%-opaque white splats on a white wall, one per coarse
pixel, with a tangential standard deviation of 0.08 pixel. It exceeds
40 dB with no holes at 16 × 16, yet every pixel falls below 80% opacity
at 64 × 64 and 75% trigger the contrast diagnostic. Widening the sites to
0.8 pixel removes both the holes and excess jumps. A separate control
compares a true one-pixel stripe to a spurious stripe.

### Public perspective check

For the optional public perspective check, use the solved `pinhole`
project from the BloodSplat check with `--fountain --adaptive`. Set
`control` to that check's output directory. Compare the result with
`fountain-growth-metal` or repeat with `--backend cpu` in a fresh
destination and compare with `fountain-growth-cpu`.

~~~sh
bin/bsplat train "$control/pinhole" "$study/fountain-geometry" \
  --geometry --detail --backend metal --size 120 --limit 1024 \
  --max-splats 1150 --steps 1000 --seed 3571
~~~
