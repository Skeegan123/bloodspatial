# Automatic X5 walkthroughs

## Run from the recording

Build [the release CLI](../README.md#reproduce-the-five-photo-run). Use Python 3.10+, NumPy, SciPy, Pillow, FFmpeg 6+ and ffprobe. On macOS the default uses VideoToolbox decoding and X5 masks with Swift and Vision. Other hosts default to CPU decoding and no masks. Select those explicitly with `--decoder cpu --mask none` to compare equivalent runs. The camera model is calibrated for individual fisheye images at 1,024 × 1,024 pixels.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
python3 apps/cli/walk.py "$VIDEO" runs/walk --binary bin/bsfm \
  --decoder videotoolbox --mask x5 --threads 8 --step 19 --loops --retries 8
```

Choose a **new** private directory every time. This command reads the original INSV. It has no argument for preselected frames, reference poses, existing masks or another project's solver cache. Keep the output with its recorded source and prepared image paths. It contains private images, extracted telemetry diagnostics and camera locations. Only a connected solution passes publication. When the command exits, inspect `measurements.json` even on failure.

```sh
python3 apps/cli/spatial.py history runs/walk/project
python3 apps/cli/spatial.py verify runs/walk/project
python3 apps/cli/spatial.py poses runs/walk/project > runs/walk/poses.json
python3 apps/studio/match_map.py runs/walk/project -o runs/walk/map.json --html runs/walk/map.html
```

* `--step` gives the source-frame interval for regular measurements. The default of 19 is about 1.58 positions/s on 30 Hz footage. The selector adds samples at turns and under changing acceleration. `--limit` bounds **source frames** for short tests. The video sample table and IMU checks still cover the full recording.
* `--imu auto` reads supported raw telemetry. The selection and geometry fall back to visual processing if telemetry is unavailable or rejected during parsing. `--imu off` disables it. `--imu require` requires successful telemetry loading. The solver still rejects inconsistent local factors and unobservable motion. Check the saved evidence to see which measurements entered the result.
* `--retries` bounds extra rounds of measurement, with eight by default. Each window can try both the standard and wide matching schedules before the driver requests new exposures. The initial source list is in `selected.json`. The retained list, added positions and any omissions are in `measurements.json`. Use `--strict` to disable omissions. A requested source index must have two synchronized images.
* `--loops` enables optional visual return search. Without it, the new workflow still uses short-range motion and image measurements. The existing [separate project commands](phase-6b.md) retain their visual behavior. Short runs up to 256 selected positions use a single native visual solve after selection. Global inertial adjustment and adaptive section repair apply only to longer walks.

## What gets measured

Start the clock before selection. Record the time through saving the versioned solution and reopening its index. Include loading camera and timing metadata, reading the inertial stream, decoding both lenses, constructing masks, verifying source clocks, importing the project, unsuccessful attempts, cache work, extra measurements, optimization and fusion. Record total wall time externally as well to include interpreter setup, file accounting and shutdown. Reopening all records with `verify`, exporting, rendering reports and independent scoring are separate checks. Never compare the full time with only the [6B.2 selected-input solve](phase-6b2.md#fresh-replay-of-the-selected-images).

Count distinct prepared positions including any later omissions. Scouting uses already selected images. Video decoding can require intermediate pictures to reach requested samples. The position count measures extracted lens pairs, not every picture decompressed inside a codec. For each attempt, the report distinguishes complete report reuse from native cache hits on newly run sections. Reused reports add no native work. The native counters include successfully verified gyro-assisted pairs before cycle filtering and adjacent gyro constraints in the polish pass.

The retained size counts regular file sizes once per inode in the output directory. It includes prepared media, diagnostics and up to 4 GiB of disposable native cache in addition to project data. It excludes the original video. Peak RSS is reported separately for the driver and its largest child, in bytes. Summing those two independent maxima would overstate what is known about concurrent use.

## Geometry and failure policy

### Sensor model

The reader accepts a checked subset of X5 raw trailer records. It checks record bounds, exposure alignment, supported ranges, sample cadence, clock continuity, saturation and coverage. The mount, time correction, accelerometer bias and lever arm are fixed estimates from a separate house recording. They are not a surveyed calibration. Cameras with different modes, firmware or physical alignment need independent validation.

Rotation maps world coordinates to the rig in right/down/forward axes. The initial inertial heading is arbitrary. The solver uses relative orientations. For each pair of successive time intervals, the reader integrates specific force with rising then falling linear weights matching the difference between consecutive mean velocities. The force is expressed at the middle rig, in m/s². Differentiate the offset between rig and IMU with the same timestamps. Fit a local gravity vector and one metric conversion per observable section. Constant velocity, poor excitation and disagreement with short-term visual turns cannot supply scale. Robust log-scale and vertical residuals constrain the similarity graph with a shared gauge. No endpoint position is assumed.

The Blood verifier tries a rotation-assisted translation hypothesis for a failed visual pair. It still needs measured correspondences, triangulation and parallax. In the final native adjustment a relative gyro factor needs at least eight active shared tracks and angular agreement. At least 80% of eligible steps must agree. Both the normal equations and trial cost include the robust rotation terms.

The global sparse bundle jointly updates measured camera centers, orientations, sampled 3D landmarks, local scale factors, a metric conversion and gravity. It uses measured fisheye directions with fixed physical lens origins. It eliminates each landmark's three coordinates in the linear solve, anchors the first pose, and checks a separate subset of sampled tracks before accepting the updates. Those tracks already contributed to local reconstruction. This is an internal consistency check. Refit point seeds for each section and run native triangulation, reprojection and fusion on the full track set. No path-only transformation is applied to a saved cloud.

### Reuse and rejection

A section has at most 256 positions. Its saved report can be reused only in the same invocation under an identical solver configuration and ordered inputs, including frame names, masks, camera calibration and any attitude samples. The source identity, image hashes, binary and stored report are checked. Insertion preserves original samples. A window that exceeds the native bound is split locally. Unchanged windows keep their measurements even if their global indices move. Sparse extractions seek to groups of requested timestamps and verify both lenses against the original packet clocks. Cached feature and match results remain available under the project's storage budget.

On motion-enabled windows with average spacing over 0.2 seconds, two consecutive failed narrow searches switch the next window to wide matching first. This includes roll hypotheses. A failed wide-first solve can still try narrow matching. Dense windows reset the policy. The report records which sections started wide in each round. When a section fails on a single endpoint already registered in its neighbor, retry that section one position shorter only if at least 36 shared positions remain. This changes the window boundary and retains the exposure in the reconstruction. The same join checks still apply.

During a registration failure, inspect three-view track counts in the successful sections. Batch weak cuts with the new measurements around the failing positions. If a join fails, try the measured dips in that overlap first. Once fusion identifies actual weak cuts, use those locations in preference to local estimates.

An isolated interior exposure missing after the wide attempt may be excluded only when no accepted covering section registered it. A rejected fragment may contain a local estimate, which remains in its original report. Record the omitted source frame and neighbors in a new project revision, keep the original, and solve the changed windows again. Require direct shared landmarks across the omission, the standard overlap checks, at least 20 three-view landmarks across every cut and at least eight observations per registered position. Require at least 120 three-view tracks per position on average and p95 angular residual at most 0.20°. A disconnected interval cannot be replaced by an inertial pose. A rejected attempt leaves diagnostic JSON and content-addressed native reports in `sections/`. Each attempt lists their keys, including useful local submodels. Their gauges are independent.

For returns, retrieve distant visits from the masked images. Check an independent 32-position model and two disjoint four-position confirmations under the [previous geometric gates](phase-6b2.md#opt-in-revisit-search). After the first inertial adjustment, corroborated returns may enter a second joint adjustment. Each constrains relative displacement and rotation derived from the two visits, allowing an actual offset. All accepted returns must still pass cycle checks. These factors do not merge the independent verification landmarks into the published cloud. Distinguish them from [final shared-point counts](match-comparison.md).

## Evaluation protocol

Use the same long interior development recording as [6B.2](phase-6b2.md). Aim for about two measured positions per second before local retries. Keep the geometry floors above fixed. Compare with the dense 6,293-position solution on the same timestamps. Targets are below 1.94% held-out center RMS and 6.32% late center RMS. Match the original timestamps to a separate SLAM-assisted trajectory. Fit a similarity to alternating camera midpoints and score the other half as a fraction of reference span. For late drift, align only the first quarter and test the last quarter. The reference has its own errors and supplies no reconstruction inputs.

### Development trials

An early diagnostic reused the 3,850-position visual section reports. On 142 common timestamps, adding scale and gravity to the section graph reduced held-out / late disagreement from 4.12% / 12.07% to 3.72% / 10.88%. Adding global visual-inertial adjustment to the original graph gave 1.71% / 4.69%. Combining both gave 1.56% / 3.99%. This diagnostic preceded the additional check for duplicate detections across the fit and validation samples. On 31,152 fixed observation triplets, median angular error changed from 0.0706° to 0.0740° and p95 from 0.2240° to 0.2236°. Seventeen triplets no longer met the depth or parallax checks. These were existing reconstruction observations.

The first full development command stopped after 1,024 seconds on a missing Python import during insertion. Of 19 initial windows, 18 required wider matching and those unsuccessful narrow searches took 150 seconds. That motivated the matching policy above. Saved reports were used for separate diagnostic retries. These trials do not supply an end-to-end timing.

## Full interior run

**The automatic run took 28 min 9 s, including all five rejected rounds.** One command started from the original 39,791-position INSV with no prepared media, project, section reports or native cache in the destination. All 2,420 positions shared with the dense project had identical image and mask hashes. The input and tools had been used before on this machine. This measures a fresh project, with no attempt to evict OS caches. The command above used the release build of Blood 0.0.19, eight CPU threads, VideoToolbox, X5 masks and opt-in `--loops`. Results are from one timed run on one development walk.

| Round | Positions | Fresh solves | Reports reused | Solve and save or reject | Added | Insertion | Outcome |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 | 2,756 | 23 | 0 | 435.14 s | 76 | 35.59 s | Two incomplete sections |
| 2 | 2,831 | 13 | 13 | 243.49 s | 30 | 27.50 s | Three weak cuts after fusion |
| 3 | 2,861 | 6 | 17 | 84.41 s | 20 | 24.72 s | Two incomplete sections |
| 4 | 2,881 | 4 | 18 | 59.70 s | 10 | 22.83 s | One incomplete section |
| 5 | 2,891 | 2 | 19 | 32.35 s | 176 | 35.72 s | Failed overlap consistency |
| 6 | 3,067 | 10 | 22 | 136.75 s | 0 | — | Accepted and saved as revision 7 |

Initial selection and setup took 6.76 s, preparation 520.91 s (421.05 s extraction, 91.87 s masking, 7.99 s hashing) and import 22.12 s. Later insertions took 146.36 s, including 58.49 s of additional extraction and 14.29 s of masking. The six solve attempts took 991.86 s combined. Elapsed time through saving was 1,688.11 s. External wall time was 1,688.81 s. The earlier dense run's 610.05 s and selected replay's 442.23 s both exclude preparation and failed attempts. The automatic run still spent more time solving than either, even excluding image preparation. Faster end-to-end performance remains unproven.

The first pass selected 2,095 regular timestamps and 661 extra motion samples. The driver prepared another 312, giving **3,068 distinct positions**, about 2.31 per second and 51.2% fewer than the dense baseline. It extracted and masked 6,136 lens images. One duplicate endpoint at source index 11,077 was removed from the failing window only. Its neighbor registered it. Source index 30,609 was the sole missing position in a wide 190/191 model, outside the overlap. A rejected 111/191 narrow fragment registered it with 19 observations. This is an omission from the connected model, with no conclusion about image quality. Its original images and both reports remain available. The final bridge between 30,603 and 30,615 has 472 verified inliers and 108 shared landmarks. All 3,067 retained positions registered, including both endpoints. The earlier diagnostic replay produced identical camera records, mask digests, pair tables and saved landmark chunks.

Of 147 section and return requests, 89 reused complete reports. Of 58 new native calls, 17 returned an incomplete result and cost 140.13 s. First-round unsuccessful narrow searches took 15.75 s. Their apparent savings over development do not all translate to end-to-end savings. Wide searches started with fewer cached features. First-round solve time fell from 459.68 to 435.14 s, including the new search for weak cuts. Across new calls the native cache supplied 11,212 of 19,948 lens feature sets and 94,126 of 201,536 local lens match sets. It reported zero write failures. There were 41,107 distinct proposed rig pairs, of which 24 touched the omitted exposure. Of the retained 41,083, there are 39,001 with recorded verification counts.

### Trajectory and geometry

| Same 142 timestamps | Held-out center RMS | Late center RMS | Lens 0 rotation p95 |
|---|---:|---:|---:|
| Earlier 3,850 selected | 4.12% | 12.07% | 8.37° |
| Dense 6,293 | 1.94% | 6.32% | 4.45° |
| Automatic 3,067 | **0.55%** | **0.95%** | **1.41°** |

On all 224 matching timestamps between the automatic and independent estimates, the three measures were 0.57%, 1.07% and 1.37°. Restricting to 173 shared by all three trajectories gave 0.56%, 0.82% and 1.30° for automatic versus 1.90%, 6.19% and 4.32° for dense. This walk has been used for development. The experiment establishes closer agreement with one independent reconstruction on this recording. It does not establish absolute accuracy, generalization to a new walk or superiority to that reference.

In the final 22 sections the native solver accepted 5,594 additional gyro-assisted pairs before cycle filtering and 4,177 adjacent gyro factors, including overlap duplicates. Twenty-one sections supplied scale and gravity measurements. The first bundle used 16,936 landmarks and reserved 2,826 for validation. Their p95 angular error fell from 0.1674° to 0.1559°. A separate joint return fit used 16,941 landmarks, with validation p95 moving from 0.1561° to 0.1595° on its own 2,827 checks. No validation triplets failed the geometry gates in either pass.

Search compared 2,015 scout pairs. One return between the first and last sections had 880 strict crossing landmarks, with 702 and 197 in the two confirmations. Joint adjustment reduced the cycle discrepancy from 5.77% of route span and 3.98° to 0.17% and 0.09°. The other proposal had 42 strict crossings and registered only two of four positions in its first confirmation. It contributed no return constraint.

The final cloud has 914,450 points and 3,188,095 observations. Fusion began with 1,281,321 section points, merged 286,926 and rejected 79,945, reporting 5,827 conflicts. The weakest of 21 joins had 84 shared three-view tracks. At least 51 observations supported every registered position. Cut 720 at source index 11,020 (367.70 s) had **exactly 20** three-view tracks, the acceptance floor, against a nearby median of 245.5. The denser reference had 94. The automatic solution had 565,867 three-view tracks (184.5 per position) versus 1,940,171 (308.3 per position) on dense. Median and p95 angular errors were 0.0493° and 0.1725°. The dense p95 was 0.168°. The better trajectory came with lower visual coverage and less margin against disconnection.

### Coverage and returns

First restrict each track to the same 2,094 original timestamps present in all three solutions. Compare using identical source IDs, clocks, image bytes, mask digests and calibration. Require three observations after restriction.

| Original positions shared by all three | Automatic | Earlier 3,850 | Dense 6,293 |
|---|---:|---:|---:|
| Three-view tracks | 276,477 | 249,168 | 324,246 |
| Observations on those tracks | 1,118,156 | 966,038 | 1,258,884 |

This restriction removes the one omitted original from all three counts. The automatic solution has stronger repeated support than the previous reduced run under this test. Coverage across the images tells a different story.

On the original 2,095-position grid, count a missing image as empty. Divide each lens into 32 × 32 cells and mark those containing an observation of a track spanning at least three positions anywhere in the walk. The automatic run covered 533,107 cells, including 485,633 of the dense run's 904,489 (53.69%) and 47,474 other cells. The earlier 3,850-position run covered 565,635. This measures image coverage. A single surface can occupy many cells.

The [pair comparison](match-comparison.md) used a separately prepared 2,750-position Spirula reconstruction of the same recording. Settings, camera sampling and preprocessing differ. Among pairs at least 60 seconds apart, 149 Blood pairs and 5,823 Spirula pairs had at least 20 verified links. Blood's links here are concentrated at the return. **No pair this far apart shared a final Blood landmark.** In Spirula, 8,327 pairs shared at least 20. On just the 224 identical timestamps there were 0 versus 37 pairs with at least 20 shared landmarks and 0 versus 30 with at least 20 verified links. This subset misses all 16 positions of the second visit in Blood's accepted return. A successful trajectory constraint still leaves the two visits with separate landmark identities. General long-range retrieval and verified fusion across visits remain open work.

### Cost and solver follow-up

The run retained 14.88 GiB including all attempts and diagnostics. This includes 375.5 MB of durable project data, a 4.00 GiB cache, 1.81 GB of native reports and 9.47 GB in the prepared directory. The driver peaked at 4,298 MiB RSS, the largest child at 2,382 MiB and the highest reported native section peak was 679 MiB. These are separate maxima. The largest child figure includes video preparation. The original timed driver used the default sparse linear solver ordering.

A separate replay of the two global adjustments on the exact final reports identified high memory use during sparse factorization after adding the return. The four shared gravity and scale unknowns connect many cameras. Eliminating them early can turn a sparse block into a dense one. The current driver uses symmetric minimum-degree ordering on the damped, gauge-fixed normal system. It checks the double-precision linear residual against `1e-8 * max(norm(rhs), 1e-12)` and retries with the standard pivoted solve if necessary. Only steps that pass the residual check enter the nonlinear cost check.

In the isolated diagnostic, ten linear solves fell from 29.26 to 1.65 s and process peak from 3,948 to 803 MiB. A second workflow check used the prepared initial images and all 147 saved native responses, exercising all six rounds including extractions, insertions, adjustment, fusion and publication. The driver peaked at 960 MiB in that cached check. Neither final adjustment needed the fallback. Camera rotations changed by at most 9.1 × 10⁻¹³ per matrix entry and translations by 2.7 × 10⁻¹¹ per component in reconstruction units. All 914,450 landmark measurement records were identical. The maximum absolute change in any point coordinate was 4.73 × 10⁻¹⁰ reconstruction units or less. Fusion statistics, the pair table, masks and all reported trajectory scores were unchanged at the precision shown. The full 1,688.81 s timing and 4,298 MiB driver peak above predate this optimization. A fresh full run with the new ordering has yet to be measured.

## Regression checks and limits

* The strict visual path with motion disabled registered all 30 positions from the first 480 house frames at step 16. It retained 17,920 points. With just two consecutive frames and no reliable geometry, the driver returned failure, recorded an incomplete reconstruction and kept only the import revision.
* The 256-position house replay retained all 130,024 points and matched the original camera transforms and archived tracks. After a mask edit the cached solve and clean replay agreed at 130,020 points. The full 2,043-position visual house run was not repeated for this revision.
* Fountain-P11 registered five of five images with 13,425 landmarks and 0.08185 px median reprojection error. Generated fusion across 4,097 positions retained 102,425 observations and all 28 joins.
* Both final interior archives passed verification. The cached check reproduced the independent scores to the precision reported above. Further evaluation needs a different long recording. There was no new timed Spirula or COLMAP run, splat training, GPU solver test or cross-platform benchmark in this phase.
