# Measuring returns with two reference views

The interior walk gained **16,969 observations on 12,189 existing landmarks**. Pairs at least a minute apart sharing 100 or more landmarks increased by 6.6%. The run took 26.67 seconds longer. Camera poses stayed fixed, so the improvement is in the saved tracks. It does not establish lower drift.

## Acceptance

Compare with [6B.12 on Metal](phase-6b12.md). On the interior walk, target at least 5% more pairs sharing 100 landmarks or 3% more sharing 50. Restrict both ends to the same 2,779 timestamps at least a minute apart. Require distinct tracks that reach a new visit and check predictions in both directions. A single track can support many pairs.

On both walks preserve registration, poses, original pixel coordinates and ownership, and the weakest local cut. Retain at least 99.5% of the strict point count and hold the 95th percentile angular error on tracks with at least three sightings within 0.5% of baseline. A strict point needs at least three positions, 2° to 178° between the first and last views and no residual above 0.15°. Budget up to 15% extra time from video.

## How an observation earns a place

1. During the final detector pass, [count shared tracks](../apps/studio/track_extension.py) across the fused preview in blocks of 256 positions. For each target use up to 48 views sharing at least 12 tracks, more than 12 positions and at least ten seconds away. Each contributing view can suggest other landmarks it sees. The target must have no observation of the suggested point.
2. Project candidate points through both calibrated lens origins. Search actual detector directions within about 0.32°. Include occupied corners as competitors and reject ambiguous nearest neighbors and conflicting assignments. Rank by independent view support, direction, scale and proximity. Exclude targets proposed in either earlier pass. Keep up to 384 proposals per position and 524,288 overall.
3. [Native fusion](../apps/cli/src/remeasure.blood) finishes the [previous assignments](phase-6b11.md) first. From the remaining free targets, select up to 262,144 with two distinct measured references, one over 12 positions away. A two-view seed needs at least 3° parallax and both original errors below 0.10°. Revalidate image and mask identity and require three clear 17 × 17 patches.
4. Apply the local calibrated warp. For each reference, require a subpixel alignment within two pixels and a reverse check within 0.4 pixels. On the distant reference [check contrast and correlation](../packages/vision/src/align.blood) on 20 surrounding samples beyond the center. The two independently aligned target pixels must agree within 0.45 pixels. Average them and require the measured direction to agree with the existing point within 0.15° before the ordinary all-ray refit. A failed refit leaves the track alone.

The pass needs separate square Mei lenses, verified returns and room in the earlier extension pass. It adds measured observations to existing points in already connected areas. It does not propose disconnected loops, rerun camera optimization or change direct pair verification.

## Replay

Use the [recording command](phase-6b7.md#what-counts) at each revision with `--backend metal`, step 19 for the interior and step 8 for the house. Use eight workers, the same original recordings and separate fresh directories. Leave preparation reuse off. After both projects verify, set `PREVIOUS` and `CURRENT` to their project directories.

~~~sh
python3 apps/cli/spatial.py verify "$PREVIOUS"
python3 apps/cli/spatial.py verify "$CURRENT"
python3 benchmarks/revisit_score.py "$PREVIOUS" "$CURRENT"
~~~

The [scorer](../benchmarks/revisit_score.py) checks the exposures, image and mask identities, camera calibration, poses and detector keys. It joins observations by position and frame-wide detector ID, allowing points to change order. It reports missing, moved, split and merged measurements separately. Use the [matched comparison procedure](phase-6b6-comparison.md#reproduce) for common timestamps and agreement with a separate trajectory.

For each point, take the widest eligible gap of at least ten seconds with two observations within five seconds on each side. Require at least 2° parallax on each side. Fit from the first pair and predict both later rays, then reverse. Use the worst of the four errors. Separately withhold each previously usable original ray on extended tracks and retriangulate from the others before and after the additions. These checks measure consistency conditional on the selected tracks and fitted cameras. The observations contributed to selection, so this is not an independent measurement of absolute pose accuracy.

## False matches and failure handling

Replay the saved interior sections and the same 410,124 previously untried proposals. Keep the detector identities and geometric checks fixed. In one control rotate both target-to-reference patch maps by 90°. In another, extract the target patch 24 pixels horizontally toward the center of its lens, leaving the predicted geometry unchanged. Recheck masks at the displaced location.

| Image evidence | Clear triples | Passed image checks | Saved observations |
|---|---:|---:|---:|
| Calibrated | 200,081 | 32,160 | 16,969 |
| Wrong orientation | 200,081 | 98 | 28 |
| Displaced target | 197,877 | 170 | 27 |

The controls measure sensitivity to wrong imagery. Repeated details can still align. A deliberately truncated proposal record failed before creating an output directory. The rotated-corner test also rejects a matching center with an inverted border. The independent scorer rejects a synthetic repeated doorway and excludes a pure rotation from usable triangulations.

## Interior

Of 2,756 initial positions and 76 additions, both runs registered 2,831 and omitted the same one. The same 759,046 points went from 3,386,737 to 3,403,706 observations. No original pixel moved or disappeared and no track split or merged. Five lens images still lack support. No saved measurement fell on a mask or failed projection.

Of the additions, 7,147 connect to an original measurement at least a minute away. A total of 1,470 tracks crossed the minute mark for the first time, including two that needed both new endpoints. The 100-point pairs cover 88 pairs of five-second intervals, up from 84, and touch 399 positions, up from 385.

| Shared timestamps at least 60 s apart | 6B.12 | 6B.13 | [Spirula, SLAM off](phase-6b6-comparison.md) |
|---|---:|---:|---:|
| Pairs with ≥20 points | 12,370 | 12,841 | 9,380 |
| Pairs with ≥50 points | 3,940 | 4,171 | 4,137 |
| Pairs with ≥100 points | 1,314 | 1,401 | 2,008 |

Restricting 6B.13 to tracks seen at three or more positions gives the same pair counts. These are links in the final reconstruction. The comparison uses the earlier matched PC output, with no new timing comparison across machines.

| Interior measurement | 6B.12 | 6B.13 |
|---|---:|---:|
| Points seen at least three times | 577,508 | 577,941 |
| Weakest local cut | 69 | 72 |
| Strict points | 421,043 | 421,419 |
| 95th percentile angle on tracks with 3+ sightings | 0.179411° | 0.179182° |
| Minute-separated points with sufficient parallax on both sides | 13,073 / 20,121 | 13,372 / 20,453 |
| All four predictions within 0.15° | 690 | 791 |
| Of those, opposite lenses across the gap | 238 | 286 |
| Original rays within 0.15° when withheld | 89,306 | 90,988 |
| Median / 90th percentile on all usable withheld rays | 0.09895° / 0.18749° | 0.09711° / 0.18199° |
| Seconds from original recording | 939.73 | 966.40 |
| Driver / largest child peak RSS in MiB | 4,895 / 1,340 | 5,009 / 1,489 |
| Sampled sum of resident memory | 5,313 MiB | 5,466 MiB |
| Retained run size | 14.627 GB | 14.629 GB |

Of 116,111 old rays on extended tracks, 114,703 were usable before the change. None lost support and 1,323 more became usable. Seven errors exceeded 1° in each run on the original usable set. On the 63,526 rays of tracks now spanning a minute, **errors over 1° rose from three to six**. Four rose above the threshold and one fell below it. The worst newly crossing case reached 1.113°. Median and 90th percentile improved for this subset. The independent checks on the same cameras and reference pixels, including the end of the walk, were unchanged.

The two attempts made the same 23 and 206 section requests with the same decisions. The 19 accepted sections accounted for 86,604 local lens matches each run. Cache retention depends on file modification times. Hits fell from 48,333 to 48,272 while Metal calls that produced matches rose from 38,271 to 38,332. The changes cancel within each affected section. Expanded searches rose from 13,235 to 13,237 with no CPU fallbacks. All 41,832 saved direct pair records agree except for the shared landmark counts. Both have 9,239,507 candidates and 6,178,148 verified inliers summed over those records.

## House

Both runs registered all 513 positions and saved 182,518 points. The same 27 section requests and decisions, camera poses, feature keys, images and masks survived verification. The new pass added 5,606 observations to 3,419 points. No original pixel moved or disappeared and no track split or merged. The count of tracks spanning a minute grew by 240. All 1,026 lens images had support and no saved pixel was masked.

| House measurement | 6B.12 | 6B.13 |
|---|---:|---:|
| Saved observations | 1,528,897 | 1,534,503 |
| Weakest local cut | 948 | 966 |
| Strict points | 109,843 | 109,828 |
| 95th percentile angle on tracks with 3+ sightings | 0.180095° | 0.179960° |
| Minute-separated points with sufficient parallax on both sides | 993 / 2,668 | 1,045 / 2,753 |
| All four predictions within 0.15° | 66 | 87 |
| Original rays within 0.15° when withheld | 55,673 | 55,831 |
| Median / 90th percentile on all usable withheld rays | 0.07565° / 0.15896° | 0.07552° / 0.15795° |
| Seconds from the original video | 145.56 | 150.84 |
| Sampled sum of resident memory | 2,486 MiB | 2,422 MiB |
| Retained run size | 2.62 GB | 2.62 GB |

The withheld-ray comparison used the same 63,497 of 63,564 original measurements. Another 62 became usable and none lost support. Neither run had an error over 1° on that fixed set. The strict count fell by 15. The separate bearing tests on identical pixels and cameras were unchanged.

Each timing is one fresh run on the same Mac, including selection, extraction, masking, failed attempts, retries and saving. The sampled sum uses one-second intervals, may miss peaks and can count shared pages twice. GPU allocations may fall outside process RSS. Retained bytes include attempts and caches.
