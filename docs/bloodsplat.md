# BloodSplat

Train a 3D Gaussian scene from a solved BloodSpatial rig project. BloodSplat
fits colored, oriented ellipsoids to the original lens photographs.
It reads one immutable revision, writes a separate directory and runs without
Python or an external trainer.

## Train, inspect and replay

Build with [Blood 0.0.26](../README.md#build). Choose a solved project with
available prepared photographs. A [localized project](project-storage.md)
also works after the originals move. Pick a fresh output directory with an
existing parent outside the project and the image directory.

~~~sh
blood build --release --opt 3 --lto full bsplat.main -o bin/bsplat
scene="$HOME/BloodSpatial/Projects/scene"
out="$HOME/BloodSpatial/Projects/scene-splat"
bin/bsplat train "$scene" "$out"
bin/bsplat render "$scene" "$out-replay" --model "$out/model.ply"
~~~

A bare `train PROJECT NEW_DIR` starts the same **Preview** fit as
[Studio](../apps/studio/README.md). Preview uses 15,000 steps and up to
1 million Gaussians with SH degree 2. **Balanced** uses 30,000 steps and
up to 3 million Gaussians. **Detail** uses 60,000 steps and up to 10 million.
Both use SH degree 3 for directional color. Use a new output directory for each fit.

~~~sh
bin/bsplat train "$scene" "$out-balanced" --preset balanced
bin/bsplat train "$scene" "$out-cpu" --preset preview --backend cpu --downscale 2
bin/bsplat train "$scene" "$out-manual" --preset manual
~~~

`--preset preview|balanced|detail` shares Studio's resolution, step count,
Gaussian limit, holdout split, working memory and checkpoint schedule. All
three presets use the full training lens resolution and prefer a compatible
GPU. Native refers to the prepared project images or the replacement lenses
supplied with `--training-images`. Use `--downscale 1|2|4|8` to divide the
long edge by that factor, rounded to the nearest pixel (ties up). For example,
`--downscale 2` turns a 1,024 px lens into a 512 px training target. For an
exact size, use `--size` alone. The minimum long edge is 16 px.
Explicit values such as `--steps` override the preset. A short recording keeps the last
registered position for evaluation if the usual split leaves too few
training positions. Two registered positions are enough for a fit without
surface constraints.

For compatibility, a training command with additional options and no
`--preset` keeps the low-level defaults in [Controls](#controls). Use
`--preset manual` to request those defaults explicitly. The `--detail`
flag on its own adjusts seed spacing and the loss. The full Detail recipe
uses `--preset detail`. Resume reads the saved recipe. Compare held-out
images from the same cameras when judging two runs.

For a fit that uses measured distances, start with `--detail --geometry`.
It keeps the established fit and reduced total training time on the
house benchmark. Try `--detail --geometry --surface` in a
separate directory if haze in front of walls or holes along the route
are a problem. Check fine detail and plain walls before choosing a model.
In the [house comparison](#house-comparison), the extra constraints
reduced foreground opacity but cost 0.21 dB on interleaved images.

If large patches obscure nearby views or multiple layers appear along
one ray, try `--detail --geometry --surface --clearance`. Keep a
surface-only control. Inspect thin edges, reflections and views from
a withheld stretch of the walk before selecting a fit. The extra
penalties favor one opaque surface and can suppress real depth variation.

If long streaks appear when you move sideways, try training with
`--limit-stretch`. Inspect real thin structures such as rails and wires
from several angles as well as the average image score.
If smooth areas contain many tiny dots, try
[`--min-child-px 0.8`](#stop-splitting-below-image-resolution)
with adaptive geometry training.

For a quick visual check, open `initial/4-0.png` and `final/4-0.png` from
the training directory. These show the same held-out camera before and after
training. Its other lens is `4-1.png`. Filenames use zero-based project slots
and lens indices. Black in a preview can mean either a rejected pixel or no
coverage. White in the corresponding `masks/` PNG marks the pixels scored.
Previews and models may contain private information.

The two snapshots are `initial.ply` and `model.ply`. Either works with
`render`, which puts the replay in `final/` and scores the same held-out
views. Use the same revision, size, split, cap and backend to reproduce a render.
Leave `--detail`, `--balance-exposure`, `--geometry`, `--surface`, `--clearance`, `--limit-stretch` and `--min-child-px`
off the render command.
For a free perspective view, [open a trained model in Studio](../apps/studio/README.md#inspect-a-gaussian-model)
with `bin/studio "$scene" --model "$out/model.ply"`. Use `--revision N` if the
project has advanced. Press **0** to return to the selected lens.

The trained PLY is published only after all final images are written and
scored. **Only a directory with a complete `run.json` is a finished run.**
A stopped run can leave partial images, a private staging file or even
`model.ply` if publication finished just before the interruption. Inspect
the directory and use a fresh output path for the next attempt.

### Fit a distant sky

For an exterior rig with separate Mei or equidistant lens images, use a
separate layer of [sky exclusions](workflows.md#exclude-sky-from-one-reconstruction).
Mark **only sky** in black. White means foreground. Exclude people and other
moving objects with ordinary project masks, which take precedence over sky.

~~~sh
bin/bsplat sky "$scene" runs/background --geometry-masks runs/sky --height 512
~~~

This writes a 1024 × 512 `sky.png` and a completion record, `sky.json`.
If the solve used geometry masks, their names and contents must match.
Pass the same `--revision`, `--holdout`, `--offset` and `--holdout-width`
as the foreground fit. The defaults reserve both lenses of position 4
and every eighth position after it. The command works independently of
Gaussian training. It leaves the project, training images and PLY unchanged.

Each texel averages the RGB observations of a distant direction in the
training images. A bilinear sample contributes only if every participating
pixel is opaque, marked as sky and kept by project masks. Camera rotation
matters, translation drops out. The 2:1 texture uses the original solution
frame, before leveling or georeferencing. The center looks along +Z, +X is
to the right, +Y is down and the seam is at −Z. Unseen directions are
transparent. Near trees, moving clouds and changing exposure can blur
the result.

The record includes image and solution hashes, a solid-angle weighted
`sphere_fraction`, and counts of marked held-out samples and those with
training coverage. `mse` scores the fitted colors before rounding against
the covered held-out observations on a 0–1 scale. It is null when no
observations overlap. A fit with no training sky fails. The default
`--height` is 256. Larger maps increase working memory quadratically.
Use `--memory-mib` to budget the map and one source decode.

### Pause, resume and refine a fit

You can also [train and continue a fit in Studio](../apps/studio/README.md#train-and-refine-a-model).
The Studio launcher passes `--from-digest` on resume to identify the exact
save selected in the viewer. This optional value is the final 32 bytes of
the checkpoint encoded as lowercase hexadecimal.

For a separate process that needs to track its own output, Studio passes
`--checkpoint-tag` with a fresh 64-character lowercase hex identifier.
The trainer writes `checkpoint.bspc.job` alongside the unchanged checkpoint
format. Its three lines contain the tag, the incoming digest and the previous
digest (initially empty). The receipt precedes the checkpoint rename so
both sides of an interrupted save can be identified. A normal exit uses the
incoming digest. Standalone inspection and resume need only the checkpoint.

Use `--checkpoint` to keep the final training state. For a longer job,
`--checkpoint-every N` also saves it every N steps. Each save replaces
`checkpoint.bspc` atomically, so an interruption leaves the last successful
save available. Automatic selection keeps checkpointed training on CPU.
For GPU checkpoints, explicitly request `--backend metal` or
`--backend vulkan` when starting the fit. Rebuild the Vulkan plugin
with this version to include the optional checkpoint extension. An older
plugin still works for ordinary training.

For example, pause partway through a planned 1,500-step fit, then finish it
in a new directory. The step numbers are absolute.

~~~sh
bin/bsplat train "$scene" "$out-preview" --detail --geometry \
  --limit 20000 --max-splats 50000 --steps 1500 --pause-after 650 --checkpoint-every 300
bin/bsplat resume "$scene" "$out-finished" --from "$out-preview/checkpoint.bspc"
~~~

The paused directory has no finished model or `run.json`. Use the same
project and build to resume. BloodSplat reopens the saved revision, checks
the source images and masks, verifies the checkpoint and restores the
optimizer, directional coefficients, density history and view sequence.
The output contains a new checkpoint. The previous directory stays intact.
You can change memory, cache and output budgets. A checkpoint resumes on
its original backend. GPU state includes the current model, optimizer
moments, per-Gaussian step counters and votes since the last split.
Use the same device, drivers and build for repeatable results. Changing
hardware or drivers can change floating-point results.
If the last training step finished but scoring or export was interrupted,
resume from that final checkpoint without changing either training budget.
BloodSplat repeats evaluation and export with no further optimizer updates.

New regularized detail fits store version 9 checkpoints. Version 7
introduced the center optimizer and image displacements. Version 8 added
local color correction and a smaller training footprint. Version 9 also
filters faint contributions and low-contrast noise in the training targets.
This build retains the saved training rule
when resuming an earlier fit. Start a new fit to use the new rule on
an existing reconstruction. Older builds reject newer checkpoints.
Rendering an exported PLY needs no optimizer state.

To refine a finished model, increase the total steps. You can also increase
the Gaussian budget. A budget allows growth at future density rounds and
does not guarantee that many Gaussians.

~~~sh
bin/bsplat resume "$scene" "$out-refined" --from "$out-finished/checkpoint.bspc" \
  --steps 6000 --max-splats 150000
~~~

Keeping the original budget continues the original schedule. Increasing
either budget starts a refinement stage. Completed steps retain their old
loss, learning rates and split decisions. If a regularized fit finished at
its Gaussian limit after at least 9,000 steps and only the step budget
increases, keep all slots. The learning rate multiplier starts at 0.10,
falls to 0.015 over the original number of steps and stays there on
further extensions. Increasing capacity or extending an interrupted
first stage allows growth on the new schedule. The original SH activation
interval still applies. The result can differ from a fit trained with
the larger budget from step one.
`run.json` records the restart step, each stage's loss and budgets, and
the full step history. The top-level loss describes the last stage.
Timings cover the current invocation.

Checkpoint files contain private scene data. CPU training uses 344 bytes
per Gaussian plus 64 for geometry and up to 588 for degree-three color.
GPU checkpoints use 192 bytes per Gaussian plus 116, 304 or 564 bytes
for directional color at degree 1, 2 or 3. Resume rebuilds the original surface
constraints. Both formats add 24 bytes for adaptive history and
16 while density votes are accumulating. Once registration starts,
allow 648 bytes per training photograph for the displacements. The
checkpoint stores them in training photograph order, before the final
checksum. Allow for the step log and for two copies during periodic
replacement. The preflight includes these bytes in `--output-mib`.
A PLY alone cannot resume training.

The [resume check](../benchmarks/check_splat_resume.py) terminates a
masked room run between saves, resumes through a split and compares the
model, held-out images, losses and density rounds to uninterrupted training.
It also exercises a new revision, damaged input and refinement. A degree
two fit checks exact resume with full filtering at 9,000 steps and again
during a 200-step extension. On GPU,
it repeats the check for degrees zero and three, including a transfer
whose last block contains one Gaussian.

~~~sh
python3 benchmarks/check_splat_resume.py "$out-resume-check"
python3 benchmarks/check_splat_resume.py "$out-gpu-resume-check" --backend vulkan
~~~

### Balance changes in camera exposure

Try `--balance-exposure` when a doorway, window or lighting transition
makes the same wall appear much brighter in some frames. Compare the
same translated views with a normal fit. Leave it off for a steady capture
or when the lighting change itself is important.

~~~sh
bin/bsplat train "$scene" "$out-balanced" --detail --balance-exposure
~~~

The trainer measures unmasked patches around landmarks shared by
training photographs. It fits a common brightness for each landmark
and a relative gain for each participating photograph, including each
lens of a pair. This works in the input RGB encoding. It assumes a
single brightness multiplier across each image and cannot undo clipped
highlights, local tone mapping or changes in white balance. Tracks need
two training rays with at least 1.5° of parallax and angular errors no
greater than 0.18°. Small camera movements may leave too few such
tracks for a correction. For long tracks, the trainer samples up to
16 observations, varying the positions by landmark.

The fit uses a robust loss on log brightness. The gain stays at one for
weak measurements and for groups with at most 2% RMS variation in log
gain. Other gains stay between approximately 0.67 and 1.49. The trainer
divides training RGB by the gain and clips to the display range. It
leaves the source, masks and held-out targets unchanged. With a GPU,
corrected targets use an expanded floating-point upload.

`run.json` records `training_gain` in the training photograph entries.
The calibration uses all eligible training photographs, even if a short
run stops before the end of its first epoch. Resuming uses the same
recipe. Held-out PSNR still compares with the original photographs and
can fall when their camera exposure differs from the balanced scene.
The [paired exposure check](../benchmarks/check_splat_exposure.py)
changes held-out brightness independently and resumes a partial epoch.

### View-dependent color with spherical harmonics

Use `--sh-degree 1` to learn smooth changes in color as the camera moves.
Try degrees 2 or 3 for finer angular variation when many views see the
same surface. Compare with a degree-zero fit using the same split, seed,
steps and backend. A better fit to training photographs can hide geometry
errors or extrapolate poorly to new angles.

~~~sh
bin/bsplat train "$scene" "$out-sh" --sh-degree 1 --steps 2400 --backend cpu
bin/bsplat render "$scene" "$out-sh-replay" --model "$out-sh/model.ply"
bin/bsplat export "$scene" "$out-sh-viewer" --model "$out-sh/model.ply"
~~~

Preview uses degree two so broad brightness changes across views can be
represented in color. At a million Gaussians this adds 96 MB to the PLY
compared with constant color. Use `--preset preview --sh-degree 0` to keep
the Preview schedule with constant color. Manual fits default to degree
zero. Balanced and Detail use degree three. The presets prefer the GPU.
For directional fits and replay, `--backend auto` uses the CPU and announces
this on stderr. Choose
`--backend metal` or `--backend vulkan` to keep the color and optimizer
state on the GPU. Rebuild the Vulkan plugin to use directional color.
An incompatible plugin fails before training. Render and export infer
the degree from the model. Pass `--sh-degree` only to
`train`. Both snapshots store the full set of coefficients, starting at
zero for all terms above DC.

* The direction is the unit vector from the individual lens center to
  the Gaussian center in world coordinates. The real orthonormal basis
  uses the 3DGS ordering, increasing degree and then order from −l to l.
  The first three directional terms are √(3/4π) times (−y, z, −x).
  Add their weighted sum and any higher bands to the DC color. Clamp
  negative channels to zero before compositing. Values above one remain
  in the floating-point loss and are clipped when writing previews.
* The derivative includes the change of direction as the center moves.
  The Adam step for directional coefficients is 0.0005 times the current
  rate under regularized detail and 0.003 otherwise. Coefficients stay
  within [−2, 2]. Each band has its own
  update clock per Gaussian. Both children of a split inherit the parent
  coefficients and start with fresh moments and clocks, including when
  reusing a weak slot.
* For degree L above zero, add one band every
  `min(1000, floor(steps / (2 L)))` completed steps. An interval of
  zero enables all bands immediately. For example, degree 3 at 2,400
  steps enables the bands at steps 401, 801 and 1,201. Check
  `sh_degree` and the one-based `sh_activation_steps` in the training
  report. Replay always evaluates the full stored degree.
* In a binary PLY the extra float32 fields run from `f_rest_0` through
  `f_rest_8`, `f_rest_23` or `f_rest_44` between the three DC fields
  and opacity. All red terms precede all green terms, then blue.
  BloodSplat accepts its own revision-bound snapshots with the exact
  property list and checksum. A viewer must support the exported degree
  to reproduce the directional color.

| Degree | PLY bytes per vertex | Extra training bytes per reachable slot | Extra replay bytes per allowed slot |
| --- | ---: | ---: | ---: |
| 0 | 68 | 0 | 0 |
| 1 | 104 | 124 | 72 |
| 2 | 164 | 320 | 192 |
| 3 | 248 | 588 | 360 |

These are the working budget allowances. Training reserves directional
values and Adam state up to the last possible split. GPU clocks store
the accumulated weights in float32, saving eight bytes per band relative
to the CPU trainer. The device keeps the coefficients and moments across
steps. Only the final model and requested checkpoints transfer them. Replay budgets for the PLY and decoded coefficients.
Allow for both snapshots when setting the training output budget.

### Check directional color

Build both CLIs and use the [independent scoring dependencies](../tools/ci/requirements.txt).
Run the [SH check](../benchmarks/check_splat_sh.py) in a new directory.
Omit `--room` for the short test. To include Fountain, add
`--fountain "$control/pinhole"` with `control` set to the output of the
[public fixture check](../benchmarks/README.md#bloodsplat-check) run with
`--fountain`.

~~~sh
study=$(python3 benchmarks/experiments.py splat-sh --reserve-gib 1 --create) || exit 1
python3 benchmarks/check_splat_sh.py "$study/check" --room
~~~

The short test imports one known Gaussian and 72 pinhole poses around it.
Each scene varies the three color channels with one Legendre polynomial
applied along the three world axes. Only 60 views enter the track and
optimizer. On Linux CPU at 2,400 steps, each fit exceeded the required
6 dB gain over degree zero on the 12 unseen views. SciPy evaluated the
saved coefficients independently at those directions. The peak color
error includes opacity and uses unit RGB.

| Signal and fitted degree | Degree-zero PSNR | Fitted PSNR | Peak RGB RMSE |
| --- | ---: | ---: | ---: |
| 1 | 41.54 dB | 72.60 dB | 0.00036 |
| 2 | 43.94 dB | 72.96 dB | 0.00061 |
| 3 | 44.62 dB | 72.01 dB | 0.00112 |

The black background makes the absolute PSNR high. These synthetic
signals test angular response and coefficient order. Changing only the
held-out colors and forcing the target cache to disk preserved the
degree-three training history and vertex bytes.

The optional controls use 1,024 seeds, a cap of 1,150, 700 steps, seed
3571 and `--detail --geometry --surface --clearance`. Both fits reached
1,076 splats and replayed their previews and masks byte for byte.
The masked room scored six lens images at 80 × 80. The five-photo
Fountain project scored one at 120 × 80.

| CPU fixture | Degree-zero PSNR | Degree-three PSNR |
| --- | ---: | ---: |
| Generated room | 32.6851 dB | 32.7701 dB |
| Fountain | 22.3277 dB | 22.5300 dB |

**The gain did not transfer to the six translated room views.** Using
the [independent pinhole renderer](../benchmarks/README.md#translated-view-geometry)
and evaluating each direction in project axes, PSNR fell from 19.6879
to 19.5004 dB. Depth cost rose from 0.1623 to 0.1643 m and holes from
12.91% to 13.75%. Early opacity fell from 14.12% to 13.74%. These are
single small fits. Check both appearance and coverage away from the route.

### Export a level copy for a viewer

The training and replay files use the solved project coordinates. If the
floor looks tilted in a viewer such as SuperSplat, export a separate copy
from the same solved revision. This takes no training and needs no GPU.

~~~sh
bin/bsplat export "$scene" "$out-viewer" --model "$out/model.ply"
~~~

Open `viewer.ply` with the viewer's default PLY import transform. Use
`--revision N` when the fit came from an earlier solution. The command
checks the source hash and revision binding, then uses the project's
[floor alignment](project-storage.md). It stops if no reliable alignment
is available. It accepts either snapshot and up to four million splats.
The default `--output-mib 512` covers the PLY and its completion record.

The floor origin maps to zero in the same units. In floor coordinates
the file stores `(X, -Z, Y)`. A half turn about Z on import brings the
floor normal to positive Y. The export rotates the centers and all
three Gaussian axes together. It rotates each spherical harmonic band
so the color along a world direction d is preserved along the exported
direction R d. A 26-point sphere quadrature integrates the products of
basis functions exactly through degree 3 before float32 rounding.
By default, DC color, opacity and scale bytes stay unchanged.
Use `model.ply` or `initial.ply` for project replay.
Leveling an existing model leaves its streaks in place. To constrain
their shape, retrain with [`--limit-stretch`](#limit-single-axis-stretch)
before exporting the viewer copy.

`viewer.json` records both file hashes and the revision. The row-major
3 by 4 matrix `viewer_from_world` maps a project point `[x, y, z, 1]`
to the PLY before the viewer's import transform. For a floor-aligned file with rotation R
and translation t, map a viewer-file point v back with `Rᵀ (v - t)`.
An interrupted directory without this record is incomplete.

### Place a model using known camera positions

If you know the WGS 84 positions of several **rig centers**, you can export
the Gaussian scene in local metres. The original project and model stay
unchanged. The position file replaces floor alignment for this export.

Both pose and anchor files can reveal a private site. Store them outside
the checkout. Choose a fresh directory and create `anchors.json` there
using the example below before running the export.

~~~sh
site="$HOME/BloodSpatial/Projects/scene-control"
mkdir -m 700 "$site"
bin/bsfm spatial poses "$scene" --revision 1 > "$site/poses.json"
bin/bsplat export "$scene" "$out-site" --revision 1 --model "$out/model.ply" --anchors "$site/anchors.json"
~~~

Use `revision_sha256` from the matching training `run.json` and the exact
registered `views[].name` values from `poses.json`. The sample below shows
the file structure. Replace its coordinates, names, digest and tolerance
with your own. Supply at least three well-separated controls forming a
triangle. For independent validation, mark extra observations as checks.

~~~json
{
  "version": 1,
  "revision_sha256": "replace-with-the-training-revision-digest",
  "origin": {"latitude_deg": 46.2, "longitude_deg": -121.456, "height_m": 49.3},
  "max_error_m": 0.2,
  "positions": [
    {"frame": "frame-00000000", "position": {"latitude_deg": 46.2, "longitude_deg": -121.456, "height_m": 51.2}},
    {"frame": "frame-00000025", "position": {"latitude_deg": 46.2, "longitude_deg": -121.4558, "height_m": 51.3}},
    {"frame": "frame-00000070", "position": {"latitude_deg": 46.2001, "longitude_deg": -121.456, "height_m": 51.1}},
    {"frame": "frame-00000100", "position": {"latitude_deg": 46.2001, "longitude_deg": -121.4558, "height_m": 51.1}, "check": true}
  ]
}
~~~

Use [WGS 84 ellipsoidal height](https://epsg.io/4979) in metres. Convert
relative or sea-level altitudes first. Match positions to the exposure
clock and account for the offset between the antenna and the rig center.
The command reads only supplied coordinates. It does not infer GPS from
video, EXIF or an external log.

The exporter fits one proper rotation, translation and positive scale
with equal weight for each control. Checks contribute only to validation.
Any control or check beyond `max_error_m` stops the export. Choose a nearby
origin so rounding PLY positions to 32-bit floats remains within tolerance.
The fit cannot correct local drift. Its errors describe agreement with the
supplied coordinates and cannot establish survey accuracy.

The PLY axes are east, down and north, in that order. For geographic
exports `viewer.json` has version 2. The `georeference` object records
the origin, input hash, scale, per-frame residuals and separate control
and check errors. Its row-major `enu_from_world` maps project points
`[x, y, z, 1]` to [local east, north and up](https://proj.org/en/stable/operations/conversions/topocentric.html).
Both 3 by 4 matrices include scale. For a matrix with linear part A
and offset t, the inverse maps v to `Aᵀ (v - t) / meters_per_unit²`.
The exporter also rescales Gaussian widths and rotates directional color.
Keep the sidecar with the PLY for alignment, and treat its location as
private when sharing.

### Align another visit to a building

Export a second visit into the same coordinates as the first visit's
ordinary level `viewer.ply`. Only the reference revision needs a reliable
floor. Keep the tie file private and choose a new output directory outside
both projects and their photographs. Use these two options together
without `--anchors`.

~~~sh
bin/bsplat export "$visit" "$aligned" --revision 2 --model "$out/model.ply" \
  --reference "$first" --ties "$site/ties.json"
~~~

For each visit, use `bsfm spatial poses PROJECT --revision N` to find
registered `views[].name` keys and zero-based sensor indices. Copy the
record digest at `history[N]` in that project's `project.json`.
`--revision` selects the source and `reference_revision` selects the first
visit, even if that project has newer edits.

This example shows one fitting feature. Add at least two more to form
a wide triangle, then add an independent feature with `"check": true`.
Choose permanent details across the site. Identical doorways can give
a convincing but incorrect match.

~~~json
{
  "version": 1,
  "source_revision_sha256": "replace-with-visit-record-digest",
  "reference_revision": 1,
  "reference_revision_sha256": "replace-with-first-record-digest",
  "max_error": 0.03,
  "ties": [
    {
      "name": "north window sill, left corner",
      "source": [{"frame":"hall-12","sensor":0,"x":821.5,"y":506.5},
                 {"frame":"hall-19","sensor":1,"x":309.5,"y":481.5}],
      "reference": [{"frame":"entry-2","sensor":1,"x":430.5,"y":561.5},
                    {"frame":"entry-8","sensor":1,"x":751.5,"y":522.5}]
    }
  ]
}
~~~

Use original, unrotated lens images. The first pixel center is
`(0.5, 0.5)`, x right and y down. Each feature needs 2–32 distinct
frame and sensor pairs **per visit**, including two rays between 2° and
178° apart. Each triangulated position must reproject within two pixels
of every click in its visit and within four pixels when mapped into the
other visit. Use unique names for 4–256 features (1 MiB file limit).
A pixel in a lens image may belong to only one feature, even when
clicks use different subpixel coordinates. Choose a positive
`max_error` in reference units and keep features
farther apart than that distance in both visits.

The fit uses one positive scale, rotation and translation. Checks have
no weight in the fit. Any feature exceeding `max_error` stops export.
Distances use the reference project's units, which may have unknown
physical scale. Version 3 of `viewer.json` records the scaled
`viewer_from_world` matrix and an `alignment` object with the reference
revision, file hash, `reference_from_world` matrix, scale, per-feature
errors and separate fitting and check RMS errors. `transfer_max_px` is
the largest reprojection error across visits in either direction.
The sidecar includes feature names. Check them for private site details
before sharing it.

### Filter fine splats for close views

Try this if small, opaque dots sparkle as you move closer to a wall.
Keep the unfiltered copy for comparison, especially around lettering and wires.

~~~sh
bin/bsplat export "$scene" "$out-filtered" --model "$out/model.ply" --filter-px 0.45
~~~

`--filter-px` is a Gaussian standard deviation in training pixels, from
0 (off) to 2. Positive values require the final model and its adjacent
`run.json` from training. The exporter checks the revision and model hashes,
then uses the distinct cameras in the training schedule. The filter record
includes their count, the report hash, the focal length and the chosen sigma.
Filtered PLYs also carry a `training_filter_sigma_px` comment.

This adapts the [3D sampling filter from Mip-Splatting](https://niujinshuchong.github.io/mip-splatting/)
for a static viewer copy. With nearest camera distance d, pixel sigma s
and maximum optical-axis focal length f at training resolution, the exporter
adds `(s d / f)²` to each principal variance. It reduces opacity by the
ratio of old to new area on the two widest axes. This approximation preserves
face-on coverage of thin surfaces. The pixel sigma is nominal at the optical
axis. Near fisheye seams, higher angular resolution can make the blur wider
in pixels. A nearby camera may face away or be occluded, leaving other details
undersmoothed. The filter leaves training and replay unchanged.

## Vulkan on Windows and Linux

Use the [Windows build shell](workflows.md#windows-x86-64) or the
[Linux build instructions](workflows.md#build). The optional plugin
needs a C++17 compiler and a Vulkan SDK with headers and `glslc` supporting
`VK_KHR_shader_maximal_reconvergence` and `GL_EXT_maximal_reconvergence`.
Python builds the plugin and embeds its shaders. Training and replay use
only the native binaries and the Vulkan driver.

With `VULKAN_SDK` set, run these commands from an x64 Visual Studio
developer shell with PowerShell. Use a fresh destination for each run.

~~~powershell
blood --frozen build --release --opt 3 --lto full bsplat.main -o bin/bsplat.exe
python tools/build_vulkan.py --splat
$env:BSPLAT_VULKAN_LIBRARY = (Resolve-Path bin/bsplat-vulkan.dll).Path
bin\bsplat.exe --devices
$scene = "$HOME\BloodSpatial\Projects\scene"
$out = "$HOME\BloodSpatial\Projects\scene-splat"
bin\bsplat.exe train $scene $out --backend vulkan --detail --geometry --surface
bin\bsplat.exe render $scene "$out-replay" --backend vulkan --model "$out\model.ply"
~~~

On Linux use `python3 tools/build_vulkan.py --splat` and
`export BSPLAT_VULKAN_LIBRARY="$PWD/bin/bsplat-vulkan.so"`. Set the
variable only to an absolute path to a trusted library. The matcher
and trainer have separate libraries. Enabling one leaves the other
unchanged. `bsplat --devices` reports the available training backend
without loading a project. Check that `preferred` is `vulkan` on this
configuration. The device probe initializes compute pipelines. It cannot
predict how large a scene will fit.

The adapter prefers a discrete GPU with Vulkan 1.3, full 32-lane compute
subgroups, subgroup size control and maximal reconvergence. It prints
the selected device on stderr. Verify `backend` in `run.json`. With
`--backend vulkan`, an absent or incompatible plugin fails the run
before the initial export. Automatic selection can fall back to CPU
during the probe. Once training starts, a device error fails the run.

Set `BSPLAT_VULKAN_PROFILE=1` for per-dispatch GPU timestamps on a
queue with timestamp support and the peak sum of requested buffer
sizes. Driver overhead, other applications and host allocations are
outside that sum. Measure process time separately for a comparison
that includes data preparation, transfers, synchronization and export.

Vulkan reports `tiles` and `late_tiles` separately for clearance runs
and for regularized detail without `--geometry`.
Multiply each mean by its dispatch count and add the totals to measure
both phases. The second kernel includes the ordered depth penalty and
runs only once the learning rate drops below one. For very small splats,
a single lane can supply the entire gradient for one tile. Empty
contributions need no gradient write.

## Adaptive training

Use `--limit` to choose how many landmarks seed the fit. Set
`--max-splats` above that count to let training add Gaussians where
photographs show persistent errors. The cap is an upper bound. A short
run or a scene with little supported error may finish below it.
Omitting the option keeps the original fixed-count fit.

For a long run on 1,024-pixel or larger lens images, use a fresh output
directory and pin the solved revision. Change `rev` to match your project.

~~~sh
rev=0
fit="$HOME/BloodSpatial/Projects/scene-adaptive"
bin/bsplat train "$scene" "$fit" --revision "$rev" --backend metal \
  --detail --steps 15000 --size 1024 --limit 129601 --max-splats 1000000 \
  --holdout 8 --offset 4 --seed 3571 --memory-mib 3072 --output-mib 1024
bin/bsplat render "$scene" "$fit-replay" --model "$fit/model.ply" \
  --revision "$rev" --backend metal --size 1024 --max-splats 1000000 \
  --holdout 8 --offset 4 --memory-mib 3072 --output-mib 1024
~~~

Pass the same cap on replay so the reader admits the trained model
and uses the same tile budget. Without a cap the reader accepts up to
the number of initial seeds selected by `--limit`. Growth leaves the
chosen PLY layout unchanged. It stores a scene for rendering, without
optimizer history.

New `--detail` fits with room for growth and at least one scheduled
density decision use regularized training. The report includes
`"regularized": true`. Add `--classic-detail` to the same training command
to repeat the earlier policy in a separate directory. Fixed counts, short
fits without a growth window and training without `--detail` retain their
previous behavior. Rebuild the GPU plugin with the CLI. A device must
acknowledge the new policy before accepting an update.

Center movement follows the current ellipsoid. Project the gradient onto
its principal axes and scale each component by `0.1 + 0.9 σᵢ / σmax`.
Use a common second moment for all three components, based on the
unscaled gradient and the angular radius at the observing lens. Scale
the step by the current largest radius and reduce it over the run.
This helps a splat move along a wall without moving as far through it.
Penalize a single axis carrying more than three quarters of the total
variance. This leaves broad, thin sheets alone. For splats without a
plane constraint, bound the longest to shortest axis ratio at six.
The optional `--limit-stretch` still limits the longest relative to
the **middle** axis. A weak RGB penalty near the ends of the display
range discourages isolated saturated contributors.

To discourage reliance on individual splats, omit a small deterministic
sample during early training. At most 4.5% of slots are omitted in
expectation. The mask depends on the schedule, slot and absolute step,
so a retry or a resumed step sees the same contributors. The last part of
training, evaluation and PLY replay use all visible splats.

Short previews have fewer visits per splat. Use
`h = clamp((9000 − planned steps) / 7500, 0, 1)²` to interpolate the
initial Adam rates between the long and short columns. The global
learning rate multiplier still applies.

| Parameter | Long (9,000 steps or more) | Short (up to 1,500 steps) |
| --- | ---: | ---: |
| Base color | 0.0016 | 0.012 |
| Opacity logit | 0.027 | 0.072 |
| Log scale | 0.020 | 0.044 |
| Rotation | 0.0035 | 0.014 |

The initial center rate is `0.000975 + 0.003 h³`. Reduce opacity pressure
by a factor of `(1 − h)²` and the omission probability by `(1 − h)⁴`.

Small disagreements between the projection and a training photograph
can turn a high-contrast edge into several offset copies. Starting at
step `max(880, 2 × training photos + 1)`, estimate residual image motion
separately for each training photograph. Use only valid pairs of pixels
within an 8 × 8 tile. Combine their luminance gradients and residuals
on a 9 × 9 grid. One update per visit pulls each node toward its
neighbors and the whole-image estimate. Displacement is bounded by
five pixels at a 1,024 × 1,024 target and scales with mean image size.

On later visits, bilinearly interpolate the displacement at the projected
center. Apply it in target pixels before binning. Keep the original
projection Jacobian for the footprint and derivatives. `run.json`
records `registration_start` and the final root mean square displacement
over all training grid nodes in `registration_rms_px`. There are no grids
for held-out views. The solution, scored cameras and PLY viewer retain
the original projection.

For long fits, estimate shared brightness error on the same valid
8 × 8 tiles. The correction ramps from zero at step 500 to full strength
at 1,800. A single gain derived from luminance discounts at most 85% of
the difference on well-covered rays. It leaves uncovered pixels and the
structural term alone. A second term pulls overlapping contributors
toward their composited color, most strongly in areas where the photo
is smooth. It changes the color gradient at fixed weights. Its full
strength falls from 3.0 to 0.135 as the tile's RMS contrast rises
from 0.015 to 0.055 on the unit intensity scale. Both effects
fade out on shorter schedules. Neither edits an input photograph or adds
a dependency to a PLY viewer.

A moving foreground can leave a large error over a surface that most
photographs already explain. From step 1,100 to 2,200, gradually reduce
the influence of this error. Compute the mean RGB residual of each
8 × 8 tile over at least eight valid pixels. Let `b` be the RMS of the
three mean residuals on the unit scale. For each pixel, multiply both
the color loss gradient and its positive split vote by

~~~
1 − 0.98 smoothstep(1100, 2200, step) smoothstep(0.58, 0.91, coverage)
    × b⁴ / (b⁴ + 0.09⁴)
~~~

Here coverage is the sum of the compositing weights along the ray.
Each smoothstep is a clamped cubic ramp. The trainer holds this weight
fixed during differentiation. Sparse coverage still gets the full
photometric update. Range, clearance and coverage penalties keep their
original weights. A sharp edge with opposite residuals on either side
can still drive a split.

Use appropriate masks when a person or another moving object is in
view. This rule estimates disagreement from the current render. It
doesn't identify objects. Reflections, changing displays and parts of
the scene visible in only a few photographs can lose detail or retain
an earlier appearance.

With no range measurements requested, regularized detail charges 0.12
for uncovered mass on valid pixels and applies the ordered depth spread
penalty from `--clearance` as the learning rate falls. This discourages
layers far apart on the same ray. It uses no additional depth targets.
With `--geometry`, the selected visibility policy sets these costs.

The following rules also apply to `--geometry`. Adding `--surface`
lets [visibility affect split and recycling decisions](#growth-with-geometry).

* The first decision follows step 500. Later decisions are 100 steps
  apart. Reserve the last quarter of the run, up to 2,500 steps, for
  fitting without further splits. The manual 256-step run has no
  density changes even with a larger cap.
* Each valid training pixel votes for the Gaussians that contributed
  to its color. Clip the squared RGB error at 0.27. Apply the above
  disagreement weight on regularized fits, then multiply by
  transmittance times alpha. For each view take the square root of
  this sum divided by the number of bounding-box tiles. This keeps a
  near-camera footprint from winning on size alone. Regularized detail
  counts close-ups even if they cover the entire frame. Other fits
  ignore projections over 128 tiles when scoring positive residuals.
* Suppress split votes below one square pixel in the product of the two
  filtered screen standard deviations. In the accepted footprint range,
  count a training visit if its peak compositing weight exceeds 0.0001.
  Divide the accumulated score by the square root of that count.
  Regularized detail samples parents without replacement, with weight
  proportional to the squared result. Other fits rank by the result.
  Require at least two such visits, peak weight of 0.05 (0.01 for other
  fits), opacity of 0.05, accumulated error score above 0.0001 and at
  least 300 steps of age. Use up to 5% more slots per round, rounded up
  and clamped to the cap.
* Reuse up to 2% of existing slots per round, including at the cap.
  Require two epochs of age, eight projections and a decaying peak
  weight below 0.05. Either opacity must also be below 0.04 or the
  decaying peak below 0.0125. Other fits use 0.005, 0.005 and 0.001,
  respectively. The peak has a one-epoch half-life. A
  replacement needs a qualifying split parent. Projections with no
  visible contribution count toward the eight, including occluded ones.
* Place the children symmetrically along the longest rotated axis.
  Multiply its standard deviation by `r` and offset each center by
  `√(1 − r²)` times the original standard deviation. This preserves
  variance on the split axis. For parent opacity α and optical depth
  fraction `f`, each child gets opacity `1 − (1 − α)^f`. Reset Adam
  only for the children. The wider transverse axes preserve coverage
  across the split. The inherited radius sets the scale bounds.

| Policy | Split axis r | Other widths | Optical depth f | Inherited radius |
|---|---:|---:|---:|---:|
| Regularized detail | 0.64 | 0.95 | 0.60 | 0.80 |
| Other adaptive fits | 0.70 | 0.85 | 0.76 | 0.70 |

The progress log reports the active count after each decision. In
`run.json`, `initial_active` and `active` count vertices in each snapshot.
`training[].active` counts the Gaussians used for that step. Each
`density` row gives the step, count before the decision, eligible parents,
weak slots, splits, recycled slots and resulting count. The increase
equals `split - recycled`. Only the training pool supplies these scores.

## Geometry constraints

Use `--geometry` to discourage foreground haze and limit drift away from
planes supported by neighboring landmarks. Add `--surface` to restrict
how hints cross edges, penalize visible layers behind a measured surface
and put more weight on coverage. Both modes work with fixed counts or
adaptive growth, with or without `--detail`. For a matched comparison
change only the destination and the extra flag. The renderer applies
no extra filtering.

Each seed starts in the solved coordinate system. A landmark supports
the fit if two reliable training observations have at least 1.5° of
parallax away from parallel or antiparallel. Compare the first reliable
observation with later ones. Reliability requires an angular residual
at most 0.18°. Ranges are radial distances from the individual lens in
scene units. The trainer keeps up to 16 measurements per supported
seed, sampled across the track in order. It requires at least three
supported landmarks.

* Fit a plane to up to 16 nearby supported points within six initial
  radii. Reject neighborhoods with fewer than seven points, line-like
  or volumetric covariance, or a plane more than one radius from the
  seed. A reliable plane sets the center and orientation. Thickness
  starts at 25% of the seed radius and cannot exceed half the current
  generation's reference radius. Adam can rotate within that plane.
  In units of the initial major radius, the normal displacement limit
  is the local RMS plane residual clamped to 0.12–0.45. Lateral
  displacement is bounded at 3.5 radii. Planar seeds use 30% of the
  usual center step.
* With no reliable plane, use the ordinary center, scale and rotation
  updates. This lets the optimizer fill regions with few features,
  such as plain walls and ceilings. Both groups receive the visibility
  and coverage terms. Each split carries the parent's support to both
  children, including when a child reuses a weak slot.

### Where range hints apply

Only training observations provide range hints. Convert the packed
measurement to local lens coordinates and scale it to the training
grid. Masked or invalid centers supply no hint. In both modes, masked
pixels contribute no training loss or registration terms. Registration
moves projected splats during training. The measured ranges stay at the
original observation pixels.

**With `--geometry` alone**, spread each measurement over a square of
radius `floor(size / 384)` pixels, clipped at the image boundary. At
1,024 pixels this covers up to 5 × 5 pixels. The shortest range wins
where squares overlap, even at another measurement's center. A square
can extend across a mask or a color edge.

**With `--geometry --surface`**, keep the nearest measurement at each
pixel. The maximum radius is `min(5, floor(size / 192))`. Below 192
pixels on the long edge, a measurement covers just its own pixel.
At 1,024 pixels it can cover up to 11 × 11 pixels. For a nonzero
radius the trainer requires a usable local projection derivative and
a fitted projection inside the grid within 1.5 pixels per axis of the
observation.

Each pixel in the rectangle between a measurement and a candidate
neighbor must be valid and within 0.08 of the center color per channel
on the unit scale. Where a pixel has another measured range, the
smaller range must be at least 90% of the larger. This prevents a hint
from crossing a mask or a color edge to reach a similar patch beyond
it. Discard the whole hint if the fitted projection falls outside the
connected region.

The radial bound shortens with distance from the measured pixel.
For each pixel step along an axis, subtract a fraction of the original
range equal to twice the local radians per pixel along that axis,
rounded up to the next multiple of 1/4,096. Use the shortest overlapping
bound. An accepted center keeps its measured range.

### Visibility loss

At a pixel with bound R, let r = z/R for a layer at radial lens
distance z. Multiply each penalty below by the layer's visible weight
(incoming transmittance times alpha). A fully hidden layer adds no cost.

Both modes charge `2 × clamp((0.95 − r) / 0.15, 0, 1)` for visible
opacity in front of the bound. Only `--surface` adds a penalty behind
it, `0.12 × clamp((r − 1.10) / 0.20, 0, 1)`. Without a bound, omit
both layer penalties.

Each valid training pixel also pays for the final transmittance left
after compositing. Multiply it by the corresponding weight below.

| Weight in `run.json` | `--geometry` | `--geometry --surface` |
| --- | ---: | ---: |
| No bound (`uncovered_weight`) | 0.12 | 0.24 |
| Bound present (`measured_uncovered_weight`) | 0.12 | 0.36 |

The extra 0.12 on measured pixels in surface mode keeps an empty ray
more costly than a visible layer behind the surface. The derivative
holds layer order and ranges fixed and accounts for attenuation of
all later layers and the remaining background.

### Stacked layers and depth spread

Add `--clearance` to `--geometry --surface` to penalize two kinds of artifacts.

* Several opaque layers can hide the measured surface and each other.
  For each visited layer, also charge `0.35 × alpha × max(0, p − 0.6)`,
  where p is the foreground penalty before applying visibility. A layer
  that the compositor never visits incurs no charge. The growth vote
  still uses the original foreground penalty.
* At each valid pixel, discourage opacity spread over distant depths.
  For ordered distances `z_i ≤ z_j`, charge each pair once using
  `λ × w_i × w_j × (1 − z_i / z_j)`. Here w is visible weight.
  The penalty vanishes at equal depths. The weight λ follows a cubic
  smoothstep from 0 to 0.40 as the learning-rate multiplier falls
  from 1 to 0.4. In detail mode this starts after two thirds of the
  steps. Accumulating visible mass, weighted range and reciprocal
  range takes linear time and constant space per pixel. Throughout
  training the remaining transmittance costs 0.48 on measured rays
  and 0.36 on other valid rays.

These terms hold the sorted distances fixed while differentiating
opacity and projected footprints. No extra measured rays enter the
optimizer and the scoring mask stays unchanged.

### Growth with geometry

With `--geometry` alone, growth uses the [image error](#adaptive-training)
of the selected training policy.
During adaptive training with `--surface`, visible opacity in front of
a measured surface can count against splitting a Gaussian. A pixel must lie
within two standard deviations of its center, have visible weight
at least 0.005 and incur a foreground penalty above 0.6 before
weighting. Subtract half the excess over 0.6 from the clipped RGB
error after any photometric downweighting and before multiplying by
the compositing weight. This adjustment affects growth decisions only.

For a negative sum S, the view contributes `−sqrt(|S| / tile_count)`
even for broad or unresolved footprints. Count scores below −0.005
in the ranking denominator alongside positive visits. A dispute
requires a window score below −0.01, a peak weight of at least 0.005
and more such negative views than one photograph could supply across
the epochs in that window.

Each dispute adds one to a decaying count. At 1.5 or above, the
Gaussian cannot split. If the count exceeds 2 after a dispute, the
trainer can replace the Gaussian once it has aged 400 steps and been
projected at least eight times. Both opacity and decaying peak weight
must be below 0.20. Ordinary stale slots have priority. The same growth
and recycling caps apply.

### Read the geometry diagnostics

For a geometry fit, `run.json` records `surface` and `geometry_policy`.
The established mode reports `nearest_v1` with `range_filter` set to
`nearest_square`. Adding `--surface` selects `surface_v1` and
`connected_rgb`. With `--clearance`, the policy becomes `clearance_v1`
and the same filter applies. The `range_radius` is the maximum reach in pixels.

| Field in `run.json` | Meaning |
| --- | --- |
| `supported_seeds` | Landmarks that passed the training parallax check. |
| `planar_seeds` | Locations with a usable local plane, including those supported by neighbors. |
| `measured_rays` | Selected training rays after initial projection checks, including unscheduled photographs. |
| `accepted_scheduled_rays` | Rays retained on scheduled photographs after the center mask check and any additional surface checks. |
| `range_samples_before_overlap` | Sum of accepted footprint sizes before merging overlaps. Repeated epochs do not multiply this count. |
| `valid_scheduled_pixels` | Valid training pixels in distinct scheduled photographs. |
| `supported_scheduled_pixels` | Valid scheduled pixels with a positive range bound after overlaps. |
| `unsupported_scheduled_pixels` | Remaining valid scheduled pixels. They still contribute to the fit. |
| `disputed_splat_windows` | Disputes across all growth windows. A slot can count more than once. |
| `disputed_recycled` | Slots replaced under the additional dispute rule. |

The last two totals appear when growth decisions occur. They and
`split_violation_weight` are zero without `--surface`. The corresponding
per-window counts are `density[].disputed` and `density[].disputed_recycled`.

The saved poses, colors and point cloud still originate from an SfM
solution using the full capture. The seed radius uses the mean distance
to all its observing lenses, including those held out. It also sets
the scale of the displacement bounds. The constraints can preserve
errors in that solution. They do not estimate new camera poses or
infer the contents of unseen spaces. A held-out score measures how the
model predicts photographs withheld from training on that fixed solve.

### Limit single-axis stretch

`--limit-stretch` works with each training loss and visibility policy.
After each contributing Adam update and any local plane constraint,
the longest standard deviation is capped at four times the middle
one. In log scale this is a ceiling of `median(s) + ln(4)` for each
component. The shorter two axes stay unchanged. A thin disk with
two broad axes keeps its area.

The optimizer can adjust neighboring splats as the fit progresses.
A thin surface seen edge-on can still draw a line, and a moving object
can leave inconsistent observations. Compare the same held-out block
and view the result from outside the camera path before selecting it.
Training records `max_major_to_middle` in `run.json` when enabled.

Rebuild the optional Vulkan plugin for this flag. An older plugin
rejects the policy at startup. Use `--backend vulkan` to require
GPU training or `--backend auto` to allow CPU fallback.

### Stop splitting below image resolution

For an adaptive fit, `--min-child-px` reserves new splats for regions
where the solved camera tracks can resolve a smaller radius. It follows
the sampling principle in [Mip-Splatting](https://niujinshuchong.github.io/mip-splatting/).
This control limits growth. The separate export filter smooths an existing fit.

~~~sh
bin/bsplat train "$scene" "$out-sampled" --detail --geometry --surface --clearance \
  --size 1024 --steps 30000 --max-splats 1000000 --memory-mib 8192 --output-mib 4096 \
  --limit-stretch --min-child-px 0.8
~~~

This example assumes 1,024-pixel lens images and a project that fits the
specified budgets. Reduce `--size` for smaller inputs. The threshold is
in target pixels. Halving the target resolution halves the nominal radius
in pixels, which can stop growth several generations earlier.

Training estimates the best sampling rate in pixels per scene unit for
each seed. It takes the largest singular value of the calibrated projection
derivative over in-frame track observations on the training side of the
split with angular error at most 0.18 degrees. This estimate uses the
solved tracks before photometric masking, including cameras a short
training schedule may skip. It ignores occlusion. The existing visibility
and error tests still decide which parents can split.

Multiply this rate by the seed's initial radius after spacing adjustment.
Each split multiplies that nominal radius by the split-axis ratio
(0.64 for regularized detail, otherwise 0.70) for both children,
including a child placed in a recycled slot. Splitting stops if the next
radius would fall below the requested threshold. Seeds without a usable
observation can still be optimized. Their split budget is zero.

This threshold limits the number of generations. A fitted axis can
shrink below the threshold or grow within the optimizer's separate
scale bounds. The final count
may stay below the cap. A high threshold can leave coarse surfaces or
lose real texture. If all eligible parents exhaust their budgets, growth
and recycling stop. Check corners and flat regions on a held-out stretch.

When enabled, `run.json` records `min_child_px` and the number of seeds
that started with no split budget in `sampling_blocked_seeds`. Each entry
of `sampling_blocked_per_window` counts otherwise eligible parents
blocked by the threshold in the corresponding `density` round. Compare
`weak` and `recycled` to see how many weak slots were actually replaced.

## Controls

The table describes manual training. A bare training command uses Preview.
The [Studio preset table](../apps/studio/README.md) lists the shared budgets.

| Option | Manual default | Meaning |
| --- | --- | --- |
| `--revision` | latest | Require an accepted solution on this exact revision. Pending edits stop the run. |
| `--size` | 256 | Output long edge in pixels, from 16 through the native long edge of the selected lens images. |
| `--steps` | 256 | One training photograph per step, from 1 to 100,000. |
| `--seed` | 3571 | Shuffle the training pool without replacement within each epoch. |
| `--holdout`, `--offset` | 8, 4 | Reserve all lenses at slots whose remainder is 4 modulo 8. |
| `--holdout-width` | 1 | Reserve this many consecutive positions starting at the offset. The block must fit within the period and leave a training position. |
| `--limit` | 150000 | Keep up to this many evenly spaced landmark ordinals. Accepts 1 through 33,554,431. |
| `--max-splats` | initial count | Upper bound for adaptive training and PLY replay. Accepts 1 through 33,554,431. Training requires room for all selected seeds. |
| `--sh-degree` | 0 | Train [view-dependent color](#view-dependent-color-with-spherical-harmonics) at degree 1, 2 or 3. Automatic selection uses CPU for these degrees. |
| `--detail` | off | Train with spacing-based radii, higher starting opacity and a robust RGB loss. Leave this off when replaying either model. |
| `--classic-detail` | off | With `train --detail`, use the previous optimizer and growth policy for comparisons. |
| `--balance-exposure` | off | Estimate relative brightness from shared training tracks before fitting. |
| `--geometry` | off | Train with local plane constraints and nearest-range squares. |
| `--surface` | off | Requires `train` with `--geometry`. Use color-connected hints, stronger coverage penalties and visibility checks during growth. |
| `--clearance` | off | Requires `train` with `--geometry --surface`. Penalize stacked foreground and depth spread. |
| `--limit-stretch` | off | Limit a single long axis during training. Keeps thin disks intact. |
| `--min-child-px` | 0 | Minimum nominal child radius in target pixels. Requires training with `--geometry`, room to split under `--max-splats` and at least 666 steps. |
| `--backend` | auto | Try Metal on macOS or a configured Vulkan plugin on Windows and Linux, then CPU. Explicit `metal` or `vulkan` requires a working device. |
| `--cache-mib` | 64 | Maximum retained target payload in RAM. Zero forces all targets into private temporary storage. |
| `--compact-cache` | off | Compress native-size RGB targets in memory when that saves space. Applies to training and replay. |
| `--memory-mib` | 2048 | Preflight ceiling for working buffers. By default, worst-case target storage must also fit this amount. |
| `--scratch-mib` | memory budget | Set a separate limit on temporary target files. This permits total target storage above `--memory-mib`. |
| `--output-mib` | 512 | Preflight allocation for PLYs, masks, logs and images. |

For a smaller capture, choose a split with at least one registered position on
each side, for example `--holdout 3 --offset 1`. To omit both lenses at
positions 8 through 13 in a 24-position capture, pass
`--holdout 24 --offset 8 --holdout-width 6` to training and replay.
The split controls training photographs and measured range hints.
SfM used all views to estimate cameras, geometry and initial landmark
colors. No held-out pixels or scores take part in the optimizer,
stopping rule or snapshot selection.

The estimates are admission checks. They do not reserve disk or cap total
process RSS. Every source photograph is hashed. Registered images and masks
are decoded in bounded batches, including views the shuffle never visits.
If a registered training image has a mask and no usable pixels, the
trainer leaves its exposure in `photographs` with `valid: 0` and skips it
in the shuffled order. Its paired lens keeps its own place. The report
counts skipped lenses in `empty_training_views`, separately from
`train_views` and `unregistered_views`. A short first epoch takes the
next usable images from the same shuffle. Training still requires at
least one usable view. An empty held-out image, an empty unmasked image,
a changed photograph or a damaged mask fails the run before export.
Before publishing a checkpoint, trained model or replay report, the trainer
rechecks the original photo and mask file stamps and the selected revision.
You can append newer revisions while a fit runs.

The trainer uses spare working memory to decode images and encode
previews in batches of up to twelve, subject to the worker count.
The two phases run separately. Their extra allocation in the estimate
is the larger of the two requirements. `run.json` gives the batch sizes
in `decode_batch` and `preview_batch`. Previews, errors and losses still
follow the recorded camera order.

On the CPU, training and replay split an image into rows of 8 × 8 tiles.
Each worker keeps the depth order within each pixel. The trainer combines
gradients in tile order and adds density votes in pixel order, so changing
the worker count preserves the fit. Set `BLOOD_THREADS=1` for a serial
comparison. Small views and views with a tile row too dense for the
temporary buffers also run serially. The per-view tile ceiling still applies.

Workers compute spacing and fit planes against a fixed set of landmark
centers. Once a batch of photos has decoded, workers reuse that memory
allowance to check depth support and trim unused packed storage. The
trainer assigns targets to memory or temporary storage in archive order.

Only scheduled targets and held-out targets are retained. For integral
boxes of at most 256 source pixels, each group of 32 output pixels uses
an 8-byte validity index. Each valid RGB triple takes 24, 30, 36 or 48
bits, enough to preserve the three sums exactly. Other sizes use 16 bytes
per output pixel for the weighted averages and validity.

At native size, `--compact-cache` stores the green byte and records
changes in the red and blue differences from green. It rebuilds the
pixel ranks from the mask and restores the original RGB bytes before
use. It leaves downsampled targets, unprofitable blocks and temporary
files in their usual format. The report adds `compressed_targets`, the
number of photos kept in this form. `cache_bytes` includes their encoded
payload. The working and storage checks still assume uncompressed data.
Try this option when targets would otherwise spill to disk. If all
targets already fit, decoding them again can cost time.

GPU training can prepare the next target and its range grid while training
on the current photograph. The cache budget counts retained targets.
The working-buffer estimate also allows for range samples and grids.
Excess targets go into a private file beside the output directory.
The file is unlinked before the first pixel is written. Its space is
released when the process exits, even on interruption. Reads verify each
block's length and SHA-256. Allow room for this scratch space in addition
to the export budget. A degree-zero PLY uses 68 bytes per Gaussian
plus its header. Reduce `--size` first if a long walk exceeds a budget.

Both count options share a 32-bit buffer limit. Memory, output space and
device buffer sizes can lower the practical maximum. Training budgets for
the splats reachable by the last split window. Each window can add at most
5% of the current count, rounded up. Recycled splats occupy existing slots.
Replay uses the PLY vertex count. In `run.json`, compare `planned_splats`
with the requested `max_splats`.

Each ellipse uses one reference per 8 × 8 tile it touches. The per-view
ceiling in `run.json` (`reference_limit`) is the smallest of the following
limits.

* The number of tiles in the image times `planned_splats`.
* The shared indexing limit of 89,478,485 references.
* The GPU buffer limit, when using a GPU.
* The remaining working budget at 64 bytes per reference.

Preflight requires space for the larger of a full image of tiles and
four references per planned splat, capped by the grid, indexing and device
limits. A view that exceeds its ceiling stops the run. Reduce `--size` or
the splat count, or raise `--memory-mib` if memory sets the ceiling.
Rebuild the optional Vulkan plugin before using models above one million
splats.

Vulkan grows edit buffers on demand. Before copying the final model
back to the host, it releases the optimizer state and allocates any
remaining staging space. Leave room for 64 bytes per active splat in
host-visible memory. If a later allocation fails, the run can stop
after training without publishing a finished model.

For disposable experiments, [reserve space](../benchmarks/README.md#experiment-storage)
before starting.

## What gets fitted

* Each seed starts at a saved scene point. Its default largest standard deviation is
  2.3% of mean observed lens distance. The other log scales start 0.08 and
  0.16 lower. Initial opacity is sigmoid(−1.25). Positions and scales stay
  in the solved scene's units.
* With `--detail`, the largest standard deviation becomes 75% of the RMS
  distance to the three nearest other active seeds, clamped to 18–125%
  of the original radius. Fewer than four seeds keep their radii. The
  log-scale offsets stay the same and initial opacity is sigmoid(−0.70).
* For a world point X, apply the saved world-to-rig transform, then the
  sensor-from-rig transform, including both translations. The supported
  separate sensors are equidistant and 13-coefficient Mei. Zero distortion
  and xi = 0 give a pinhole. A flat perspective report or an equirectangular
  image alone is outside this workflow.
* The center of pixel (x,y) maps to ((x+0.5)W/w, (y+0.5)H/h) in the
  original W × H sensor. The valid field comes from calibrated inverse
  projection, including rays behind the lens plane. RGB is the exact
  box average of the encoded source samples scaled to [0,1]. Any overlapping
  nonopaque source pixel or mask luminance below 128 invalidates the bin.
* New regularized fits soften low-contrast noise only while training.
  Blend each valid pixel up to 65% toward the average of its four axial
  neighbors. Skip borders and require all four neighbors to be valid.
  The blend falls smoothly to zero with opposite-neighbor contrast
  (0.030 to 0.105) and center-to-average difference (0.021 to 0.057).
  Use the largest absolute channel difference in each case. A smoothstep
  from 4,000 to 9,000 planned steps scales the blend. The per-step MSE
  and image registration use this training target. Evaluation and replay
  use the unfiltered target. The source photographs and cache stay intact.
* Project the three principal axes through the local camera Jacobian.
  The display covariance is JΣJᵀ + 0.3I in squared pixels. Clip at
  three standard deviations. Short regularized fits add variance
  `0.3 − 0.15 min(1, sₓ sᵧ + 0.5p)` on each axis. Here sₓ and sᵧ are
  target dimensions divided by sensor dimensions and p = h³ from the
  short preview schedule above. For new fits, blend this variance toward
  0.1 with the same 4,000 to 9,000 step ramp. This makes the model supply
  more of the footprint at all resolutions. The ramp brings the minimum
  sample alpha from zero to 1/255. Ignore smaller values in both raster
  passes, including gradient and split evidence. Scoring and replay keep
  the display covariance and do not apply this threshold.
  Composite front to back on black by radial distance
  with seed order breaking ties. Stop below 0.0001 transmittance.
* All backends differentiate color through the complete composited
  suffix. With Metal or Vulkan, the model and Adam moments stay
  on the GPU. At adaptive decisions Blood reads the per-slot statistics
  and opacity logits, gathers the chosen parents and writes back the
  changed slots. Each step uploads the camera and target, plus a range
  grid with `--geometry`. GPU kernels project, bin and sort by radial
  depth and seed ordinal, then render 8 × 8 tiles. If a buffer needs to
  grow within the reference ceiling, the adapter repeats the view
  before applying Adam. Both GPU backends sum each
  Gaussian's gradients in row-major tile order. Vulkan stores ten
  32-bit gradient components per reference, or 40 bytes. The preflight
  still allows for older 48-byte layouts. Training returns tile errors,
  counts and, while learning image motion, five 32-bit normal equation
  terms per tile. Scoring returns RGB.
  All backends update center, three log scales, rotation, opacity logit
  and RGB. Rotation uses a three-dimensional tangent increment and a
  normalized quaternion. The local projection Jacobian, ordering and
  visibility stay fixed within a derivative step and are recomputed
  at the next render.
* By default the optimizer differentiates half the summed squared RGB
  error per image. With `--detail` it sums the Charbonnier loss
  √(e² + 0.04²) over valid channels, where e is the channel error on
  the unit intensity scale. Adaptive detail runs add a structural term
  throughout training, including after growth stops. For each RGB channel
  of each 8 × 8 tile, add w N (1 − SSIM) / 2 for N valid pixels.
  The weight w is 0.29 for regularized fits and 0.2 for classic fits.
  Use population moments over valid pixels, constants 0.01² and 0.03²,
  and skip the structural term for tiles with fewer than eight valid
  pixels. In regularized fits the [disagreement weight](#adaptive-training)
  applies to the sum of the Charbonnier and structural derivatives.
  This local training loss is separate from independent scoring
  on held-out images. All modes report mean squared error per
  valid channel. Pooled PSNR is −10 log₁₀(MSE), capped at 160 dB.
  MSE uses unrounded floating-point renders. Comparing the saved 8-bit
  PNGs introduces rounding error.
* With zero-based step fraction t = step index / total steps, the default
  Adam rate multiplier is 1 − 0.75t. Detail mode holds full rate for
  two-thirds of training and then tapers toward 0.1.

`run.json` records the revision, capture, constraints and solution digests,
exposure IDs, image and mask hashes, valid counts, training sequence, losses,
update counts, backend, budgets, model hashes and per-view scores.
`cache_bytes` and `temporary_target_bytes` count retained and spilled
payloads at preparation. `timing` gives milliseconds per stage, including
device setup. Training steps record bounding-box tile references before
empty corners are culled. The binary little-endian PLY has 17 float32
values per vertex at degree zero.
After XYZ and zero normals come SH DC RGB, opacity logit, three natural log
standard deviations and a local-to-world unit quaternion in wxyz order.
DC is (RGB − 0.5) / 0.28209479177387814. The reader requires the emitted
layout and the two PLY comments binding revision and vertex checksum.

For the final GPU export, the trainer releases the optimizer buffers
and reads up to 4,096 vertices at a time. One pass computes the vertex
checksum for the header. A second writes a private PLY. The trainer
reloads those bytes in blocks, validates the complete file and scores
the decoded model. It rechecks file identity, length and digest before
publishing `model.ply` without replacing an existing file.

## Checks and limits

[Replay the masked-room check](../benchmarks/README.md#bloodsplat-check).
On 24 generated positions with two different masks, training used 32
of 42 available photographs at 100 × 100. The six held-out images improved
from 11.86 to 19.29 dB on CPU and Metal. Both exported 8,725 Gaussians.
With `--detail` the same split went from 14.92 to 24.72 dB. Repeating the
standard run with no resident cache reproduced each backend's model hash.
The CPU uses double precision for projection and optimization. Metal uses
float32. Rounding, tile boundaries and accumulated updates can differ
between backends and devices.

A second control used the five [Fountain images](../datasets/fountain-p11.json)
at half resolution, with intrinsics scaled by 0.5 in a single-sensor
zero-distortion Mei rig. The CPU solved five positions and seeded 13,065
Gaussians. With 32 steps at 120 × 80 the one held-out image improved from
14.32 to 18.64 dB on both backends. Detail mode improved from 12.98 to
18.15 dB, below the standard result. Each saved model replayed its own
previews byte for byte.

With `--adaptive` the fixture check also trains for 1,000 steps with
1,024 seeds and a cap of 1,150. Both backends reached the cap at step
700 and reproduced both sets of final images and masks exactly on
replay. Independent 8-bit room scores reached 31.92 dB on CPU and
31.93 dB on Metal. The single held-out Fountain view reached 23.53 and
23.50 dB respectively, from 10.90 dB. At the same 1,000 steps and
starting vertices, fixed-count detail scored 24.22 and 24.19 dB.
The first adaptive trial scored 24.56 and 24.61 dB. The revision that
improved the house below lost quality on this small perspective case.

## Matched fixed-count measurements

We used a Mac with an M4 Pro and 48 GiB of memory. The main X5 control
had 256 positions, 129,601 fixed Gaussians and 512,999 SfM observations.
The split kept both lenses together, leaving 448 training photographs
and 64 held-out images. See the [measurement protocol](../benchmarks/README.md#bloodsplat-check)
for the flags and quality thresholds.

Each BloodSplat run includes reading the solved project, checking and
preparing photographs, Metal setup, fitting, scoring and saving initial
and final snapshots. Capture import and SfM are outside the timer.
Evaluation matched held-out views by filename without alignment. Independent
scoring compared saved renders with exact box averages of the source images.
The table averages per-view PSNR and SSIM. The pooled floating-point PSNR
in `run.json` weights errors differently. Detail correlation compares the
luminance residual after subtracting a Gaussian blur with σ = 1 pixel.

BloodSplat used Blood 0.0.22, `--release --opt 3 --lto full`, Metal and
`BLOOD_THREADS=8`. Spirula Studio 2026.12.15 (`3b01378`) used Vulkan
`train 360-camera`. All rows used SH0 color, sampling seed 3571 and the
full starting point count as the cap. Spirula refinement began beyond
the training budget (`--refine-start-iter 1025` for 1,024 steps).
Its `--train-resolution-divisor` was 4, 2 or 1 for 256, 512 or 1,024 pixels,
respectively, with progressive resolution disabled and
`--mask-mode ignore --mask-boundary-offset 0`.

On the same control before these changes (`dca5749`), 256 steps at
256 × 256 took 12.75 s with 904 MiB peak RSS. At 1,024 steps the
corresponding run took 34.38 s and reached 940 MiB. These are individual
measurements of the earlier version.

### Release comparison

The table shows medians from 45 timed runs, three interleaved trials per
row. Each size is the square lens image edge in pixels. House uses the
256-position control above. Indoor uses 64 positions, 31,428 Gaussians,
112 training images and 16 held-out images. Seconds are process wall time.
Peak resident memory (RSS) and physical footprint are separate readings
from macOS `/usr/bin/time -l`, both in MiB. Physical footprint does not
measure total VRAM. Runs left OS caches intact. P10 is the tenth percentile of
per-image PSNR in dB. Higher is better for PSNR, SSIM and P10.

| Scene | Size | Steps | Trainer | Seconds | RSS | Footprint | PSNR (dB) | SSIM | P10 |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| House | 256 | 256 | BloodSplat | 2.66 | 251 | 355 | 16.785 | 0.5482 | 12.119 |
| House | 256 | 256 | BloodSplat detail | 2.69 | 248 | 352 | 18.225 | 0.6281 | 15.513 |
| House | 256 | 256 | Spirula direct | 4.86 | 478 | 615 | 16.027 | 0.6021 | 12.955 |
| House | 256 | 256 | Spirula direct, warm | 4.36 | 383 | 520 | 16.076 | 0.6034 | 13.111 |
| House | 256 | 256 | Spirula split, SH0 | 8.30 | 436 | 652 | 15.078 | 0.5643 | 11.488 |
| House | 256 | 1,024 | BloodSplat | 5.70 | 253 | 357 | 21.198 | 0.7080 | 19.014 |
| House | 256 | 1,024 | BloodSplat detail | 5.41 | 251 | 354 | 21.694 | 0.7466 | 18.829 |
| House | 256 | 1,024 | Spirula direct | 14.56 | 482 | 616 | 19.585 | 0.7398 | 16.833 |
| House | 256 | 1,024 | Spirula direct, warm | 14.11 | 403 | 536 | 19.586 | 0.7391 | 16.850 |
| House | 512 | 1,024 | BloodSplat | 7.48 | 254 | 382 | 20.874 | 0.7261 | 18.783 |
| House | 512 | 1,024 | BloodSplat detail | 6.56 | 257 | 398 | 21.422 | 0.7565 | 19.072 |
| House | 512 | 1,024 | Spirula direct | 14.17 | 532 | 688 | 19.236 | 0.7528 | 16.757 |
| Indoor | 256 | 256 | BloodSplat | 0.87 | 141 | 226 | 20.297 | 0.5728 | 18.662 |
| Indoor | 256 | 256 | BloodSplat detail | 0.92 | 142 | 221 | 20.930 | 0.6249 | 19.445 |
| Indoor | 256 | 256 | Spirula direct | 2.04 | 421 | 514 | 19.465 | 0.6170 | 18.070 |

Spirula direct used native fisheyes with `--warp-to-pinhole 0`. Warm
runs reused previously prepared JPEGs. Split used perspective views with
degree-zero spherical harmonics. The two tools shared poses and starting
point positions and colors. The calibration check gave a 95th-percentile
difference of 0.139 pixels. In the short House run the direct fisheye
masks included extra pixels around the common calibrated field. All scores
used the common valid pixels without color alignment. The private
photographs are excluded from the repository.

The standard trainer used less time and memory than Spirula direct in
these tests, with lower SSIM. Detail mode improved mean PSNR and SSIM
over both on these two captures. Fine structure remains a tradeoff.
Correlation of high-frequency image content on House was lower than
Spirula direct at all three settings (0.321 vs 0.330, 0.494 vs 0.519,
and 0.362 vs 0.376, respectively). At 256 pixels and 1,024 steps, P10
fell by 0.185 dB from standard to detail. Together with the Fountain
result, this is why detail remains optional.

The 64 MiB target cache used 0, 37.2 and 279.4 MiB of temporary storage
on the three House workloads in table order. Within each setting all
three BloodSplat runs reproduced their PLYs and PNGs byte for byte.
Swapping the held-out photos changed evaluation scores and left the
trained model unchanged on CPU and Metal. Independent checks covered
64 held-out replays and 12 failure cases.

The SHA-256 digests identify the exact executables tested.

| Executable | SHA-256 |
| --- | --- |
| BloodSplat | `bb0219f73b87410fc7ff3141c052510590344ad57ede2373cddeb3443d2dd1e9` |
| Spirula | `53d92b20b832c3dc872a3ac70142df6929603dee04e93941e4297583085fbb12` |

### Native lens resolution

A separate six-run series used the same House revision and executables
at 1,024 × 1,024 for 1,024 steps. BloodSplat used `--detail --output-mib 1024`.
Each row gives the median of three interleaved runs, with memory in MiB.
All six runs included all 64 held-out images and all 43,570,171 pixels
in the common calibrated mask.

| Trainer | Seconds | RSS | Footprint | PSNR (dB) | SSIM | P10 (dB) | Rim PSNR (dB) | Detail correlation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BloodSplat detail | 17.00 | 317 | 527 | 21.155 | 0.7717 | 19.039 | 20.529 | 0.2158 |
| Spirula direct | 27.25 | 635 | 831 | 18.999 | 0.7653 | 16.726 | 18.548 | 0.2217 |

BloodSplat used 1,062 MiB of temporary target storage and reproduced
the same model three times. In the second Spirula trial, the training
log and checkpoint reported 129,601 active Gaussians. The exported PLY
header and its 68-byte vertex records both gave 129,600. The other five
exports contained 129,601 vertices. We retained the discrepant trial
and scored every render.

## Adaptive house results

On the same 256-position X5 house revision we used the [long-run
settings](#adaptive-training) with 448 training photographs and 64
held-out images. Both lenses of a position stayed together. Every
BloodSplat run started from the same 129,601 landmarks. The comparison
uses the intersection of the native masks and the saved Spirula
evaluation masks, 43,294,916 pixels across all 64 views. All values
below are averages over views except P10, the tenth percentile of PSNR.
The holdout is photometric only. SfM saw the whole capture.

| 15,000 steps at 1,024 pixels | Mean PSNR (dB) | SSIM | Detail correlation | P10 (dB) |
| --- | ---: | ---: | ---: | ---: |
| BloodSplat detail, fixed count | 23.618 | 0.8113 | 0.3692 | 20.382 |
| First adaptive trial | 23.818 | 0.8036 | 0.3903 | 20.121 |
| BloodSplat adaptive detail | 23.932 | 0.8372 | 0.4641 | 20.211 |
| Earlier Spirula, split faces and SH3 | 22.658 | 0.8324 | 0.3817 | 19.227 |

The first adaptive trial introduced grain on smooth surfaces. The
revision added the masked structural term, excluded unresolved
projections from split votes and changed the child widths and opacity.
Both adaptive runs reached one million at step 4,600. These changes
were tested together, so the measurements do not isolate their
individual effects. We used the first result to guide development.
The second result is a repeat on the same capture, with no held-out
pixels or scores in the fitting loop.

Against fixed count, the revised fit improved SSIM in 63 of 64 views
and PSNR in 46, but P10 fell by 0.17 dB. Reflective or moving screens
and walls with little support still show artifacts. Against the
earlier Spirula fit it improved SSIM in 37 views and PSNR in 51.
Spirula used the same starting cloud but split the lens images into
faces and allowed view-dependent color. Its 15,000 steps saw different
image samples. This is a single-capture comparison.

On the M4 Pro, the revised Metal run took 247.35 s end to end including
239.96 s of training. Peak RSS was 923.3 MiB, physical footprint
1,470.8 MiB and temporary target storage 1,062.1 MiB. The busiest training
image needed 4,915,923 tile references. The earlier Spirula run took
1,033.39 s with 2,442.9 MiB RSS and 3,157.6 MiB physical footprint.
These are individual timings.

Across 121 decisions the trainer split 873,193 parents, reusing 2,794
slots and adding 870,399. The final 2,500 steps left the count and
membership unchanged. The 68,000,597-byte PLY contained one million
distinct centers. Reloading it with `--cache-mib 0` took 4.44 s and
reproduced all 64 masks and 64 final previews byte for byte.

## Translated room views

The measurements here and in the contiguous house holdout below were
recorded in `2fae122`. They use the established geometry policy without
the optional surface constraints.

The [geometry check](../benchmarks/README.md#translated-view-geometry)
scores camera translations using known walls and textures. Both Metal
fits used the same 8,725 seeds, 42 training photos, six withheld
photos, adaptive detail settings, 200 × 200 targets and 3,500 steps.
Both finished at 25,544 splats under a 26,000 cap. Of 8,464 landmarks
with reliable training parallax, the trainer collected 53,015 measured
rays. It fitted planes at 7,647 seed locations.

| Measure | Adaptive detail | With geometry |
| --- | ---: | ---: |
| Mean absolute center distance to a wall | 10.22 cm | 6.79 cm |
| Translated depth cost including gaps | 26.61 cm | 13.45 cm |
| Opacity over 15 cm in front of the wall | 7.34% | 0.36% |
| Mean uncovered fraction | 21.12% | 7.47% |
| Pixels under 80% opacity | 35.36% | 8.64% |
| Translated color PSNR | 17.62 dB | 18.56 dB |
| Withheld capture PSNR | 32.28 dB | 32.01 dB |

The translated test includes all pixels in six pinhole images taken
from two positions away from the route. It rewards correct depth and
coverage together. Withheld photos along the original route favored
the unconstrained model. The room has textured planar walls and no
clutter, so this test alone cannot establish performance on furniture,
stairs or other complex surfaces.

For a separate contiguous holdout of positions 8 through 13, the two
backends trained for 700 steps with 1,536 seeds and one split round.
Both reached 1,600 splats. CPU scored 32.752 dB and Metal 32.751 dB.

On the small Fountain control above, adding `--geometry` to the
1,024-to-1,150 fit lowered the score on the single withheld view from
23.50 to 23.07 dB on Metal. There is no translated depth reference
for this capture in this check.

## Contiguous house holdout

The 256-position benchmark above used a local reconstruction with
revisit matching disabled in the saved rig. At that length, passing
`--loops` still leaves the stored setting in effect. Changing only
the rig setting verified 45 return pairs. The median difference
between visits across 78 features in a repeated area fell by 93.4%.
With the same images, masks, order and 15,000-step trainer, PSNR rose
from 22.92 to 23.87 dB. Check the saved camera alignment across visits
before attributing a double image to the trainer.

A separate test used one 513-position house revision with 182,518
landmarks. The adaptive detail fits used 15,000 steps and a cap of
one million. With both lenses held out every 16 positions starting
at slot 8, adaptive detail scored 25.31 dB and the geometry
fit scored 25.21 dB. In an earlier trial, limiting the movement of
nonplanar seeds produced foreground haze. Restricting their size
also left gaps in several ceilings. Allowing ordinary updates for
nonplanar seeds restored coverage in these views.

The harder split used `--holdout 513 --offset 8 --holdout-width 32`.
Positions 8 through 39 contributed neither training photos nor range
hints. Both splits used 962 training photographs and 64 for evaluation.
Both house splits are photometric holdouts. All positions contributed
to the saved SfM solution. Only the generated room tests translations
to previously unseen camera positions.

An independent check started with 115,200 corners, triangulated from
two disjoint pairs of withheld photos and checked the projection in a
fifth. It accepted 3,306 sightlines in 24 target views with a median
projection error of 0.24 pixels. For triangulated radial range R,
sum the front-to-back contributions before 0.8R for early opacity,
and from 0.8R inclusive to 1.2R exclusive for near-surface opacity.
Count a sightline as missing when its total opacity is below 0.8,
regardless of depth accuracy. For depth, take the radial lens range
where accumulated opacity first reaches 0.5. Exclude rays that never
reach that threshold from the depth error only. This leaves 3,299
depths for adaptive detail and 3,306 for the geometry fit.

| Contiguous holdout | Adaptive detail | With geometry |
| --- | ---: | ---: |
| Mean early opacity | 17.32% | 4.99% |
| Mean near-surface contribution | 77.53% | 88.82% |
| Sightlines marked missing | 36 | 2 |
| Median relative depth error | 1.924% | 2.045% |
| Pooled color PSNR | 18.43 dB | 18.49 dB |

Mean early opacity fell in all 24 target views. The median relative
depth error rose slightly. These measurements favor textured features
and share the original camera poses. They cannot establish absolute
depths or coverage in untracked regions.

## House comparison

The paired timings and quality comparisons below use separate builds
of the two training modes. We then [repeated three full fits](#compatibility-of-the-combined-executable)
with both modes in one executable.

One X5 walk provided 513 positions with two lenses each. Each split
withheld both lenses at 32 positions, leaving 962 photographs for
training and 64 for evaluation. The fits used Metal on an M4 Pro with
48 GiB, 1,024 × 1,024 targets, view-independent color (SH0), seed 3571,
182,518 initial Gaussians, a cap of 1,000,000 and 15,000 steps.

**The holdout starts after reconstruction.** All 1,026 photographs
contributed to the saved SfM solution, including poses, landmarks and
initial colors. The optimizer did not train on the held-out photos.
The results measure how well the splats fit that shared reconstruction.
Stereo ranges are depth proxies and can miss textureless areas. These
measurements do not establish absolute depth accuracy or performance on
other captures.

### Same fit, accelerated training

The interleaved split held out every 16th position starting at slot 8.
We ran each implementation twice with `--detail --geometry`. All four
runs matched at every one of the 15,000 logged training losses. Both PLYs,
64 masks, 64 initial images and 64 final images matched byte for byte
across the runs, 194 files in all. Each run reached one million splats,
used 2.14 GiB of temporary target storage and retained 144.32 MiB of
output, including the report.

| Median of two runs | Earlier geometry | Accelerated geometry |
| --- | ---: | ---: |
| Elapsed time through process exit | 310.210 s | 201.535 s |
| Peak resident memory | 1,039.71 MiB | 685.09 MiB |
| Peak physical footprint | 1,455.21 MiB | 945.07 MiB |

The elapsed times were 305.36 and 315.06 seconds for the earlier build
and 201.07 and 202.00 seconds for the accelerated build. The median fell
by 35.0% on this workload. Timing includes input preparation, device
setup, training, scoring and export from the solved project. External
evaluation and the original SfM solve are separate. Two runs per build
give limited evidence about timing variability.

### What changes with surface training

The following comparisons use the same renderer, evaluation cameras
and valid pixels for both PLYs within each split. Pooled PSNR uses
the combined squared error over valid color channels. The common
renderer rounds to 8-bit color, so scores can differ slightly from
the floating-point values in `run.json`.

For reference range R, early opacity sums front-to-back contributions
before 0.80R. Near-surface opacity sums contributions from 0.80R
inclusive to 1.20R exclusive. A hole is a ray or pixel with total
opacity below 0.80, regardless of the depth or color of the layers.

| Interleaved split | Geometry | With surface training |
| --- | ---: | ---: |
| Pooled PSNR, 64 lens images | 25.20873 dB | 25.00063 dB |
| Tenth percentile per-image PSNR | 23.21163 dB | 23.12688 dB |
| Mean masked SSIM | 0.89515 | 0.89361 |
| Mean early opacity, 46,636 supported rays | 2.3799% | 1.1376% |
| Mean near-surface opacity, same rays | 90.9019% | 95.7709% |

The 46,636 ranges come from well-supported SfM observations. They
measure agreement with the shared reconstruction. The passage tests
below estimate ranges separately from withheld photographs.

**Surface training missed the preregistered 25.10 dB pooled PSNR floor.**
PSNR rose in only 16 of 64 images. The tenth percentile cleared its
23.10 dB floor. The largest individual drop was 2.50 dB at slot 328,
lens 1. This tradeoff is why the stronger constraints are opt-in.
The single surface trial took 202.61 seconds. It is separate from
the paired timing comparison.

### Withholding a continuous stretch

The first passage withheld both lenses at slots 8 through 39. Pooled
PSNR over all 64 held-out images rose from 18.4859 to 18.5762 dB.
During development, the 3,306 sightlines in the
[original holdout](#contiguous-house-holdout) met all three passage
criteria with surface training. Mean early opacity was 2.207% (limit
5%), no ray had a hole (limit two) and median relative depth error was
1.849% (limit 2.05%). These measurements helped select the settings.

After fixing the settings, we checked a separate set of 24 lens images
from the same passage. The stereo check tracked 6,683 of 114,762
candidate corners and verified 3,394 rays across all 24 views.
The whole-image check used every valid pixel in those views, including
pixels without stereo support.

| Contiguous split | Geometry | With surface training |
| --- | ---: | ---: |
| Mean early opacity, 3,394 stereo rays | 4.753% | 2.049% |
| Mean near-surface opacity, same rays | 89.052% | 93.736% |
| Median relative depth error | 1.955% | 1.824% |
| 90th percentile relative depth error | 10.234% | 8.030% |
| Holes on those stereo rays | 4 | 0 |
| Holes among 16,412,517 valid pixels | 47,940 | 11,014 |
| Holes among 7,078,639 low-detail pixels | 1,511 | 2,225 |

The low-detail pixels are a subset of the valid pixels. Their local
9 × 9 grayscale span was at most 12 on the 8-bit scale. Across all
valid pixels, surface training filled 41,697 existing holes and
introduced 4,771 new ones. **Low-detail areas had 714 more holes**
even as overall coverage improved. Zero holes on the stereo samples
does not mean every pixel was covered. A covered pixel can still have
incorrect depth or color.

The early-opacity reduction also held when all reference distances
were scaled by 0.95 or 1.05. The depth errors use the first crossing
of 0.5 accumulated opacity, reached on all 3,394 rays by both fits.

### A second passage in the same house

We chose slots 240 through 271 before training a fresh pair of models.
Both excluded all 64 lens images from their schedules and range hints.
Earlier experiments may have used them for training. The stereo check
used only withheld photographs from odd slots, disjoint from the two
earlier evaluations. The photo check retained all 64 images, including
four also evaluated on the interleaved split.

| Second passage | Geometry | With surface training |
| --- | ---: | ---: |
| Pooled PSNR, 64 images | 22.9953 dB | 23.1589 dB |
| Mean per-image PSNR | 23.2421 dB | 23.3635 dB |
| Tenth percentile per-image PSNR | 21.7324 dB | 21.8913 dB |
| Mean masked SSIM | 0.85446 | 0.85304 |
| Holes among 43,647,305 valid pixels | 10,029 | 3,689 |
| Mean early opacity, 847 stereo rays | 7.3884% | 5.0009% |
| Mean near-surface opacity, same rays | 84.785% | 90.620% |
| Median relative depth error | 1.923% | 1.854% |
| 90th percentile relative depth error | 10.539% | 8.571% |

Surface training filled 9,348 holes and introduced 3,008. PSNR rose
in 37 of 64 images, while SSIM rose in only 15. Excluding both lenses
at slots 248 and 264 left 60 images. Pooled PSNR rose from 22.9812 to
23.1397 dB and mean SSIM fell from 0.85435 to 0.85289.

**Stereo support was limited.** Of 115,200 candidates, 113,869 failed
tracking and 484 failed the geometry checks. Only 847 passed, below
the planned minimum of 1,200. Five of 24 target views had no support.
Lens 0 contributed 144 rays and lens 1 contributed 703. Both models
covered all 847 rays. Early opacity fell at 10 of 12 sampled positions,
but the mean remained just above 5%. The sparse sample cannot establish
coverage in the five unsupported views or transfer to another building.

### Reproduce the settings

Use the same accepted house revision and a fresh directory for each
fit. Set `scene` to the project and `out` to a new directory under a
[reserved experiment](../benchmarks/README.md#experiment-storage).
For either passage replace `--holdout 16` with
`--holdout 513 --holdout-width 32`. Keep `--offset 8` for the first
passage or use `--offset 240` for the second. For surface training
add `--surface` to the training command only.

~~~sh
BLOOD_THREADS=8 bin/bsplat train "$scene" "$out" --revision 1 \
  --backend metal --detail --geometry --size 1024 --steps 15000 \
  --limit 182518 --max-splats 1000000 --seed 3571 \
  --holdout 16 --offset 8 --cache-mib 64 --memory-mib 4096 --output-mib 2048
~~~

### Compatibility of the combined executable

With both modes in one build, we retrained three house models from
the same solved revision. Each reached one million splats. For each fit
separately, all 15,000 training records and all 194 PLY and PNG files
matched the corresponding earlier implementation exactly.

| One run per setting, all with `--detail` | Elapsed | Peak RSS | Peak physical footprint |
| --- | ---: | ---: | ---: |
| Interleaved, `--geometry` | 200.23 s | 555.8 MiB | 884.6 MiB |
| Interleaved, `--geometry --surface` | 204.47 s | 613.9 MiB | 929.4 MiB |
| Slots 8–39 withheld, `--geometry --surface` | 202.38 s | 591.5 MiB | 908.7 MiB |

These single runs check reproducibility. They cannot establish a speed
difference between modes. The second passage was evaluated only with
the separate builds.

A separate 80-pixel fixture compared each mode with its corresponding
earlier implementation on the same backend. The 24 cases covered CPU
and Metal, three modes (detail alone, detail with geometry and detail
with both geometry and surface), two target cache budgets (0 and
64 MiB), and fixed or adaptive counts. The fixed runs used 1,536 seeds
for 87 steps. The adaptive runs used the same seeds for 700 steps
with a cap of 1,600.

All cases matched their references in training logs, growth counts and
the bytes of both PLYs and all 36 PNGs. Twelve replays of the adaptive
models matched the masks and final views. Four invalid flag combinations
failed before creating output. This checks the mode switch at small
scale. It does not measure full-size training speed.

The release built from the updated workspace had a different binary
hash from the combined build used for the house timings. Across 11
short comparisons on the same backend, the two builds matched all
6,848 training records and 286 PLY and PNG files. Each build replayed
the other's models with identical final images and masks. The full
house timings above apply to the benchmark executable.

### Surface training in the generated room

In the [room check](../benchmarks/README.md#translated-view-geometry),
surface training scored 32.5244 dB on CPU and 32.5256 dB on Metal
with both lenses withheld at six consecutive positions (12 images).
The separate 3,500-step Metal comparison scored six translated views
away from the capture route. PSNR was 17.62 dB with detail alone,
18.56 dB with geometry and 19.46 dB with geometry and surface training.

### Windows Vulkan room comparison

The [translated-view check](../benchmarks/README.md#translated-view-geometry)
used the same solved 24-position room for all four fits. On an RTX 4080
with driver 610.88, each fit started with 8,725 seeds, used 3,500 steps,
200-pixel targets, seed 3571 and a 26,000 cap, and finished with 25,544
splats. Run the check with `--backend vulkan --surface --clearance`.

Each row scores all 139,626 valid pixels in six withheld lens images
and all 55,296 pixels in six translated pinhole views. The translated
depth score charges each visible layer its absolute camera-axis depth
error capped at one metre and charges missing opacity a full metre.
Early opacity is more than 15 cm in front of a wall. Holes have over
20% transmittance. Lower values are better for all three.

| Mode with detail | Held out, dB | Depth cost, m | Early opacity | Holes | Translated, dB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Detail alone | 32.31 | 0.2695 | 8.592% | 35.46% | 17.41 |
| Geometry | 32.03 | 0.1347 | 0.360% | 8.12% | 18.66 |
| Geometry and surface | 31.96 | 0.0983 | 0.402% | 4.37% | 19.37 |
| Geometry, surface and clearance | 31.94 | 0.0818 | 0.228% | 3.78% | 20.07 |

Both surface fits had measured support for 283,096 of 977,382 valid
training pixels. The other 694,286 remained in the loss. In separate
timed runs the surface and clearance processes took 2.03 and 2.07 s,
including device setup, transfers and export. Peak working sets were
127.0 and 127.1 MiB. Each output used 2.91 MiB including a 1,737,587-byte
trained PLY. These single timings illustrate cost on one machine.

Repeating both surface fits with seeds 3571, 24626, 26744, 4449, 60784
and 61866 and two splits gave lower translated depth cost and fewer holes
with clearance in all 12 pairs. Translated PSNR improved in 11 pairs.
Early opacity fell in only five pairs. The means below include every run.

| Split | Mode | Held out, dB | Depth cost, m | Early opacity | Holes | Translated, dB |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Every eighth position, offset 4 | Surface | 31.99 | 0.0962 | 0.326% | 4.71% | 19.42 |
| Every eighth position, offset 4 | Clearance | 31.92 | 0.0819 | 0.348% | 3.71% | 19.97 |
| Positions 8–13 | Surface | 31.52 | 0.0992 | 0.225% | 4.68% | 19.78 |
| Positions 8–13 | Clearance | 31.45 | 0.0820 | 0.235% | 3.76% | 20.28 |

For the second split use `--holdout 24 --offset 8 --holdout-width 6`
on the same project. Use `--seed` on each training command. Keep the
scoring poses and complete set of translated pixels fixed. The largest
translated PSNR loss was 0.259 dB, just beyond the 0.25 dB tolerance
used for the default check. These runs do not establish a general
reduction in foreground opacity.

In the 700-step block test with clearance, CPU scored 32.3642 dB and
Vulkan 32.3675 dB. Changing held-out colors left the fitted PLY and
training history identical. Same-backend replay reproduced the masks
and final images byte for byte. Clearance has not been measured on Metal.

### CPU and Vulkan on Fountain

We also ran both backends on the same Windows release executable for
the six seeds above. The five-image pinhole project used 120 × 80
targets, 1,024 seeds, a cap of 1,150, 1,000 steps and one held-out image.
For a replay, pass `--detail --geometry --surface --size 120 --limit 1024
--max-splats 1150 --steps 1000` to `bsplat train`, adding `--clearance`
for the second pair. Set `--backend` and `--seed` for each run.

| Mode | Mean CPU, dB | Mean Vulkan, dB | Within 0.25 dB | Largest absolute difference |
| --- | ---: | ---: | ---: | ---: |
| Surface | 22.5590 | 22.4899 | 5/6 | 0.2567 dB |
| Clearance | 22.6389 | 22.6356 | 6/6 | 0.1774 dB |

Surface exceeded the tolerance at seed 60784. Training can diverge
across backends even when the same model renders consistently.
For clearance the mean whole-process time fell from 17.89 s to 0.81 s
on this small fixture. The maximum process working set rose from
43.8 to 82.5 MiB, excluding device memory. The timing includes startup,
transfers, training, evaluation and export. Keep the training backend
fixed when drawing conclusions about a change to the loss.

### CPU and Metal on Fountain

**Surface training exceeded the 0.25 dB adaptive comparison tolerance**
on the [five-image Fountain check](../benchmarks/README.md#translated-view-geometry).
Both builds reproduced the following scores on the single held-out
image. Both used `--detail`, 120 × 80 targets, 1,024 seeds, a cap of
1,150, seed 3571 and 1,000 steps.

| Training mode | CPU | Metal | Absolute difference |
| --- | ---: | ---: | ---: |
| `--geometry` | 23.0958 dB | 23.0695 dB | 0.0263 dB |
| `--geometry --surface` | 21.7345 dB | 22.7031 dB | 0.9686 dB |

The surface fits started with identical PLYs and accepted the same
number of measured rays. The tile reference counts first differed at
step 35, before any splits. Replaying each saved model on the opposite
backend changed its score by less than 0.00011 dB.

We repeated the comparison on the same image with `--cache-mib 0`,
using seed 3571 and five seeds chosen in advance (24626, 26744, 4449,
60784 and 61866). The table counts seeds with an absolute CPU–Metal
PSNR difference below 0.25 dB.

| Adaptive cap | `--geometry` | `--geometry --surface` |
| --- | ---: | ---: |
| 1,150 | 6/6 | 4/6 |
| 1,025 | 6/6 | 6/6 |

At 1,150, the largest geometry difference was 0.23255 dB. Surface
training missed the tolerance at seeds 3571 (0.96860 dB) and 4449
(0.27108 dB). At 1,025 the difference for seed 3571 fell to 0.03838 dB.
Both caps retained the structural loss. The smaller cap allowed only
one net addition, though splits could still recycle weak Gaussians.
On each backend the first 500 training records matched across caps.
Equal split counts do not identify which parents split.

At a fixed count of 1,024, surface training met the tolerance for 5/6
seeds. This also removes the structural term from the Charbonnier
image loss, so the comparison cannot isolate the effect of growth.
The cause of the training differences remains open. Keep the training
backend fixed when comparing surface fits.

## Remaining limits

Splits refine existing support and can leave holes where no seed projects.
A higher cap alone does not guarantee better detail or coverage. The CLI
renderer replays saved cameras. Use [Studio](../apps/studio/README.md)
to inspect a model from other viewpoints.
