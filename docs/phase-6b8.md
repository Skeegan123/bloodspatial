# Camera refinement after fusion

Refitting cameras with the longer tracks from native fusion improved trajectory agreement and return predictions on the interior walk. The second recording showed smaller, mixed changes. The extra pass cost 27 seconds and 939 MiB of peak driver RSS on the interior.

## Reproduction

Follow the [6B.7 recording command](phase-6b7.md#what-counts) in a fresh directory. Use the same release build, eight CPU workers, 1,024-pixel lenses, masks and retry budget. Use step 19 for the interior and 8 for the house. Verify all revisions. Use the [fixed trajectory and pixel checks](phase-6b6-comparison.md#reproduce) separately. The reference is another reconstruction with its own errors.

## Acceptance and fallback

1. [Sample measured pixels](../apps/studio/track_refinement.py) from native fusion. Balance short tracks across exposures, lenses and quadrants. Require two sightings per side of a return gap of at least four seconds. Spread the budget over distinct visit pairs. Cap the sample at 100,000 local and 65,000 returning tracks, with up to five observations locally or four per side of a return.
2. Reserve every seventh eligible landmark in each population. The first fit and native fusion have seen these pixels. They check the incremental adjustment only.
3. [Restore local scale](../apps/studio/graph_bundle.py) by solving the tridiagonal motion problem at the current poses. Keep the original motion increments and lens offsets as references. Take up to three robust steps with finer spacing, anchoring the first camera. Resetting scale to one in a trial moved a camera by 30% of the walk span. The motion checks rejected it.
4. Require local loss to stay level or fall and return loss to fall. Recheck motion bounds and every verified visit. Repeat native fusion with identical proposals. Require supported joins, at least as many accepted visits and at least 99% of the previous observations and three-position landmarks. A failed trial keeps the previous poses and preview.
5. Only a successful correction reopens nearby frames in the final search. Keep the same appearance, ownership and angular checks and the combined limit of one million proposals.

The saved walk records the fits under `track_graph.bundle` and `track_graph.refinement`. Skip the second fit if the first failed, no verified neighborhoods are available or the first search exhausted the proposal budget.

## Full interior walk

The 6B.8 run from the recording reproduced the pilot's poses and native fusion summary. All three input revisions matched 6B.7 on exposure identity, clocks, image hashes, calibration and masks. All 23 initial and 206 retry decisions matched, including 13 reused requests. Both runs added 76 positions to 2,756, omitted one and registered the remaining 2,831. The weakest local cut stayed at 69 tracks.

| Measurement | 6B.7 | 6B.8 |
|---|---:|---:|
| Landmarks | 757,455 | 759,046 |
| Observations | 3,345,890 | 3,374,632 |
| Landmarks seen at three or more positions | 574,356 | 577,379 |
| Landmarks seen at five or more positions | 236,797 | 240,283 |
| Whole tracks passing the strict 0.15° test | 411,937 | 420,871 |
| Residual p95 on three-position or longer tracks | 0.18106° | 0.17949° |
| Two sightings on each side of a gap of at least 60 s | 24,752 | 25,068 |
| Lens images without observations | 4 | 5 |
| External elapsed | 1,331.78 s | 1,358.52 s |
| Elapsed through save | 1,328.97 s | 1,355.95 s |
| Connecting and extending tracks | 223.30 s | 250.73 s |
| Driver / largest child peak RSS | 4,259 / 1,165 MiB | 5,198 / 1,181 MiB |
| Sampled combined peak RSS | 5,304 MiB | 6,271 MiB |
| Retained including caches | 13.62 GiB | 13.62 GiB |

The extra camera fit and its checks cost 25.18 s. The full run took 2.0% longer and peak driver RSS rose 22.0%. The simultaneous RSS samples use the [same one-second interval and caveats](phase-6b7.md#full-walk). Retained size grew by 1,404,054 bytes. Timings are single runs.

Of 142,741 sampled landmarks, 20,392 were reserved. The fit used 629,759 measurements. All 37 earlier visit checks still passed. Native fusion accepted 19 visits, up from 18. One lens lost its only observation. Its mask allowed about 0.1% of the centered disk with diameter 90% of the image width. There were 38 detections on that lens. The other lens retained 1,037 measurements at that position.

## Independent checks on the interior

Use the [same reference reconstruction](phase-6b6-comparison.md#how-well-do-the-cameras-agree) throughout. Align on alternating timestamps from the 142 fixed positions and score the other 71. Center RMS fell from 0.2236% to 0.2024% of the reference span. Rotation p95 fell from 0.4310° to 0.4287°. Aligning only on the first quarter, last-quarter RMS fell from 0.3166% to 0.2848%.

The first three rows use 277,723 common pixel observations at 193 timestamps. They summarize per-pair median angular errors. The last two rows use the [third observation prediction](match-comparison.md#predict-a-return-from-a-local-pair) reserved until after selection. Neither version failed a triangulation.

| Median / p90 angular error | 6B.7 | 6B.8 |
|---|---:|---:|
| 214 lens pairs below 10 s | 0.06232° / 0.11530° | 0.06044° / 0.10588° |
| 85 lens pairs from 10 to 60 s | 0.07053° / 0.18950° | 0.06746° / 0.17000° |
| 34 lens pairs at least 60 s apart | 0.06765° / 0.11583° | 0.06146° / 0.11574° |
| 798 predictions from 10 to 60 s | 0.2133° / 0.9409° | 0.2091° / 0.9015° |
| 385 predictions at least 60 s apart | 0.2486° / 0.9155° | 0.2328° / 0.8013° |

Predictions within 1° rose from 724 to 737 of 798 at medium range and from 350 to 351 of 385 at long range. The [matched Spirula result](phase-6b6-comparison.md#can-two-observations-predict-the-third) reached 360 of 385. The long-range pair p90 barely changed. Both releases used this building for development, and the original solvers could see the images used in the prediction check.


## Second recording

A fresh house walk at step 8 kept 513 of 513 positions in four sections. The two runs used the same exposures and masks. The weakest local cut rose from 939 to 941 tracks. Observations increased from 1,514,786 to 1,518,755. Landmarks fell from 182,752 to 182,518 and those seen at three or more positions from 169,083 to 169,014. Elapsed time rose from 147.86 to 158.47 seconds and driver RSS from 2,011 to 2,085 MiB.

All 256 timestamps from the earlier step-16 reference were present. The [bearing check](../benchmarks/walk_score.py) excludes the previous benchmark's attempted pairs. Gaps below are in reference positions. A separate check uses 363,201 fixed measurements from an earlier Spirula solve. All 4,238 eligible external pairs were less than ten seconds apart.

| Median / p90 angular error | 6B.7 | 6B.8 |
|---|---:|---:|
| 246 pairs, gap 7–12 | 0.04514° / 0.06746° | 0.04444° / 0.06778° |
| 70 pairs, gap ≥24 | 0.04916° / 0.07670° | 0.04815° / 0.07891° |
| 4,238 external lens pairs | 0.04519° / 0.07208° | 0.04462° / 0.07159° |

The largest p90 increase was 2.9% on the 70 wider pairs, close to the 3% tolerance. On the 128 held positions the center RMS changed from 1.0989% to 1.0993% of reference span. Rotation p95 improved from 0.356° to 0.343°. These measurements support a modest median improvement with a mixed effect on harder pairs.

## Regression checks

The five-photo Fountain run registered all views with 13,425 points. The 4,097-position synthetic walk kept all 28 joins. A masked edit on a 256-position project matched a clean solve on 130,020 landmarks and 517,587 observations. Studio recovered a failed run, repaired the doorway and rejected a false join.
