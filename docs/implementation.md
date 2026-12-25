# Blood SfM phase history

These historical briefs cover phases 0–5 and the [performance and Studio checkpoint](performance.md). Their assignments and review stops applied to those phases. Use the [roadmap](../ROADMAP.md) for future work and the [agent guide](../AGENTS.md) for current working rules.

## From an empty workspace to five photos

### 0. Establish the shared conventions

The lead pins Blood, creates the workspace and verifies a clean test run. Implement only the small `f64` vector, transform, ray and pixel types needed for the first test. Record transform direction, pixel centers, units, valid depth and numerical tolerances.

Use a hand-calculated example. Two cameras with identity rotations and centers at (0, 0, 0) and (1, 0, 0) look along +Z. With focal lengths of 400 pixels and principal point (320, 240), the world point (0, 0, 4) projects to (320, 240) and (220, 240). The second ray starts one unit to the right and points along (−1, 0, 4) / √17.

**Ready to split** when both packages can use the types and a test transforms the world point into (0, 0, 4) and (−1, 0, 4) in the two camera frames. The projection and triangulation assertions belong to phase 1. Dataset preparation can start earlier.

### 1. Recover a known point

| Worker | Owns | Evidence to return |
| --- | --- | --- |
| Geometry | `packages/geometry/` | Triangulate two rays with different origins. Reject coincident centers, near-parallel rays and intersections behind a ray. |
| Camera | `packages/camera/` | Project and unproject calibrated pixels. Verify an offset sensor, a rotated rig, resize and crop against independently computed values. |
| Evaluation | `datasets/` and `tools/evaluate/` | Pin the five fountain-P11 inputs, separate intrinsics from reference poses and check projections against EPFL matrices. Deliberately perturb a pose and demonstrate that scoring detects it. |

The lead connects projection, unprojection and triangulation in one test using the known point. A round trip can hide two inverse mistakes, so also check the intermediate pixels and ray origins. Synthetic work can proceed while real data is prepared. Real-image scores require a verified evaluator.

### 2. Recover a real camera pair

First agree on one small example of a feature set, candidate matches and a verified pair. Use stable image and feature IDs, source pixels, an explicit resize transform and a recorded random seed.

- **Vision** owns `packages/vision/`. Decode and mask images, extract features and return candidate matches. Test a known image transform and a fully masked image.
- **Pair estimation** owns `packages/sfm/`. Use synthetic correspondences with outliers to estimate relative pose, select inliers and reject pure rotation or insufficient parallax.
- **CLI** owns `apps/cli/`. Use the agreed example to exercise file loading, overlays, failure messages and the JSON report before real matches arrive.

The lead runs all ten real pairs. Require at least one real pair with triangulated inliers. Inspect its overlay and compare relative rotation and translation direction to the reference. Verify rejection separately using a pure rotation. A passing test on supplied correspondences alone does not establish that real photos work.

### 3. Recover all five views

The lead defines the track and pose input types and supplies a noisy synthetic scene. Mapping and refinement own separate files in `packages/sfm/`. Evaluation stays in `tools/evaluate/`.

| Worker | Owns | Evidence to return |
| --- | --- | --- |
| Mapping | Tracks and registration | Reject contradictory tracks and register another camera from known 3D points with outliers. |
| Refinement | Bundle adjustment and its numerical routines | Compare Jacobians with finite differences. Reduce error on noisy data while fixing the first pose and one baseline length. Report degeneracy on weak geometry. |
| Evaluation | Independent scoring and adversarial cases outside the solver | Detect a dropped view, a wrong transform and a bad scale comparison. Verify that a valid global similarity leaves the aligned score unchanged. |

The lead integrates registration before refinement, connects the CLI outputs and runs the [five-photo acceptance test](plan.md#get-a-result-we-can-check). Save the serial CPU baseline, colored PLY, camera poses, overlays and JSON report together. Use the same image IDs across the files. Keep partial results and rejection reasons when a view fails.

### Phase 3 review

Once the CLI produces a saved run, assign one available worker to a read-only viewer in `apps/studio/`. The lead checks the results independently. The viewer opens the saved run locally without invoking the solver.

1. Orbit, pan and zoom around the colored point cloud. Show where each registered camera was and which way it faced.
2. Select a camera to see its source photo and toggle the reprojection overlay. List every input, including rejected images with the reason each failed.
3. Show coverage, track counts, reprojection error, stage times and peak memory from the run report. Keep missing measurements visibly unavailable.

Verify the viewer against the actual five-photo run and the dropped-view test. The displayed counts must match the CLI report. A rejected image must remain selectable without inventing a camera pose. Leave live updates and editing for a later decision.

**Stop for user review.** Hand over the runnable viewer, saved run, replay command and a short assessment. Compare the measured results with the targets, point out visible failures, and summarize what Blood and the agent workflow made easy or difficult. Recommend whether to fix the baseline, try another scene or advance. Pause even if every target passes. Wait for the user's decision before assigning further work.

### Phase 3.5 review

The user approved a validation pass before Phase 4. Keep the [original reconstruction](phase-3.md) as a baseline. Use the same release build mode and score fresh runs against withheld reference poses.

- The fixture worker owns the full 11-view fountain and the independent 8-view Herz-Jesu sequence. The scoring worker owns reference checks and shared metrics. The localization worker owns image patch alignment.
- The lead owns matching, multi-view consistency, integration and sequential timing. Evaluate total points alongside tracks in three distinct views, coverage and the worst reprojection errors. A fully masked input must still fail registration.
- Review [the measured tradeoffs and replay commands](phase-3.5.md) with the user. Stop before scheduling Phase 4 or Phase 5.

## Phase 4 review

The lead defined the snapshot, calibration and angular solver interfaces. Three workers owned the cache and video extractor, spherical camera models and CLI, and rig pose estimation and refinement. The lead integrated and independently replayed the results, including original X5 video and an unstable selection. See the [handoff](phase-4.md). Pause before Phase 5.

| Work | Parallel tasks | Acceptance check |
| --- | --- | --- |
| 4A. Incremental edits | Implement cache invalidation and snapshot persistence separately from the rig work. | Add the fifth image, then edit its mask. Each time reuse four feature sets and six pair results, recompute one set and four pairs, and compare with a clean run. Cancelling must preserve the last accepted reconstruction. |
| 4B. Native 360° | Implement lens models and rig pose estimation using fixed synthetic observations. | Pass seam, pole and distinct-origin tests. Reconstruct a connected short walk and record coverage by rig frame. |
| 5. Doorway repair | After 4A and 4B, divide local refinement, diagnostics and independent evaluation. | Recover the withheld connection, reject a false doorway match and report what changed, what was reused and drift against a clean rerun. |

Studio could next follow a running reconstruction. Add COLMAP export when a scene snapshot can be round-tripped. Test bindings on a small stable operation first. These tasks can proceed independently of repair as capacity permits.

## Phase 4.5 review

Use the same masked, calibrated 256-frame walkthrough and five-neighbor window for the CPU comparison. Match the previous cloud byte for byte before changing landmark selection. Compare both total points and three-frame support at shared angular tolerances. Check a known room and score lost coverage alongside error. An unstable walk must still warn, and excluded pixels must stay excluded.

The lead owns bounded frame batches, ordered parallelism, patch alignment, landmark quality and integration. One worker optimizes exact descriptor matching, a second optimizes the triangulation search and a third scores the saved rig reports independently. See the [handoff and replay](phase-4.5.md). Stop for review before Phase 5.

## Phase 4.6 review

The user approved improving low-texture coverage and long-distance pose consistency before Phase 5. The lead owns the revisit search, verification, final camera solve and integration. Three workers own sparse corner recovery, image coverage scoring and held-out pose scoring. Use the same prepared frames, calibration and masks as Phase 4.5. Check short and long gaps separately, including the worst tenth of pairs. Exclude direct training pairs and check a closed walk with known geometry. A repeated pattern with inconsistent depths must be rejected. See the [handoff](phase-4.6.md). Pause before scheduling Phase 5.

## Phase 5 review

The lead reproduced a break, integrated snapshot reuse, camera alignment, distant return checks and track merging, then replayed the combined solver. Three workers owned fixed-boundary refinement, independent scoring and Studio diagnostics. The [repair handoff](phase-5.md) records the negative controls, the short section, the full walk and the remaining accuracy gap. Stop for review. Automatic gap discovery, interactive editing and merging separate visits remain open.

## Performance and Studio checkpoint

Three workers handled the benchmark harness, person masks and the Studio runner. The lead integrated these paths with the CPU solver, implemented the Metal and Vulkan matchers, and used focused reviews to guide profiling. Recheck the [shared scoring rules](../benchmarks/README.md) before tuning. Preserve the original frames and masks for the cross-tool comparison. Evaluate any new masks separately.

### Optimization experiments

After the sparse pipeline works, use the profiler to choose one expensive stage. Give two workers the same baseline and different hypotheses, such as row storage versus `@derive(std.SoA)`, or scalar versus SIMD scoring. Give a third worker the unchanged reference and difficult inputs. Keep alternatives isolated, time them one at a time on the same hardware and rerun end-to-end before adopting a change. Keep the simpler implementation if the improvement disappears or accuracy, coverage or memory regress beyond the agreed limits.

Record the hypothesis, commands, result and decision in the private experiment directory so later agents can build on negative results too. Keep comparisons of prepared inputs separate from complete capture-to-export workloads.
