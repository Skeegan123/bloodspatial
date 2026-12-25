# Time and memory from an X5 recording

The same walk finished in **22 min 12 s**, saving 119.53 s (8.2%). Peak driver RSS fell 27.6%. Every saved camera pose and every geometry and observation chunk matched the previous run.

## What counts

Use the [6B.6 interior walk](phase-6b6.md) and the original recording. The performance target is below **1,451.31 s** including failed work, and below **5,883 MiB** peak driver RSS. The result must preserve the selected source exposures, clocks, images, masks, section and retry decisions, ownership, poses and complete landmark measurements. This pass keeps the same projection, detector, matching criteria and fit. A different result requires a separate accuracy evaluation.

Replay on macOS using the [pinned release build](../README.md#reproduce-the-five-photo-run), [X5 prerequisites](phase-6b3.md#run-from-the-recording), NumPy and SciPy. Set `VIDEO` to the original recording and `WALK` to a fresh private destination.

~~~sh
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLOOD_THREADS=8
/usr/bin/time -l python3 apps/cli/walk.py "$VIDEO" "$WALK" --binary bin/bsfm --threads 8 \
  --decoder videotoolbox --mask x5 --step 19 --loops --retries 8
python3 apps/cli/spatial.py verify "$WALK/project"
~~~

Read `measurements.json` for the cost of each round. Keep the same release flags and compare the original PNG hashes and effective masks in all input revisions. Compare the ordered section keys and exit codes, then the pose and pair tables and hashes of the saved observation arrays. Run independent geometric checks on the same measurements. A fresh destination excludes reuse of earlier project artifacts. It does not flush the operating system's file cache.

## Full walk

Each column is one run on the same Mac with 1,024-pixel lenses, eight CPU workers, VideoToolbox and X5 masking. Both include selection, preparation, failed attempts, retries and publication. The track graph runs within the retry.

| Measurement | 6B.6 | 6B.7 |
|---|---:|---:|
| Initial preparation | 445.44 s | 391.40 s |
| First solve round | 428.86 s | 421.23 s |
| Further extraction, masking and insertion | 18.43 s | 17.15 s |
| Retry through publication | 533.87 s | 475.12 s |
| Of which connecting and extending tracks | 277.48 s | 223.30 s |
| Elapsed through save including selection and import | 1,449.44 s | 1,328.97 s |
| External elapsed | 1,451.31 s | 1,331.78 s |
| Driver peak RSS | 5,883 MiB | 4,259 MiB |
| Largest child peak RSS | 2,348 MiB | 1,165 MiB |
| Retained including attempts and caches | 13.62 GiB | 13.62 GiB |

Initial preparation overlapped 104.84 s of masking and hashing with decoding. One-second samples of the driver and its live children peaked at a combined 1,275 MiB during preparation and 5,304 MiB during reconstruction. Summing RSS can count shared pages twice and sampling can miss short peaks. Only the new run has these samples. Retained size increased by 11,923 bytes.

Both runs measured 2,756 initial and 76 additional positions. They omitted the same single position and registered 2,831. All 23 initial and 206 retry requests agreed on key, exit status and reuse, including 13 reused solves. The three input revisions had matching lens clocks, image hashes, sensors and effective masks. The preparation recipe changed, so the outer manifest digest differs. All four project revisions passed verification.

The ordered views, pair tables, match map and all 740 saved chunks agreed. Both had 757,455 landmarks, 3,345,890 measurements, 574,356 three-position landmarks, a minimum of 69 local tracks across any cut at a 12-step gap and four lens images without observations. The [previous independent checks](phase-6b6-comparison.md) reproduced on the same trajectory and pixels. This pass makes no claim of improved accuracy.

## Where the work changed

* [Decode and mask](../tools/long_insv.py). VideoToolbox decodes each input stream with one FFmpeg input thread. Long continuous selections can split across two readers. Each seek checks both source clocks before any images are published. A bad seek retries the batch sequentially. Masking and hashing the previous batch overlap the next read. The final manifest checks file identity again. Changing the selector and seek code changes the preparation fingerprint, so earlier preparation recipes can require fresh extraction. Existing projects remain readable.
* [Recover detector rows](../apps/cli/src/track_graph.blood). The 4 GiB cache contained 3,183 of 5,662 required lens records at the end of the baseline walk. On a miss, check the masked frame identity and run the same feature detector without building unused color and ray buffers. Blood workers validate projection and compact rows in parallel. The ordered collector scatters descriptors into point order. Overlap ownership and the one-section detector scratch limit stay fixed.
* [Pair matching](../packages/vision/src/roll.blood). Reuse the winning prefix matches for a rotated lens. A descriptor depends only on its own patch and the tested angle. A longer list cannot change those prefix values or their order.
* [Retrieve returns](../apps/studio/track_search.py). Share the block ordering between upright and rotated searches. Scatter rotated descriptors directly into that order. Assign vocabulary labels on disjoint rows with up to four workers and reduce in the original sample order. Exclude nearby votes with sorted range bounds. Pair matching reuses one score array per worker, at most 1,536² floats or 9 MiB. The two searches still vote independently.
* [Check 3D neighbors](../apps/studio/track_graph.py). Limit the descriptor gather to 4,096 pairs at a time, even in a crowded neighborhood. Preserve the global sort and the original ordering of equal scores.
* [Extend tracks](../apps/studio/track_extension.py). Skip a wide descriptor query only when the unique nearest detector fails the upright threshold and cannot be rescued by rotation. Equidistant detectors still take the full query because its tie order can differ. Bound the descriptor gathers, batch small rotation groups and release the contributor lookup before normalizing the fused descriptors.

## Development measurements

These are isolated checks. They overlap in a complete run and their savings cannot be added.

* A 224-position prefix took 42.42 s with the previous preparation code, 40.74 s with one limited reader and 38.11 s with two. All 896 encoded images and masks, decoded pixels, sensor data and clocks agreed. In a separate stress run with more batches, sampling every 150 ms found 1,010 MiB combined across both readers and Vision. A single child peaked at 408 MiB.
* On three sections with different cache contents, the detector output hashes agreed in both alternating trials. The slowest section took 2.14 and 2.20 s before parallel compaction and 1.72 and 1.76 s after.
* The two searches over 860,389 descriptors took 26.63 s and 2,647 MiB before the changes, then 15.12 s and 1,671 MiB. Every ordered match, confidence and attempted block pair agreed. The oriented retrieval sub-timer now includes rotation, so compare the entire search.
* On the same tracks after joint refinement, checking 3D neighbors took 4.41 s and 2,259 MiB before batching and 2.83 s and 829 MiB afterwards. All 199,929 owner pairs, their errors and their appearance scores agreed byte for byte.
* On 152 target positions, two alternating trials took 3.64 and 3.58 s before the changes and 2.86 and 2.99 s after. All 45,606 proposed observations and 5,565 repeated owner pairs were identical. A separate pooling check on 2,898,607 observations reproduced the same descriptor and contributor hashes and reduced peak RSS from 1,790 to 1,282 MiB.

Blood's sampling profiler attributed 49% of the samples on a 64-position solve to the SIMD distance scan, including parked workers in the denominator. Two larger tiles reproduced the exact solve but ran within the variation of the baseline. We kept the original scan. Prefetching the next section in parallel with track extension took 15.41 or 19.81 s compared with 15.90 s in sequence, depending on how many workers were reserved. It also needed a second section on disk. The sequential handoff stays in place.

## Controls

The [benchmark checks](../benchmarks/README.md) retained 13,425 landmarks on all five Fountain photos with p95 error 0.58947 px. The house mask edit and a fresh solve each kept 256 positions, 130,020 landmarks and 517,587 observations. The 4,097-position control kept 28 joins and 102,425 observations. Studio passed doorway repair, false join rejection, mask editing and recovery. All 42 Blood tests and 97 Python tests passed. Blood check, lint and both builds completed. Lint advisories matched the baseline.
