# Matching repeated visits in a dual-fisheye walkthrough

The question is whether the saved reconstruction connects separate passes through the same rooms. The [workflow](phase-6b5.md) starts from a recording. Each map cell compares two rig positions by source time. The [map reader](match-comparison.md) counts a landmark only once per pair, even with two lenses. A strong pair shares at least 20 final landmarks. A region groups the two timestamps into a pair of five-second intervals.

## What the Spirula comparison revealed

We studied [Spirula's two-stage retrieval](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/feature/PairSelection.h#L163-L271), [expansion to rig mates after verification](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/Pipeline.cpp#L2751-L2789) and [completion of existing landmarks](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/map/Mapper.h#L6440-L6518). A pair can be worth testing even if only one side ranks the other highly. A local chain can connect two views that share no recorded direct match. Spirula's [live matrix and saved match table](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/app/gui/MatchMatrix.cpp#L31-L38) also provide different information about rejected work.

In the matched Spirula model, 5,613 of 9,380 strong pairs at least a minute apart had no positive direct match in the saved table. Of the remaining 3,767 pairs, 1,125 had positive matches only between different lens indices. For gaps from 10 to 60 seconds, the equivalent counts were 12,063 of 21,416 without a positive record and 3,012 of 9,353 with only opposite-lens matches. These are associations. A saved pair record cannot identify which particular correspondences survived mapping.

Blood searches both lenses together using local landmarks. The solver checks sets of proposed links against independent groups, adjusts cameras and then looks again for measurements. This leaves the direct image matcher and its logs separate. The old standalone map displayed only attempted pairs. The new report counts all final pairs, including indirect connections. The independent benchmark already counted all of them in 6B.4.

## What was held fixed

One fresh Blood run on the original X5 video measured 2,832 rig positions and saved 2,831 in one component. The schedule, insertion of 76 positions and omission of one exposure match 6B.4. We checked all 5,664 images and 5,664 masks against the manifest for the [earlier non-SLAM Spirula run](phase-6b4-comparison.md#same-images-and-masks-different-computers). That run used all positions up front. It placed 2,780 in the main component and 2,829 distinct positions across three components. All scores below use each engine’s main component. We reused the PC output and rescored it independently of reconstruction.

Blood took **24m 47s** from the recording, up from **21m 05s** for 6B.4 on the same Mac. This includes preparation, both attempts and saving the project. The new graph stage took 214.10 s. Total reconstruction time across attempts was 997.94 s, up from 773.78 s. Spirula took 836.44 s starting with prepared images on a Windows PC with an RTX 4080. The different hardware and timing boundaries prevent a same-machine speed comparison. See [run and resource costs](phase-6b5.md).

## How much of the route is connected?

| Return coverage | Blood 6B.4 | Blood 6B.5 | Spirula |
|---|---:|---:|---:|
| Strong pairs, 10 to 60 s | 890 | 15,716 | 21,416 |
| Strong pairs using three-position or longer tracks, 10 to 60 s | 889 | 15,716 | 21,311 |
| Interval pairs, 10 to 60 s | 60 | 643 | 629 |
| Strong pairs, 60 s or more | 374 | 7,449 | 9,380 |
| Strong pairs using three-position or longer tracks, 60 s or more | 374 | 7,449 | 9,343 |
| Interval pairs, 60 s or more | 16 | 338 | 311 |
| Positions on a strong pair at least 60 s apart | 92 | 1,024 | 1,109 |
| Pairs connecting the first and last 30 s | 243 | 1,114 | 1,312 |
| Landmarks with two sightings each side of a 60 s gap | 2,540 | 20,521 | 22,241 |
| Same test on surviving measurements at 0.15° | 1,714 | 16,311 | 13,503 |
| Directly verified pairs at least 60 s apart with 20+ inliers | 438 | 438 | 5,264 |

On the same 22-minute interior recording the new map reaches 1,024 positions with a strong return at least a minute away. The five most connected interval pairs used to account for 71% of these edges. They now account for 6.6%, close to Spirula's 7.0%. This gain extends beyond the return to the starting room.

On the 2,779 common timestamps, Blood connects 9,241 of Spirula's 9,380 strong long pairs with at least one point. Only 4,799 of those exact pairs reach 20 in both. Blood has 2,650 other strong pairs. The five-second regions also differ. The models share 230, with 108 additional regions in Blood and 81 in Spirula. A similar outline on the map can hide quite different evidence.

The threshold makes a material difference. At ten shared landmarks Blood reaches 16,662 long pairs versus 15,663. At fifty it reaches 2,011 versus 4,137. At a hundred the counts are 539 and 2,008. All use common timestamps. Counting only landmarks seen at three or more positions still leaves almost the same gap at twenty.

Among those strong long pairs in Spirula with positive matches only between like lens indices, Blood reaches 20 shared landmarks on 1,407 of 2,062 (68%). For opposite indices alone it reaches 534 of 1,125 (47%). For pairs with no positive direct record it reaches 2,512 of 5,613 (45%). These are useful groups for investigating measurement density. Their camera separation, viewing direction and texture can also differ.

The strongest opposite-lens example at least a minute apart in Spirula was source frames 14,497 and 16,492, about 8m 04s and 9m 10s. Spirula shared 681 points there, 605 observed from at least three positions. Blood shared 60, all with three or more positions. These are diagnostic observations from the saved models. Neither timestamp participates in a solver rule.

## What happened to the sparse points?

| Support in each largest component | Blood 6B.4 | Blood 6B.5 | Spirula |
|---|---:|---:|---:|
| Registered rig positions | 2,831 | 2,831 | 2,780 |
| Landmarks | 846,268 | 764,058 | 1,257,553 |
| Two positions | 334,183 | 203,792 | 757,812 |
| Three or more positions | 512,085 | 560,266 | 495,489 |
| Three or more common positions | 508,709 | 556,030 | 495,416 |
| Five or more positions | 143,727 | 218,417 | 184,558 |
| Observations | 2,871,679 | 3,213,620 | 4,216,958 |
| Lens images without an observation | 5 | 4 | 16 |
| Occupied cells on three-position or longer tracks | 736,120 | 917,909 | 900,028 |
| Median / p95 angular residual on those tracks | 0.063° / 0.185° | 0.083° / 0.186° | 0.099° / 0.277° |
| Strict 0.15° unmasked landmarks | 357,709 | 382,849 | 204,639 |
| Distinct point and position combinations at 0.15° | 1,869,290 | 2,338,145 | 1,646,405 |
| Occupied cells at 0.15° | 670,987 | 846,155 | 682,076 |

Consolidation reduces the total when several local fragments become one longer track. Blood saved 82,210 fewer points and 341,941 more observations than 6B.4. Its median residual on multi-view tracks rose, and the number of landmarks passing the stricter whole-track test also rose. Four individual lens images were unsupported. Every saved rig position had support. Blood had zero masked or unprojectable measurements. Spirula had 598 mask hits, one unprojectable ray and 4,252 landmarks supported at only one rig time. The [coverage tests](match-comparison.md#check-geometric-support) distinguish a whole track passing from a subset of its observations passing. Neither is a measure of independent accuracy.

## How well do the cameras agree?

The comparison uses the [same earlier SLAM-assisted estimate](phase-6b4-comparison.md#do-the-same-pixels-line-up-on-a-return) throughout. We compared 277,723 eligible reference pixel observations at 193 timestamps shared by all three reconstructions. The first three rows give the median and p90 of per-lens-pair angular errors. The center rows give distances as a percentage of the reference trajectory’s maximum span. On the 137 shared timestamps divisible by 19, a similarity transform fitted on 69 alternating positions leaves 68 to score. The last-quarter test fits the first 34 only.

| Agreement with the SLAM-assisted reference | Blood 6B.4 | Blood 6B.5 | Spirula |
|---|---:|---:|---:|
| Under 10 s, 214 pairs | 0.064° / 0.129° | 0.061° / 0.118° | 0.057° / 0.093° |
| 10 to 60 s, 85 pairs | 0.143° / 0.667° | 0.076° / 0.232° | 0.063° / 0.102° |
| At least 60 s, 34 pairs | 0.479° / 2.773° | 0.081° / 0.288° | 0.064° / 0.091° |
| Held center RMS | 0.499% | 0.285% | 1.015% |
| Held center median | 0.283% | 0.177% | 0.282% |
| Last quarter RMS | 0.367% | 0.379% | 0.243% |
| Rotation p95 | 0.686° | 0.614° | 0.820° |

Blood’s position agreement improves even at the median. A large discrepancy in Spirula near 15m 44s affects RMS more than the median. Near 8m 28s, Blood's disagreement after aligning the first quarter dropped from 2.55% to 1.01%, with Spirula at 1.06%. Blood still trails on local angular agreement and on last-quarter RMS. On the separate two-way test covering all 142 baseline timestamps, last-quarter RMS improved from 0.447% to 0.399%. Changing the common set changes the alignment. The [acceptance criteria](phase-6b5.md#acceptance-criteria) use that fixed two-way test.

The reference has no surveyed ground truth and shares a solver family with Spirula. All development passes used this same recording. A diagnostic substitution of Spirula’s refined intrinsics at scoring time changed Blood’s long-range median from 0.0811° to 0.0807° and p90 from 0.288° to 0.312°. The cameras stayed fixed. This cannot predict the effect of jointly optimizing poses and calibration.

## Can the other cameras explain the same measurements?

The [four-pixel check](match-comparison.md#check-geometric-support) selects a landmark's widest qualifying return, freezes both sets of cameras and estimates a new point independently in each. It tests a sample chosen by the source engine. We evaluated 43,061 of 62,472 Spirula quartets and 32,060 of 47,931 Blood quartets after checking time, masks and image radius. The denominator below includes only those fitting the source cameras within 0.25°.

| Source of the pixels | Gap | Source fits | Fit in both | Incompatible | Unresolved |
|---|---|---:|---:|---:|---:|
| Spirula into 6B.4 | 10 to 60 s | 24,209 | 12,707 (52.5%) | 9,250 | 2,252 |
| Spirula into 6B.4 | 60 s or more | 10,136 | 3,735 (36.8%) | 5,546 | 855 |
| Spirula into 6B.5 | 10 to 60 s | 24,209 | 18,602 (76.8%) | 4,056 | 1,551 |
| Spirula into 6B.5 | 60 s or more | 10,136 | 8,070 (79.6%) | 1,318 | 748 |
| 6B.5 into Spirula | 10 to 60 s | 19,229 | 17,875 (93.0%) | 1,055 | 299 |
| 6B.5 into Spirula | 60 s or more | 11,426 | 10,428 (91.3%) | 806 | 192 |

For long returns changing lenses at the gap, 3,817 of 4,552 eligible Spirula quartets fit Blood’s cameras (84%). With the same lens on either side, 4,253 of 5,584 fit (76%). This makes it worth examining how often the detector, descriptor and track extension recover opposite-lens observations before loosening geometric tolerances. These are different samples from the direct pair table. A shared fit demonstrates geometric feasibility only.

## What if we give the matcher the missing pair?

After scoring, we selected four difficult pairs with no positive Blood direct record. We chose Spirula's strongest opposite-lens long return, then its strongest opposite-lens long, same-lens long and opposite-lens medium returns where Blood shared fewer than 20 points. The lens labels come from Spirula's positive direct records. No outside poses, points or correspondences entered a solve.

For each target, take four preceding selected positions, the target and three following positions from the final schedule on each side. Use the same images, masks and adaptive detector. Run the native CPU `rig` command twice on these 16 positions with `--window 15`, empty `walk_gaps` and `walk_roll` disabled. Set `walk_swap_after` to 0 for like lenses and 8 for opposite lenses. Each run checks all 64 pairs across the two groups. The target indices are 4 and 12. These isolated visual solves have no motion priors or global track growth.

| Source frames | Saved points shared by Blood / Spirula | Candidate links on target, like / opposite | Verified pairs across groups, like / opposite | Registered positions, like / opposite |
|---|---:|---:|---:|---:|
| 14,497 and 16,492 | 60 / 681 | 60 / 28 | 0 / 7 | 8 / 16 |
| 14,136 and 16,644 | 16 / 327 | 27 / 24 | 0 / 4 | 8 / 16 |
| 29,042 and 35,587 | 19 / 445 | 48 / 33 | 4 / 0 | 8 / 8 |
| 10,507 and 11,495 | 18 / 707 | 24 / 18 | 0 / 0 | 8 / 8 |

All eight target pairs failed direct verification. Neighboring pairs still joined the first two groups with opposite lenses, yielding 20 and one shared landmark respectively on those targets. The third example had four verified edges but no connected solve. The existing full reconstruction shared more points on all four targets than either isolated solve. Simply scheduling more pairs leaves failure modes in detection, descriptor matching, geometric verification and track growth. The examples were deliberately selected after seeing both outputs and cannot estimate the frequency of these failures.

## Reproduce

Use the [walk command](phase-6b5.md#scope-and-replay) and [matched input procedure](phase-6b4-comparison.md#two-timing-boundaries). Keep each video, project, image, log and interactive report private. Set `WALK` to the new run, `OTHER` to the directory containing Spirula's `result`, `INPUTS` to its exact input tree, `REFERENCE` to a separate export with source-frame filenames, and `OUT` to a new directory.

```sh
umask 077
mkdir "$OUT"
P="$WALK/project"
python3 benchmarks/match_compare.py "$P" "$OTHER/result" --source-ids \
  --html "$OUT/comparison.html" > "$OUT/map.json"
python3 benchmarks/walk_quality.py --project "$P" > "$OUT/quality.json"
python3 benchmarks/walk_quality.py --spirula "$OTHER" --inputs "$INPUTS" \
  --check-returns "$P" > "$OUT/fit.json"
python3 benchmarks/compare_walks.py "$P" "$REFERENCE" --step 19 > "$OUT/poses.json"
python3 benchmarks/compare_walks.py "$P" "$REFERENCE" --reference-pixels > "$OUT/pix.json"
python3 benchmarks/compare_walks.py "$P" "$REFERENCE" --step 19 --other "$OTHER/result" > "$OUT/fixed.json"
python3 benchmarks/compare_walks.py "$P" "$REFERENCE" --other "$OTHER/result" \
  --reference-pixels > "$OUT/joint.json"
```
