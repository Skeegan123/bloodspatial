# Connecting repeated visits in an X5 walk

The final run connected **2,831 of 2,832 measured interior positions in 21 min 5 s**. Eighteen returns constrained the trajectory and 5,180 landmarks connected different visits. A separate exterior recording failed before the return stage. See [interior results](#interior-runs-from-video), [the exterior failure](#independent-exterior-run) and the [Spirula comparison](phase-6b4-comparison.md).

## Reproduce the run

Build the [release CLI](../README.md#reproduce-the-five-photo-run) with the pinned compiler. Follow the [X5 requirements and flags](phase-6b3.md#run-from-the-recording). Use a new, private output directory. The video, prepared images and masks stay local.

```sh
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
/usr/bin/time -l python3 apps/cli/walk.py "$VIDEO" "$WALK" --binary bin/bsfm \
  --threads 8 --decoder videotoolbox --mask x5 --step 19 --loops --retries 8
python3 apps/cli/spatial.py verify "$WALK/project"
python3 apps/cli/spatial.py poses "$WALK/project" > "$WALK/poses.json"
python3 apps/studio/match_map.py "$WALK/project" -o "$WALK/map.json" --html "$WALK/map.html"
```

The timing command above uses macOS. Stop timing after the walk command. Verification, reports and [comparison with Spirula](phase-6b4-comparison.md) are separate operations.

For long dual-lens recordings with usable X5 telemetry, `--loops` enables whole-walk retrieval, joint adjustment and landmark fusion. The native solver still handles at most 256 rig positions per invocation. The adaptive driver connects many such sections. Without the inertial model the visual section graph retains its existing return check. A short single-section solve uses the existing rig path.

## Read the evidence

* Start with `measurements.json`. Check the original source indices, omissions, extra measurements, successful and failed solves, elapsed times and retained bytes. A failed round has its own `attempt-*/rejected.json`. An omitted exposure remains in the capture history. A failed solve cannot replace an accepted revision.
* In the pose export, `loops.distributed` reports the extra image searches. Its `appearance` counts cover proposals retrieved independently of the current position estimate. Each `loops.attempts` entry identifies the actual rig slots, joint result and any disjoint checks. `accepted` means the visit constrained the camera path. `fused` means it contributed measured landmarks after the poses were fixed. Either can happen without the other. `expanded_from` identifies a larger check around an earlier visit.
* Follow a trial's zero-based `fusion_index` into `fusion.visits` for its cross-visit proposals, support, additions, extensions, merges, conflicts and rejections. A merge turns two local points into one landmark. `fusion.visit_tracks` and `visit_observations` count the resulting unique tracks and measurements once, even if several visits helped.
* The Studio map shows **attempted** pairs. The [comparison reader](match-comparison.md) counts every pair sharing a saved landmark, including indirect links. A large number of matches from rejected hypotheses can coexist with few surviving links. Compare the same source timestamps wherever possible.
* A track spanning a long absence can cross many time boundaries. `min_crossing3` counts all such three-view tracks. After cross-visit fusion, `min_local3` and the driver's `min_cut` require actual neighboring observations at most 12 positions apart, the wide local matching range. The publication floor is 20. The map also reports a narrower five-position diagnostic.

## How a return earns a constraint

The original wide return search can give the driver an initial correction. For shorter visits the driver selects one well-supported exposure per second where possible. It searches both nearby camera centers after a detour and similar masked images across the entire recording. The second search pools gradient directions over a spatial grid, subtracts each occupied cell's temporal mean, and compares compact signatures in both lens orders. Eight seeded random-hyperplane tables restrict lookup to a small neighborhood in each sorted table. The number of candidates grows with duration. Neither search allocates a dense frame-by-frame matrix.

Both routes require patch matches at a second pair of exposures. Selection spreads proposals over time and location. Scores only decide which checks to run. The native solver reconstructs eight positions per visit and can swap the matching partners of the two lenses across visits. Camera calibration, masks and detector indices stay in their original order.

Each model needs at least 20 spatially distributed landmarks with two or more measurements per visit, at most 0.15° angular residual and at least 2° first-to-last parallax. Check each arm in its own local section and measure disagreement around the full cycle. For a pose correction, reconstruct two disjoint camera groups independently. If alternating exposures lack support, try a partition chosen by how many measured tracks can be seen from both groups. Disagreeing estimates block the correction. A second global adjustment starts from the original pre-return poses with the corroborated visits together. It keeps the same inertial, visual holdout and local motion checks, and must improve each return and pass every cycle. On failure the previous trajectory survives.

If a short visit lacks enough split-camera evidence, the driver can check it against **two different section clouds**. A contradictory check still vetoes it. Match each crossing track to one unambiguous detector owner per arm. Exclude overlapping tracks and repeated claims. Use the separately measured section coordinates to predict every ray in the other section in both directions. The joint solve supplies the transformation between the two gauges. Its point coordinates never enter the prediction.

Require at least 20 such track pairs with angular spread on both sides. Each needs an additional observation beyond its matched detections and at least ten pairs must include a camera outside the joint solve. These counts are in `section_support`. Local owners must have residuals at most 0.20°. The cross-prediction bound of 0.50° allows error from both reconstructions. The extra measurements are absent from the joint return solve but participated in the local sections. This is an internal check.

Try the new constraints together, protecting every previously accepted one. If a new constraint gets worse, exclude it from a single retry. If an existing constraint gets worse, try removing the shortest new interval enclosing it. Record each attempt, including the excluded indices. Keep the previous poses if the retry fails any gate.

A full joint model can still supply fixed-camera point candidates if it passes the final cycle and has no contradictory independent check. For a short visit with at least 80 strict tracks, at most 1% cycle shift, 0.5° angle and a 1.05 scale ratio, the driver can try extending the two arms to 16 positions each. This extra solve contributes only to the landmark check.

## What reaches the cloud

The coordinate convention remains world-to-rig `R, t` with camera center `-Rᵀt`. Scene scale is arbitrary. Physical sensor offsets stay fixed in the rig. Raw measurements are pixel centers in the side-by-side lens image. Fusion checks the exposure names, masks, calibrated cameras, feature identities and detector ranges. It retains only candidate owners across section boundaries, finishes the normal join checks, then fits crossing tracks in the common frame.

For already verified local tracks the robust point fit uses the full angular tolerance as its loss width. If the fit leaves a ray outside the tolerance, a short Lawson reweighting pass gives higher weight to large angular residuals. The accepted point must still explain **every** measurement with positive depth, sufficient parallax, valid projection and at most 0.25° residual. Existing two-view points keep the tighter 0.1° and 5° requirements.

Cross-visit proposals must have measurements at two distinct positions on each side. A repeated detector has one owner. Reject conflicting claims, duplicate positions and extensions that invalidate earlier rays. Require at least 20 independent strict crossing tracks after refitting in the common frame, with support spread in two angular dimensions on both visits. Otherwise keep the local tracks. Exact visual aliases remain possible.

## Cost of retries

For an indexed X5 hardware decode with masking, a single decoder prepares the next batch while Vision masks the previous one. A failed seek retries sequentially and both source clocks must match before any batch can be published. The timed command includes the overlap once. Do not add overlapping stage durations without subtracting `overlap_s`.

One invocation can reuse its demuxed packet index, prepared-image checks and masked scout descriptors. Changes in file identity, size or modification metadata invalidate these entries. Final publication reads and hashes the images again. Small search jobs share a cache-trimming pass, including a final pass on failure. This can transiently exceed the configured disk budget during a batch. The retained cache remains disposable.

## Development checks

Replaying the **second rejected round** from [6B.3](phase-6b3.md#full-interior-run) isolated the reason for four later rounds. All 2,831 retained cameras already registered. Three cuts had only 19, 18 and 17 three-view tracks. Holding every pose and section fixed, the reweighting step alone raised those counts to 22, 22 and 20. The same measurements yielded 512,921 three-view tracks instead of 488,551 and 2,859,690 observations instead of 2,722,451. This diagnostic used the earlier loss width and no cross-visit fusion. The final workflow also changes the loss width and fits the returns.

A trial matching nearly 4,900 extra image pairs around proposed returns yielded only 112 additional tracks. The driver instead spends extra checks on longer windows around visits with independent geometric support. In a separate 180-position preparation test, a second simultaneous decoder saved 4.4 s while each reader could peak at about 2.3 GiB. The driver keeps one reader.

## Evaluation protocol

Run the interior development video from scratch, then run the independent exterior recording once with the same executable and options. Keep failures, retries and disconnected or omitted exposures in the accounting. Compare against the [previous full command](phase-6b3.md#full-interior-run), including time for preparation, solving, retries and publication. The earlier measurement predates the sparse ordering optimization at the end of 6B.3. A change in full command time includes that change too. Neither run flushes operating system caches.

For the interior, use the same 142 source timestamps shared with an external SLAM-assisted estimate. Fit a similarity to alternating camera centers and score the other half. The targets are at most 0.60% center RMS relative to reference span and 1.5° first-lens rotation p95. With a separate fit on the first quarter, aim for at most 1.10% last-quarter RMS. These measure agreement with another estimate. The solver never reads it. Check image coverage and repeated observations on the original step-19 grid, because extra samples can increase the raw point count. Count both 10–60 s and at least 60 s returns.

## Interior runs from video

The final workflow saved **7 min 4 s (25.1%)** over 6B.3. All three runs used the original 39,791-frame video on the same Mac with Blood 0.0.19, eight CPU threads, VideoToolbox, X5 masks and opt-in loops. The first 6B.4 run preceded the reciprocal check. The final run used a fresh project, starting from the original recording with the same native release binary. A low-priority transfer of previously prepared inputs to a second machine overlapped part of the final run. The timings are single observations.

| Whole command | 6B.3 | First 6B.4 | Final 6B.4 |
|---|---:|---:|---:|
| Selection and setup | 6.76 s | 6.34 s | 7.19 s |
| Initial preparation | 520.91 s | 443.94 s | 448.66 s |
| Import | 22.12 s | 15.63 s | 16.55 s |
| Additional measurements and insertion | 146.36 s | 18.10 s | 18.32 s |
| Solve rounds including failures and publication | 991.86 s | 748.93 s | 773.78 s |
| Through save | 1,688.11 s | 1,233.24 s | 1,264.58 s |
| External wall time | 1,688.81 s | 1,233.89 s | 1,265.25 s |
| Driver peak RSS | 4,298 MiB | 1,062 MiB | 1,239 MiB |
| Largest child peak RSS | 2,382 MiB | 2,332 MiB | 2,355 MiB |
| Retained including attempts and caches | 14.88 GiB | 13.59 GiB | 13.60 GiB |

Final preparation spent 437.87 s decoding and writing images, 102.75 s masking and 8.25 s hashing. Masking overlapped extraction for 100.23 s. The reader itself was slower than the earlier 421.05 s. Memory figures are separate high-water marks. The driver peak includes the benefit of the earlier sparse ordering change.

The final first round spent 431.40 s on 23 section solves. As in 6B.3, two sections failed. An overlap endpoint at source frame 11,077 remained registered by a neighbor. The workflow extracted 76 additional pairs and omitted frame 30,609 from the connected trajectory. Round two took 342.38 s, reused 13 section reports, ran eight fresh section solves and made 185 native return checks. Revision 3 retained **2,831 of 2,832 measured positions**. The earlier six-round result retained 3,067 of 3,068.

The original 2,756 source indices, paired lens clocks and 11,024 initial image and mask hashes matched 6B.3. Both 6B.4 projects passed verification across all four revisions. For the two 6B.4 runs, every lens image, effective mask and source clock matched across all 5,664 lens exposures, including the 152 inserted images and both original images of the omitted position.

| Interior geometry | 6B.3 | First 6B.4 | Final 6B.4 |
|---|---:|---:|---:|
| Pose constraints from returns | 1 | 5 | 18 |
| Landmarks fused across visits | 0 | 4,452 | 5,180 |
| Total saved points | 914,450 | 846,631 | 846,268 |
| Tracks observed at 3+ positions | 565,867 | 512,295 | 512,085 |
| Total observations | 3,188,095 | 2,870,480 | 2,871,679 |
| Median angular residual | 0.0493° | 0.0537° | 0.0538° |
| P95 angular residual | 0.1725° | 0.1728° | 0.1732° |

Final fusion started with 1,151,050 points and reported 237,031 merges, 67,751 rejections and 5,448 conflicts. The 5,180 cross-visit tracks have 46,742 measurements. Every rig had at least 53 observations but five individual lens images had none. Support ranged from 88 to 4,270 tracks across the 18 joins. Long connections lifted the minimum crossing count to 2,232. Requiring local measurements dropped that minimum to **20**, exactly the publication floor. The narrower five-position check had a minimum of 17. Improvements in trajectory agreement therefore coexist with fragile local support and slightly higher angular residuals.

## Coverage and return accuracy

On the same 2,094 original timestamps shared with 6B.3, 291,251 tracks retained at least three observations after restriction, up from 276,477. Those tracks had 1,208,218 observations on this grid, up from 1,118,156. Divide each original lens image into 32 × 32 cells and count observations on tracks supported by three positions anywhere in the walk. Occupancy changed little, from 533,107 cells to 534,030. More repeat observations need not imply much new surface coverage.

Of 41,832 directly attempted pairs, 437 pairs 10–60 s apart and 342 pairs at least a minute apart shared 20 or more saved points. Counting all co-observations, including indirectly linked pairs, gives 890 and 374 respectively. Only 16 distinct five-second intervals contained an endpoint of these longer links. Of 2,550 three-view tracks spanning a minute or more, 2,540 had two observations on each side of a gap of at least a minute. In 6B.3 no saved point spanned a full minute.

The distributed search checked 1,326 image sites. Twenty extra proposals came from the appearance search. None of those additional proposals produced an accepted pose constraint or a fused group on this recording. The successful constraints came from the earlier wide search and the search near the estimated path.

In the first run, 28 visits passed the main geometry check but lacked support in one or both disjoint groups. The extra section check identified 14 candidates. Trying all 14 increased the loss of an earlier short return. Removing one enclosing constraint preserved all five earlier returns, giving **18 pose constraints**. All cycles passed. On the 2,550 held-back local triplets, p95 rose from 0.1577° before adjustment to 0.1613° after it. No triplet failed the geometry gates. Replaying the existing visit windows gave 5,180 shared tracks from 12 groups. The fresh final run reproduced those counts and the trajectory scores below.

| Same 142 timestamps | Held-out center RMS | Last-quarter RMS | Lens 0 rotation p95 |
|---|---:|---:|---:|
| 6B.3 | 0.553% | 0.949% | 1.41° |
| First 6B.4 interior run | 0.486% | 0.477% | 1.00° |
| Final 6B.4 | 0.462% | 0.447% | 0.75° |

Across all 199 timestamps common to the final walk and the reference, 2,398 correspondences in 34 lens pairs at least a minute apart gave median angular discrepancies of 1.676°, 1.306° and 0.479° respectively. The final p90 was still 2.77°. These correspondences came from a separate reconstruction and do not cover all returns. See the [comparison protocol](phase-6b4-comparison.md).

## Independent exterior run

**No connected result.** The frozen interior executable and options were applied once to a different 21,086-frame recording. Of 1,208 initial positions, 1,110 came from the regular grid. The first round rejected the join between sections 3 and 4. Only 34 of 48 positions agreed and the p95 center discrepancy was 61.91% of overlap span despite a median of 0.11%.

Eight retries added 622 measurements. The driver omitted one unregistered exposure at index 11,759 and retained both adjacent source frames. Several later overlaps still disagreed. In the last round of 1,829 positions the join between sections 10 and 11 had only 10 of 48 inliers, median center discrepancy 7.80%, p95 34.92% and p95 rotation discrepancy 1.832°. No trajectory was published and the run never reached the distributed return stage. The exterior had no trajectory to score against an independent reference.

The failed run cost 837.83 s wall time including 239.80 s of preparation, 102.47 s for insertions and 485.29 s in solves. It retained 10.72 GiB for all attempts, including 3,660 lens images and their masks. Driver and largest child peaks were 340 MiB and 2,362 MiB. Keep the final `attempt-8/rejected.json` alongside the earlier attempts. A visual audit found an overlapping exposure where one section relied on 112 cloud observations while another used 50 observations on the opposite lens. Test sky exclusion before interpreting this as a section boundary problem. This does not establish the cause of every failed join.

## Regression checks

* The [house replay](../benchmarks/project_replay.py) registered 256 of 256 positions with 130,024 points. After a one-lens mask edit the cached and fresh solutions matched at 130,020 points. Earlier solutions verified after cache eviction.
* The [five-photo Fountain-P11 run](../README.md#reproduce-the-five-photo-run) registered all five cameras with 13,425 points, 41,102 observations and 0.08185 px median reprojection error.
* The [synthetic fusion check](../benchmarks/check_fusion.py) preserved 25 landmarks across 4,097 positions, including all 28 joins and 102,425 observations. This exercises the archive and measurement indices without testing real-image registration.
* The [Studio doorway check](../apps/studio/README.md#replay-the-safety-check) repaired the connected case, reused the unaffected side after a mask edit and rejected the lookalike rooms without publishing a result. In a separate project, masking both lenses at one position caused a real solve failure and left the index unchanged. The earlier solution and mask edit survived reopening. Retrying from the earlier revision reproduced 24 registered positions and 10,811 points.
* The CPU release rebuilt byte for byte with the same executable name. These runs do not measure GPU feature matching or establish performance on other hardware.
