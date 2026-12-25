# Selecting fewer exposures and checking revisits

The [interior experiment](#interior-experiment) recovered the full walk at 3,850 positions, down from 6,293. It missed both drift goals. Keep the dense result for work that depends on accuracy over distance.

A position is a synchronized pair of measured lens images. Count each distinct source timestamp needed by the planner, revisit search or solver once, including failed attempts. Repeated attempts still cost time. Video decoding may advance through many more frames to reach these positions.

## Try a sparse selection

Use the [long-walk setup](phase-6b.md), the [release build](../README.md) and a fresh destination for each replay. Keep the original preparation and any accepted project. Supply a private video and its matching preparation. The development walk started at source index zero, sampling every 19 frames through the end. All stages used two 1,024-pixel lens PNGs and their original masks, with the X5 recipe and padding 14.

```sh
python3 benchmarks/walk_replay.py "$ORIGINAL" runs/original --video "$VIDEO"
```

Stop when the project succeeds. The following commands are for **rejected** runs. A nonzero exit with a rejected `poses.json` records measurements for replanning. A crash or an unreadable input does not qualify. Use the same camera model, mask parameters, decoder and binary. Add an existing matching preparation with another `--reuse` to hard-link its checked PNGs. Never edit a shared PNG.

```sh
python3 tools/walk_infill.py "$ORIGINAL" runs/original/poses.json runs/pilot.json --targeted
python3 tools/long_insv.py "$VIDEO" runs/pilot-images --indices runs/pilot.json \
  --reuse "$ORIGINAL" --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 benchmarks/walk_replay.py runs/pilot-images runs/pilot --video "$VIDEO"
```

The normal infill command remains available. With `--targeted`, inspect the **first** candidate counts from adjacent and two-step matches across all original intervals. Keep a gap unchanged when there are at least 400 direct candidates and 120 on either spanning two-step edge. Otherwise add up to two exposures when the direct count is below 100 and up to one elsewhere. Subdivide on the existing infill grid. In a three-part gap prefer the side with the weaker two-step link. These counts only schedule measurements.

```sh
python3 tools/walk_infill.py "$ORIGINAL" runs/original/poses.json runs/retry.json \
  --targeted --after runs/pilot/poses.json
python3 tools/long_insv.py "$VIDEO" runs/retry-images --indices runs/retry.json \
  --reuse runs/pilot-images --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 benchmarks/walk_replay.py runs/retry-images runs/retry --video "$VIDEO" \
  --windows-from runs/pilot/poses.json
```

Each `--after` must match the previous source and index list exactly. If a section failed to register, expand the intervals where registration stops or resumes, including one neighboring interval on each side. For a rejected overlap, `--all-sections` also counts three-view landmarks spanning each cut inside the locally registered sections. Insert one available exposure at a cut below 20 and up to two below 10. Include missing boundaries in failed wide replacements with at most 5% missing. If the overlap contains no reported weak cut, fill that overlap. Inspect the diagnostic before adding another pass.

`--windows-from` preserves successful intervals whose measurements did not change. It rebalances modified and rejected windows, keeping at least 36 common positions in their original order. Normal overlap is 48. If the window count changes or any boundary moves by more than 12 slots, keep all previous source intervals when they still fit within 256 positions each. Otherwise replan all windows. The full actual intersection must pass the [geometry and fusion checks](phase-6b.md). Only the partition is reused. The CLI recomputes sections when solving a new project.

## Inspect connections

```sh
python3 apps/studio/match_map.py "$PROJECT" -o runs/map.json --html runs/map.html
python3 benchmarks/walk_density.py runs/original/project "$PROJECT" "$DENSE_PROJECT"
```

The offline report separates counts of candidate matches from landmarks in the saved reconstruction. Select a cut on the graph or slider. Cut 42 lies between Studio frames 42 and 43. Pair and source indices in JSON begin at zero. A local link spans the cut between successive observations of the same track separated by at most `--max-gap` selected positions (default five). Nonuniform samples make that a variable duration. The relative score divides by the median of up to 12 surrounding cuts on each side, excluding the selected cut. A support dip is a place to inspect. Zero final shared landmarks alone cannot tell whether a pair was attempted or rejected.

For comparable density, the first project defines the ordered exposures. Verify the archives and compare only runs containing that entire selection with identical lens identities, source times, recorded PNG hashes, effective masks and calibration. Count a track as observed on three originals only if three such positions survive after excluding all other observations. Extra images still influence the fitted scene, so this measures support at common timestamps across different input selections.

## Opt-in revisit search

Add `--loops` to `spatial.py solve` or `walk_replay.py` for a long dual-lens project. The default solve stays independent. Keep a no-loop revision for comparison. A failed proposal leaves the no-loop graph in place. A failed solve does not append a revision.

1. Search at most 72 existing positions, spreading them across the walk and sampling both ends more densely. On each lens, mask out invalid patch neighborhoods before selecting up to 96 corners from a 320-pixel thumbnail. Test both lens orders, distinctiveness, roughly consistent image displacement and coverage on both sensors. Require separation of at least one section and an eighth of the route by index. Temporal endpoints are ordinary proposals. A strong image score alone cannot move cameras.
2. For at most three distinct proposals, run the native matcher on every pair of two 16-position snippets. Require registration of all 32, valid scales and at least 20 distinct cross-visit landmarks seen twice or more on each visit. Each must have known feature identities, worst residual at most 0.15° and at least 2° of first-to-last ray parallax, excluding nearly opposite rays. Require distributed bearings, at least three supported cameras per visit and meaningful motion. The independent solve supplies a candidate relative similarity. Its landmarks are diagnostic only.
3. Check both visits against their local section and the no-loop graph. Poses map world coordinates into rig coordinates. Two fits map the independent solve into the uncorrected global gauge, one from each visit. Disagreement must be at most 10% of the intervening route span, 10° and a scale ratio of 1.35. Never constrain the endpoints to share a center or orientation.
4. Split the four most supported cameras per visit across two more native reconstructions. They have no exposures in common with one another. Each needs at least 20 strict landmarks seen by all four cameras. Compare both corrections to each other and to the primary estimate. Allow at most 10% of local return motion, 1.5° and a scale ratio of 1.1.
5. Offer the primary model to the existing similarity graph. Require that both visits remain linked after graph pruning, every previously used control survives, all required joins pass and the adjusted route still agrees with the visit model. Use at most one loop. Reproject and check the fused sections as usual. The match map reports the loop evidence separately from landmarks in the final cloud.

**An exact visual copy can fool the search.** In a generated repeat-room test the same wall and local paths with 4 units of discrepancy failed the cycle check. A 0.6-unit discrepancy (8.49% of route span) passed the primary check. A second group that sees a different offset vetoes that alias. If every group sees the same copy with the same offset, the available evidence may be insufficient. The checks reuse scene content, even though the two confirmation solves use disjoint cameras. Sparse scouting can miss returns, and swapped-lens or rotated content may fail native registration. Inspect the saved trajectory before relying on an opt-in correction.

## Interior experiment

This walk is development data. Use the [previous measured result](phase-6b1.md#full-interior-recovery) as the baseline. The predeclared goal was at most 3,200 distinct positions including all 2,095 originals. Require every selected position measured, distributed join support of at least 20 three-view tracks, at least 20 such tracks across every final cut and eight observations per view. Target a p95 residual of at most 0.20°, at least 120 retained three-view tracks per selected position and native peak RSS below 2 GiB. Compare separately against an independent trajectory, aiming for held-out center RMS within 2.5% of span and last-quarter RMS within 7% after aligning on the first quarter. No reference pose, inertial reading, endpoint equality or synthesized camera enters the solve.

| Measured positions | What was observed |
| ---: | --- |
| 2,095 | Original solve rejected. Five of 15 sections fully registered. |
| 3,174 | Added 1,079 positions from original pair counts. Three of 22 sections failed. |
| 3,190 | Added 16 near registration boundaries. A new partition lost a previously complete section. Keeping every prior boundary also failed. Preserving only unmodified successful windows registered all sections, then rejected the join between sections 13 and 14. |
| 3,199 | Nine more positions at seven local support dips. A section still missed one camera. |
| 3,207 | All windows registered, but the 15/16 join failed and its wide retry missed a camera. |
| 3,216 | All 21 local joins passed. Global support and independent trajectory checks failed. |
| 3,824 | Added 608 positions in neighborhoods of weak three-view support. All 27 sections registered. One of 26 mandatory overlaps still failed, including both wide retries. |
| 3,850 | Filled that overlap and the remaining weak cut with 26 additional positions. All 27 sections and 26 joins passed. The independent drift goals were missed. |

The 3,216-position candidate illustrates the risk of judging by local residuals. Fusion produced 862,574 tentative points including 486,410 in three or more views. The p95 residual was 0.164° and at least 67 distributed landmarks supported every join. **Five internal cuts had fewer than 20 three-view tracks** with a minimum of 12. No stride-two bridge registered fully. A joint return solve had 913 strict cross-visit landmarks, yet the two ends predicted positions differing by 42.47% of route span, 6.88° and a scale ratio of 3.21. The cycle gate rejected it. None of these camera poses are published as an accepted project.

### Reproducing the sequence of decisions

Keep rejected diagnostic files. The example below continues after the rejected `runs/retry` above. Each line depends on the preceding rejection. Stop if a run succeeds, if a diagnostic is missing or if an input differs. A later change to the solver can change the next selection. Use the same GPU decoder for preparation, CPU solver, eight threads, five offsets, pinned build and fresh projects. Replace the image reuse path with a matching dense preparation when available.

```sh
python3 tools/walk_infill.py "$ORIGINAL" runs/original/poses.json runs/third.json \
  --targeted --after runs/pilot/poses.json --after runs/retry/poses.json
python3 tools/long_insv.py "$VIDEO" runs/third-images --indices runs/third.json \
  --reuse runs/retry-images --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 benchmarks/walk_replay.py runs/third-images runs/third --video "$VIDEO" \
  --windows-from runs/retry/poses.json
```

Repeat with the next output name, adding the most recent diagnostic as another `--after`, and using that diagnostic for `--windows-from`. The fourth and fifth selections follow this pattern. When the **fused** solution fails support, `--all-sections` provides a broader diagnostic. A subsequent `--after` fills the five-offset neighborhoods of local cuts below 100 three-view tracks on the same source grid. This threshold schedules new frames. The minimum for acceptance is still 20. Start a new balanced partition for this broader expansion.

The seventh selection used the sixth rejection for both `--after` and `--windows-from`. Given the source video and preparation settings, the only planning data required for replay are the ordered source frame indices (`$INDICES`) and the prior partition (`$WINDOWS`). The partition JSON contains `status`, `source`, `count`, `source_frames` and the `start`, `count` and `accepted` fields of each section. No earlier correspondences, landmarks or poses enter the solve. Use `$PREPARED` for the existing preparation to share, or omit `--reuse` to decode the selected images.

```sh
python3 tools/long_insv.py "$VIDEO" runs/selected --indices "$INDICES" \
  --reuse "$PREPARED" --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 benchmarks/walk_replay.py runs/selected runs/selected-replay --video "$VIDEO" \
  --windows-from "$WINDOWS" --loops --binary bin/bsfm
python3 apps/studio/match_map.py runs/selected-replay/project \
  -o runs/selected-map.json --html runs/selected-map.html
```

### Measurement budget and search cost

The selections are nested. There are 2,095 original timestamps plus 1,755 new ones, or **7,700 distinct lens images and 7,700 matching masks**. The 72 search positions in the last trial are already in the selection. The independent dense baseline and its separate loop experiments used 6,293 positions. All development trials together accessed this existing 6,293-position pool. The reduced replay does not require the discarded images.

All image preparations here used the previous full preparation by hard link. The last one verified and shared 11.85 GB of PNGs in 30.21 s with no new PNG bytes. That measures reuse. A new video still needs decoding, scaling and masking. No complete from-video runtime was measured.

Selection itself was expensive. The earlier original failure took 362.69 s. From prepared inputs, the 3,174-position run took 23.84 s to import and 329.43 s to reject. The separately repartitioned 3,190 run took 23.96 s and 308.22 s. Development probes reused matching native section reports and disposable caches. The measured section and bridge times in the 3,199, 3,207, 3,216 and 3,824 probes totaled about 30, 14, 119 and 214 s respectively, excluding preparation, project setup, graph work, loop trials and fusion. These are partial costs, unsuitable for predicting independent cold runs. The final replay below starts from a frozen selection.

### Revisit results

On the dense project, 72 scouts compared 2,017 pairs. Sixteen passed the image filters before suppression. The strongest proposal was between zero-based positions 0 and 6,290. The independent 32-position reconstruction contained 4,624 tracks crossing the two visits. Of these, 770 passed the strict test. Both disjoint confirmations registered all four cameras, with 364 and 156 strict common landmarks. The three estimates agreed within 3.28% of local motion, 0.201° and 1.014× in scale. The original chain still differed by 7.15% of route span, 6.33° and 1.053×.

The original graph rejected the new constraint. The visit fits exceeded the allowed residuals after optimization. Giving a corroborated visit the total weight of a 48-position overlap broke required join 7/8, with only seven of 48 inliers. A quadratic refit also failed a visit check. Neither experimental loss is used. Two other visual proposals failed confirmation or primary support. The resulting dense camera poses stayed unchanged. On the 3,850-position selection, the strongest candidate had 913 strict landmarks but disagreed with the uncorrected trajectory by 19.55% of span and failed the cycle check. A separate negative probe of the start and middle of the 3,174-position selection registered just eight of 16 cameras. **No real loop was applied.** The generated offset return exercises successful application without equating endpoints.

### Independent checks

A separate scorer compared camera midpoints with a SLAM-assisted reconstruction of the same recording. The reference is an estimate, so these numbers quantify disagreement. None of its poses entered the selection or graph. For the 142 common original timestamps, fit one similarity on alternating samples and hold out the other 71. The late test fits on the first quarter only and measures the last quarter. Center errors use the reference trajectory span as the unit.

| Measured positions | Held-out center RMS | Late center RMS | Lens-0 rotation p95 |
| ---: | ---: | ---: | ---: |
| 3,216 diagnostic, rejected | 8.29% | 18.87% | 9.77° |
| 3,850 experimental | 4.12% | 12.07% | 8.37° |
| 6,293 baseline | 1.94% | 6.32% | 4.45° |
| Goal | ≤2.5% | ≤7% | — |

Including intermediate exposures gave 281 shared timestamps for the last two rows. The reduced and dense runs respectively gave center RMS of 3.82% and 1.76%, rising to 10.95% and 5.46% on the late test. Both comparisons favor the dense trajectory. The reduced solve lost every optional longer-baseline connection. The dense solve retained eight. This is a plausible contributor to the difference. The runs also differ in sampling, windows and track support, so attribution needs a controlled test.

The independent coverage check divided each of the 4,190 original lens images into a 32 × 32 grid. Count an occupied cell once if it contains an observation of a track seen in three or more selected positions, allowing intermediate timestamps. The reduced solution occupied 565,635 cells. Of these, 539,660 were among the dense solution's 904,489 occupied cells, retaining **59.66%** and adding 25,975 elsewhere. The rejected 3,216 trial retained 50.18%. These image cells measure the distribution of observations. A count of unique physical surfaces would require a different reference.

### Fresh replay of the selected images

Use the same release binary, eight CPU threads, five default offsets and a 512 MiB cache budget. Both projects started empty. The 3,850-position solve includes 10.56 s for opt-in loop search and verification. The earlier 6,293-position solve used the default path. Dense loop diagnostics were a separate experiment. The solve timer includes saving the checked solution. It excludes selection, image preparation, import, reopening for verification and export. Each time comes from one run.

| Metric | 3,850 selected | 6,293 baseline |
| --- | ---: | ---: |
| Project import | 27.87 s | 44.24 s |
| Solve and save | 442.23 s | 610.05 s |
| Peak native process RSS | 843 MiB | 1,756 MiB |
| Peak scratch, sampled | 2.02 GiB | 5.25 GiB |
| Durable project excluding cache, external images and export | 273.5 MiB | 614.2 MiB |
| Reopened verification | 23.58 s | 52.71 s |
| Export | 16.22 s | 37.95 s |
| Registered positions | 3,850/3,850 | 6,293/6,293 |
| Shared three-view tracks at weakest join | 185 | 343 |
| Fewest three-view tracks across any cut | 26 | 94 |
| p95 angular residual | 0.156° | 0.168° |
| Saved points | 1,259,056 | 2,642,055 |
| Observations | 4,277,623 | 10,693,648 |
| Tracks spanning at least three positions | 779,942 | 1,940,171 |
| Such tracks per position | 202.6 | 308.3 |

Four of 27 sections required wider matching. All 26 joins passed, with worst p95 center discrepancy of 2.01% of overlap span and rotation discrepancy of 0.500°. The backbone registered only three of 241 cameras. None of the 13 stride-two bridges registered fully. Fusion received 1,675,622 points, merged 359,354 and rejected 57,212 including 8,434 conflicts. Every frame index, timestamp, rotation and translation matched the no-loop diagnostic exactly. Neither revisit proposal changed the trajectory.

Every registered position retained at least 77 observations. The native sections reported 2,752,348 quality rejections and 2,861 projection rejections before fusion, counting overlapping windows separately. Reading back the 799 MB export matched all 1,259,056 tracks against the reopened archive.

The known selection used **38.8% fewer positions** and saved **27.5% of solve time**. Selection plus failed runs exceeded the dense solve cost. Although local residuals decreased, support and agreement over distance deteriorated. Keep the 6,293-position result as the stronger baseline. The experiment establishes a feasible selection for this walk and does not establish a minimum.

### Common support and failure checks

Restrict observations to the 2,095 original exposures with identical clocks, masks, input hashes and calibration. Only count a three-view track here when at least three **original** exposures see it. This stricter count differs from the grid check above.

| On the original selection | 3,850 selected | 6,293 baseline |
| --- | ---: | ---: |
| Points seen at least twice | 617,039 | 896,072 |
| Points seen at least three times | 249,215 | 324,281 |
| Original observations of those three-view tracks | 966,254 | 1,259,044 |
| Three-view tracks per original position | 119.0 | 154.8 |

The reduced map contained 32,343 attempted pairs including 512 between the two visits in the loop trials. At cut 2,469 (source index 27,993, 934.03 s) just 26 local three-view tracks remained against a nearby median of 382. The dense baseline had 46,850 attempted pairs. Its weakest cut, 1,637 (source index 11,109, 370.67 s), had 91 local tracks and 94 total three-view tracks against a nearby local median of 588.5. That agrees with the [earlier rotation disagreement](phase-6b1.md#full-interior-recovery). Both cuts are inside sections. A report covering joins alone would miss both.

Rechecking the saved 3,216-position fusion stream with the publication check rejected cut 2,460. Recomputing the local diagnostics found 88 distinct weak cuts across 95 section observations. Replanning from the saved diagnostics exactly reproduced all seven index lists and partitions. Only the last selection received an independent timed replay of the complete final CLI with a new project and cache.

### Regression checks

* Without either optional flag, the 2,043-position house replay took 217.33 s for solve and save. All positions, camera transforms, fusion counts and the held-out score report matched the previous run. The project retained 441,839 points at 0.167° p95 residual. On 264 short and 85 long held-out pairs the median errors were 0.04188° and 0.05178°.
* The 256-position storage replay retained 130,024 points. The edited revision and fresh replay after cache eviction agreed at 130,020 points.
* Fountain-P11 registered five of five cameras, with 13,425 points and 0.08185 px median residual. The generated 4,097-position fusion check retained 102,425 observations across 28 joins.
* Both maps matched the archived three-view counts at every cut. Node exercised the generated chart, slider and weak-cut navigation against a minimal DOM. Browser rendering was not evaluated. No new external reconstruction or GPU comparison was run for this phase.
