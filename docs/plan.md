# Blood SfM design notes

The original SfM design targeted [Blood 0.0.19](https://github.com/anomalyco/blood/releases/tag/v0.0.19).
The [phase history](implementation.md) records the tests and results.
See the [architecture](../ARCHITECTURE.md) for the packages in use today,
the [README](../README.md) for supported workflows and the [roadmap](../ROADMAP.md)
for current priorities.

## Get a result we can check

The [two-camera example](implementation.md#from-an-empty-workspace-to-five-photos)
required recovery of a known point within a stated tolerance, including
an off-axis ray from a second origin. Coincident centers, near-parallel
rays and invalid depth had to fail.

The [EPFL fountain-P11](https://documents.epfl.ch/groups/c/cv/cvlab-unit/www/data/multiview/denseMVS.html)
test used `0003.png` through `0007.png` with shared intrinsics at 3072 × 2048.
The design fixed input hashes and the resize transform to 1536 × 1024.
Only pixels and adjusted intrinsics went to the solver. The evaluator
checked its pose convention against EPFL's projection matrices.

The [incremental SfM baseline](https://demuc.de/papers/schoenberger2016sfm.pdf)
combined [Blood image](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/image)
decoding, grayscale pyramids, optional masks and feature descriptors.
Seeded RANSAC verified matches across all ten pairs. A well-supported pair
with parallax initialized triangulation. Registration used 2D–3D matches.
Bundle adjustment refined poses and points with intrinsics, coordinate
frame and scale fixed.

| Provisional acceptance test | Target |
| --- | --- |
| Registered views in one component | 5/5 |
| Tracks seen in three or more views | At least 50 |
| Median reprojection error at working resolution | Under 2 pixels |
| Median relative rotation error across pairs | Under 2° |
| Center RMSE after one rotation, translation and uniform scale alignment | Below 5% of the largest reference baseline |

The [first results](phase-3.md#five-calibrated-photos) paired independent
pose scores with a colored sparse PLY, camera poses and per-photo overlays.
A single viewpoint can hide misplaced cameras and gaps. Low pixel error
can hide dropped views. The JSON report specification included pair inliers, parallax,
rejection reasons, track lengths, median and p95 reprojection error,
stage times and peak resident memory.

## Workspace layout

The proposal used [one Blood workspace](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/packages.md)
under the [MIT license](../LICENSE). Members under `packages/*` and `apps/*`
each had a `package.blood`. The plan included Blood bindings explicitly
and excluded host-language projects. The first five rows cover photos.
Later rows describe proposed packages, each requiring a caller and a test.

| Directory | Owns | Can use |
| --- | --- | --- |
| `packages/geometry` | Vectors, transforms, rays and triangulation | No local dependencies |
| `packages/camera` | Calibration, projection, visibility, sensors and rigs | Geometry |
| `packages/vision` | Decoding, preparation, masks, features and candidate matches | Geometry, camera as needed |
| `packages/sfm` | Pair verification, tracks, registration, bundle adjustment objectives, repair and progress | Geometry, camera, vision, later scene and optimization |
| `apps/cli` | `bsfm.main`, options, files, outputs and exit status | Library APIs and adapters |
| `packages/optimization` | Reusable numerical solvers and sparse linear algebra | Geometry as needed |
| `packages/scene` | Stable identities, calibrated observations, landmarks, visits and revisions | Geometry, camera |
| `packages/storage` | Persistence, cache keys, snapshots and recovery | Scene and versioned artifact formats |
| `packages/compute` | Device resources, dispatch and shared buffer layouts | No application or solver dependencies |
| `packages/colmap` | Import, export, model conversion and loss reporting | Scene, camera, geometry |

The proposed `spatial.*` libraries, such as `spatial.camera`, kept geometry
CPU-only and free of host capabilities. The host supplied persistence and
optional acceleration. Scene data could stand alone without storage or
an SfM run. Numerical kernels belonged with their algorithms.

| Other directories | Purpose |
| --- | --- |
| `apps/studio`, `apps/playground` | Local project runner and offline viewer, plus a future space for isolated experiments |
| `bindings/c`, `bindings/wasm`, `bindings/typescript`, `bindings/python` | Native ABI, browser module and language wrappers |
| `datasets/`, `benchmarks/`, `tools/` | Input manifests and permitted small fixtures, repeatable measurements, acquisition and evaluation utilities |
| `examples/`, `docs/` | Runnable examples, experiment summaries and design decisions |

The design separated the GUI from the CLI binary. In-memory solvers could
share a detector, matcher or optimizer when a second caller or platform
needed it.

## Camera convention

A visit contains timestamped rig frames. Each image belongs to one frame
and one calibrated sensor. The transform from world to sensor is
`sensor_from_world = sensor_from_rig × rig_from_world`. Camera axes point
right, down and forward. Source pixels start at center (0.5, 0.5) with
explicit crop and resize transforms. Unprojection gives an origin and unit
direction in the rig frame. Visibility depends on the lens domain. A fisheye
can see behind its optical plane.

| Input | Model |
| --- | --- |
| Drone photo | One perspective sensor |
| Dual fisheye | Two synchronized sensors with distinct centers |
| Stitched equirectangular panorama | Approximate central camera with horizontal wrap |

The proposed checks covered seam crossings, poles, lens overlap and
angular errors across lenses. Single-center solvers must reject unsupported
multi-center inputs.

## Incremental reconstruction and repair

The [Phase 4 test](phase-4.md#incremental-edits) inserted `0005.png` and
then edited its mask with extraction and matching settings fixed. Both
changes had the same expected cost of one feature set and four pairs, with
four sets and six pairs reused. Each result needed a clean comparison on
identical inputs because tracks and poses can change globally.

[COLMAP](https://colmap.github.io/faq.html) already registers new images and merges models sharing registered images. It also supports [rigs and panorama rendering](https://colmap.github.io/rigs.html). Spirula has [a SLAM pass](https://github.com/harry7557558/spirula-studio/releases), [model merging](https://github.com/harry7557558/spirula-studio/blob/master/src/sfm/README.md) and [reuse across runs](https://github.com/harry7557558/spirula-studio/blob/master/docs/notes/dataset-rerun.md). The Blood SfM design asked how much work and how many new observations a reliable repair would require.

| Proposed test | Evidence |
| --- | --- |
| [Spherical cameras](phase-4.md#rig-inputs) | Rig pose and joint refinement on synthetic rays, then a calibrated synchronized walk. Count registered frames even if only one lens contributes. Test stitched panoramas separately. |
| [Controlled omission](phase-5.md) | Withhold frames until a connected walk splits. Plot verified connections over time to find the last reliable frames on both sides. Proposed manual inputs included suggested pairs, correspondences and masks. |
| Local repair | Restore doorway frames in batches, recompute affected features, pairs and tracks and fit the components from verified overlap. Refine with fixed boundary poses, widening the window if needed. Compare withheld matches, coverage, boundary errors, drift, reuse and changed poses with a full rerun. Weak evidence must preserve the previous solution. A false doorway must stay disconnected. |
| [Reversible edits](phase-6a.md) | Stable source, sensor, frame and observation IDs. Each result records input, mask, calibration, settings and algorithm revisions. A mask edit can invalidate incident matches and downstream tracks while preserving unrelated features. Separate candidate solutions use a versioned manifest and arrays. A custom binary format was deferred. |
| [COLMAP text export](https://colmap.github.io/format.html) | Round-trip a saved scene, check projections and track links and report lossy camera conversions. |
| Multiple visits | Retain observations from earlier visits when the scene changes. Estimate unknown scale and check alignment on independent evidence. |

## Use Blood where we can verify the benefit

| Opportunity | Proposed use in Blood 0.0.19 |
| --- | --- |
| [Effects and ownership](https://github.com/anomalyco/blood/tree/v0.0.19/docs/guide) | Pure geometry with `caps: []`, typed input failures, borrowed image buffers and linear ownership for resources released exactly once. |
| [Verification](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/verify) | Property tests for projection round trips, comparisons of optimized kernels with a scalar reference and a finite edit/cancel/commit model for stale results. Proofs apply only to the model. Contracts also have runtime checks. |
| [Layout and budgets](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/perf.md) | Observation scoring with `@derive(std.SoA)` versus rows. Allocation and copy budgets on warmed test wrappers, with separate elapsed time and peak memory measurements. |
| [Parallelism](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/concurrency.md) | Bounded image decoding, independent image and pair jobs, stable tie breaks and comparison with the serial run. |
| [GPU](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/gpu) and [shared layouts](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/abi) | [Metal and Vulkan](../apps/cli/native/README.md) dispatch tiled descriptor search through a narrow host interface. Blood controls matching policy and owns the CPU reference. Generated layouts were an option for structured transfers. |
| [Embedding](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/ffi.md) | The plan started with CPU builds on Apple silicon and Linux, a small C ABI, shared projection tests in Wasm, binary size checks and viewer hot reload. Windows was experimental then. See [current Windows x64 support](workflows.md#windows-x86-64). |

**Numerical risk.** Blood 0.0.19's `math.Vec3` used `f32`. The geometry
reference used `f64`. The design called for independent checks of small
matrix decompositions on well-conditioned and nearly singular pose problems,
with optional system math libraries.

**Reference comparisons.** The [dual-rig harness](../benchmarks/README.md)
uses equivalent inputs and public geometry controls. The comparison plan
separated local pairing from each engine's normal search policy, reported
accuracy, completeness, time, process memory and executable size together,
and timed masking, repair and cold reconstruction separately. Additional
measures included track distributions, GPU memory and
[global mapping](https://github.com/colmap/glomap).
