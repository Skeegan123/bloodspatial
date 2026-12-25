# Recovering a stalled walk

Start with a [versioned project](phase-6b.md#prepare-and-run). Preserve each accepted revision. A failure can be useful evidence about which exposures to insert. SLAM, a global loop-closure guarantee, combining independent captures and interactive gap repair remain outside this checkpoint.

## What changes on a retry

* The local mapper still starts on the strongest verified pair. After a stall on more than 64 positions it can try two other seeds with at least one previously unreached endpoint. Each attempt starts with an empty map. Keep the largest measured component and never splice poses from disconnected seeds. A complete first pass skips the extra work.
* Large turns can rotate an upright descriptor out of the mutual nearest-neighbor test. A failed default long-walk section already gets a wider pair search. During that retry, for separations of one to three slots and fewer than 400 proposals on a lens, test relative image rolls of ±15°, ±30° and ±45° on at most the first 512 descriptors per image. Rotate the spatial cells and gradient bins halfway on each side. Opposing lenses can choose opposite signs. Only a higher seed count than the upright search with at least eight matches earns a full guided pass. Both lists use the original mutual ratio test. Keep the longer list for the unchanged geometric, cycle, track and pose checks. These CPU probes do not change upright cache entries. Cache hits count reuse of the original match lists.
* A refined 65–256-position project that exits with an incomplete reconstruction retries once with roll matching at its requested window. An already successful standalone project takes the same path as before. The lower-level native `rig` command can reproduce the second pass explicitly with `"walk_roll": true` in its rig JSON.
* A fully registered window can still have a bad join. Before solving the global graph, check each 48-position overlap. After a rejection, prioritize the side with fewer observations at its weakest shared camera. A section gets at most one wide attempt in total. A replacement must pass every adjacent overlap, including the one on its other side. Keep the union of attempted pairs for scoring. The report lists the strongest candidate count and retains `first_candidates` where a retry found more.
* When no backbone fixes the gauge, use a more accurate iterative linear solve inside the graph optimizer. A long optional bridge can appear consistent in its own units while bending a narrow required overlap out of tolerance. Drop optional cycles crossing that cut and solve again from the original chain. A remaining bad join or a failure to converge still rejects the solution.
* In `--profile` mode the native solver logs verified edges, cycle results, seeds, placements and boundaries where placement stopped. A link connects two detections. A tie needs a triangulated point supported by cameras already placed. On the original first section, one edge had 408 links but only six usable ties for the next pose. At least eight were required. Adding neighbors alone could not fix this.

### Use additional exposures

Run the following in fresh directories. `--all-sections` continues collecting evidence after failed sections. Only use the remaining commands after a local rejection, with the original recording, calibration, decoder and mask settings. For a completed solve, inspect the accepted poses directly.

```sh
python3 apps/cli/spatial.py solve runs/scene --binary bin/bsfm --backend cpu \
  --threads 8 --window 5 --all-sections > runs/attempt.json
```

```sh
python3 tools/walk_infill.py runs/prepared runs/attempt.json runs/selection.json
python3 tools/long_insv.py "$VIDEO" runs/filled --indices runs/selection.json \
  --reuse runs/prepared --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 apps/cli/spatial.py insert runs/scene runs/filled/rig.json runs/filled/frames --video "$VIDEO"
python3 apps/cli/spatial.py solve runs/scene --binary bin/bsfm --backend cpu --threads 8 --window 5
python3 apps/cli/spatial.py verify runs/scene
```

The selection is a complete, strictly increasing JSON list of zero-based video frame indices. The planner keeps all originals. It uses adjacent and two-step candidate counts in rejected sections to split each weak interval into two, three, four or six parts where possible. These are sampling heuristics. No pose, landmark or score from another reconstruction enters the solver. For an isolated test, `--prefix 184` limits the original positions and requires a new project instead of `insert`.

Repeat `--reuse` to include a previously prepared pilot. Conflicting pixels, timestamps or recipes are errors. As in 6B, legacy preparations missing hashes rely on the supplied original. The recording identifier samples bytes and is not a full video checksum. Checked PNGs are hard-linked, so keep source and destination on the same filesystem and treat prepared images and masks as immutable. Use the project for mask edits. Decoding still advances through intervening video frames, but scaling, PNG creation and automatic masking only process missing outputs.

### Pose consistency and size limits

The [6B geometry and rejection rules](phase-6b.md) still apply. Poses take world points to rig coordinates. When a regularly sampled backbone agrees with every section, its center and rotation differences can correct slow drift. Require at least eight controls per section, 16 total and predictable residuals at two lags. Apply at most a quarter of a typical coarse step and 0.25° overall, limiting incremental corrections to 5% of each measured step and 0.01°. Only the correction field is interpolated. Missing poses still reject the solution. Fusion reprojects observations against the resulting cameras.

* Projects and INSV preparation no longer stop at 4,096. An omitted `--limit` samples to the end of the source. Dense operations stay local to at most 256 positions. The default long-walk windows contain at most 192 with 48 positions shared.
* Metadata and file sizes still matter. Individual rig and capture documents, the archive index, the native fusion plan and a single streamed point have 64 MiB budgets. The project history has a 4 MiB budget. A native section report has a 512 MiB input budget. Pose tables, pair records, error quantiles, scratch files and Studio display buffers grow with the selection. There is no promise of constant memory.
* Archive lens slots, per-track observation counts and global position/feature keys must fit their 32-bit fields. Crossing counts use signed 32-bit values. An archive with a track above 16,384 observations uses a version 2 singleton block. Ordinary archives retain version 1. Studio widens the display records when 16-bit indices or counts would overflow.
* `python3 benchmarks/check_fusion.py --binary bin/bsfm` projects a fixed grid through a moving camera and exercises native fusion, report validation and archive reopening with 4,097 positions. This tests indexing independently of feature detection and pose recovery.

## Evaluation protocol

Use Blood 0.0.19 at the workspace revision and the release command from the [README](../README.md). The private runs used eight CPU threads, one process at a time and new project directories. Time covers solving and saving from prepared inputs unless a different stage is named. Compare wall time and maximum resident set size separately from temporary storage, disposable cache and retained project bytes. Poses from other tools, held-out rays and score files never participate in registration or fusion.

```sh
python3 benchmarks/walk_replay.py "$INTERIOR" runs/interior-original --video "$INTERIOR_VIDEO" --binary bin/bsfm
python3 benchmarks/walk_replay.py "$INTERIOR" runs/turn --video "$INTERIOR_VIDEO" --binary bin/bsfm --limit 184 --window 12
python3 benchmarks/walk_replay.py "$HOUSE" runs/dense --video "$HOUSE_VIDEO" --binary bin/bsfm
python3 benchmarks/walk_score.py runs/dense/project "$HOUSE_256/result" "$BEARINGS"
python3 benchmarks/project_replay.py "$HOUSE_256" "$HOUSE_VIDEO" runs/legacy --binary bin/bsfm
```

### Interior walk

The first evaluation remains [frozen at 6B](phase-6b.md#independent-interior-evaluation). This capture is now development data. Its 2,095 rig positions used every nineteenth frame and the same 4,190 masked 1,024-pixel lens images. The default 6B.1 run reached 1,775 distinct positions in at least one local fit, up from 627. Five of 15 windows registered fully, up from zero. The full solution remained rejected. It took 362.69 s and 590 MiB peak RSS. The failed project had only revision zero. These are local results without a common coordinate system.

On the same first 184 positions, widening the original search from five offsets to twelve at 6B raised registration from 22 to 33. Retrying seeds alone got 70 at twelve offsets. The automatic roll retry got all 184 in the same project. The two attempts and save took 20.82 s with 444 MiB peak process RSS. Across the cut before zero-based position 77 the adjacent pair went from 38 candidates to 552 with 456 verified links. Before position 87 the counts went from 73 to 1,206 with 1,099 verified. All 61,847 exported points matched the reopened project, with 33,501 in at least three views and at least 74 such tracks across every cut. The p95 angular residual was 0.178°.

Spirula 2026.12.15 with the same 368 images and masks, 12 sequential offsets, no loop closure and no SLAM returned two overlapping models spanning positions 0–140 and 129–183. For each component fit a similarity on alternating camera midpoints and evaluate the others. On 70 and 27 held-out positions respectively, Blood's center RMS disagreement was 0.55% and 0.46% of component span. The corresponding p95 lens-0 rotation disagreement was 1.40° and 0.55°. Neither model provides surveyed truth.

An earlier sampling experiment used the first 184 original positions and 267 additional synchronized exposures selected from the 6B failure report. It needed 56.15 s of additional preparation with the originals reused. A development build without roll retries recovered all 451 positions in three sections with 1,087 and 892 shared three-view tracks at joins. Solve and save took 31.13 s and 657 MiB peak RSS. All 225,850 exported tracks matched the reopened archive. The denser selection changes the input and cost.

### Full interior recovery

Use the [original rejected diagnostic](phase-6b.md#independent-interior-evaluation) from the 6B pass over every section for this replay. A new rejection can produce a different selection. The pilot is optional and only saves repeat work.

```sh
python3 tools/walk_infill.py "$INTERIOR" "$DIAGNOSTIC_6B" runs/all.json
python3 tools/long_insv.py "$INTERIOR_VIDEO" runs/full-prep --indices runs/all.json \
  --reuse "$INTERIOR" --reuse "$PILOT" --size 1024 --decoder videotoolbox --mask-mode x5 --mask-padding 14
python3 benchmarks/walk_replay.py runs/full-prep runs/recovered --binary bin/bsfm --video "$INTERIOR_VIDEO"
```

The selection kept 2,095 originals, reused 267 pilot positions and inserted 3,931 more exposures. All 2,362 existing lens and mask pairs were shared. Preparation took 592.47 s including 443.88 s for decoding and reuse checks, 132.38 s for masking and 16.20 s for hashing. It wrote 12.16 GB of new PNGs and reused 7.25 GB. Preparation peaked at 2.34 GiB RSS.

The first attempt registered all 44 sections but rejected the join of sections 1 and 2. Over zero-based positions 284–331, p95 disagreement was 17.31% of overlap span and 3.036°. The weaker section had only 165 observations at one position. A wide retry on that section alone brought the local p95 values to 0.099% and 0.077° while also satisfying the preceding join.

**Accepted on a clean replay.** The automatic retry selected the same section. The saved project contains all 6,293 positions including all 2,095 originals. The one coarse backbone placed only 2/252 cameras and was discarded. Of 21 shorter bridges, 14 registered every camera and eight contributed consistent constraints. All 43 required joins passed. The worst p95 across joins was 2.65% of overlap span for centers and 0.453° for rotation. At least 343 shared three-view tracks supported each join, with at least 94 across every consecutive cut.

* Fusion received 3,510,354 section landmarks, merged 725,950 and rejected 142,349 including 16,931 conflicts. The final 2,642,055 landmarks included 1,940,171 seen in three or more positions, with 10,693,648 observations. The p95 angular residual was 0.168°. Project verification took 52.71 s. Export took 37.95 s and an independent readback matched all 2,642,055 tracks against the reopened project.
* Import took 44.24 s. Solving and saving took 610.05 s, including 13.58 s for the replacement and 10.89 s for fusion. Peak process RSS was 1.71 GiB. Peak scratch was 5.25 GiB, retained project data 614 MiB and disposable cache 512 MiB. This excludes preparation, previous experiments, separately retained diagnostic copies and export.
* **Drift remains measurable.** An independent comparison with a SLAM-assisted reconstruction aligned camera midpoints by one similarity on alternating exact timestamps, fitting 226 and holding out 225. Center RMS disagreement was 1.72% of the reference span, median 1.12% and p95 3.27%. Lens-0 rotation p95 was 4.32°. With only original exposures in common, 71 held-out timestamps gave 1.94% center RMS and 4.45° rotation p95. Fitting just the first 112 shared timestamps raised center RMS disagreement on the last 112 to 5.40%.
* The largest disagreement in successive rotation was 2.88° near 6 min 10 s inside section 11. No optional bridge survived there. A post hoc check found a dip in shared tracks across that interval even though enough observations supported its local poses. Flagging weak internal cuts for additional measured connections is a follow-up. The SLAM-assisted poses were used for scoring only and provide no absolute accuracy guarantee.

### Dense house check

The two programs received the same 4,086 lens images and masks at 1,024 pixels per lens, checked by digest. Both reconstructed 2,043 rig positions. Each timing is a single process run on an M4 Pro with prepared inputs. Blood includes project saving. Spirula used a cold process on separate APFS clones. The comparison excludes extraction, masking and subsequent export verification.

| Run | Seconds | Peak process RSS | Attempted rig pairs | Points | Seen in 3+ positions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Blood CPU 6B | 241.75 | 1.17 GiB | 12,226 | 442,159 | 393,831 |
| Blood CPU 6B.1 | 219.87 | 1.17 GiB | 12,226 | 441,839 | 393,606 |
| Spirula GPU sequential | 416.57 | 10.83 GiB | 20,375 | 637,171 | 498,388 |

Spirula 2026.12.15 (3b01378) used its fitted rig, masks and `sfm auto --quality high --max-image-size 1024 --threads 8 --decode-threads 8 --pairs sequential --no-loop-closure --overlap 10`. This attempted 40,750 lens pairs. The tools use different search schedules. Blood covers wider temporal intervals with fewer pairs. RSS excludes separate GPU allocations. A different run with Spirula's default loop search stopped after 165 s and has no completion time. These numbers describe one configuration and scene. The comparison does not establish a general speed or accuracy ranking.

The scores below measure angular disagreement on unused camera pairs using independently matched features and the same initial thin-prism rays. Each cell gives median / 90th percentile in degrees. Smaller is better. The second schedule uses 255 different timestamps, starting at zero-based position 4 with stride 8, reserved for a separate check. Both schedules excluded every attempted pair, including retries and return searches. All listed pairs were available and none required exclusion.

| Positions and pairs | Blood 6B | Blood 6B.1 | Spirula sequential |
| --- | ---: | ---: | ---: |
| Original, 264 short | 0.0438 / 0.0662 | 0.0419 / 0.0652 | 0.0555 / 0.1009 |
| Original, 85 long | 0.0613 / 0.1051 | 0.0518 / 0.0748 | 0.1832 / 0.7772 |
| Midway, 265 short | 0.0436 / 0.0650 | 0.0428 / 0.0613 | 0.0546 / 0.0987 |
| Midway, 84 long | 0.0625 / 0.1055 | 0.0530 / 0.0832 | 0.1635 / 0.6285 |

**Lens calibration changes the short-range result.** A separate sensitivity check used each solver's own model for the same 80,571 verified correspondences. The original pixels for all 161,142 endpoints agreed with the COLMAP keypoints within 0.00000005 pixels. The check recomputed rays with Blood's native Mei model and Spirula's exported thin-prism cameras, keeping every pair. Spirula leads narrowly at short range. Blood retains the lower long-range errors. Both tests measure consistency within a single capture.

| Own calibration, degrees | Blood 6B.1 median / p90 | Spirula sequential median / p90 |
| --- | ---: | ---: |
| Original, short | 0.0424 / 0.0646 | 0.0405 / 0.0610 |
| Original, long | 0.0517 / 0.0796 | 0.2029 / 0.7486 |
| Midway, short | 0.0426 / 0.0618 | 0.0408 / 0.0600 |
| Midway, long | 0.0527 / 0.0804 | 0.1736 / 0.6567 |

The original short and long median targets were 0.05° and 0.065°. Their p90 limits were 0.075° and 0.11°. Both correction components qualified on all 14 sections. The new model had 5,070,551 observations, at least 1,202 three-view tracks across each cut and at least 1,525 shared tracks at each join. All 441,839 exported tracks matched the reopened archive. Scratch peaked at 2.15 GiB, cache at the end was 512 MiB and retained project data was 260.2 MiB. The point counts measure different track policies and do not determine downstream rendering quality.

### Regression checks

* The 256-position project retained the exact poses and all 130,024 tracks (517,616 observations). Editing a single lens mask reused 511/512 feature sets and 2,520/2,530 matching results. Rebuilding without the cache gave identical edited poses and track blocks.
* Fountain-P11 registered five of five views with 13,425 points and 41,102 observations. Median relative rotation error was 0.0464°, aligned center RMS was 0.0302% of span and p95 reprojection error was 0.5895 pixels.
* The synthetic 4,097-position check retained all 25 tracks and 102,425 observations through 28 joins. A separate generated 65,537-observation track exercised the wide archive and viewer layouts. These checks cover indexing and storage. They do not simulate the memory footprint of a real cloud at that length.
