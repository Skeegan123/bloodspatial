# 6B.11 · Recheck rejected observations against the images

The strongest pairs on the long walk still share fewer points than the comparison reconstruction. A detector that is slightly off can fail to extend an otherwise well-supported track. Try to measure the displacement from the image itself while keeping all camera poses, existing observations and geometric thresholds fixed.

## Method

The native final fusion pass may request the original separate fisheye images and their masks. Keep ordinary extension priority. Visit unclaimed detections in the second list before the first list. Use at most 65,536 pairs and one attempt per detection. For a two-position seed, require three degrees of parallax and a precise original fit. This stage cannot create a point, move a camera or replace an existing observation.

For each pair, map a small tangent plane through both camera models. The differential maps pixel offsets between lenses, including in-plane rotation. Reject a poorly conditioned warp. Decode the requested images in bounded parallel batches with Blood tasks, check the feature keys and require the entire 17 × 17 patch to be unmasked. Align the measured patches in both directions. Limit the change to two pixels and the round-trip error to 0.4 pixels. Send the corrected detector position through the ordinary geometric refit. Projected coordinates alone never count as observations.

## Decision

Using the [same recording and settings](phase-6b8.md#reproduction), require at least a 2% gain in pairs with 100 shared points or 1% in those with 50 on the original common timestamps at least a minute apart. Keep all previous observations, the weakest local cut and the strict track count. Allow at most a 0.5% increase in 95th percentile angular error. A deliberately wrong 90° patch orientation must remove at least 90% of successful alignments.

On the saved interior sections, 64,093 of 65,536 selected pairs had two clear patches. Bidirectional alignment recovered 37,490 measurements. Of these, 12,105 survived the existing geometric checks. Using the incorrect rotation, 843 passed alignment and 147 survived geometry. This negative control checks orientation sensitivity. The true false-match rate remains unknown. Altering the effective masks caused a verification failure before a solution could be published.

Withhold each old observation of an extended landmark and triangulate it again using the others. On 112,716 usable tests from 113,164 measurements the median angle fell from 0.10844° to 0.10768° and the 90th percentile from 0.19834° to 0.19583°. These are conditional checks because the old observations helped select the tracks and fit the poses. Checking fixed pixels against the same poses should give the same prediction errors.

## Full runs

On the interior recording the new pass kept all 3,374,632 original measurements on 759,046 points. It extended 10,511 tracks, including 602 that now span at least a minute for the first time. Of 12,105 added observations, 5,379 connect to an original measurement at least a minute away. The weakest local cut held at 69. Five lens images still have no final observation. The check found no masked or unprojectable measurements.

| Interior measure | 6B.10 | With image remeasurement |
|---|---:|---:|
| Registered positions / measured | 2,831 / 2,832 | 2,831 / 2,832 |
| Pairs sharing at least 20 points | 11,882 | 12,370 |
| Pairs sharing at least 50 points | 3,760 | 3,940 |
| Pairs sharing at least 100 points | 1,238 | 1,314 |
| Points seen from three or more positions | 577,379 | 577,508 |
| Strict points at 0.15° | 420,871 | 421,043 |
| Median angle on tracks with at least three positions | 0.08352° | 0.08380° |
| 95th percentile for the same statistic | 0.17949° | 0.17941° |
| Seconds from original video | 1,061.66 | 1,063.69 |
| Driver peak / largest child in MiB | 4,933 / 1,181 | 4,925 / 1,345 |
| Sampled sum of resident memory in MiB | 5,367 | 5,368 |

Pair counts use the same 2,779 common timestamps at least 60 seconds apart. One long track can support many pairs. The comparison reconstruction still has 2,008 pairs at the 100-point threshold. The slight increase in median error is a cost of accepting more observations. Cameras stayed fixed, so these new links have yet to demonstrate a reduction in drift.

On the second recording all 513 positions and 182,518 points survived. The check kept the original 1,518,755 observations and gained 10,142. The weakest local cut rose from 941 to 948. Prediction on the same 256 timestamps was unchanged. The run took 145.76 seconds after 144.61. Each timing is a single run with fresh inputs, including selection, masking, retries and project publication.
