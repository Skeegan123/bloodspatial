# Phase 4.6 · Low-texture detail and return visits

The floor was an early visual check for missing geometry. Nothing in feature detection, matching, camera refinement or export classifies a floor or gives part of an image preferential treatment. This review measures the whole usable image across every sensor and time.

## How the default works

For rigs longer than 64 frames, the [detector](../packages/vision/src/features.blood) keeps the original two octaves. It then offers the best remaining fine-scale corners with response from 16 up to 64 to cells with few detections. Each 32 × 32 pixel cell gets a chance to reach one corner before a second pass tries to reach two. Masks, nonmaximum suppression and the existing image and tile budgets still apply. Detection can help faint repeatable texture. A uniform surface does not supply a position to triangulate.

The [revisit search](../apps/cli/src/revisits.blood) keeps up to 1,600 descriptors per lens from the midpoint of every four-frame block. After local mapping, each selected camera proposes at most two earlier spatial neighbors outside the window, separated by at least 16 frames from the current camera. The distance between centers must be less than half the distance traveled along the path. All sensor combinations are eligible, since a return trip can swap the front and rear views. This assumes a connected walk with usable initial poses.

- Refine patch positions first. The [camera solve](../packages/sfm/src/rig_bundle.blood) uses tracks with three or more remaining observations. Require a usable depth direction after trimming (sine of parallax above 0.01) and at least 12 such tracks at every frame. One nearly singular point can otherwise stop the entire adjustment.
- [Verify each revisit](../packages/sfm/src/rig_revisit.blood) using two disjoint local tracks. Each must predict the other's matched ray within about 2.9° and its other bearings within about 5.7°, including positive depth. Require at least 12 distinct ties spanning roughly 20° and at least one third of eligible attempts. Each track participates in at most one tie.
- Temporarily combine the paired tracks during up to nine robust bundle steps with the original anchor fixed. Refit landmarks at the resulting poses. The exported tracks keep their local identities. A long-range tie alone cannot inflate the reported support. Failed or unsupported solves retain the local cameras and report zero pose tracks.
- Studio lists accepted return pairs, their links and the number of tracks used for pose refinement. Shared exported tracks and temporary revisit links are separate quantities.

Use the X5 helper's `--local-only` or set `"revisits": false` in a rig manifest to constrain matching to the local window. Camera refinement still runs on long walks. `"adaptive": false` disables sparse corner recovery. `--high-detail` keeps its denser detector. `--raw-tracks` preserves the legacy diagnostic output. Default behavior for 64 or fewer frames and the perspective pipeline is unchanged.

## Whole-image coverage

The [texture scorer](../tools/evaluate/texture.py) groups full 32 × 32 cells by mean absolute two-pixel horizontal and vertical luminance differences, independently of detections. It uses the same pooled thirds for both runs and excludes partial cells, masked areas and the lens rim. Each cell counts once per lens and time, so counts measure coverage in images, not square meters of recovered surface. The strict check requires at least three distinct frames, every angular residual at most 0.15° and first-to-last parallax from 2° to 178°.

| X5 texture | Eligible cells | 4.5 occupied | 4.6 occupied | 4.5 strict | 4.6 strict |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low | 101,240 | 992 | 1,381 | 456 | 653 |
| Middle | 101,227 | 23,271 | 23,897 | 15,472 | 15,928 |
| High | 101,231 | 65,519 | 65,387 | 54,982 | 55,222 |
| Total | 303,698 | 89,782 | 90,665 | 70,910 | 71,803 |

The low group gained 389 occupied cells, but only 1.36% of that group now has three-frame support. There is a small loss in unfiltered high-texture coverage. On a separate 96-frame AIST Living Lab 1 equirectangular clip, both runs registered all views. Occupancy increased from 29,863 to 30,567 and strict coverage rose from 16,453 to 17,375. The low third went from 36 to 45 occupied cells, only 11 to 18 under the strict check.

## Long-distance consistency

The walk uses the same 256 masked X5 pairs at 1024 pixels per lens as [Phase 4.5](phase-4.5.md). The local window still covers the next five times. Phase 4.6 additionally searched 109 possible revisits and used 2,453 track ties across 31 pairs. The earlier COLMAP and Spirula timings used only local pairs and are not equivalent workloads.

The [pose scorer](../tools/evaluate/pose_pairs.py) uses the previously matched lens bearings and excludes any frame pair offered to either mapper, across all lenses. None of the 349 evaluation pairs were offered. The score is the median or 90th percentile across pairs of each pair's median angular Sampson error. Smaller is better. The images are shared, and these measurements cannot establish absolute pose accuracy.

| Pair separation | Lens pairs | Phase 4.5 | 4.6 local only | 4.6 default |
| --- | ---: | ---: | ---: | ---: |
| 7–12 frames, median | 264 | 0.0455° | 0.0424° | 0.0424° |
| 24+ frames, median | 85 | 0.1594° | 0.1484° | 0.0554° |
| 24+ frames, p90 | 85 | 1.2139° | 1.1797° | 0.1018° |
| 128+ frames, median | 39 | 0.5122° | 0.6440° | 0.0653° |

The local-only change regressed the longest gaps. The return ties account for most of the observed gain. Large initial drift may keep the correct pair out of the candidate set. A repeated structure that also passes multi-view checks could still create a false tie. This step cannot connect disconnected components.

## Known geometry

The [closed walk](../tools/evaluate/loop.py) renders 81 dual-lens views around a loop inside a six-meter cube, with faint bands on all faces. The camera returns to its start with a different orientation. The evaluator fits one similarity transform using all centers. Neither wall coordinates nor true camera poses enter reconstruction.

Both runs registered 81/81. Center RMS fell from 2.45 to 0.67 mm and endpoint separation from 7.94 to 0.58 mm. Median rotation error fell from 0.041° to 0.014°. Median wall distance for points with three-frame support went from 1.57 to 1.43 cm. The faint bands had 6,972 and 6,978 points within 10 cm respectively, essentially unchanged. The fitted scales were 0.929 and 0.943. These are synthetic, scale-aligned checks. They do not promise millimeter accuracy or metric scale on real footage.

## Cost and choice of defaults

The aggregate measurements use an Apple M4 Pro on macOS 27.2.1, Blood 0.0.19 release, seed 3571, working tree based on `90da9ad57684`. Elapsed time includes reading the already prepared images, building previews, all reconstruction stages and writing the results. It excludes splitting video, mask generation, scoring and viewer packing.

| X5 walk | Wall time | Peak process RSS | Points | 3+ frames | Strict points |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4.5, eight threads | 24.58 s | 0.93 GiB | 131,558 | 86,614 | 50,159 |
| 4.6, eight threads | 28.22 s | 1.03 GiB | 132,131 | 86,839 | 50,449 |

The 4.6 row uses medians from 27.68, 28.22 and 28.24 seconds. Automatic dispatch chose 14 threads and took 27.64 seconds. All four clouds matched byte for byte. All 256 times registered with support from both lenses. All 503,804 kept observations fell on allowed pixels. The CLI grew from 2,027,521 to 2,077,265 bytes.

A four-corner trial took 30.68 seconds and reached 674 strict low-texture cells versus 653 with two. It would also admit more weak detections on the way into pose estimation. The default budget was set to two corners. On the short X5 sample, adaptive detection cost 36 three-frame tracks and two strict tracks. Short rigs retain the original default. High detail remains available for deliberate denser runs.

## Reproduce

Use new output directories. The X5 footage, masks, model files and bearing archive are unavailable in the repository. To reproduce the independent synthetic check with NumPy, Pillow and SciPy installed, run the following from the project root.

~~~sh
mkdir -p bin
blood build --release bsfm.main -o bin/bsfm
python3 tools/evaluate/loop.py --generate runs/loop-46
BLOOD_THREADS=8 bin/bsfm rig runs/loop-46/rig.json runs/loop-46 runs/loop-46-result --window 5
python3 tools/evaluate/loop.py --score runs/loop-46-result/run.json
~~~

For a local X5 clip use the [capture instructions](workflows.md#insta360-x5) or replay prepared images. The following commands use the same inputs for the two paths.

~~~sh
export BLOOD_THREADS=8
python3 tools/insta360.py "$VIDEO" runs/walk-46 --every 16 --limit 256 --mask-people
python3 -c 'import json,sys; print(json.dumps(dict(json.load(sys.stdin), revisits=False)))' < runs/walk-46/rig.json > runs/walk-46/local.json
bin/bsfm rig runs/walk-46/local.json runs/walk-46/frames runs/walk-46/local --window 5
for run in local result; do
  python3 tools/evaluate/rig.py runs/walk-46/$run/run.json
  python3 tools/evaluate/texture.py runs/walk-46/$run/run.json runs/walk-46/frames --cache runs/walk-46/texture.npz
done
python3 apps/studio/pack.py runs/walk-46/result --masks runs/walk-46/frames/masks
~~~

The pose check requires a separate, precomputed archive for the same images. Its schema is described in [pose_pairs.py](../tools/evaluate/pose_pairs.py). The X5 evaluation used extra COLMAP correspondences at gaps of 7 and 12, plus both sensor combinations at multiples of eight frames separated by at least 24. The fitted thin-prism model converts pixels to unit directions. Keep forward rays with sensor z above 0.05 inside the 450-pixel central radius and require 40 valid correspondences. Supply all compared runs as exclusions to ensure a shared evaluation set.

~~~sh
for run in local result; do
  python3 tools/evaluate/pose_pairs.py runs/walk-46/$run/run.json "$BEARINGS_NPZ" \
    --exclude-run runs/walk-46/local/run.json --exclude-run runs/walk-46/result/run.json
done
~~~

The second clip uses the [AIST source](../datasets/walk.py) with 96 frames from source index 630 at stride 8, a 1920 × 960 equirectangular lens and window 5.

## Review checkpoint

All 21 tests passed in debug and release. Checks, lint and release build passed, with the previous 31 lint advisories unchanged. The new tests cover faint corners near masked and blank areas, and two visits with indistinguishable central views but incompatible neighboring depths. The existing perspective, cache, synthetic INSP and failure checks passed. The short X5, AIST and unstable clouds matched Phase 4.5 byte for byte. The unstable sample still warns about scale and the fully masked input registers zero frames.

Validation on a second real loop with repeated rooms and independent
camera references remained open. [Phase 5](phase-5.md) tested a different
failure case by removing a contiguous section from a connected walk.
