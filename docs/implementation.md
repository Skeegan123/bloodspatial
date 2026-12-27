# Blood SfM phase history

Phases 0–5 took the solver from a hand-calculated projection to a repair
across two saved sections of a walk. The [original design](plan.md) sets
out the targets. The reports below give the measurements, failure cases
and replay commands for each build.

[Later milestones](milestones.md) · [Current workflows](workflows.md) · [Roadmap](../ROADMAP.md)

## From an empty workspace to five photos

### 0. Establish the shared conventions

The first test specified shared `f64` vectors, transforms, rays and pixels.
It required explicit units, valid depth and numerical tolerances alongside
the [camera convention](plan.md#camera-convention).

Consider two cameras with identity rotations and centers at (0, 0, 0) and
(1, 0, 0), looking along +Z. With focal lengths of 400 pixels and principal
point (320, 240), the world point (0, 0, 4) has these coordinates.

| Camera center | Point in camera frame | Image pixel |
| --- | --- | --- |
| (0, 0, 0) | (0, 0, 4) | (320, 240) |
| (1, 0, 0) | (−1, 0, 4) | (220, 240) |

The second ray starts one unit to the right and points along (−1, 0, 4) / √17.
Phase 0 required the two camera-frame coordinates. Phase 1 added projection
and triangulation.

### 1. Recover a known point

Two inverse mistakes can cancel in a round trip. The test therefore checks
the intermediate pixels and ray origins as well as the recovered 3D point.

| Component | Independent checks |
| --- | --- |
| [Geometry](../packages/geometry/) | Triangulation from distinct origins, with rejection of coincident centers, near-parallel rays and intersections behind a ray |
| [Camera](../packages/camera/) | Calibrated projection and unprojection against computed values for an offset sensor, a rotated rig, resizing and cropping |
| [Evaluation](../tools/evaluate/) | Five [fountain-P11 inputs](../datasets/), intrinsics separate from reference poses, projections checked against EPFL matrices and a deliberately perturbed pose to test scoring |

### 2. Recover a real camera pair

Stable image and feature IDs connected source pixels, resize transforms,
candidate matches and verified pairs. The example also specified a random seed.

- [Vision](../packages/vision/) covered decoding, masks, feature extraction
  and matching. The controls were a known image transform and a fully masked image.
- [Pair estimation](../packages/sfm/) used synthetic correspondences with
  outliers to test relative pose, inlier selection and rejection of pure
  rotation or insufficient parallax.
- The [CLI](../apps/cli/) exposed file loading, overlays, failures and a JSON report.

Of the ten real pairs, at least one had to yield triangulated inliers
for overlay inspection and comparison of relative rotation and translation
direction with the reference.

### 3. Recover all five views

The [five-photo acceptance test](plan.md#get-a-result-we-can-check) required
registration before refinement and independent scoring.

| Stage | Check |
| --- | --- |
| Tracks and registration | Rejection of contradictory tracks and registration of a camera from known 3D points with outliers |
| Bundle adjustment | Jacobians checked by finite differences, reduced error on noisy synthetic data with the first pose and one baseline length fixed, and a warning on degenerate geometry |
| Scoring | Detection of a dropped view, a wrong transform and a bad scale comparison. Invariance of the aligned score under a valid global similarity. |

The serial CPU baseline used consistent image IDs across the saved outputs,
including partial results and rejection reasons.

### Phase 3 review

The [five-photo baseline](phase-3.md) registered 5/5 cameras. Masking the
middle photo dropped registration to 4/5 even as median pixel error fell.
The read-only viewer opened saved runs locally without the solver. It
showed camera position and direction in the cloud, with orbit, pan and zoom.
Each camera linked to its photo and reprojection overlay. Rejected inputs
stayed selectable without a pose.

Both runs required the viewer to match the CLI report on coverage, track
counts, reprojection error, stage times and peak memory, with missing
measurements marked unavailable.

### Phase 3.5 review

The [three-fixture comparison](phase-3.5.md) added the full 11-view Fountain
and the independent 8-view Herz-Jesu sequence. Sequential trials in the
same release mode compared matching, multi-view consistency and patch
alignment against the original solver. Scoring paired withheld reference
poses with point counts, three-view support, image coverage and the largest
reprojection errors. The masked photo still failed registration.

## Phase 4 review

Adding a fifth photo and editing its mask each met the
[reuse targets](plan.md#incremental-reconstruction-and-repair).
Both [cached runs](phase-4.md#incremental-edits) matched clean solves.
Cancellation left the accepted snapshot intact.

The [360° tests](phase-4.md#replay-the-360-runs) covered stitched panoramas
and dual-lens X5 video. Both sequences registered 8/8 rig frames. An unstable selection
registered 4/8 and triggered a scale warning. The [longer walk](phase-4.md#longer-x5-walk)
tested masks and coverage on low-contrast surfaces.

## Phase 4.5 review

The [CPU comparison](phase-4.5.md) held the 256 calibrated, masked frames
and five-neighbor window fixed. Before landmark filtering, the parallel
solver reproduced the previous cloud byte for byte. The study compared
total points, three-frame support and coverage at shared angular tolerances.
A known room exposed the loss of good points alongside outliers. The unstable
walk still triggered a warning. No retained observation landed on an excluded pixel.

## Phase 4.6 review

The [return-visit study](phase-4.6.md) used the same prepared frames,
calibration and masks. It measured faint corners across the usable image
and checked camera consistency on short and long gaps, including the worst
tenth of pairs. Scoring excluded pairs offered to either mapper. A synthetic
closed walk supplied known geometry. Repeated views with incompatible
neighboring depths tested false matches.

## Phase 5 review

The [repair study](phase-5.md) compared a restored connection with a clean
rerun on a short section and the full walk. It measured snapshot reuse,
camera alignment, fixed-boundary refinement and track merging. Distant
returns reduced drift but the clean solve still fit the held-out matches
better. The [replay](phase-5.md#replay) includes a false doorway match
between unrelated rooms. Automatic gap discovery, interactive correspondence
editing and merging separate visits were outside this test.

## Performance and Studio checkpoint

The [follow-up study](performance.md) timed CPU and Metal matching, tested
Vulkan through MoltenVK and evaluated person masks and Studio diagnostics.
The [comparison protocol](../benchmarks/README.md) holds frames and masks
fixed across tools and evaluates new masks separately. Prepared-image
timings exclude video decoding and mask generation.

### Optimization experiments

The original profiling plan contrasted row storage with `@derive(std.SoA)`
and scalar scoring with SIMD. Each comparison called for an unchanged
reference, difficult inputs and separate timings on the same hardware.
An optimization had to improve the full workflow within the accuracy,
coverage and memory limits to justify the extra complexity.
