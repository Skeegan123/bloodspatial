# Long walks in a spatial project

Use this path for one ordered, calibrated walk with separate lens images. Phase 6B had a 4,096-position ceiling, removed in [6B.1](phase-6b1.md). Above 256 the project solves overlapping sections and checks every join before publishing a revision. The standalone dense solver and legacy repair retain their original limits. No capture merging, loop-closure guarantee, metric scale or live SLAM is implied.

## Prepare and run

Use the [release build](../README.md#reproduce-the-five-photo-run), Python 3.10+, Pillow, NumPy and SciPy. Video preparation uses FFmpeg and ffprobe. The commands below use VideoToolbox decoding and [X5 masking](../tools/masking/README.md) on macOS. For software decoding use `--decoder cpu`. Omit both mask options to run without automatic masking. Keep the original video and all generated files private.

```sh
python3 tools/long_insv.py "$VIDEO" runs/prepared --start 0 --every 19 --limit 2112 \
  --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 apps/cli/spatial.py init runs/scene runs/prepared/rig.json runs/prepared/frames --video "$VIDEO"
python3 apps/cli/spatial.py solve runs/scene --binary bin/bsfm --backend cpu --threads 8 --window 5
python3 apps/cli/spatial.py poses runs/scene > runs/poses.json
python3 apps/cli/spatial.py info runs/scene --frame 257
python3 apps/cli/spatial.py track runs/scene 0
python3 apps/cli/spatial.py verify runs/scene
python3 apps/cli/spatial.py export runs/scene runs/export.json
python3 apps/studio/serve.py runs/scene
```

Choose new destinations. A position is one synchronized exposure pair. `--every` counts original video frames. Use a smaller interval when the motion between frames is large. Source indices, sensor numbers, pair endpoints and track IDs start at zero. The CLI's interactive frame selector starts at one. Track IDs refer to one saved solution. Common detections use the same exposure identity and frame-wide feature index across overlaps. A changed mask or detector can change those feature indices.

The project keeps one reference to the prepared directory. Mask snapshots are stored by content so edits cannot overwrite the accepted selection. Each local solve receives a small manifest and the same image and mask roots. A prefix run uses a shorter manifest with the same frame files. For denser sampling of the same original, pass `--reuse runs/prepared` to a new preparation on the same volume. This hardlinks compatible PNGs and skips their resizing, encoding and eligible masks. A video decoder can still need intermediate reference frames. Treat hardlinked files as immutable. Use the project editor to change masks.

New preparations check the decoding recipe, FFmpeg build, selected PNG digests, matching calibration and clock records. Compatible mask reuse also checks the mask recipe. The video identifier samples the file and is not a full video hash. Legacy inputs with no PNG table require trusting the supplied original and earlier extraction. A warning and provenance record identify that exception. The [project guide](phase-6a.md) describes inserting a superset of frames, editing and revisiting earlier revisions.

## What counts as a solution

1. Split into balanced windows of at most 192 positions with 48 shared positions. The default five temporal comparisons use source time. Below 50 ms between positions try offsets 3, 5, 8, 13 and 21. Below 100 ms try 1, 2, 3, 5 and 8. Otherwise use 1 through 5. Only a failed window gets a second attempt, adding 29, 34, 42, 55 and 63 in the first case, 13, 21, 29 and 34 in the second, or 6 through 12 in the third. A custom window other than five uses consecutive gaps. Retain the actual pair IDs for scoring, including retries and return searches.
2. Require a measured pose for every position in every accepted window. Fit a similarity to corresponding camera centers and measured rotations. Use a separately solved, thinned trajectory of at most 256 positions as extra constraints. If that solve fails at a stride above two, try shorter bridges at stride two. Solve a sparse graph over section similarities. Remove inconsistent optional edges and recheck the required edges. A chain with no accepted extra constraints is more vulnerable to drift. Check `constraints` and `gauge` in the pose output.
3. Poses map world to rig as `R X + t`. A local similarity `s Q X + d` moves the center by the same transform and maps the rotation to `R Qᵀ`. Blend only duplicate measurements in overlaps. Keep physical rig offsets fixed. Pixels use the existing combined lens preview coordinates, with centers at half-integers. Residuals are in degrees.
4. Reject an unobservable scale or fewer than 75% distinct inlier centers. Require median and p95 center disagreements below 3% and 10% of overlap span, p95 rotation below 1.5°, maxima below 20% and 3°, and at least 75% inliers within 3% and 1.5°. The native fusion pass rejects conflicting ownership, refits against the final rays and requires at least 20 shared three-view tracks with distributed bearings spanning each join. Also require at least 20 three-view tracks across every consecutive cut and eight observations per pose.
5. Publish only after all checks pass. A failed solve leaves the prior revision selected. Add `--all-sections` to collect local registration failures along the entire walk. A failed local section cannot contribute a partial solution. Inspect the failed solve's standard output for zero-based missing positions and standard error for the reason.

The mapper caches each active group's triangulation, including failed fits. Adding an observation invalidates that group. In-loop bundle adjustment invalidates all active groups. Candidate order stays deterministic. Dense systems stay local. The global pose table, sparse pair list, stored observations and scratch reports grow with the walk. The cache budget applies between section solves. Temporary files and the optional text export need additional space. Studio still builds display buffers for the full cloud.

## Replay the measurements

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
python3 benchmarks/walk_replay.py runs/prepared runs/prefix --binary bin/bsfm --limit 512 --no-export
python3 benchmarks/walk_replay.py runs/prepared runs/full --binary bin/bsfm --video "$VIDEO"
python3 benchmarks/walk_score.py runs/full/project "$ORIGINAL_256/result" "$BEARINGS" > runs/score.json
python3 benchmarks/project_replay.py "$ORIGINAL_256" "$HOUSE_VIDEO" runs/regression --binary bin/bsfm
```

The scorer is specific to the dense house replay. Prepare that case with `--every 2 --limit 2048 --reuse "$ORIGINAL_256"` and the same 1,024 px lens size and mask settings. Use the corresponding [independent bearing archive](../benchmarks/README.md#freeze-additional-pose-checks). Match calibration, image hashes and ordering. Exclude the union of attempted frame pairs in both reconstructions. Before tuning, target a median angular Sampson error of at most 0.20° and p90 of at most 0.50° in both short and long bins. The comparison to all 256 common poses uses one similarity fit and tests consistency on shared inputs. It cannot establish absolute accuracy.

The replay reports wall seconds, peak process RSS from `wait4`, sampled scratch bytes, retained project bytes and disposable cache bytes separately. RSS is a process high-water mark rather than the sum of simultaneous processes. The native target was 2 GiB per solver process. Scratch sampling can miss brief peaks. Disk sizes are logical bytes counted by file identity. The binary, original video, prepared inputs, benchmark logs and exported JSON are outside the project totals.

## House results

The short X5 walk was sampled every second source frame, roughly 30 positions per second. This tests dataset size and weak motion between nearby samples. It still covers the same rooms in the same short time. The CPU mapper used eight workers on one Apple Silicon Mac with Blood 0.0.19, release optimization 3 and full LTO. Timings are single runs.

### Why the pair schedule changed

On the first 512 positions, five consecutive neighbors left the first 18 positions unregistered in the first section. Twelve consecutive neighbors and five spaced offsets both registered all 512. The wider pilot took 95.04 s with 120,442 points, including 116,241 in three or more views. The spaced pilot took 75.96 s with 123,536 points and 112,744 in three or more views. Local matching time fell from 5.09 to 2.34 s. Differences in partial cache hits, builds and concurrent development make those pilot timings directional. The extra points did not all have stronger support.

The sparse schedule alone failed at the end of the full walk. Only 149 of the last 191 positions registered. Twelve consecutive offsets yielded 130. Keeping the first five spaced offsets and adding five longer ones recovered 191/191. The unsuccessful attempt remains in the final accounting. Across the walk, 12,226 unique frame pairs were attempted out of 2,085,903 possible pairs, including the coarse pass.

On one cold 190-position section, Blood stack sampling attributed 34% of all samples to `rig_locate`, including idle workers in the denominator. With the triangulation cache, mapping took 9.60 s versus 11.78 s, wall time 14.60 s versus 16.43 s, and user CPU time 82.77 s versus 104.26 s. Both release builds produced identical view tables, serialized point arrays and PLY bytes. This isolates the cache on one section.

### Geometry and continuity

All 2,043 positions registered in 14 local sections. The independent coarse pass on the original 256 positions attached to all 14 sections and recovered the original poses and 130,024 point records exactly. The worst join's p95 center disagreement was 0.659% of the overlap span and worst p95 orientation disagreement was 0.143°. The 13 joins each had 1,504–5,218 shared three-view tracks. Across all 2,042 cuts the minimum was 1,232 three-view tracks. The largest step at a join was 1.08 times its local median.

Local quality and projection filters rejected 792,418 and 1,028 tracks respectively, summed over accepted sections with overlap. Of 620,629 input landmarks, fusion merged 107,757 and rejected 70,713, including 14,044 ownership conflicts. The final 442,159 landmarks had 5,084,140 observations and 393,831 tracks in three or more views. Every exported point and observation matched the reopened archive. The Studio session generated matching cloud and sample counts, including 5,981 three-view tracks across a cut near the end.

| Held-out lens pairs | Original 256 median / p90 | Dense 2,043 median / p90 |
| --- | ---: | ---: |
| 264 short | 0.0427° / 0.0638° | 0.0438° / 0.0662° |
| 85 long | 0.0520° / 0.0741° | 0.0613° / 0.1051° |

All 349 pairs remained eligible, with no missing or degenerate baseline. The dense run passed both targets but lost some long-baseline accuracy. Against the earlier same-walk Spirula solution, fit one similarity on alternating 128 shared camera midpoints and score the other 128. Dense center RMSE was 1.111% of the common trajectory diameter with p95 lens-0 rotation disagreement 0.349°. The earlier 256-position run gave 1.115% and 0.294°. These measure agreement between reconstructions. The shared observations and use of a coarse trajectory preclude a ground-truth claim.

### Space and timing

The dense preparation referenced 4,086 distinct lens images totaling 5,169,476,900 bytes. It reused 512 images and 512 masks from the legacy selection, sharing 653,113,936 PNG bytes and writing 4,552,695,386 new ones. Preparation took 219.26 s including 160.27 s for extraction and 58.99 s for masking. That run preceded the new digest table and four-thread VideoToolbox PNG encoding. A separate 32-pair test confirmed byte-identical images with the new thread count.

Project import took 18.32 s. Solving and saving took 241.75 s including 179.02 s for the accepted sections, 10.53 s for the rejected attempt, 6.54 s for the coarse pass and 5.24 s for native fusion. The balance includes hashing, alignment, validation, serialization and other orchestration. Reading the pose report took 0.16 s, verification 16.37 s, looking up the last track 0.11 s and writing the optional 844,471,650-byte JSON export 17.12 s.

| Positions | Distinct images | Points | Solve + save | Peak RSS | Peak scratch | Durable project |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 512 | 1,024 | 123,536 | 70.71 s | 1.12 GiB | 0.72 GiB | 74.7 MiB |
| 1,024 | 2,048 | 235,524 | 114.96 s | 0.86 GiB | 1.19 GiB | 140.4 MiB |
| 2,043 | 4,086 | 442,159 | 241.75 s | 1.17 GiB | 2.15 GiB | 260.7 MiB |

These runs used the same binary, settings, prepared files and fresh projects. Each retained another 512 MiB of disposable cache. All positions registered in each run. The 512-position prefix also matched the spaced pilot's view table, pairs and archived point blocks exactly. The smaller peak in the middle run illustrates that local content and section layout matter. Three prefixes of one walk do not establish an asymptotic bound.

## Regression checks

The original 256-position project replay recovered all 130,024 tracks and 517,616 observations. A one-lens mask edit reused 511 of 512 feature sets and 2,520 of 2,530 local lens matches. It produced exactly the same poses, matches and 130,020 tracks as a fresh solve. The project history verified after removing the disposable cache. The public five-photo Fountain fixture registered all five cameras with 13,425 points, 0.0464° median relative rotation error and 0.0302% center RMSE over span.

The scale and degeneracy checks use generated geometry, including a straight corridor, a fixed physical lens offset at changing scene scale, a bad cycle, one corrupted pose, ambiguous feature ownership and a join just below the support threshold.

## Independent interior evaluation

**Rejected.** The 22-minute X5 recording is an independent test of a longer route. Before reading the input, the local evaluation recorded hashes for the release binary, relevant sources and criteria, and fixed the selection and solver settings. The full-span selection ran from source index 0 to 39,786 at stride 19, about 1.58 positions/s. It used 2,095 positions, 1,024 px lenses, X5 masking with 14 px padding, VideoToolbox, eight CPU workers, default adaptive detection, window five, retries and a 512 MiB retained cache. No settings were tuned on this recording.

* All 4,190 lens images imported. Extraction took 419.93 s, masking 67.35 s and digesting 5.03 s. Prepared PNGs occupied 6,487,289,279 bytes. The preparation process tree peaked at 2.29 GiB RSS, higher than the native solver target.
* None of the 15 windows registered every position. The first pass covered 434 distinct positions in disconnected local results. Retrying increased that to 627/2,095, with a median of 36 per window and a range of 11–107 out of 184 or 185. Ten windows improved and five did not change. These counts deduplicate shared positions across windows. **Zero global poses were accepted.** The project remained at import revision 0. There was no global alignment, reference pose score or cloud export.
* Import took 19.76 s. Diagnosing all windows took 341.81 s, with 25,062 unique attempted pairs, 530,235,392 bytes peak RSS, 227,242,731 bytes sampled scratch and 32,649,573 durable project bytes plus 536,581,708 cache bytes. Failure costs are not representative of a completed solve.
* A separate diagnostic build logged verified frame pairs and cycle checks on the first 184 positions. Both attempts reproduced the frozen view-table and point-array hashes with caching enabled. Increasing five offsets to twelve produced 639 verified edges instead of 461, with 554 and 428 surviving cycle checks respectively. Both verified graphs had three components, even before cycle checks. No edge crossed the cuts before zero-based positions 77 and 87, about 48.8 and 55.2 seconds. Of the largest component's 97 positions, only 22 and then 33 registered. On retry, 13 consistent edges from the registered fragment still reached eight unplaced neighbors. Pair connectivity alone does not ensure usable multiview support.
* An independent check against a SLAM-assisted reference found the expected lens and time for 18 sampled images. Of 2,749 adjacent gaps in its selection, 81.6% were shorter than 19 video frames. Across 150 reference pairs spaced 19 source frames apart, the median lens-0 turn was 26.95° and p95 was 44.35°. This suggests testing motion-aware selection and inserting intermediate exposures at weak cuts. The reference has a different selection and tracking assistance, so these observations cannot prove the cause. Also investigate pose placement within connected components. Preserve this failed evaluation separately from any later recovery experiment.

Full COLMAP comparison, cross-capture merging, SLAM and Studio interaction work remain outside this checkpoint.
