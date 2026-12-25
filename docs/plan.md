# Blood SfM design notes

These notes cover the original acceptance criteria, camera conventions and proposed package boundaries. See the [roadmap](../ROADMAP.md) for priorities and the [README](../README.md) for supported workflows.

## Get a result we can check

1. **First change.** Pin [Blood 0.0.19](https://github.com/anomalyco/blood/releases/tag/v0.0.19), create the workspace and establish the geometry and camera conventions below. Project known 3D points into two calibrated views, invert pixels to rays and triangulate. Recover the points within a stated tolerance. Reject coincident centers, near-parallel rays and invalid depth. Include an off-axis ray from a second lens with a different origin.
2. **First photos.** Use views `0003.png` through `0007.png` of [EPFL fountain-P11](https://documents.epfl.ch/groups/c/cv/cvlab-unit/www/data/multiview/denseMVS.html). They share intrinsics at 3072 × 2048. Pin input hashes and the resize transform. Start at 1536 × 1024 with adjusted intrinsics. Give the solver pixels and intrinsics only. Check the evaluator's pose convention against EPFL's projection matrices before scoring.
3. **First reconstruction.** Decode with [Blood image](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/image), create grayscale pyramids, accept optional masks, detect and describe features, then match all ten pairs. Verify pairs with seeded RANSAC. Start with a well-supported pair with parallax, triangulate tracks, then register each remaining camera from 2D–3D correspondences. Use bundle adjustment to refine poses and points while holding intrinsics, coordinate frame and scale fixed. Follow the [incremental SfM reference](https://demuc.de/papers/schoenberger2016sfm.pdf) for the baseline.
4. **Visible output.** Write a colored sparse PLY, camera poses, an overlay of reprojected points on each photo and a JSON run report. Show pair inliers, parallax, rejected views and reasons, track lengths, median and p95 reprojection error, time per stage and peak resident memory.

**Provisional acceptance test.** Register 5/5 views in one component with at least 50 tracks seen in three or more views. Aim for median reprojection error under 2 pixels at working resolution and median relative rotation error under 2° across the pairs. Align estimated centers to the reference once by rotation, translation and uniform scale. Target center RMSE below 5% of the largest reference baseline. A low pixel error alone can hide dropped views or wrong geometry.

**Visual review.** Inspect the camera positions, point cloud and per-photo overlays together. A convincing cloud from one angle can hide a misplaced camera or a gap in coverage. Compare those observations with the independent pose scores before deciding whether to expand the pipeline.

## Workspace layout

Keep `workspace.blood`, `AGENTS.md`, `README.md` and the dependency lock at the repository root. Keep the [MIT license](../LICENSE) at the root. Use [one Blood workspace](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/packages.md) with `packages/*` and `apps/*` as they appear. Each Blood member has a `package.blood`. Include Blood bindings explicitly and keep host-language projects outside the member list.

The first five members serve the photo reconstruction. Add each subsequent package with a working caller and test.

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

Keep library package names under `spatial.*`, such as `spatial.camera`. Scene data must remain usable without storage or an SfM run. The host supplies persistence and optional acceleration. Put algorithm-specific kernels with their algorithms. Keep geometry CPU-only and free of host capabilities.

| Other directories | Purpose |
| --- | --- |
| `apps/studio`, `apps/playground` | Local project runner and offline viewer, plus a future space for isolated experiments |
| `bindings/c`, `bindings/wasm`, `bindings/typescript`, `bindings/python` | Native ABI, browser module and language wrappers |
| `datasets/`, `benchmarks/`, `tools/` | Input manifests and permitted small fixtures, repeatable measurements, acquisition and evaluation utilities |
| `examples/`, `docs/` | Runnable examples, experiment summaries and design decisions |

Keep solvers callable on in-memory data. Split out a detector, matcher or optimizer when another consumer or platform needs it. Keep the GUI out of the CLI binary.

**Camera convention.** A visit contains timestamped rig frames. Each image belongs to one frame and one calibrated sensor. Use `sensor_from_world = sensor_from_rig × rig_from_world`, with camera axes right, down, forward. Store source pixel coordinates with the first center at (0.5, 0.5) and explicit crop/resize transforms. Unprojection gives an origin and unit direction in the rig frame. Test visibility in each lens's valid domain. A fisheye can see behind its optical plane.

Model a drone photo as one perspective sensor, dual fisheye as two synchronized sensors with distinct centers, and a stitched equirectangular panorama as an approximate central camera with horizontal wrap. Test seam crossings, poles and lens overlap early. Use angular errors across lenses. Single-center solvers must reject unsupported multi-center inputs.

## Incremental reconstruction and repair

**Phase 4 reuse test.** Leave out `0005.png`, then add it. With fixed extraction and matching settings, reuse four feature sets and six pair matches. Compute one feature set and four new pairs. Edit only that image's mask and check the same boundary again. Compare each result with a clean run on identical inputs. Tracks and poses may change globally even when pair matches are reusable.

[COLMAP](https://colmap.github.io/faq.html) already registers new images and merges models sharing registered images. It also supports [rigs and panorama rendering](https://colmap.github.io/rigs.html). Spirula has [a SLAM pass](https://github.com/harry7557558/spirula-studio/releases), [model merging](https://github.com/harry7557558/spirula-studio/blob/master/src/sfm/README.md) and [reuse across runs](https://github.com/harry7557558/spirula-studio/blob/master/docs/notes/dataset-rerun.md). The question for Blood SfM is how little work and how few new observations it takes to fix a specific break reliably.

- **Phase 4 spherical baseline.** Start with synchronized lens images and known calibration. Validate rig pose estimation and joint refinement on synthetic rays before a short real walk. Count registered rig frames, including frames where only one lens has useful matches. Test stitched panoramas separately.
- **Reproduce the break.** Withhold frames from a connected walk until the rooms separate. Plot verified connections over time and identify the last reliable frames on both sides. Let a person suggest a pair, mark a correspondence or change a mask.
- **Try a local repair.** Restore doorway frames in small batches. Recompute affected features, pairs and tracks. Estimate the transform between the two components from verified overlap before fixing boundary poses for local refinement. Check withheld correspondences, coverage, boundary errors and drift against a full rerun. Show work reused, work repeated and what moved. Widen the window if necessary. Keep the previous solution if evidence is weak. A repeated doorway with no true overlap must stay disconnected.
- **Keep edits reversible.** Give sources, sensors, frames and observations stable identities. Track input, mask, calibration, settings and algorithm revisions for each derived result. A mask edit can invalidate incident matches and downstream tracks while preserving unrelated features. Save candidate solutions separately. Start with a versioned manifest and arrays. Defer a custom binary format. Verify [COLMAP text export](https://colmap.github.io/format.html) by reading it back and checking projections and track links. Report lossy camera conversions.
- **Multiple visits.** Preserve visit-specific observations so a new wall does not erase the previous visit. When aligning captures, estimate scale if unknown and check alignment on independent evidence.

## Use Blood where we can verify the benefit

| Opportunity | First use |
| --- | --- |
| [Effects and ownership](https://github.com/anomalyco/blood/tree/v0.0.19/docs/guide) | Set `caps: []` on pure geometry. Use typed failures for bad inputs, borrowed image buffers, and linear ownership for resources that must be released exactly once. |
| [Verification](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/verify) | Property-test projection round trips and compare optimized kernels to a scalar reference. Model-check a small edit/cancel/commit sequence for stale results. Scope proof claims to the model. Contracts also have runtime checks. |
| [Layout and budgets](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/perf.md) | Compare `@derive(std.SoA)` with rows when scoring observations. Put allocation and copy budgets on warmed test wrappers. Measure elapsed time and peak memory separately. |
| [Parallelism](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/concurrency.md) | Bound decoded images in flight. Parallelize independent images and pairs, use stable tie breaks and check results against the serial run. |
| [GPU](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/gpu) and [shared layouts](https://github.com/anomalyco/blood/tree/v0.0.19/pkg/abi) | [Metal and Vulkan](../apps/cli/native/README.md) dispatch tiled descriptor search through a narrow host interface. Blood controls matching policy and owns the CPU reference. Consider generated layouts when moving structured data across the device boundary. |
| [Embedding](https://github.com/anomalyco/blood/blob/v0.0.19/docs/guide/ffi.md) | Start on Apple Silicon and Linux CPU. Export a small C ABI and run the same projection cases in Wasm. Track binary size. Try hot reload for the viewer. Treat Windows as experimental. |

**Numerical risk.** Blood 0.0.19's bundled `math.Vec3` uses `f32`. Start the geometry reference in `f64`. Check the small matrix decompositions needed for pose estimation against an independent solver on both well-conditioned and nearly singular inputs. Keep system math libraries optional.

**Measure against reference tools.** Use the [dual-rig harness](../benchmarks/README.md) for equivalent inputs and the public controls for geometry. Keep local pairing separate from each engine's normal search policy. Report accuracy, completeness, elapsed time, process memory and executable size together. Time masking, repair and cold reconstruction separately. Track distributions, GPU memory and [global mapping](https://github.com/colmap/glomap) as additional measurements.
