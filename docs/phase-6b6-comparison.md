# Revisited rooms on the interior X5 walk

On the same timestamps, **11,555 pairs at least a minute apart share 20 or more landmarks** in 6B.6. The previous version connected 7,449 pairs and Spirula connected 9,380. Spirula still has more pairs sharing 50 or 100 points and lower angular error on the same pixels.

## Inputs and timing

The two Blood runs used the same 22 min 08 s recording, sampling rule, 1,024-pixel lenses and masks. Each selected 2,756 positions, added 76 in one retry and omitted the same single exposure. Both connected 2,831 positions. We checked all 5,664 image and 5,664 mask digests against the [matched Spirula input manifest](phase-6b4-comparison.md#reconstruct-on-a-second-machine). The earlier Windows run received all these inputs up front with SLAM off. It registered 2,780 in the largest component and 2,829 distinct positions across three components. We rescored that output.

The [complete 6B.6 workflow](phase-6b6.md) took 24 min 11 s on the Mac, including preparation, the unsuccessful attempt, recovery and saving. Both solves together took 16 min 03 s. Spirula took 13 min 56 s on an RTX 4080 PC starting with prepared inputs. Hardware, scheduling and timing boundaries differ. The first 6B.6 development build had a separate 24 min 03 s run that failed the accuracy check. The corrected build started fresh.

## How connected is the saved reconstruction?

Restrict both ends of each pair to the 2,779 source times shared by the largest components. Count distinct landmarks once per pair of rig positions, regardless of lens. The 20-point threshold defines a strong pair. A region is a pair of five-second intervals containing at least one strong pair.

| Shared timestamps | Blood 6B.5 | Blood 6B.6 | Spirula |
|---|---:|---:|---:|
| 10 to 60 s apart, ≥20 points | 15,715 | 24,544 | 21,416 |
| 10 to 60 s apart, ≥50 points | 4,777 | 8,449 | 11,023 |
| 10 to 60 s apart, ≥100 points | 1,489 | 2,891 | 5,595 |
| At least 60 s apart, ≥20 points | 7,449 | 11,555 | 9,380 |
| At least 60 s apart, ≥50 points | 2,011 | 3,651 | 4,137 |
| At least 60 s apart, ≥100 points | 539 | 1,185 | 2,008 |
| Regions with a strong pair at least 60 s apart | 338 | 393 | 311 |
| Positions on those pairs | 1,024 | 1,238 | 1,109 |
| Strong pairs connecting the first and last 30 s | 1,114 | 1,460 | 1,312 |

Including all registered positions gives 24,595 and 11,557 strong pairs for 6B.6. All of them still qualify when counting only landmarks seen from at least three positions. Studio and the independent [map reader](match-comparison.md) agreed on all 265,399 positive pairs and their three-position counts. The separate direct verification layer still has just 438 long pairs with 20 inliers in Blood versus 5,264 in Spirula. The added connections come from matching and joining tracks across views.

**Which pairs are still weak?** Of Spirula's 9,380 strong long pairs, 7,526 also qualify in 6B.6. Another 4,029 qualify only in Blood and 1,854 only in Spirula. On the exact 9,380 pairs the median rose from 20 to 38 shared points, versus 43 in Spirula. Of the previous 7,449 strong Blood pairs, 605 dropped below 20. All but seven still share at least ten points.

The largest percentage-point gain was on the 1,125 strong long pairs where Spirula recorded positive direct matches only between different lens indices. Blood reached 20 shared landmarks on 1,006 of them, up from 534. At 50 shared landmarks the counts were 173, 552 and 771 respectively for 6B.5, 6B.6 and Spirula. At 100 they were 40, 263 and 439. On the [previous example](phase-6b5-comparison.md#how-much-of-the-route-is-connected) near 8m 04s and 9m 10s, support grew from 60 to 352 points. Spirula shared 681 there. These groups describe Spirula's direct records. They do not establish how a particular point was found.

## What happened to the points?

Use the entire largest component here. The point total fell by 6,603 as two-position points fell by 20,693 and longer tracks grew by 14,090. A landmark seen twice on each side of a minute-long observation gap counts once, regardless of how many map cells it contributes to.

| Saved evidence | Blood 6B.5 | Blood 6B.6 | Spirula |
|---|---:|---:|---:|
| Points | 764,058 | 757,455 | 1,257,553 |
| Observations | 3,213,620 | 3,345,890 | 4,216,958 |
| Points at three or more positions | 560,266 | 574,356 | 495,489 |
| Points at five or more positions | 218,417 | 236,797 | 184,558 |
| Median / p95 angular residual on three-position or longer tracks | 0.083° / 0.186° | 0.085° / 0.181° | 0.099° / 0.277° |
| Whole tracks passing the strict 0.15° test | 382,849 | 411,937 | 204,639 |
| Occupied 32 × 32 pixel cells after filtering observations at 0.15° | 846,155 | 905,436 | 682,076 |
| Two sightings each side of a gap of at least 60 s | 20,521 | 24,752 | 22,241 |
| Same count after filtering observations at 0.15° | 16,311 | 21,591 | 13,503 |

Four registered Blood lens images had no accepted observation. The saved measurements contained zero masked or unprojectable observations. [Whole-track and individual measurement checks](match-comparison.md#check-geometric-support) measure consistency with the reconstruction's own cameras. The slight increase in median residual shows why we also check common observations.

## How well do the cameras agree?

A separate SLAM-assisted reconstruction supplied pixel correspondences and a trajectory for scoring. It shares a solver family with Spirula. There is no surveyed ground truth. All development trials used this building.

For the first three rows, use 277,723 central unmasked observations at 193 common timestamps. Measure the median angular Sampson error per lens pair with at least 20 correspondences, then the median and 90th percentile across pairs. Just 34 lens pairs qualify in the longest band.

| Shared evidence, lower is better | Blood 6B.5 | Blood 6B.6 | Spirula |
|---|---:|---:|---:|
| Under 10 s, 214 pairs | 0.061° / 0.118° | 0.062° / 0.115° | 0.057° / 0.093° |
| 10 to 60 s, 85 pairs | 0.076° / 0.232° | 0.071° / 0.189° | 0.063° / 0.102° |
| At least 60 s, 34 pairs | 0.081° / 0.288° | 0.068° / 0.116° | 0.064° / 0.091° |
| Held center RMS | 0.285% | 0.226% | 1.015% |
| Held center median | 0.177% | 0.157% | 0.282% |
| Last-quarter RMS | 0.379% | 0.307% | 0.243% |
| Rotation p95 | 0.614° | 0.498° | 0.820° |

For the trajectory rows, align on 69 of the 137 shared timestamps from the initial sampling grid and score the alternating 68. Report translation relative to the reference span. The last-quarter test aligns on the first quarter alone. Spirula's discrepancy near 15m 44s raises its overall RMS, while it leads in the last quarter. The [phase targets](phase-6b6.md) also use a separate two-way comparison covering all 142 fixed timestamps available in Blood.

Replacing Blood's intrinsics at scoring time with Spirula's refined intrinsics changed long-range median / p90 from 0.068° / 0.116° to 0.074° / 0.120°. Medium-range p90 improved to 0.171°. All poses stayed fixed. Joint calibration remains untested.

## Can two observations predict the third?

The [prediction check](match-comparison.md#predict-a-return-from-a-local-pair) chooses three distinct times per eligible reference landmark. Triangulate with the local pair alone and measure the direction error at the other visit. Failed fits count as 180°. Only this triangulation withholds the test measurement. The original solver may have seen the images.

| Gap and test positions | Blood 6B.5 | Blood 6B.6 | Spirula |
|---|---:|---:|---:|
| 10 to 60 s, 72 positions, median / p90 | 0.250° / 1.073° | 0.213° / 0.941° | 0.208° / 1.079° |
| Within 1° of 798 targets, failed fits in parentheses | 710 (0) | 724 (0) | 716 (29) |
| At least 60 s, 35 positions, median / p90 | 0.411° / 1.182° | 0.249° / 0.916° | 0.180° / 0.699° |
| Within 1° of 385 targets, failed fits in parentheses | 335 (0) | 350 (0) | 360 (3) |

The rejected four-step candidate predicted only 156 of the 385 long targets within 1°, despite retaining 416,397 strict landmarks. We kept the prediction scores out of candidate selection. This check complements the [four-pixel fit](match-comparison.md#check-geometric-support), which can adjust the point to fit both visits. Of 10,136 long quartets that fit Spirula's cameras within 0.25°, the number fitting Blood improved from 8,070 to 8,918. Of 12,153 fitting the new Blood cameras, 11,537 fit Spirula's cameras. The two directions use different source landmarks.

## Reproduce

Run the [walk workflow](phase-6b6.md#replay) and the [matched scoring commands](phase-6b5-comparison.md#reproduce) for each project. Use the same reference export and matched PC output. The `--reference-pixels` command now includes `reference_pixels.prediction`. In the comparison report, filter to common times and vary the minimum shared count. Keep the capture, inputs and generated reports private.
