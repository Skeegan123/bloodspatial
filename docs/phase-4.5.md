# Phase 4.5 · CPU reconstruction and landmark quality

The goal was to recover useful detail on a masked 360° walkthrough at a competitive CPU cost. The previous standard run took 100 seconds. The comparison uses the same 512 prepared images and masks from the [Phase 4 walk](phase-4.md#longer-x5-walk) throughout. No point budget is fitted to another engine.

## Where the extra points came from

The Phase 4 rig detector found 1,647,382 calibrated features in standard mode and 3,298,800 in high detail. Spirula reported 1,059,393 features. These are different detectors and counts reflect different validity checks. The old rig output accepted any track with two visible projections after bundle adjustment. The robust loss downweighted large errors during fitting, but the export still included those points. Of 222,190 old standard points, 101,317 had just two observations.

COLMAP's two-view policy also matters. Allowing two-view triangulation in the same database raised its total from 63,414 to 111,945. The count supported at three or more times went from 60,188 to 60,181. Comparing the total alone rewards an engine for exporting weak tracks.

## Default behavior

- The CPU pool processes frame batches, matches independent pairs and verifies them in parallel. Commits follow the input order and each pair keeps its original seed. The exact descriptor search reuses a target row across four queries. During triangulation, the solver stops evaluating hypotheses once they cannot beat the current consensus.
- A batch targets at most 16 megapixels of decoded input or one large frame. After each batch, the matching window releases descriptors whose last neighbor is available. Long walks use five future neighbors per sensor by default. At 64 or fewer frames the X5 helper uses three and the bare rig command still tries all pairs. An explicit window of 1–63 overrides either choice.
- After bundle adjustment, collect 15 × 15 grayscale patches for tracked features in three or more frames. Reopen the original lenses in bounded batches and compare checksums with the first pass. Fit a translation against the middle observation of the track on the same sensor. Skip borders, ambiguous patches and possible moves onto a masked pixel. Keep the original detection if alignment fails. The accepted shift is at most two pixels.
- Refit each multi-view point with five iterations of robust, range-weighted line intersection. Each line starts at its own lens center. The angular Cauchy width is half the final observation limit. Poses stay fixed. The reported color remains the average of the retained original detection colors.
- Drop observations above the smaller of the configured pose threshold and 0.25°. This is about 1.2 pixels near the center of the 1024-pixel X5 lens. A track with at least three surviving observations needs one pair more than 2° away from parallel or antiparallel. For just two surviving observations require 5° and at most 0.10° error on each, about half a central pixel. A greater angle makes depth less sensitive to a given angular error. These are provisional engineering choices, especially for low-motion shots and other resolutions.
- Keep the post-solve visibility and scale checks. The report separates projection failures from quality exclusions. Studio displays the two-frame count and the number removed by the quality checks. The Python scorer evaluates stricter filters on the saved observations. No filter introduces a third view by counting both lenses at one instant.

Use `--high-detail` for weaker corners. Use `--raw-tracks` to inspect the unpolished Phase 4 output. These options are independent. The corresponding rig manifest fields are `high_detail` and `raw_tracks`. The standalone numerical entry points return the unfiltered pose solution. The rig CLI performs the final image alignment, point refit and output selection.

## Reproduce

The original build used Blood 0.0.19. For a new comparison, use the
[compiler pinned by the workspace](../README.md#build) and a fresh output
directory. The original video is outside the repository. On macOS, set `VIDEO` to a
comparable X5 capture. The commands prepare it once, then score and repeat
the sparse stage with the same working images. The timing comparison excludes video extraction, person masking, scoring and viewer packaging. It includes the CLI's file reads, feature extraction, matching, mapping, final image reread, refinement, previews and saved model.

~~~sh
blood build --release bsfm.main -o bin/bsfm
BLOOD_THREADS=8 python3 tools/insta360.py "$VIDEO" runs/x5-default --every 16 --limit 256 --mask-people --backend cpu
python3 tools/evaluate/rig.py runs/x5-default/result/run.json
python3 apps/studio/pack.py runs/x5-default/result --masks runs/x5-default/frames/masks
for workers in 1 8; do
  BLOOD_THREADS=$workers bin/bsfm rig runs/x5-default/rig.json runs/x5-default/frames "runs/x5-$workers" --window 5 --backend cpu
done
cmp runs/x5-1/cloud.ply runs/x5-8/cloud.ply
python3 -c 'import json,sys; print(json.dumps(dict(json.load(sys.stdin),raw_tracks=True)))' < runs/x5-default/rig.json > runs/x5-default/raw.json
BLOOD_THREADS=8 bin/bsfm rig runs/x5-default/raw.json runs/x5-default/frames runs/x5-raw --window 5 --backend cpu
python3 tools/evaluate/rig.py runs/x5-raw/run.json
python3 tools/evaluate/insp.py --compare-raw
~~~

The standalone [rig scorer](../tools/evaluate/rig.py) uses the standard library. It reads the measured observation errors and recomputes support, sensor centers and parallax. Its strict comparisons use first-to-last parallax between 2° and 178° and require every observation within the stated angular limit. The solver accepts any qualifying pair so a track that returns to its start can still contribute. Image coverage counts 32 × 32 pixel cells per lens and time. The script reports the CLI memory sample taken before JSON encoding. Use an external process measurement for peak RSS through exit.

The [synthetic walk](../tools/evaluate/insp.py) requires NumPy, SciPy, Pillow and FFmpeg. It renders a textured six-meter cube with known camera motion. Fit one scale to the four camera centers, then measure the shortest distance from each transformed point to the six finite faces. There is no fit to the walls. The optional raw replay uses the same images and requires identical poses.

## Walkthrough results

X5 capture, 256 paired times, 1024 × 1024 per unrotated lens, 60,000/1,001 fps sampled every 16 source frames starting at zero. Every engine used the same prepared image and mask files, with different file names where required. Five future neighbors per sensor gave 2,530 candidate matches between images. All runs registered every time and had observations from all 512 images. Count a point once even if it appears on both lenses. Reprojection statistics below cover observations on tracks seen at three or more distinct times.

| Run | Seconds | Peak GiB | All points | 3+ frames | 5+ frames | Median / p95 | Strict 0.15° |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Phase 4 standard, one CPU thread | 100.0 | 1.21 | 222,190 | 120,873 | 52,450 | 0.139° / 0.576° | 34,690 |
| Phase 4.5 default, eight CPU threads | 24.6 | 0.93 | 131,558 | 86,614 | 31,514 | 0.058° / 0.206° | 50,159 |
| Phase 4.5 high detail, eight CPU threads | 38.3 | 1.41 | 167,690 | 103,615 | 33,881 | 0.061° / 0.211° | 56,429 |
| COLMAP 4.2.1, eight CPU threads | 126.9 | 2.54 | 63,414 | 60,188 | 24,921 | 0.063° / 0.296° | 38,403 |
| COLMAP allowing two-view tracks | 140.0 | 2.54 | 111,945 | 60,181 | 24,916 | 0.063° / 0.296° | 38,392 |
| Spirula Studio 2026.11.12, GPU | 28.8 | 0.69 | 123,768 | 60,302 | 22,457 | 0.056° / 0.204° | 42,530 |

### Speed and memory

- The eight-worker default row uses medians from 24.58, 24.86 and 24.45 seconds. Eight-worker peak process RSS ranged from 0.89 to 0.94 GiB. Automatic dispatch reported 14 workers, 23.95 seconds and 0.88 GiB. With one worker it took 78.01 seconds and 0.73 GiB. Every one of these clouds was byte-identical.
- The old standard run spent 30.92 seconds extracting features and 43.42 matching. With one worker those stages now take 31.06 and 19.55 seconds. At eight workers they take 4.42 and 2.64 seconds. Mapping, including pair verification and bundle adjustment, now dominates at about 14.2 seconds.
- At eight workers the raw replay took 23.61 seconds, producing the old 222,190-point PLY byte for byte. The default does the same mapping work, then spends about 0.94 seconds on point refinement. The smaller cloud saves some serialization time. The number of input features influences matching, and the number of observations influences mapping. Throwing away output points alone cannot explain the speedup.
- The comparison uses earlier reference runs on the same Mac. A second COLMAP run took 126.44 seconds. The COLMAP two-view estimate includes the original feature, rig and match stages plus its alternate map. Spirula used Vulkan via MoltenVK with eight host threads. Its installed CLI offers CPU bundle adjustment, while [feature extraction and matching](https://github.com/harry7557558/spirula-studio/blob/667e353/src/sfm/README.md) use the GPU. Peak process RSS can miss GPU allocations. This one capture cannot establish a general speed ranking.
- Blood used the native X5 Mei projection. The other two started from a thin-prism fisheye fit to that calibration. COLMAP held it fixed and Spirula could refine focal length, rotation and axial separation. Residuals reflect each run's retained observations and its camera model. They do not measure absolute position error.

### Coverage and geometry

All 256 poses are unchanged from Phase 4 standard. The new point cloud covers 98,763 image cells at three or more timestamps, down from 116,179. At the strict 0.15° check coverage increases from 65,504 cells to 77,665. Spirula has 63,391 and COLMAP 57,144 under the same check. The solver adjusted 256,864 measurements before filtering. No kept observation landed in an excluded pixel. The masks themselves can miss people or hide scenery.

In the six previously chosen floor patches, 205 of 212 points with three-frame support were within 5% of estimated camera height of the plane fitted to the other patches. This compares with 280 of 315 previously, 77 of 77 for Spirula and 76 of 76 for COLMAP. The fraction improved while the number close to the plane dropped. Blood still misses the low-texture doorway patch at three-frame support. These small patches have no surveyed positions. Inspect high detail when floor coverage matters.

High detail recovers 289 of 312 near the floor plane, still missing the doorway. That mode also changes the poses. After a similarity alignment, the default camera centers differ from Spirula by 0.49% RMS of the trajectory span and from COLMAP by 0.51%. The two reference trajectories differ by 0.19%. On 85 image pairs at least 24 sample intervals apart, the median of per-pair median angular epipolar errors was 0.159° for the default, 0.189° for high detail, 0.128° for Spirula and 0.212° for COLMAP. These pairs were outside the matching window but reused the images and COLMAP features. The real walk lacks independent pose or depth measurements.

### Known room

The two synthetic X5 container sizes both use 500-pixel working lenses. These check the import paths and known geometry, with the same scene for both. Distances cover all exported points after scale alignment.

| Input | Mode | Points within 10 cm / total | Median distance | p95 distance |
| --- | --- | ---: | ---: | ---: |
| 18 MP | Raw | 2,109 / 3,785 | 8.21 cm | 71.15 cm |
| 18 MP | Default | 1,355 / 1,585 | 3.51 cm | 21.75 cm |
| 72 MP | Raw | 2,080 / 3,796 | 8.77 cm | 71.00 cm |
| 72 MP | Default | 1,342 / 1,571 | 4.41 cm | 21.26 cm |

The default loses good points as well as outliers. Among three-frame tracks the loss within 10 cm is smaller, from 1,192 to 1,108 at 18 MP and from 1,157 to 1,117 at 72 MP. Maximum camera position error was 1.6 mm after fitting scale. The required scale factors of 3.46 and 4.24 rule out a claim of metric scale recovery.

## Review checkpoint

Tested on an Apple M4 Pro, macOS 27.2.1, Blood 0.0.19 release build, working tree based on `90da9ad57684`. Blood and COLMAP used seed 3571. The CLI grew from 1,760,529 to 2,027,521 bytes. The timed executable and the final build have matching machine code sections and produce identical default clouds on the full walk.

- `blood test` and `blood test --release` each passed 19 tests. `blood check`, `blood lint` and the release CLI build passed. The 31 existing lint advisories are unchanged.
- Both eight-frame X5 and AIST samples registered 8/8. The unstable sequence retained its scale warning at 4/8, fully masked images registered 0/3, and missing or malformed masks failed. The 16-frame bare rig default matched an explicit window of 15 byte for byte.
- The five-view perspective Fountain cloud matched Phase 4 byte for byte. `python3 tools/evaluate/replay.py` passed cold and cached runs, invalidation, cancellation and output preservation. Offline browser checks passed for Studio, the scale warning, masks, floor patches, common point filters and mobile width.

Mapping remained the largest CPU cost. The raw replay here measured the
effect of landmark filtering in Phase 4.5. Current raw mode also disables
adaptive detection, patch alignment and revisit refinement, so a replay on
the current CLI measures their combined effect.
[Phase 4.6](phase-4.6.md) examined weakly textured
surfaces and long-gap pose consistency. The long-gap result still needed
validation on another walk.
