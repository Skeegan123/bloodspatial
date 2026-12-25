# Phase 3 review

**Historical baseline.** The [Phase 3.5 review](phase-3.5.md) compares this original solver with the current build. The [replay instructions](../README.md#reproduce-the-five-photo-run) use the current build.

## Five calibrated photos

The solver received the five [fountain-P11](../datasets/README.md) photos and shared calibration. Only the evaluator read reference poses. All ten pairs verified. Joint refinement produced 3,921 points with 12,534 observations. A second release run produced a byte-identical PLY on the same machine.

| Check | Initial target | Observed |
| --- | ---: | ---: |
| Cameras in one component | 5 of 5 | 5 of 5 |
| Tracks seen in at least three views | ≥ 50 | 2,453 |
| Median reprojection error at 1536 × 1024 | < 2 px | 0.202 px |
| Median relative rotation error across ten pairs | < 2° | 0.0502° |
| Center RMSE after one similarity alignment, divided by reference span | < 5% | 0.0354% |

The 95th percentile pixel error was 0.951 px. The cloud outlines the fountain and textured wall. Smooth surfaces, the base and ground are much sparser. Good camera alignment says little about dense coverage or metric scale.

**Negative control.** With a black mask over the entire middle image, registration fell to 4/5. Studio kept the image selectable and correctly omitted its pose. The median pixel error improved to 0.166 px. The evaluator still failed the run on coverage. To replay, use a separate copy of the inputs with a black 3072 × 2048 mask at `masks/0005.png`. Expect CLI status 3 and scorer status 1.

## Light reference comparison

Both methods used the same five original images and fixed intrinsics. COLMAP 4.2.1 used CPU SIFT with a 1536-pixel extraction limit, exhaustive matching and incremental mapping. Blood used half-resolution photos, two detection scales and upright gradient descriptors. The same evaluator measured the resulting poses.

| Method | Registered | Sparse points | Median relative rotation | Center RMSE / span |
| --- | ---: | ---: | ---: | ---: |
| Blood SfM | 5/5 | 3,921 | 0.0502° | 0.0354% |
| COLMAP | 5/5 | 7,800 | 0.0469° | 0.0305% |

COLMAP recovered about twice as many points and had slightly smaller pose errors. Point counts depend on detector settings and track filtering. This single example cannot establish general accuracy or relative speed. Reproduce the optional comparison with NumPy and `pycolmap==4.2.1` using `python3 tools/evaluate/colmap_reference.py runs/colmap-check`.

## What we learned

- **Runtime.** One serial release replay on an Apple M4 Pro took 0.96 s wall time with 108.25 MiB peak resident memory as measured by macOS. This includes CLI export and excludes download, reference scoring and Studio packaging. The binary was 1,462,129 bytes. Feature extraction and matching took most of the measured compute time. This is a local observation with warm files.
- **Blood.** The CPU implementation uses double precision for geometry and pose solving. Seven focused tests cover projection, degeneracy, masks, noisy matching, track merging and refinement. The [track model](../packages/sfm/src/tracks_tests.blood) exercised the actual merge operation across 413 reachable states and 9,912 transitions for three views with two detections each. Both allowing conflicts and refusing every merge failed in isolated mutation checks. This proves the two merge properties only for that finite model. Accuracy rests on numerical checks and independent reference data.
- **Coordination.** Independent feature, pose and evaluation work could proceed against small agreed interfaces. Separate Blood stores helped concurrent tests, but a partial file in another package could still block workspace loading. Use an isolated checkout for changes that leave the source tree temporarily incomplete. The lead integrated the mapper and verified the saved run and rejected-view behavior.
- **Recommendation.** Inspect the reprojection overlays and test a second calibrated scene with larger rotations or weaker texture before expanding the solver. The current descriptors assume roughly upright views, registration requires a verified relative pose to an existing view, and the mapper keeps one connected component.
