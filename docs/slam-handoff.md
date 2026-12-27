# From video tracking to the final map

An indoor X5 walk took **11m 30s** from video to saved project with [track coverage](slam.md#inspect-coverage-before-mapping) set to 0.8. It registered all 2,811 selected positions in one attempt. The previous guided run took **17m 47s** and needed a second attempt. Most of the gain came after frame selection. The new run used more memory and temporary space.

The [tracker guide](slam.md) explains which measurements a solve can reuse and when a position estimate is trustworthy.

## Repeat the measurement

The private interior recording contains 39,791 paired exposures at 30000/1001 Hz. Each lens measures 3,840 pixels square at capture and 1,024 for reconstruction. The test machine used an Apple M4 Pro, 48 GiB of memory, macOS 27.2.1, FFmpeg 9.0.2 and Blood 0.0.22.

Use a fresh directory for each run and the same original dual-fisheye INSV. To run the control, omit only `--track-overlap 0.8`.

```sh
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
BLOOD_THREADS=8 /usr/bin/time -l bin/bsfm walk "$VIDEO" "$OUT" \
  --step 19 --threads 8 --backend metal --decoder videotoolbox \
  --mask x5 --imu auto --loops --retries 8 \
  --slam --keyframes --track-step 4 --revisits --track-overlap 0.8
bin/bsfm spatial verify "$OUT/project"
jq '{initial, measured, registered, omitted, seeded_pairs, selection_s, seconds,
     before_mapping: (.supplement | length), after_selection_s: (.seconds - .selection_s),
     attempts: [.attempts[] | {positions, added, native_reuse, section_work, loop_work}]}' "$OUT/measurements.json"
```

The wall clock includes startup, video decoding, preparation, rejected attempts, repairs and project publication. Subtract `selection_s` to measure the wait after frame selection. The preview also prepares masks and matches concurrently. Adding all the worker durations would count some of this time twice. The loop timer includes the global track graph. Local mapper timings exclude matching, checking revisits, alignment between sections and final fusion.

For long walks `section_work` records completed local solves, including rejected fits. `loop_work` covers independent solves used to verify returns. Each distinguishes fresh work from reuse. A cached section contributes no historic GPU counts, timings or worker peak. The report records hard worker failures separately under `failed`, `failed_label` and `failed_s`. Worker times include loading, matching, validation and overhead. Sum `map_s` and `refine_s` for local camera placement and refinement. When Metal matching overlaps verification, `match_verify_s` records the shared interval once. Add it to `match_s` and `verify_s` when comparing with sequential workers.

For memory, sample the combined resident sizes of the process tree once a second. The peak can include shared pages more than once and can miss short spikes. The maximum RSS from `time -l` alone does not measure the combined peak. Count logical bytes once per inode within the output directory every eleven seconds and at exit. Include temporary files, exclude the input video and measure again after cache trimming.

## Reading overlapping work

For a matched speed comparison, keep coverage fixed and
[check both tracking reports](../benchmarks/README.md#check-equivalent-tracking-work).
In `keyframes.json`, `decoder_wait_s` measures time blocked on decoder children,
including retries. `decode_s` includes concurrent tracking in the dual-decoder
path. `lens_prepare_s` is part of `tracking_s` and includes feature extraction
and optical-flow image preparation. The scratch bound `peak_raw_bytes` covers
up to three gray batches when space allows. With two 384-pair batches at
384 pixels square the bound is 216 MiB, with three it is 324 MiB.

With `--track-overlap`, a failed combined decode or a missing candidate
image triggers one more decode of that batch at the same seek. Both lenses
must pass the same clock and image checks. A second failure stops the run
before revisit fitting. Other walks can still continue with gray tracking
and extract the selected color images separately.

On a masked, prefetched walk, the revisit fit reads a fixed preview while
the main task verifies the color images and masks. Neither task starts a
section solve. In `measurements.json`, `selection_s` includes the fit and
`revisit_overlap_s` reports how much of it ran during preparation. Adding
these stage times counts their overlap twice. Use `through_save_s` for total
latency and `seconds` for a preview-only run. Inspect `revisits.json` for
search budget exhaustion and the actual verdict before comparing times.

## Controlled comparison

Each column represents one fresh run from the same recording. The previous CLI was `6567a5bf7b65` (SHA-256 prefix, 6,836,065 bytes). Both new runs used `7a2b01b778d2` (7,348,272 bytes). They share the decode between tracking and preparation, retain verified measurements through retries and stream detector rows into the global graph. Only the last column enables coverage-based selection and additional patch checks. Timings are single observations on this machine.

| Measurement | Previous guided solve | Same selection, reuse | Reuse and 0.8 coverage |
| --- | ---: | ---: | ---: |
| Tracking and selection | 435.4 s | 426.3 s | 425.9 s |
| Remaining time to saved project | 631.1 s | 314.2 s | 263.8 s |
| End to end | 1,066.6 s | 740.5 s | 689.6 s |
| Peak combined RSS | 3.44 GiB | 3.54 GiB | 4.00 GiB |
| Peak logical output | 13.79 GiB | 15.67 GiB | 15.29 GiB |
| Output retained before cleanup | 12.37 GiB | 12.37 GiB | 12.35 GiB |
| Solve attempts | 2 | 2 | 1 |
| Added before mapping | 0 | 0 | 70 |
| Added during repair | 74 | 74 | 0 |
| Registered positions | 2,815 | 2,815 | 2,811 |
| Landmarks | 770,384 | 770,384 | 767,321 |
| Landmarks seen at least three times | 584,693 | 584,693 | 581,953 |
| Observations | 3,438,255 | 3,438,255 | 3,415,538 |
| Weakest local cut | 67 | 67 | 72 |
| Angular residual p95 | 0.17644° | 0.17644° | 0.17637° |

Keeping the original frame selection cut the wait after selection by 50.2%. The first two runs started with 2,741 positions and added 74 on a retry. Every final camera pose and every landmark chunk matched exactly. All 42,128 frame pairs matched by identity. Search order changed 669 first-search candidate counts, 97 verified inlier totals and two final candidate totals. The retry reused 12 of the 19 section solutions, solved the seven changed sections and repeated two join checks.

The two new runs tracked 39,751 poses each, and both reached the end of tracking in 395.6 s. Every image and mask digest in the two preview reports matched across the 2,756 candidates. The fixed-selection run reused 17,486 of 17,634 lens feature requests and 159,706 of 175,380 upright match lists. It took 25.4 s to place the local cameras and 22.2 s to refine them across both attempts.

Enabling coverage reduced the wait after selection by 58.2% and end-to-end time by 35.3% relative to the previous guided solve. The weakest cut improved from 67 to 72 supporting tracks. The result contains 0.4% fewer landmarks and 0.47% fewer three-view tracks. The coverage check saved another 50.9 s over reuse alone, with 0.46 GiB higher peak RSS. A separate earlier run without SLAM took 770.4 s and registered 2,831 of 2,832 measured positions on a different schedule.

The fixed-selection comparison used 97 held-out positions. The previous and new runs both scored 0.1870% center RMS relative to span and 0.2538° median orientation error. Two trials that also initialized translations in long-walk sections registered every camera, but their center RMS rose to 0.2035% and 0.2111%. The second trial had only 57 tracks at its weakest cut. Long walks therefore use rotation guidance and estimate translations from the image measurements. The [short-walk checks](slam.md#check-which-camera-positions-were-reused) also allow starting positions when the scale, gyro and track evidence agree.

## Why the extra frames moved

The PC export of this recording used Spirula’s tracking option with overlap set to 0.8. Its tracker reported 411.4 s and 39,749 localized exposures. The reconstruction log recorded **118.1 s of mapping within 669.8 s of reconstruction**. It registered all 5,500 lens images at 2,750 paired times. Gaps between log entries prevent a continuous video-to-project timing. The machines, resolutions, frame schedules and stage definitions differ.

Only 191 PC positions coincided with Blood’s original 2,741 selections. The original selection registered every camera inside its local section. Two sections disagreed across 48 shared positions, spanning source frames 11,020 to 11,742. Repair searched for weak connections along the route and requested 74 more positions. The new pass measures [persistent feature coverage](slam.md#inspect-coverage-before-mapping) before starting the solver. A value of 0.8 specifies a fraction of active quadrants. The PC software may use a different definition.

All 2,741 original positions remain. At 0.8 the pass found 94 weak windows among 2,752. It chose 48 midpoints and 22 further positions next to weak turns or breaks in feature continuity. That gave 2,811 positions before reconstruction. Only 15 of the 70 additions coincide with the 74 positions previously added during repair.

| Source frames, inclusive | Original selection | Previous after repair | Coverage 0.8 | Separate PC solve |
| --- | ---: | ---: | ---: | ---: |
| 10,973–11,167 | 11 | 47 | 30 | 18 |
| 17,357–17,509 | 8 | 26 | 18 | 19 |
| 21,651–21,765 | 6 | 16 | 11 | 15 |
| 33,226–33,321 | 6 | 16 | 14 | 11 |
| Four regions | 31 | 105 | 73 | 63 |

The coverage pass added 42 positions inside these regions and 28 elsewhere. The PC frames are used only to score and explain the result. The experiment kept every original selection, so it cannot establish the fewest frames needed for this recording.

### Could we use fewer positions?

Earlier versions tested smaller additions on the same video with the same 0.8 threshold. A version that added 43 positions ahead of time needed another 172 during repair. One that added 48 needed 10 more. Adding 59 finished in one attempt at 2,800 positions, but left only 576,732 tracks seen at least three times. That missed the minimum of 581,770. The final version has 581,953 such tracks, only 183 above the minimum.

These trials changed the choice of frames as well as their number. They also preceded the final point recovery checks. They show why first-attempt success alone was insufficient to pick a version. The 70 additions remain an experimental choice for this walk.

## Where the time went

With coverage enabled, tracking reached the final frame after 395.6 s. It tracked all 39,751 frames from index 40 onward in one map. Selection, including revisit checks and completion of concurrent work, finished at 425.9 s. The following intervals account for the remaining 263.8 s.

| Work after selection | Seconds |
| --- | ---: |
| Finish preparation and import | 28.2 |
| Solve 19 local sections | 73.6 |
| Check return visits, excluding global graph | 52.6 |
| Build and fit the global track graph | 68.5 |
| Fuse sections | 17.9 |
| Remaining coordination, validation and save | 22.9 |

Inside the 73.6 s of section work, placing cameras took 14.8 s and refining them took 13.8 s. The graph time is already inside the 121.1 s return-visit timer in the report. The table splits it out once. The last row is the balance of wall time.

All 19 local sections used rotation guidance. None started from SLAM translations. The solve used 11,329 rotation hints, including 258 direct ones. Across workers it reused 11,700 of 11,840 lens feature sets, 101,872 of 117,516 upright match lists and 15,971 of 16,419 separate roll searches. Overlapping sections request some measurements more than once. No cache writes failed and Metal reported no fallbacks.

## Protecting the existing map

A local measurement that survives another patch alignment can still change a section join. One trial added 1,302 local points without changing the local cameras. Letting those points participate in the global solve changed 16 joins and displaced 95,770 final tracks. The selected method reserves those measurements until the estimated camera path and existing landmarks are fixed.

A control without recovery used exactly the same 2,811 positions and prepared images. The final solve retained all 766,502 control landmarks in order with identical values, including their observations. Of 1,302 proposals, 819 supplied valid new tracks and 483 were rejected. The new tracks used 2,985 previously unclaimed observations. All had at least three views and 351 had at least four. The two solves agreed on all cameras, transforms, joins and revisit fits.

Two 192-position sections matched on CPU and Metal with empty caches and with cached local matches. On three rendered routes with known depth, the same binary produced identical CPU and Metal geometry with recovery enabled or disabled. All 23 additional points passed the depth check. Other depth outliers remained in the original cloud.

## Quality checks

Compare identical source indices, both exposure clocks, calibration, effective masks, image hashes, features and registration. The tracker must produce one continuous route with no loss after bootstrap. For a changed selection, compare the original retained images on their shared timestamps and count every extra position separately.

Use sensor zero for orientation and the midpoint of the two optical centers for translation. For a rig pose mapping world coordinates to the rig by `R X + t`, the center is `Rᵀ (midpoint − t)`. Match exact display indices against the independently adjusted PC trajectory. Fit one positive-scale similarity on alternating rows in time order and score the other rows. Divide center RMS by the diameter of the matched reference centers. The comparison checks agreement between reconstructions. It cannot establish absolute accuracy.

The fixed-selection protocol keeps the [194 PC frame indices shared by the earlier set of routes](slam.md#full-x5-interior-walk), with 97 for alignment and 97 for scoring. If row-vector centers transform as `s C Q + b`, compare the absolute world-to-lens orientation `R₀ Q` with the PC orientation at each test frame. Relative turns can hide a constant orientation error. The first-quarter drift diagnostic uses a separate fit.

For an optional change of selection, preserve all 2,741 initially retained times. Count missing initial times, replaced repair frames and new frames separately. Run `spatial verify` on both projects with the original media available. Check the PC recording, frame numbering, lens order and pixel geometry separately. Numeric filenames alone cannot establish those facts.

```sh
python3 benchmarks/compare_walks.py "$NEW_PROJECT" "$REFERENCE" \
  --baseline-project "$OLD_PROJECT" --reference-pixels
```

Intersect the registered times in all models before splitting. Recompute the baseline on those same rows and require at least 90 distinct withheld positions for this capture. Report missing views for each model and compare the split digests before ranking trials. If they differ, score all the trials together on one intersection. Check each route quarter and the unadjusted PC track separately. These rows are withheld from similarity fitting. Repeated tuning on this walk still needs confirmation on an independent recording.

Before tuning, allow at most 0.01 percentage point more center RMS and 0.01° more median rotation error. Require complete registration, no omissions, at least 99.5% of both landmark counts, at least 60 local tracks spanning three positions at the weakest cut, and p95 angular error at most 0.17844°. Check the weakest cuts as well as totals. Good reprojection alone can hide a change of scale along the route.

### Local connections

For a cut between successive positions, count tracks with at least three observations that cross the cut in a step of at most 12 selected positions. A feature seen again a minute later can connect visits without supporting the intervening path.

We compared the weakest cut in each interval between consecutive positions common to both solves. Of 2,755 intervals, support increased in 1,503, fell in 1,185 and stayed the same in 67. In the 38 intervals with fewer than 150 supporting tracks previously, 28 improved and 10 weakened. The largest relative drop across the whole walk was between frames 17,385 and 17,404, from 2,474 to 533 tracks. The threshold of 150 here describes a subset for inspection. The acceptance minimum was 60.

### Independent comparison on the interior

The previous solve after repair and the new solve share 2,756 times, including 15 additions. Separately they match 195 and 197 of the 2,750 adjusted PC times. The three reconstructions have 193 times in common. Of those, 192 belong to the earlier set of 194 and one is outside that set. Recomputing the alternating split on these 193 shared times gives 97 for fitting and 96 for scoring both trajectories.

| Shared reference metric | Previous guided solve | Coverage 0.8 |
| --- | ---: | ---: |
| Held-out center RMS / span | 0.1871% | 0.1618% |
| Median orientation error | 0.2412° | 0.1903° |
| Orientation error p95 | 0.4948° | 0.4301° |
| Last-quarter center RMS / span after first-quarter fit | 0.2983% | 0.2941% |
| Worst later center error / span after first-quarter fit | 0.5970% | 0.6695% |

The overall change does not apply uniformly. In the first quarter median orientation error rose from 0.1741° to 0.1858°. Center RMS rose slightly in the third and fourth quarters. Against the unadjusted PC tracker on a separate split with 1,376 test times, center RMS fell from 0.7078% to 0.6961% and median rotation error from 1.5589° to 1.5418°.

The reference-pixel test uses only external measurements. It triangulates a landmark from a nearby pair, then predicts a measurement on another visit. For 766 landmarks seen again after 10 to 60 seconds, median angular error rose from 0.2039° to 0.2077°. For 384 landmarks with gaps of at least a minute, the median fell from 0.2467° to 0.2294°. The adjusted cameras and the measurements come from the same PC reconstruction, so those checks share a reference. Neither establishes true scene geometry.

### Checks on other selections

On a second X5 recording of 4,086 paired exposures, a step of 15 selected 269 positions. The coverage pass checked 273 windows, found none weak and added no positions. Enabling the check preserved the cameras, all 111,617 landmarks and all 668,045 observations. With a denser step of 8 and coverage off, both CLIs registered all 432 positions, with identical camera poses and 159,019 landmarks. That run took 103.3 s with reuse and 105.0 s previously. These single timings tell us little about speed on short recordings.

The first 1,650 paired exposures of the second recording gave a single solve of 108 positions at step 15. Of these, 104 started from SLAM positions. The other four were placed from the images. All 107 adjusted steps passed the gyro check. Placement took 0.35 s against 0.44 s with rotation hints alone. Refinement took 0.58 s in both. The whole runs took 19.62 s and 19.83 s respectively. Landmarks changed from 61,315 to 61,271 and the number seen at least three times rose from 43,990 to 43,993.

Three prefixes of the interior recording show why offering starting positions does not guarantee their use. At 722 exposures the scale check rejected the start and the solver used verified rotations. At 2,223 and 2,945 exposures the agreeing pairs failed to connect enough cameras. After retrying without the route and searching for camera roll, both solves registered every position. All three prefixes matched the previous camera poses and landmark data exactly.

On the public Fountain subset the final CLI registered all five photos with 13,425 landmarks, 0.0464° median relative rotation error and 0.0302% center RMS relative to span. The rendered room registered all 24 positions with center RMS of 0.064 cm after alignment. These controls exercise the shared solver. They do not establish the quality of keyframe selection on other real walks.

A decoder failure test forced a refusal while another decoder was writing the next range. The command exited with code 2. It left a diagnostic report, no running children, no scratch directory and no published project. With the failure removed it registered all 269 positions. Both runs left the input unchanged.
