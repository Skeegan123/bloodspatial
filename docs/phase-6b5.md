# Cross-visit tracks on a long X5 walk

On the interior X5 recording, **7,449 pairs at least a minute apart shared 20 or more saved landmarks**, up from 374 in 6B.4. The stronger connections involved 1,024 rig positions. The reconstruction took 24 min 47 s from video, 3 min 42 s longer than the previous run. See [the full comparison](phase-6b5-comparison.md) for accuracy, masking, threshold sensitivity and remaining gaps versus Spirula.

## Scope and replay

On an adaptive dual-Mei walk longer than one native section, `--loops` can connect local landmarks across the route and move cameras before the final fit. It requires a successful visual-inertial adjustment. A failed section or inconsistent join still stops this path. Nothing in this stage selects a video frame, edits a mask or supplies a camera pose from another reconstruction.

Build the [release CLI](../README.md#reproduce-the-five-photo-run) with the pinned compiler. Follow the [X5 prerequisites](phase-6b3.md#run-from-the-recording), including NumPy and SciPy. Choose a new private directory. Preserve the project, its inputs and its retry history together.

```sh
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
python3 apps/cli/walk.py "$VIDEO" "$WALK" --binary bin/bsfm --threads 8 \
  --decoder videotoolbox --mask x5 --step 19 --loops --retries 8
python3 apps/cli/spatial.py verify "$WALK/project"
python3 apps/studio/match_map.py "$WALK/project" -o "$WALK/map.json" --html "$WALK/map.html"
```

## Acceptance criteria

Freeze the interior recording, source clocks, sample policy, masking and the [6B.4 baseline](phase-6b4.md). Count final rig pairs sharing at least 20 distinct landmarks and pairs of five-second intervals containing such a connection. Count a return landmark once if measured at least twice on each side of a gap of at least one minute. Before tuning, set these targets.

| Measurement | 6B.4 | Goal | 6B.5 |
|---|---:|---:|---:|
| Pairs 10–60 s apart | 890 | ≥3,560 | 15,716 |
| Pairs at least 60 s apart | 374 | ≥1,496 | 7,449 |
| Five-second interval pairs, same bands | 60 / 16 | ≥240 / 64 | 643 / 338 |
| Repeated landmarks across at least 60 s | 2,540 | ≥7,620 | 20,521 |
| Held pixel median, under 10 s / 10–60 s / 60 s and up | 0.064° / 0.143° / 0.479° | ≤0.07° / 0.11° / 0.25° | 0.061° / 0.076° / 0.081° |
| Fixed 142 timestamps, held center RMS / last quarter | 0.462% / 0.447% | ≤0.462% / 0.447% | 0.270% / 0.399% |
| Worst center after first quarter / rotation p95 | 2.77% / 0.75° | <2.77% / ≤0.75° | 1.014% / 0.634° |

Keep 2,831 positions connected, minimum local three-view support ≥20 and no false join on the lookalike control. Keep at least 98% of the original 512,085 three-position landmarks and 357,709 strict unmasked landmarks, with three-position p95 ≤0.19°. Aim for elapsed time within 1.5 times the prior 1,265.25 s and retained disk below 20 GiB. Reference agreement is a diagnostic. Both the external trajectory and the held pixel correspondences have their own errors and selection biases.

The angular row uses the 193 timestamps shared with both the matched model and the separate reference. The fixed trajectory check aligns on 71 timestamps and holds out 71. The last-quarter and worst-center checks align on the first quarter. Percentages are relative to the reference span. The saved cloud had 560,266 three-position tracks, including 382,849 passing the strict test. All observations were projectable and outside the masks. Median and p95 residuals on three-position tracks were 0.083° and 0.186°. Four individual lens images had no accepted observation.

## Timed run from video

The two runs used the same recording, 1,024-pixel lenses, Mac, Blood 0.0.19 release build options, eight CPU threads, VideoToolbox and X5 masks. Each started from a fresh destination. This table compares individual timings on the development capture.

| Stage or resource | 6B.4 | 6B.5 |
|---|---:|---:|
| Selection and setup | 7.19 s | 7.05 s |
| Initial preparation | 448.66 s | 445.98 s |
| Import | 16.55 s | 16.43 s |
| Additional measurements and insertion | 18.32 s | 18.42 s |
| Solve rounds and publication | 773.78 s | 997.94 s |
| Through save | 1,264.58 s | 1,485.90 s |
| External wall time | 1,265.25 s | 1,487.26 s |
| Driver peak RSS | 1,239 MiB | 4,828 MiB |
| Largest child peak RSS | 2,355 MiB | 2,335 MiB |
| Retained with attempts and caches | 13.60 GiB | 13.62 GiB |

The 2,756 initial positions matched. Decoding and writing took 434.76 s. Masking took 104.71 s including 101.95 s of overlap. The first round used 432.01 s across 23 section requests. Two sections failed. The retry added 76 measurements, omitted source frame 30,609 and reused 13 of 206 section and visit requests. It cost 565.94 s including publication. We checked lens clocks, image hashes and effective mask keys at import, omission and insertion against 6B.4. An independent audit verified all 11,328 image and mask hashes, including the omitted position. Both runs retained 2,831 of 2,832 measured positions in one solution.

The added graph stage took 214.10 s. Local indexing used 28.90 s. Visual voting and descriptor search took 13.32 s, the geometric checks 3.71 s and bundle adjustment 2.95 s. Reassociation used 64.36 s for the first pass and 72.90 s for the second. Those times already include 59.48 s of detector reads and regeneration across the two passes. Final native fusion took another 7.55 s. Driver and child peaks are separate high-water marks. This run used substantially more host memory than 6B.4.

## What changed

[Spirula’s pair selection](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/feature/PairSelection.h) lets either endpoint nominate a pair. Its [sequence and rig handling](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/README.md) and [shared tracks](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/map/GlobalTracks.h) motivated broader retrieval, neighborhood expansion and a shared multi-view fit. Blood uses its own section tracks, descriptors, calibration and joint solver. The comparison software and its outputs are unnecessary for reconstruction.

1. **Recover measured tracks.** The [native reader](../apps/cli/src/track_graph.blood) resolves a feature by measured position and frame-wide detector index. It follows the original lens order and skips detections outside the calibrated field. Cache payloads are bound to the key. On eviction it re-extracts features after checking the decoded images and masks against section identity. Overlap duplicates can contribute only once to the pose fit.
2. **Retrieve across both lenses.** Average each local track’s descriptors and normalize. [Visual voting](../apps/studio/track_search.py) learns a small vocabulary from this capture, probes two words and ranks nonlocal blocks of up to four exposures. Combine either side’s shortlist with sequence neighbors and nearby estimated camera centers. Compare track descriptors in both directions, including opposite-lens revisits. Distinctive reciprocal matches are proposals.
3. **Verify neighboring visits.** [Geometric verification](../apps/studio/track_graph.py) intersects the original calibrated rays in the current world frame. Range uncertainty increases as parallax falls. For each pair of 12-position neighborhoods, split independent owner pairs into halves. Each half estimates a local similarity and tests the other half. Require at least 20 consistent links, support from both halves, distributed bearings and a bounded correction. This similarity is only a test. It cannot directly place a camera.
4. **Refine before fusing.** [Bundle adjustment](../apps/studio/graph_bundle.py) uses world-to-rig inputs, physical lens offsets, unit bearings and inverse depth. It jointly adjusts local and repeated landmarks and interpolates pose corrections between knots, retaining the first camera as gauge. Eliminate landmark variables before the sparse camera solve. Keep one seventh of whole landmarks in each group out of this adjustment, re-triangulate them and check both local and return residuals. Reject excessive motion or scale changes and recheck the earlier independently solved visits. A rejected update retains the previous trajectory.
5. **Grow and refit.** Search near the updated 3D estimates, check descriptor agreement and depth uncertainty, and [look for additional actual detector measurements](../apps/studio/track_extension.py) on both lenses. A projected coordinate only proposes a search location. A used corner can corroborate a merge through a reverse match or a second exposure. An unused corner must win the appearance and ownership checks. The native fit requires positive range, sufficient parallax, distinct positions and every observation in the combined track. A merge cannot discard an old observation to improve the residual. Section joins are tested before this growth, and the local support test uses only measured steps at most 12 positions apart.
6. **Revisit the fused points once.** Use a provisional native fit with the same section transforms, poses and verified visits as final fusion. Pool local descriptors by surviving observation ID. Search again only in remote neighborhoods nominated by the track graph or supported by the provisional tracks. Two-view anchors require about 3° of parallax between the first and last rig centers. This pass can propose unused detections. It cannot add another camera constraint or merge two more tracks.

The pose convention is world to rig, with center `-Rᵀt`. The sensor offset is fixed in rig coordinates. Pixel coordinates use the original combined image with the right lens shifted by one image width. Scale comes from the preceding inertial solve. Keep the original Mei parameters. Substituting externally optimized intrinsics at scoring time in [6B.4](phase-6b4-comparison.md) changed the median angular error on long pairs from 0.479° to 0.476°. Joint calibration remains an open experiment.

## Reading the evidence

The project archive records the search, rejected links and holdout checks in `header.walk.track_graph`. Each row of `blocks` contains two zero-based four-position block starts, reciprocal descriptor proposals, independent geometric confirmations and proposed links after growth. The block of a track comes from its median observed position. Growth can add a link outside the original shortlist. The native `walk.fusion.graph` and `walk.fusion.extensions` counts describe final ownership and reprojection decisions. The [match map](match-comparison.md) counts connections again from the saved observations. A track proposal never increments a direct image pair’s verified inlier count.

`fusion.visit_tracks` includes tracks changed by local extensions as well as returns. Count long returns from distinct timestamps in the saved observations. The solver's `min_local3` allows up to 12 steps between consecutive measurements. The default offline map uses five. A large count across a gap in the full graph can still hide weak local support.

In the timed run, 1,108,662 section tracks yielded 860,389 distinct owners. The solver compared 26,940 block pairs and proposed 1,044,746 reciprocal links. It tested 3,176 pairs of neighborhoods with sufficient support. Of these, 335 passed and contributed 20,324 confirmed links. The fit used 169,922 observations after sampling and excluding withheld landmarks.

After the fit, 80,304 of 208,509 proposed merges succeeded. Of the others, 4,996 lacked an owner, 9,012 were already connected, 26,464 conflicted and 87,733 failed refitting. The solver added 341,599 of 638,804 proposed measurements. The archive contains 764,058 points and 3,213,620 observations. The minimum local support was 63.

### Verification of independent support

A review during video preparation found that a middle track in a short A→B→C chain could count twice within one neighborhood. Ten real landmarks split into three fragments each falsely satisfied the 20-link test. The [regression](../apps/studio/test_track_graph.py) demonstrates the failure. We changed the graph verifier to award each track one vote across both endpoint roles before splitting a neighborhood into independent groups.

The timing includes a brief local test of that correction during decoding. The graph module first loaded later, after the section and visit solves. The executable, already loaded modules, source and settings stayed unchanged. The earlier integrated replay had 336 supported neighborhoods and 20,350 verified links. The saved run recorded the corrected algorithm fingerprint and the new independent-owner count of 532,138 candidates before the minimum group size and fit tests.

A separate project replayed all 206 requests using the timed run’s checked section reports, an empty feature cache and the corrected code from the start. It reproduced all 2,831 saved views, sample identities, graph blocks, fusion counts and 747 pairs of geometry and measurement block hashes exactly. The algorithm fingerprint began with `9428f41a` in both cases. This 363 s replay includes reopening and verification. It excludes video preparation and the original section solves.

## Development checks

These trials reused the accepted sections of the same recording. They vary the correspondence and fusion policy. Counts are taken from trial clouds before the independent mask audit. They are useful for choosing a policy, and do not measure end-to-end speed or generalization.

| Trial | Shared by 20+ landmarks, 10–60 s / ≥60 s | Repeated across ≥60 s | 3+ p95 |
|---|---:|---:|---:|
| Early spatial merging | 10,754 / 4,866 | 13,302 | 0.202° |
| Conservative new detector observations | 5,942 / 2,279 | 13,047 | 0.183° |
| Wider search with all-ray refit | 13,229 / 6,046 | 18,954 | 0.185° |
| Corroboration from already owned corners | 14,413 / 6,689 | 19,404 | 0.186° |
| One more pass on fused points with at least three views | 15,645 / 7,433 | 20,279 | 0.186° |
| Also allow well-separated two-view seeds and revisit neighbors | 15,733 / 7,477 | 20,516 | 0.186° |

The early spatial merge lost too much local evidence. It left only 478,584 three-position points and crossed the 0.19° error ceiling. Keeping the verified poses and adding new measured corners recovered support without relaxing the native error ceiling. Broadening the balance adjustment at ordinary section joins also raised the error tail and reduced strict support, so those joins retained the old rule.

The integrated solver makes a single joint choice between occupied and free detections, unlike the separate searches in the last three trials. Use the fresh archive for the final counts.

### Why stop after one camera adjustment?

The confirmed graph reserved 5,190 whole landmarks from its fit. On that split, the median and p95 dropped from 0.1384° and 0.6245° to 0.1032° and 0.2611° across visits. Local median and p95 rose from 0.0565° and 0.1458° to 0.0576° and 0.1507°. These checks measure the change caused by the additional fit. They share the previous registration, features and calibration with the training observations.

A separate pilot applied a **second** camera adjustment to the provisional three-view cloud. We tested those poses with the same links as the last development trial. All the old loop checks passed. The medium and long pair counts rose from 15,733 and 7,477 to 16,007 and 7,818. Median long-gap discrepancy on external pixels dropped from 0.0861° to 0.0799°.

The extra 341 long pairs represented only 11 additional long repeated landmarks. The pilot lost 820 three-position tracks and 1,603 observations. Minimum local support fell from 62 to 58. Strict point count rose by just 26. On the pilot’s own withheld landmarks, local p95 rose from 0.1383° to 0.1399° and return p95 from 0.2065° to 0.2092°. Return loss barely improved, from 0.3020 to 0.3016. Choosing the extra step from its external score would favor this particular capture. The confirmed algorithm omits it.

### Working set

The first integrated trial kept all detections on disk at once, using 6.65 GB for the index and detector records. The revised reader builds a 565 MB local observation index, releases it, then regenerates at most one section of detector records at a time (408 MB peak here). The second pass also reads a 573 MB provisional cloud. The sizes refer to different files with different lifetimes. The raw detector pass trades more cache reads and re-detection on misses for lower peak disk usage. Scratch files are discarded when the stage finishes.

On a replay with an empty feature cache, the new graph took 253 s including 84 s re-reading or re-detecting the two sets of detector batches. The first-pass proposals and all camera poses matched the original trial exactly. The Python driver peaked at 4,739 MiB, down from 5,065 MiB on the one-pass trial. These are separate development replays with different workloads. Several arrays still grow with the total number of observations. The pair schedule, local match matrices, bundle sample, detector batches and native link files have explicit bounds. This is still a high-memory option for very long captures.

## Regression checks and remaining limits

* The 256-position [house replay](phase-6a.md#replay-the-storage-check) reproduced 130,024 landmarks and 517,616 observations. Editing one lens mask yielded 130,020 landmarks and 517,587 observations in both the cached and fresh solves. All 256 cameras registered and the project verified after cache eviction.
* The five [Fountain photos](../README.md#reproduce-the-five-photo-run) registered with 13,425 points, 41,102 observations and 0.08185 px median reprojection error.
* The [synthetic fusion control](../benchmarks/check_fusion.py) preserved 25 landmarks and 102,425 observations across all 28 joins at 4,097 positions. The [Studio doorway test](../apps/studio/README.md#replay-the-safety-check) passed repair, rejected the lookalike connection and retained prior results after reopening.
* The release executable rebuilt byte for byte. These tests exercise CPU reconstruction. VideoToolbox and the X5 mask backend were enabled for the timed recording.

More of the trajectory now has strong shared landmarks, but many returns still have fewer observations than the matched Spirula result. The [comparison](phase-6b5-comparison.md) separates direct two-frame verification, common 3D tracks and independent geometry. The same development recording guided the design. Test a different route before generalizing. A walk that cannot connect the original sections still stops before this stage, including the [earlier exterior failure](phase-6b4.md#independent-exterior-run), which was not rerun here.
