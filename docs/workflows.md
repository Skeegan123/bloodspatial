# BloodSpatial workflows

[Quick start](../README.md) · [Photos](#perspective-photos) · [X5 video](#longer-x5-walks) · [Panoramas](#calibrated-rigs-and-panoramas) · [Studio](#start-a-studio-project) · [Repair](#repair-a-gap-in-a-walk) · [Splats](#train-a-gaussian-splat)

Run commands from the repository root. Each output path must be new.
Use the example `runs/` paths for short trials. Keep projects you want to
retain in a separate directory outside the checkout.

## What you can do

| Tool | Workflow |
| --- | --- |
| **Blood SfM** · `bsfm` | Estimate camera poses and a colored sparse point cloud. Work directly with [calibrated photos](#perspective-photos), [panoramas](#calibrated-rigs-and-panoramas) or the two fisheye lenses of an [Insta360 X5](#insta360-x5). |
| **[Studio](../apps/studio/README.md)** · `studio` | Follow a 3D point back to its source photos, edit a mask and re-solve a weak section. Earlier revisions stay available. |
| **[BloodSplat](bloodsplat.md)** · `bsplat` | Fit a Gaussian scene to a solved rig, inspect held-out views and export a Gaussian PLY. [Adaptive training](bloodsplat.md#adaptive-training) can grow up to one million seeds into four million splats within the memory and tile budgets. |
| **[Offline viewer](../apps/pack/README.md)** · `bpack` | Turn a saved reconstruction into one interactive HTML file you can open without a server. |
| **[Match map](match-comparison.md)** · `bmap` | Inspect which images connect two parts of a walk and compare the evidence across revisions. |

[Visual SLAM](slam.md) selects keyframes, shares image measurements and suggests camera rotations for the final solve. Each section can also [start from checked camera positions](slam.md#check-which-camera-positions-were-reused). The mapper refines the route from image measurements. Check coverage before training a splat, especially after difficult turns.

## Build

Start with [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26) and a native compiler. On macOS, install the Xcode Command Line Tools. Linux builds need Clang 16 or later and LLD. On Ubuntu 24.04 x86-64 you can install the dependencies and the pinned compiler from the repository root.

```sh
sudo apt-get update
sudo apt-get install clang lld git curl
mkdir -p .blood
sh tools/ci/install-blood.sh .blood/toolchain
export PATH="$PWD/.blood/toolchain:$PATH"
```

The installer expects a new directory and keeps Blood beside its standard library. Build from the repository root on either platform. The first package fetch needs network access.

```sh
blood --version
blood pkg fetch
mkdir -p bin runs
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
```

The [workspace](../workspace.blood) pins the compiler and [package.lock](../package.lock) pins the dependencies. The CLI runs on the CPU with optional [Metal or Vulkan descriptor matching](../apps/cli/native/README.md). Default video decoding uses FFmpeg. [Smear](#native-x5-video) can decode dual HEVC in process. [Studio](../apps/studio/README.md) uses AppKit on macOS, GTK 3 on Linux and Win32 with GDI+ on Windows.

### Windows x86-64

The native `bsfm.exe` CLI supports calibrated still photos and prepared
rigs. The Windows smoke test covers a generated room, importing a project
and verifying its lock. For training and replay, see
[BloodSplat on Windows](bloodsplat.md#vulkan-on-windows-and-linux).
[Build Studio](../apps/studio/README.md#native-desktop-app) to inspect a solution or
a trained model. This Windows workflow starts with prepared images.

Install Git, Visual Studio 2022 Build Tools with **Desktop development with C++**
and a Windows SDK, and x64 LLVM with Clang and LLD on PATH (tested with
21.1.8). Open an **x64** Visual Studio developer shell and run PowerShell
from the repository root. Check that `$env:VSCMD_ARG_TGT_ARCH` is `x64`.
The developer shell supplies the SDK and runtime library paths in `LIB`.

Run the [download helper](../tools/ci/install-windows.ps1) once with a new
directory. It verifies the Blood 0.0.26 archive before unpacking it. Keep Blood beside its standard library.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File tools\ci\install-windows.ps1 .blood\windows
```

In each build shell, put the pinned compiler on PATH.

```powershell
$tools = (Resolve-Path .blood\windows).Path
$env:PATH = "$tools\blood\bin;$env:PATH"
$env:BLOOD_CC = (Get-Command clang.exe).Source
$env:BLOOD_TOOLCHAIN_AUTO = '0'
blood --version
blood pkg fetch
blood --frozen pkg fetch
blood check apps packages tools
New-Item -ItemType Directory -Force bin | Out-Null
blood --frozen build --release --opt 3 --lto full bsfm.main -o bin/bsfm.exe
if ($LASTEXITCODE -ne 0) { throw "Windows build exited with $LASTEXITCODE" }
.\bin\bsfm.exe --devices
```

The solver runs without Python.
For the public example, install Python 3 and use a fresh output directory.
Only the optional scoring step needs NumPy.

```powershell
python datasets/fetch.py
if ($LASTEXITCODE -ne 0) { throw "Dataset verification exited with $LASTEXITCODE" }
$env:BLOOD_THREADS = '8'
.\bin\bsfm.exe datasets/fountain-p11.json datasets/local/images "runs\Fountain CPU" --backend cpu
if ($LASTEXITCODE -ne 0) { throw "CPU reconstruction exited with $LASTEXITCODE" }
python tools/evaluate/score.py "runs\Fountain CPU\run.json"
```

Expect 5/5 cameras and about 13,425 points. The [optional Vulkan matcher](../apps/cli/native/README.md#vulkan)
has a startup cost that can outweigh faster matching on small inputs.

## Reproduce the five-photo run

The [EPFL fountain-P11 example](../datasets/README.md) downloads about 70 MB. You need Python 3 and curl for the downloader. The solver itself runs without Python. Use a fresh output directory for each run.

```sh
python3 datasets/fetch.py
BLOOD_THREADS=8 bin/bsfm datasets/fountain-p11.json datasets/local/images runs/fountain --backend cpu
```

The result includes a colored point cloud in `runs/fountain/cloud.ply` and camera poses and observations in `runs/fountain/run.json`. Our Apple silicon run registered **5/5 cameras** and recovered **13,425 points**, including 7,890 visible in at least three views.

### Explore the result

For an interactive view, build the [offline viewer](../apps/pack/README.md#build). This step needs Clang with the `wasm32` target and a `wasm-ld` linker.

```sh
sh tools/build_pack.sh
bin/bpack runs/fountain
```

Open `runs/fountain/studio.html` in a browser. Drag to orbit, Shift-drag to pan and scroll to zoom. Select a camera to see its photo. Toggle **Reprojection** to compare detections with projected points, or choose **3+ views** to hide two-view landmarks.

> **Capture privacy** — The HTML embeds photographs and observations. Feature masks do not redact the original images. Keep projects, reports and exports private unless you intend to share their contents.

For an independent comparison to the published camera poses, install NumPy and run `python3 tools/evaluate/score.py runs/fountain/run.json -o runs/fountain/scores.json`. The solver never reads the reference poses.

### Build the other tools

```sh
blood build --release --opt 3 --lto full bsplat.main -o bin/bsplat
blood build --release --opt 3 --lto full studio.main -o bin/studio  # macOS only
blood build --release --opt 3 --lto full bmap.main -o bin/bmap
```

Build only what you need. Keep `bsfm` and `bsplat` beside `studio` when moving the executables.
On Apple silicon, [build the Mac app](../apps/studio/README.md#open-studio-on-a-mac) to bundle all three.
The [earlier Python and web tools](phase-6n6.md#replay-the-reference) remain available for comparison.

## Train a Gaussian splat

Start from a solved **rig project** with its lens images available, such as the project created by the [X5 walk command](#longer-x5-walks). The five-photo example above produces a sparse run, which has a different format.

```sh
bin/bsplat train runs/new-walk/project runs/house-splat --detail --geometry
```

Inspect the held-out views in `initial/` and `final/` under the output directory. The trained model is `model.ply`. If you see haze in front of walls, try `--surface` in a new directory and compare the fine detail. See [training options and quality measurements](bloodsplat.md) for densification, memory limits and rendering.

## Share a project between the CLI and Studio

Keep durable projects in `$HOME/BloodSpatial/Projects` and [disposable benchmarks](../benchmarks/README.md#experiment-storage) in `$HOME/BloodSpatial/Experiments`. Choose private directories outside Git worktrees.

For prepared rigs with separate lens images, the [native project CLI](phase-6n1.md) keeps masks, source clocks when available, poses and tracks together. Build the solver above and the [Studio executable](../apps/studio/README.md) for your platform. Choose a new directory. Include `--run runs/walk/result` on import if you already solved the rig. Omit the solve step in that case.

~~~sh
scene="$HOME/BloodSpatial/Projects/scene"
bin/bsfm spatial init "$scene" runs/walk/rig.json runs/walk/frames
bin/bsfm spatial localize "$scene"
bin/bsfm spatial solve "$scene"
bin/bsfm spatial verify "$scene"
bin/bsfm spatial info "$scene" --frame 1
bin/studio "$scene"
~~~

By default an import references the prepared images at their original location. [Localize](project-storage.md) copies and verifies the images for every capture inside the project. Run it again after inserting frames. Keep any linked original INSV for video checks and long-walk solves.

The project CLI reads original INSV clocks in Blood without Python or `ffprobe`. The [native Mac viewer](phase-6n5.md) opens projects directly. Use `bpack` for a self-contained copy of a run and `bmap` to inspect match evidence across a project. Run `bin/bsfm spatial --help` for mask edits, frame insertion, verification and export.

### Longer X5 walks

The [native walk command](phase-6n4.md) solves overlapping sections, checks their shared measurements and saves one project. The 256-position limit applies to each individual solve. Choose [a video decoder](#native-x5-video) independently of the matcher. Return-visit search scores 128-component descriptors with [Blood SIMD](../packages/walk/src/track_descriptor.blood) on all platforms. On Apple silicon with macOS 15 or newer, `--backend auto` and `--backend metal` also use [Metal](../apps/cli/native/track.metal) to shortlist candidates for large searches. Blood rechecks close rankings and computes the final scores.

For an X5 video, build the release binary above and choose a fresh destination.
A new `bsfm walk VIDEO.insv NEW_DIR` uses the same starting settings as
**Studio → New walk**. Both process the full recording, select SLAM keyframes
on a 19-frame candidate grid, prepare 1,024 pixels per lens edge, use up to
eight workers and select the matching device automatically. Studio also
requests live previews. The decoder is VideoToolbox on macOS and CPU elsewhere.
Person masking prefers the built-in X5 model on macOS, then an installed
SAM Tiny or Base+ model. It stays off when none is available. To reproduce a
particular machine's choices, pass `--decoder`, `--mask` and `--backend`
explicitly. Use `--mask none` to disable masking.

Full video walks search for verified returns across the recording by default, independently of the local `--window`. Use `--no-loops` to skip the extra loop and track graph work for a faster solve. Existing commands with `--loops` still work. The search can [recognize a rotated view on the opposite lens](phase-6b6.md) and [refine the camera path using tracks shared across visits](phase-6b5.md). Inspect `measurements.json` for retries or omitted exposures. Use `--strict` to require every selected exposure.

~~~sh
bin/bsfm walk /path/to/video.insv runs/new-walk
bin/bsfm spatial verify runs/new-walk/project
bin/studio runs/new-walk/project
~~~

For more sparse points, pass `--density` to `bsfm walk` or to
`bsfm spatial solve PROJECT` on a prepared dual-lens walk. The pass runs
after the original solve meets its support checks. It reads the images and
masks again, tracks corners in adjacent views of the same lens and keeps
points confirmed from three or four rig positions. It leaves the solved
cameras and original landmarks in place. Extra points can increase solve
time, memory use and project size.

New walks start with density off. A prepared walk inherits its saved choice
unless you specify `--density` or `--no-density`. Preview, planning and
specialized short solves do not generate extra points. In the saved
`walk` report and video walk’s `measurements.json`, `density_added` counts appended points and `density_seconds`
covers image processing through recounting the extra tracks. Time the
whole command to include indexing the original points and saving the project.

Run `bin/bsfm walk VIDEO.insv OUT --slam --keyframes --preview-only --track-step 4 --step 19` for a [per-exposure X5 trajectory](slam.md). The tracker uses paired grayscale images at video rate, updates its 3D map every four frames or sooner and selects full-size images on a separate grid. Inspect `OUT/keyframes.json` for paired clocks, measured poses, support, lost frames, map changes and scale estimates. Omit `--preview-only` to prepare the retained exposures and guide full-resolution reconstruction. Plain `--slam` tracks the full prepared selection and reports extra verified pairs in `slam.json`.

If the walk passes through the same area again, add [`--revisits`](slam.md#check-a-return-on-an-x5-walk) to the preview command above to check for drift. This experimental preview correction requires explicit `--slam --keyframes --track-step 4`. Check `OUT/revisits.json` for the decision. For a comparison, keep the full solver's `--loops` setting the same in both runs. A long solve may also report [estimated metres per scene unit](slam.md#interpret-solved-distances) for distances between rig centers only.

To keep a walk, [localize and verify the project](project-storage.md) inside the output directory before moving it. Keep any separate comparison reports you need.

For the earlier [motion-based selection](phase-6b3.md) without SLAM, pass
`--no-slam`. To select every Nth source exposure, pass `--fixed-interval --step N`.
At 60 fps, `--step 30` starts with two positions per second. Either mode can
retry, add or omit positions. A `--limit N` run processes only the first N
source frames. Its registered count refers to the selected positions in that
prefix. Use `--backend cpu` to force CPU matching or `bin/bsfm --devices` to
check this build. See [matching and repeat runs](phase-6b12.md) for the measured costs and limits.

Use `bin/bsfm mask-all --models` to inspect local [masking models and setup](../tools/masking/README.md#native-sam-21). Use `--mask auto`, `--mask sam-tiny`, `--mask sam` or `--mask none` for a walk. `x5 prepare` takes `--mask-mode` and `mask-all` takes `--mode`. Both resolve `auto` before saving the recipe. Changing the model allows matching photos to be reused and regenerates the masks.

### Reuse prepared X5 frames

Studio and `bsfm walk` look for earlier walks directly inside the destination’s parent
when it contains a regular `.studio-building.json` with format `studio/building/1`.
A combined reconstruction in that building can also reuse standalone walks
and earlier numbered video components. Later single walks can reuse those same
components. Discovery skips the current reconstruction and separately marked
projects. It never follows directory links.
For a dedicated CLI folder without that marker, pass `--reuse-project` on each run.
Use `--no-reuse` to skip discovery, or `--reuse PREPARED` to require a specific
preparation. These options are mutually exclusive. Preview-only and speculative
overlap jobs skip discovery.

~~~sh
bin/bsfm walk video.insv building/first --fixed-interval --live --step 30 --reuse-project
bin/bsfm walk video.insv building/second --fixed-interval --live --step 15 --reuse-project
~~~

On a 60 fps recording the second grid includes every position from the first.
Both lenses must match the original recording, calibration, presentation clocks,
decode recipe, size and digests. An incomplete preparation is ignored. A damaged
pair can come from another pass or be decoded again. Changing mask settings
keeps matching photos and regenerates the affected masks. The PNG manifest
lists the exact sibling exposure IDs under `project_frames` and `project_masks`
when present. Reopening a saved version needs no sibling. **Keep prepared PNGs
immutable.** In-place edits to a hard link change every version sharing it.
Use the project or Studio for edits.

A numeric `--size` pins that exact lens edge. Use `--size full` for the recording's
lens edge up to 3840 px or `--size saver` to cap it at 768 px. Studio offers
maximum detail and Preview for these choices. Only requested sizes are prepared.
A different size comes directly from the original video on demand, without
resampling a previous solve or creating a separate size pyramid. Every saved
version keeps its own required pixels, including smaller sizes.

`bsfm reconstruct` stages combined photos as independent copy-on-write clones
on supported macOS and Linux volumes. It verifies each clone against the saved
photo hash and falls back to verified copies when cloning is unavailable.

When the source and destination report the same device, reuse requires hard links between them. Some mount boundaries can prevent this even on one device. For a different device, preparation writes verified copies and needs room for them on the destination. Check `reused_frames`, `shared_png_bytes` and `new_png_bytes` in `preparation.json`. A reused image copied across volumes counts toward new bytes.

~~~sh
bin/bsfm walk /path/to/video.insv runs/repeat --loops --backend metal --reuse runs/new-walk/prepared
~~~

On a fresh Mac run with VideoToolbox, X5 masks and over 256 selected positions, ordinary walks can [start solving complete sections during extraction](phase-6b9.md). Guided walks can [mask and match the color frames during tracking](slam.md#prepare-and-solve-in-parallel) or solve complete sections while later frames are masked. Check `prefetch` and `overlap` in `measurements.json`. The [performance notes](phase-6b7.md) cover cache compatibility and memory measurements. To control preparation and solving separately, use the visual workflow below.

For X5 person masks above 1024 pixels per lens, the CLI runs up to four
exposure pairs concurrently, limited by the worker pool and a 256 MiB
budget for the paired RGBX buffers. Vision, PNG decoding and the rest of
the pipeline use additional memory. The first pair of each batch runs
alone. Each worker uses the native prepared resolution.

For a fresh, sparse X5 solve, add [`--track-overlap 0.8`](slam.md#inspect-coverage-before-mapping) to `--slam --keyframes`. It checks which features persist across five exposures and fills weak stretches before mapping. On one 39,791-frame indoor walk it registered all 2,811 positions on the first attempt. Tracking and selection took 7m 06s. The rest of reconstruction and saving took 4m 24s. See the [full command, timing breakdown and accuracy checks](slam-handoff.md) for the hardware, extra frames and memory cost.

~~~sh
bin/bsfm x5 prepare /path/to/video.insv runs/prepared --every 19 --limit 2112
bin/bsfm spatial init runs/long runs/prepared/rig.json runs/prepared/frames
bin/bsfm spatial solve runs/long --threads 8 --all-sections
bin/bsfm spatial poses runs/long > runs/trajectory.json
~~~

After a mask edit, repeat `bin/bsfm spatial solve runs/new-walk/project --threads 8` with the original solver and matching settings. The command inherits the walk’s exposure grid and loop search, reuses eligible sections and recomputes the global fit. Add `--fresh` for a run without cached matches or sections. Use `bin/bsfm spatial export runs/new-walk/project runs/walk-export.json` to write a native rig report.

### Check a long repair before solving

For more than 256 positions, run `bin/bsfm spatial solve "$scene" --threads 8 --plan`.
The `connection` field shows the weakest local cut saved by the nearest
solved revision on this branch (`changes.prior`). It is null without a
saved minimum. Removing or reordering an accepted exposure, or changing
its clock or pixels on restoration, also leaves `connection` null and
prevents selecting a cut. To inspect another connection, add `--cut N`.
This reads the accepted tracks and counts
three-view tracks crossing the cut in steps of at most 12 slots.
Only planning accepts `--cut`.

In the [generated walk](../benchmarks/README.md#check-a-section-repair),
cut 54 separates slots 53 and 54 in the accepted walk. After inserting
six exposures, the same cut maps to slots 53 and 60. The boundary frames
stay at 848 and 960. The number of unselected indices drops from 111 to
105, and the suggested frame changes from 904 to 856.

On timed walks with strictly increasing source IDs, `connection.source_gap`
reports `left_frame` and `right_frame` as zero-based display indices in the
original recording. `unselected_count` and `unselected_ranges` cover only
indices strictly between them, excluding all current selections. Each range
includes both `first` and `last`. `candidate_frame` is the lower midpoint of
the first widest range, or null when the ranges are empty. These are gaps
in the selection. The plan does not check whether a decoder can read those
frames or whether they will match. Untimed or out-of-order walks omit
`source_gap`.

To try one candidate on X5 footage, close the project and set `trial` to
a fresh private directory outside it. [Copy the whole project](project-storage.md)
to `$trial/project`. Set `video` to the original INSV and `prepared` to the
preparation used for import or a later insertion on this branch. Match its
`--size`, `--decoder`, `--mask-mode` and `--mask-padding` settings. This example
uses the defaults.

~~~sh
denser="$trial/denser"
bin/bsfm x5 prepare "$video" "$denser" --fill-cut "$trial/project" 54 --reuse "$prepared"
~~~

`--fill-cut PROJECT N` reads the current revision and uses the same one-based
accepted cut as `--plan --cut N`. It keeps every current display index,
including earlier insertions, and adds the suggested frame by default. It
stops if there is no candidate. Supply exactly one matching native v2
preparation with `--reuse` and leave out other selection flags. Automatic
sibling discovery applies to walks only. Use the latest matching preparation
to reuse earlier insertions.

If the suggested frame is blurry, choose a sharper exposure from the current
plan's `connection.source_gap.unselected_ranges`. For example, if frame 901
is in one of those ranges, append `--source-index 901` to the prepare command
above. Use the zero-based display index in the original INSV. A slot in the
prepared walk can refer to a different exposure. This option works only with
`--fill-cut` and one `--reuse`. The command rejects either endpoint, any
already selected frame and any index outside that cut.

Preparation leaves the project unchanged. Check the reported revision, frame
and images. Only if you approve the insertion and the project is still at that
revision, run these commands on the copy.

~~~sh
bin/bsfm spatial insert "$trial/project" "$denser/rig.json" "$denser/frames" --video "$video" &&
  bin/bsfm spatial solve "$trial/project" --threads 8 --plan --cut 54
~~~

Review the new plan before running
`bin/bsfm spatial solve "$trial/project" --threads 8 --all-sections`
on the copy. Keep the denser preparation available. Insertion requires
every existing camera in order with the same pixels and clocks.

`connection.left_slot` and `right_slot` index the current capture.
The full `source_frames` array remains available on timed recordings.
`connection.sections` lists the sections spanning any part of that
interval. Each section's `edited_slots` lists insertions and mask changes
within it, including edits shared by overlapping sections.
`changes.changed_masks` identifies each affected lens, including masks on
inserted cameras and the white sibling mask created by a first brush.
Slots, sections and lenses start at zero. Add one to a slot for `mask --frame`.
Use the same solver options for preview and solve, and pin `--revision N`
in both if later edits exist.

The `guidance` field shows whether the prior rotations are `restored`,
`inactive` for this request or `absent` from the project.
Edits are relative to the nearest solved ancestor, or the initial import
if there is no earlier solution. `checked_insertions` includes earlier
repair slots on this branch, even after a mask edit or a short solve.
An omitted exposure counts as an insertion when restored. The solver
accepts automatic retries and older long solves as the starting capture.

For each section, `narrow` and, when applicable, `wide` show which requests
can reuse work. `cached` and `cached_failure` identify verified files from
earlier successful or failed requests. `new` means the inputs or settings
have changed or that request has never run. `missing` means a previous
file is absent or failed its digest check. `disabled` means the solve
will bypass the cache. The plan does no fitting. Retries, joins and the
global fit depend on the results of the local fits.

Guided walks store the original preview rotations once and reference them
from later revisions. A solve with `--imu off` retains any gyro-derived
guidance without using it. With the recording available, `--imu require`
can reactivate it. A preview larger than the 64 MiB project record limit
falls back to the earlier behavior on reopening.
An internal insertion keeps safe section boundaries in source coordinates.
If the new slots mix source times out of order, the solver disables the
rotation and IMU priors. A request for `--imu require` then fails.
Exposure names with extra leading zeros also disable the rotation prior.
New positions get no inherited pose, and the solver drops direct turns
across them. A fresh solve uses the same guidance and boundaries. Older
projects without saved rotations can still reuse matching sections. On
long repairs the solver requires at least 20 local three-view tracks
between an inserted interval and the earlier capture on each available
side. It checks that minimum on each available side of every inserted
camera too. See
[`insertion_support` in the repair replay](../benchmarks/README.md#check-a-section-repair).

To [inspect match support or plan fewer measurements](phase-6b2.md), save the failed solve with `--all-sections` or create an offline match map from an accepted project. A long dual-lens solve can opt into `--loops` to test a visually retrieved return. Keep a baseline to compare against, as repeated rooms can be ambiguous.

~~~sh
bin/bmap runs/long -o runs/matches.json --html runs/matches.html
~~~

## Start a Studio project

With both executables built and FFmpeg installed on a Mac, prepare the images in Blood and launch Studio.

~~~sh
bin/bsfm x5 prepare /path/to/video.insv runs/walk \
  --every 16 --limit 256 --decoder videotoolbox --mask-mode x5 --mask-padding 14
bin/studio runs/walk/rig.json runs/walk/frames runs/walk/studio
~~~

Studio opens after extraction. Choose **Run settings → Reconstruct all** to set the matching window and backend. The same panel sets the detector and CPU threads. Open **Log** for job progress and saved results. For an existing rig, skip extraction and open the same project directory on subsequent launches. Include `--run DIR` to show an external result alongside the project history.

~~~sh
bin/studio runs/walk/studio
~~~

**Progress** shows registration and support. **Quality** lists omitted exposures. Drag across the support plot to jump along the walk. Left or middle drag orbits, right or Shift-drag pans, and scrolling zooms toward the pointer. Double-click a point to center the orbit. Press **Z** for focus mode.

Use **Review** to inspect weak connections and compare a cut with an earlier solution. **Pick point** follows a landmark through its supporting photos. Choose **Strict · 3+** to filter by track quality and **Export** to save the filtered points as a PLY. **Set repair range** is available for supported legacy runs. Keep the project and capture files private. Close the window when finished. The [Studio guide](../apps/studio/README.md) covers selection, mask revisions, saved sections and offline exports.

## Insta360 X5

Use unstitched, bare-lens originals. The [native X5 workflow](phase-6n2.md) reads calibration, motion and presentation timestamps in Blood. Inspect before decoding. The default video path and 72 MP photo preparation need FFmpeg. Each pair of fisheyes shares a single rig pose.

~~~sh
bin/bsfm x5 inspect /path/to/video.insv --step 19 > selection.json
bin/bsfm x5 prepare /path/to/video.insv runs/video --every 10 --limit 8
bin/bsfm rig runs/video/rig.json runs/video/frames runs/video/result --window 3
~~~

Use `--step N` for motion-aware sampling, `--every N` for fixed stride, or `--indices FILE` for a JSON array of display indices. `--limit N` caps the number selected. Add `--extra FILE` to insert exposures and `--reuse DIR` to share verified images. Choose a new directory for every preparation. Native preparation can cover long walks. Each standalone rig solve takes 2–256 positions.

For photos, use `bin/bsfm x5 prepare /path/to/INSP-folder runs/photos --limit 8`. Pass the original directory to `bsfm rig` for 18 MP photos and `runs/photos/frames` for split 72 MP photos. Original X5 videos and synthetic INSP photos have been exercised. Camera-original stills and metric scale remain unverified.

### Native X5 video

Use the same `--decoder` on `x5 prepare` and `walk`. These examples use
[Smear](https://github.com/Skeegan123/smear/tree/3f8964508fa977c4184391e069b14016339aa63c)
in the CLI process and require neither FFmpeg nor ffprobe.

```sh
BLOOD_THREADS=8 bin/bsfm x5 prepare "$VIDEO" runs/native --decoder smear --every 16 --limit 8
BLOOD_THREADS=8 bin/bsfm walk "$VIDEO" runs/preview --decoder smear --threads 8 \
  --slam --keyframes --preview-only --step 4 --track-step 2 --limit 32 --mask none --imu off
```

- `smear` uses the Blood CPU decoder with up to three workers per lens.
  `smear-videotoolbox` requires macOS and hardware decoding on both tracks.
  It requests three compressed samples per track per batch and downloads
  selected surfaces for the same CPU conversion. Reference-only seeks
  can extend a batch. An unavailable
  decoder, inconsistent clock or damaged picture fails the request. Neither
  option launches a fallback program.
- For non-live `--preview-only` runs over 384 exposures,
  `smear-videotoolbox` can decode the next gray batch while tracking the
  previous validated batch. This requires at least four workers and
  enough scratch space for two paired gray batches plus the usual
  reserve. Other Smear previews decode and track serially.
- Use two equal square 8-bit 4:2:0 HEVC tracks in an original calibrated
  recording. Track numbers include intervening audio. The complete edited
  display times must agree with X5 and each other before any output.
  Decoding shares one read-only mapping per batch. Resident mapped pages,
  sample tables and decoder references contribute to memory use.
- Private decoder files use atomic writes without a per-frame disk sync.
  Collection checks paired clocks and complete images before moving them.
  Preparation hashes the images and publishes the validated directory by
  rename. This does not guarantee durability across power loss.
- Tracking uses bilinear gray previews and optional sampled RGB pairs. Sparse
  candidate grids can share this pass. Dense selections prepare the retained
  PNGs in a separate pass. Live updates arrive in batches. Preparation uses
  Lanczos scaling and opaque RGB PNGs. HEVC supplies range and matrix.
  Explicit MOV matrix tags take precedence. Unspecified defaults to BT.601.
  Native-size PNGs share chroma across each 2x2 block and use host-specific
  integer rounding. At 3840x3840, full-range BT.709 tracking uses a tenfold
  bilinear filter and includes both chroma planes in the gray conversion.
  The x86-64 path models FFmpeg 9.1 with left-sited chroma. The arm64 path
  models FFmpeg 9.0.2 with centered scaling. These conventions are fixed at
  runtime. Scaling uses separable fixed-point filters with edge
  replication. BT.709 gray enlargements convert to RGB before filtering.
  Odd RGB widths use a separate chroma sample per output pixel.
  Only left and centered chroma locations are supported. Mixed or
  vertically shifted locations fail with a request to use `--decoder cpu`.
  Other dimensions, FFmpeg versions and PNG compression may differ.
  Reuse requires matching conversion revision,
  decoder and host rounding. Masked track overlap requires FFmpeg VideoToolbox.
- For packed side-by-side video, other codecs, deeper samples or unsupported
  colour metadata, explicitly use `--decoder cpu` with FFmpeg. Default choices
  are unchanged. The mask and matcher options are independent.

On a Mac with a compatible FFmpeg build, add `--decoder videotoolbox` to accelerate 8-bit 4:2:0 INSV import. The [FFmpeg hardware decoder](https://ffmpeg.org/ffmpeg.html#Advanced-Video-options) keeps frames on the device until sampling. Only selected images pass through [hwdownload](https://ffmpeg.org/ffmpeg-filters.html#hwdownload). Use the default `--decoder cpu` for other formats or hosts. This choice is independent of the solver's `--backend`. The importer writes extraction, masking and total preparation times in seconds to `preparation.json`.

For a roughly 68-second, 60 fps walkthrough on macOS, try the following. The stride samples about 3.75 pairs per second.

```sh
bin/bsfm x5 prepare /path/to/video.insv runs/walkthrough --every 16 --limit 256 --mask-people
bin/bsfm rig runs/walkthrough/rig.json runs/walkthrough/frames runs/walkthrough/result --window 5
python3 tools/evaluate/rig.py runs/walkthrough/result/run.json
bin/bpack runs/walkthrough/result --masks runs/walkthrough/frames/masks
```

Use `--mask-people` for the original accurate Apple Vision pass, or `--mask-mode x5` to check the seams too. Review the **Mask** overlay for missed people or excluded scenery. **The original photos remain visible in Studio.** Masks exclude feature centers and provide no privacy redaction. Other platforms can supply [per-lens masks](phase-4.md#rig-inputs). `--high-detail` admits weaker corners at higher runtime and memory cost. Inspect **3+ views** and **Reprojection** before trusting the extra points.

The default rig detector searches for faint corners where both image scales left sparse coverage. This choice depends on each lens image and its mask. Selecting fewer exposures or splitting a walk keeps the same detector. High detail already searches for weak corners throughout the image. Set `"adaptive": false` in the rig manifest to disable the extra search. A prepared walk inherits the accepted detector unless you choose a new one with `--detector standard`, `--detector adaptive` or `--detector detail`.

Refined rigs start with a five-position matching window. Set `--window N` to choose a different local budget. After local mapping the solver checks for return visits outside the window and refines the camera poses using calibrated landmark observations. Pass `--local-only` or set `"revisits": false` in the rig manifest to disable return searches.

Solver commands accept `--backend auto|cpu|metal|vulkan`. Automatic selection checks Metal, then a [configured Vulkan plugin](../apps/cli/native/README.md), then CPU. Use `BLOOD_THREADS=1` with `--backend cpu` for a serial replay or `BLOOD_THREADS=8` to limit the pool to eight workers. `--raw-tracks` reproduces the old detector and unfiltered mapping output, skipping adaptive detection, revisit searches and final refinement. Its camera poses can differ from the default. You can combine it with `--high-detail`. Keep images and masks available and unchanged until refinement finishes.

## Calibrated rigs and panoramas

```sh
python3 datasets/walk.py
bin/bsfm rig datasets/local/walk/rig.json datasets/local/walk runs/walk --window 3
bin/bpack runs/walk
```

The [manifest](phase-4.md#rig-inputs) supports equirectangular, equidistant and unified omnidirectional (Mei) sensors. Studio shows angular residuals and each sensor’s observations in the selected photo. A scale warning means most measured ranges are shorter than the rig diameter. Check the frame interval and calibration before using that result.

### Check alignment between the two lenses

A full `walk --slam --keyframes` tests one lens correction automatically
when the entire walk fits in a single section with 32–256 positions and
two separate square Mei images at least 640 pixels wide per position.
Use `--factory-lenses` to skip the trial. A rejected fit keeps the factory
calibration. Re-solving the walk inherits its choice. Feature identities
and independent loop checks always use the original capture calibration.

For a standalone rig or a dedicated project calibration, request the same
check with `--refine-lenses` and normal patch refinement. Use a fresh
run directory or solve a new project revision.

~~~sh
bin/bsfm rig runs/walkthrough/rig.json runs/walkthrough/frames runs/checked --window 5 --refine-lenses
bin/bsfm spatial solve "$scene" --refine-lenses
~~~

The regular solve establishes the path and scene depths. The check then
searches both ways for the same texture in the simultaneous raw images,
respecting both masks. It samples at most 48 pairs of images and tests up
to 256 patches per pair. One quarter of the sampled times are set aside
for validation. The overlap constrains scene scale, two principal points
and shared magnification. Tracks across the image interior constrain
central magnification, first radial distortion and a common rotation of
the rig axes. Every point is refitted with the updated rays.

The two lenses keep their original relative rotation and physical spacing.
The path keeps its shape. Its translations and the scene share one scale
factor. Distances depend on the original spacing being accurate. A known
distance is still needed to verify physical scale. The visible rim of a
lens mask does not locate its optical principal point.

Check `stereo.accepted` in the run report. `before` and `after` are the
median held transfer errors in working lens pixels after the fit reaches
validation. `train` and `held` count usable correspondences out of
`attempted` probes. If the estimate lacks support, fails validation or
weakens the reconstruction beyond the quality limits, the report gives a
reason and retains the original solution. A successful correction belongs
to that solution alone. Use its cameras, measurements and points together
for viewing, export and training. The input calibration and existing
project revisions remain unchanged.

The check requires full registration, at least 96 fitting matches and 40
held matches from disjoint times, and improvement in multiple parts of
the recording. The corrected result must keep at least 99.5% of the
original points, tracks seen at three or more positions, and observations.
The same retention floor applies to tracks and observations in the
benchmark's strict 0.15° subset. Neither median nor 95th-percentile
angular error may rise by more than 0.002°. Each position must retain at
least 90% of its observations and support on every previously observed
lens. Local connections need at least 60
three-view tracks or their original count if it was lower.

This option does not run for sectioned walks, repair, swapped visits or
raw tracks. A single good seam cannot establish the quality of a whole
walk. Keep the fixed calibration for fixed-camera benchmark protocols.

### Match repeated views after lens refinement

Use both flags when a walk sees the same surfaces again from a different
part of the path. The second step tests whether moving the rig poses can
improve agreement across those visits. Both lenses move together. Their
calibration and physical separation stay fixed at the first step's result.

~~~sh
bin/bsfm rig runs/walkthrough/rig.json runs/walkthrough/frames runs/visits --window 5 --refine-lenses --refine-passes
bin/bsfm spatial solve "$scene" --refine-lenses --refine-passes
~~~

The additional step runs only if the lens correction succeeds. It searches
up to 24,576 patches at least eight positions apart. Each match must work in
both directions. It sets aside whole landmarks for a separate test, limits
the pose adjustment to eight iterations and constrains local motion more
tightly where few observations support the path. Two-view tracks constrain
changes in the angle between the measured rays and their common plane.

Check `passes.accepted` and `passes.reason` in the run report. The
`before` and `after` values are mean prediction errors on held matches,
normalized to a 1024-pixel lens width and capped at four pixels per
measurement. The validation points use only their original observations.
The new matches must improve the mean. The median and mean across lenses
may each increase by at most 0.01 pixels. A successful trial refits every
saved landmark and checks the quality limits above against both the
initial map and the lens-corrected map. It never publishes the additional
patches as measured features. If the trial fails, the lens-corrected map
is retained. The test measures agreement on the available images. Check
metric accuracy separately with known distances.

### Experimental multi-video reconstruction

Use [Multiple videos](align-walks.md) to build one project from overlapping
X5 recordings. Each new clip runs independently before registration. You
can reuse solved single walks, inspect [shared landmarks](compare-visits.md)
and retry a failed connection without repeating successful solves.

### Exclude sky from one reconstruction

For experimental sky masking on an outdoor X5 video, choose **Mask sky** in **Multiple videos** or run
`bsfm walk outside.insv outside --mask-sky`. For a combined visit,
[use `--outdoor` on just those recordings](align-walks.md). Install
[the semantic model and adapter](../tools/masking/README.md#sky-masks)
before launching Studio. The option runs PP-MobileSeg on selected lens images
after frame selection. It excludes sky during reconstruction, including section
solves, while retaining the original photographs and people masks for training.
The geometry files stay in the walk's `geometry-masks` folder. This option
requires a full video solve. Preview-only tracking and combining person
masking with explicit track-overlap checks are unsupported.

For a rig of 2–256 positions, keep person masks in the rig or project and supply a separate directory of sky masks. Use one opaque PNG per lens at the working lens dimensions (1- or 8-bit grayscale or 8-bit RGB). Name each file `<frame name>-<lens>.png` using the exact `frames[].name` from the rig and a zero-based lens number, for example `frame-00000016-0.png`. Frame names must be simple filenames. Paint sky black and everything else white. A feature center must have luminance at least 128 in every supplied mask.

~~~sh
bin/bsfm spatial solve "$scene" --geometry-masks runs/sky
bin/bsplat train "$scene" runs/exterior-splat
~~~

You can also use the same sky-only layer to [fit a separate panoramic background](bloodsplat.md#fit-a-distant-sky).

The solve records a digest of the sky mask names and contents as `geometry_masks_sha256` in its settings and rig report. Project masks stay unchanged, so splat training can still use the sky and exclude people. Keep the PNGs for replay and pass the option again for each solve, including with `--fresh`. Missing or invalid files and edits during a solve cause it to fail. The same option works on `bsfm rig` with or without `--cache`. Manually supplied mask folders remain unsupported for sectioned walks and `repair`.

## Repair a gap in a walk

Start with a single ordered rig manifest including the frames you want to restore. Choose the gap using **one-based, inclusive** frame numbers. This example withholds frames 175–182 of a 256-frame walk. Use a new working directory.

Use the original capture manifest. `split-rig` resamples visit keys for each shorter selection. It rejects internal walk manifests with gyro measurements, swapped visits or explicit pair offsets because repair cannot apply those settings to the new frame order.

```sh
w=runs/repair
images=runs/walk/frames
bin/bsfm split-rig runs/walk/rig.json "$w" --gap 175 182
bin/bsfm rig "$w/left.json" "$images" "$w/left" --window 5 --cache "$w/cache"
bin/bsfm rig "$w/right.json" "$images" "$w/right" --window 5 --cache "$w/cache"
bin/bsfm repair "$w/full.json" "$images" "$w/repaired" --left "$w/left" --right "$w/right" --cache "$w/cache"
bin/bpack "$w/repaired" --masks "$images/masks"
```

For a walk already sampled from a denser manifest, `--stride N` keeps every Nth frame outside the repair and includes **all** frames inside the gap. For example, `--stride 2 --gap 180 180` uses source positions 1, 3, …, 179 on the left and 181, 183, … on the right. It adds the skipped frame 180 between them. The tool prints the new position in `full.json` for Studio. Stride starts at the first frame of `--range` or at 1. The gap numbers always refer to the original manifest. Use the [sparse walk example](../benchmarks/replay.md#restore-a-skipped-frame) to compare the two selections.

If you already have two complete Phase 5 runs, call `repair` directly. The first and last frames of the manifest must match the saved sections in order, including image names, masks and calibration. Supply a separate output directory. The cache is optional and contains private image descriptors. Omit the `bpack --masks` option for unmasked inputs.

By default the local solve uses five old frames on each side of the gap and a five-frame matching window. Use `--overlap N` to change the boundary length or `--window N` to change the matching range. Keep the local solve within 64 frames and the full manifest within 256. For a weak connection, try more intermediate frames or a longer overlap in a new directory. A rejected join exits 3 without publishing a cloud or run report.

Studio marks inserted frames. Click a bar in the track chart to inspect the later frame, or jump to a boundary from the labels beneath it. Counts show tracks spanning each cut, including tracks with skipped frames. The repair summary separately reports the weakest cut for tracks seen in at least three frames. See [validation and limitations](phase-5.md) before relying on a join.

## Perspective photos

```text
bsfm CALIBRATION.json IMAGE_DIR NEW_RUN_DIR [--cache DIR] [--window N] [--backend auto|cpu|metal|vulkan]
```

Supply 2–64 upright, distortion-corrected photos from **one shared pinhole calibration**. Use lowercase `.png`, `.jpg` or `.jpeg` extensions. Images must have the same even dimensions, at least 64 pixels on each side. By default the solver tries every image pair. With `--window N`, match only frames up to N positions apart in filename order. A preliminary descriptor search guides local matching on images with enough overlap. Use small collections with similar orientation. It does not infer intrinsics from EXIF.

```json
{"calibration":{"width":3072,"height":2048,"fx":2759.48,"fy":2764.16,"cx":1520.69,"cy":1006.81}}
```

Use full-resolution pixel units, with the top-left pixel centered at (0.5, 0.5). The CLI halves each dimension and scales calibration accordingly. An optional full-resolution grayscale mask in `IMAGE_DIR/masks/` uses the same filename as its photo. Black excludes feature centers. The reference scorer requires one of the [pinned EPFL fixtures](../datasets/README.md). Skip it for your own scenes.

For repeated perspective runs, pass the same private `--cache DIR`. Unchanged images and masks can reuse features. Unchanged pairs can reuse matches and verification when calibration and settings agree. Poses and tracks are solved again. Keep the cache separate from output and treat it as capture data.

## Saved runs

Choose a fresh output directory on every run. Exit codes are 0 for complete registration, 3 for partial, failed or suspect-scale reconstruction with diagnostics, 2 for invalid configuration or an unavailable backend, and 1 for an I/O, codec or device failure. Studio can open partial results.

- `cloud.ply` contains the colored sparse points in arbitrary scene units.
- `run.json` contains camera poses, pair support, per-point observations, projections, errors and stage measurements. A registered pose maps world to camera (or rig) as `R X + t` with row-major R and axes right, down, forward. Rejected views have no pose.
- `view-N.jpg` contains the preview for zero-based view N. The report and Studio use working-resolution pixel coordinates.

## Licenses and data

BloodSpatial is available under the [MIT License](../LICENSE). External tools, [datasets](../datasets/README.md) and [optional model weights](../tools/masking/README.md) remain subject to their own terms.
