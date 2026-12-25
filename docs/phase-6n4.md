# Native long walks and repair

A walk starts from a single dual-fisheye X5 video and ends with a versioned spatial project. One Blood executable runs selection, preparation, section solves, return search, adjustment, fusion, edits, verification and export. It starts copies of itself for isolated work and uses FFmpeg for video decoding. Studio and the independent benchmark readers still use Python. The older [6B.13 workflow](phase-6b13.md) remains available for comparison.

## Reproduce a walk

Use the pinned Blood 0.0.19 toolchain and a fresh output path. The build links Accelerate on macOS or OpenBLAS on Linux through Blood's `blas.cblas` package. The runs here used Apple Silicon, VideoToolbox, Vision masks and Metal descriptor matching. For CPU-only decoding and matching without Apple Vision use `--decoder cpu --backend cpu --mask none`. That changes the input masks.

```sh
blood pkg fetch
mkdir -p bin
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
export BLOOD_THREADS=8 VECLIB_MAXIMUM_THREADS=1
bin/bsfm walk "$VIDEO" "$OUT" --step 19 --threads 8 --backend metal \
  --decoder videotoolbox --mask x5 --imu auto --loops --retries 8
bin/bsfm spatial verify "$OUT/project"
bin/bsfm spatial poses "$OUT/project" > "$OUT/poses.json"
bin/bsfm spatial export "$OUT/project" "$OUT/rig-report.json"
```

Use step 8 for the house. Step is the maximum interval in source frames. The selector adds exposures on turns and changes in acceleration. `--limit` bounds source frames before solving. The prepared-project replay harness instead takes a prefix of selected positions. `--imu require` rejects a recording with unusable inertial data, `auto` permits visual fallback and `off` skips motion selection. Inertial bundle adjustment needs at least twelve original grid positions. With `--strict`, retries may insert extra measurements or trim a duplicated section endpoint but cannot omit a position.

The top-level `selected.json` records the initial exposures. Each retry leaves its reason, pair evidence and any new selection under `attempt-I/`. Check `measurements.json` for the final selection, omitted exposure numbers, complete request history and timing. The process peak covers the parent. The section peak covers native rig reports. Use an external process-tree sampler for concurrent memory. Retained bytes count hard links once within the run. They include the logical size of shared files and can differ slightly from the final size after writing the last report.

## Edit and recover

```sh
bin/bsfm spatial mask "$OUT/project" --frame 17 --lens 0 --exclude 420 640 90 60
bin/bsfm spatial solve "$OUT/project" --backend metal --threads 8
bin/bsfm spatial history "$OUT/project"
bin/bsfm spatial verify "$OUT/project"
```

The example uses a one-based position and zero-based lens. Replace the rectangle with one measured in the lens image. Edits create new revisions. Close Studio before taking the project lock. Solve inherits the nearest solved ancestor's sampling step, loop policy, omissions and, when the selection agrees, window boundaries. Use `--imu off` for a visual solve. A prepared rig imported independently has no recorded sampling contract and uses a visual solve. To retain compatible windows after manual insertion, run `spatial solve PROJECT --all-sections` and save its rejected JSON from stdout. Pass it as `--windows-from FILE` on the next solve from the same source.

The section key covers the solver binary, matching settings, ordered image hashes, masks, camera model, gyro samples and frame configuration. A saved revision records the expected content digest and exit code of each result. Unchanged, verified section files can be reused within the project's cache budget. A missing or damaged file causes a recomputation. Global alignment, return decisions and fusion run again. `--fresh` bypasses the cache. `clear-cache` discards project cache entries. A video run also keeps separate section reports under `sections/` for diagnostics. Never modify those files or shared PNGs in place. For a new walk, `--reuse PREPARED` uses the [verified preparation rules](phase-6n2.md).

A single rig solve still accepts at most 256 positions. Normal windows contain up to 192 positions with a 48-position overlap. Reopening an accepted walk can reuse its smaller trimmed windows. Growth beyond the rig limit splits a window again. Retained windows must cover the entire ordered sequence, with at least eight positions shared at each boundary. The solver can try a wider pair schedule and measure more exposures near a weak cut. A skipped exposure requires direct support from at least 20 measured tracks across its gap. A failed solve leaves prior revisions available.

## How the sections fit together

The [scheduler](../apps/cli/src/walk_run.blood) can start solving while later images are still being prepared. It publishes batches only after both lenses and their requested masks are complete. A speculative result must match the imported exposure clocks and image and mask digests before it can be used. On a fresh Mac video run this overlap requires more than 256 positions, VideoToolbox and X5 masks. In `measurements.json`, `overlap.positions` counts positions covered by these early requests once, even when a section overlaps its neighbor or needs another attempt.

The [walk library](../packages/walk/src/section_align.blood) fits a similarity between overlapping sections. Each stored pose maps world to rig as `R X + t`, with center `−Rᵀt`. Both lenses share the exposure pose and retain their own optical centers and calibrated projections. Lens coordinates start at the upper-left pixel center (0.5, 0.5), with x right and y down. The [inertial fit](phase-6n3.md) uses metres and exposure times in seconds. A visual reconstruction may need a similarity alignment before measuring distances.

Adjacent joins are mandatory. A proposed return to an earlier place needs support across multiple cameras on both visits. The solver checks that separate fits agree, then checks the mandatory joins again after global adjustment. A conflicting optional constraint can be removed. A broken mandatory join blocks publication. The [track graph](../packages/walk/src/track_graph.blood) connects measurements by exposure and detector identity, refits landmarks and checks observations against the adjusted poses.

The [detector batches](../apps/cli/src/walk_graph_batches.blood) can share time at a cost in scratch space. Blood 0.0.19 lacks a filesystem capacity query. If `/bin/df -Pk` cannot confirm sufficient free space, this stage uses one detector directory at a time.

## How to read the comparisons

Compare the same original video against the saved [6B.13 runs](phase-6b13.md) on the same Mac. Each time is one fresh run, from process start to exit, including preparation, failed attempts, insertions, retries and saving. Verification and independent scoring follow separately. The memory figure sums resident sizes across the process tree once per second. It can miss peaks, count shared pages twice and omit GPU allocations. Disk figures use decimal GB and include caches and failed attempts. The release executable measured 5,480,804 bytes excluding system libraries and FFmpeg.

Require identical exposure selection, ordering, clocks, decoded images, mask pixels, omissions and accepted returns. Check that the weakest local cut and join retain their support. Require at least 99.5% of reference coverage, including strict landmarks, occupied cells and minute-separated evidence. Allow at most a 0.5% relative increase in the selected angular error summaries, 0.05% of the reference radius in aligned center RMS and 0.05° in maximum orientation difference. Report exact coordinate agreement separately, with no rounding before comparison.

The [quality scorer](../benchmarks/quality.py) counts a strict landmark when at least three positions observe it, the first and last rays span 2° to 178° and every angular residual is at most 0.15°. The [revisit check](phase-6b13.md#replay) predicts across a gap in both directions using two observations on each side. These are consistency measures. Only the synthetic path and public fixture supply independent pose truth. For archived bearing checks, the benchmark accepts the two exact JSON spellings of an integral lens limit such as `96` and `96.0`. Other calibration fields and the image digests must still match.

### Fresh runs from video

| Recording | Version | Elapsed | Sampled peak | Retained | Independent checks |
| --- | --- | ---: | ---: | ---: | ---: |
| House | 6B.13 | 150.84 s | 2,422 MiB | 2.621 GB | Reference |
| House | 6N.4 | 104.61 s | 1,942 MiB | 2.609 GB | 81/82 |
| Interior | 6B.13 | 966.40 s | 5,466 MiB | 14.629 GB | Reference |
| Interior | 6N.4 | 902.06 s | 4,144 MiB | 13.251 GB | 149/150 |

The corrected release took 30.6% less time on the house and 6.7% less time on the interior. Sampled peak memory fell by 19.8% and 24.2%. Both missed only the exact coordinate check. These figures compare the native workflow with the previous Python driver and native solver. They do not isolate the cost of the language change. The larger run shows why the house result alone is a poor speed forecast.

The same release produced both projects (SHA-256 `e50e76993283efb2311933d4ff470fb67db480fa831859aed9746326d28d03d9`). The child process search path contained only FFmpeg. We excluded a separate 104.30 s house verification run because scratch cleanup overlapped its start. The first candidate (`98a285899ac21c18be654a5e28be81e92b372e6f8e048b22e1bfe50561edb391`) missed the interior quality thresholds described below.

### House

Both runs registered all 513 positions and supported all 1,026 lens images. The same 27 section requests produced four accepted sections and three joins. The native fusion report counted 313,293 input points, 105,870 merges and 24,905 rejections. The two reconstructions agreed on track membership for 182,518 landmarks, 1,534,503 observation identities and all sampled colors. The mask PNG encodings differed but all mask pixels matched and no saved observation fell inside a mask.

Both retained 109,828 strict landmarks in 217,019 cells. The weakest local cut had 966 tracks. Of 2,753 tracks spanning a minute, 87 passed the four-ray prediction check in both runs. The 95th percentile angular error on tracks seen at least three times was 0.179960° in each run. All 70 long-gap bearing pairs remained evaluable, with a 90th percentile error of 0.078914°.

The exact pixel comparison failed. Of 1,534,503 observations, 397,538 differed in x or y. The largest displacement was 3.433 × 10⁻⁹ pixels. The [patch alignment](../apps/cli/src/rig_alignment.blood) depends on the estimated pose. Swapping only the interpolated gyro inputs in one section reproduced each version's 386,912 observations exactly with the same solver. The archive retains the full double-precision values. After similarity alignment the center RMS difference was 5.62 × 10⁻¹¹% of the reference radius and the largest orientation difference was 1.12 × 10⁻¹⁰°.

### Why the first interior run failed

The first native candidate finished in 861.59 s and registered the same 2,831 positions. It failed the independent comparison. Strict landmarks fell from 421,419 to 412,410. Center RMS disagreement reached 0.108% of the reference radius and maximum orientation disagreement reached 0.1505°. During fusion the proposed adjustment reduced the number of supported return connections from 20 to 18 out of 37. The [acceptance check](../apps/cli/src/walk_graph_preview.blood) correctly kept the earlier fit.

Replaying the same input poses and 860,389 local tracks isolated two differences in [pair selection](../packages/walk/src/track_schedule.blood).

* In large visual words, the reference samples 512 gallery entries by multiplying a floating-point step and fixing both endpoints. Exact integer division selected three different descriptors in one word. Matching the reference step restored the visual shortlist.
* A busy exposure can span multiple batches of descriptors. Two batches centered on the same exposure tied for the last spatial neighbor. The two searches chose different halves. The native search now admits up to four extra batches per query to finish an exposure at a cutoff. A different exposure at the same location gets no special treatment.

The corrected search tested five more distinct batch pairs than the reference. It recovered all 60,498 verified connections and the same ordered lists of exposure indices for 50,199 local and 43,490 remote adjustment samples. Order matters because the [fit](../packages/adjust/src/graph.blood) reserves every seventh accepted track in each group. Losing one early track can change thousands of later assignments. A future experiment could assign holdouts by stable track identity. This comparison retains the existing split and all original acceptance thresholds.

### Interior after correction

Both workflows selected 2,756 initial positions from 39,791 source frames, added 76 positions and omitted the same unsupported exposure. The first round made 23 solve requests and the second made 206, including return checks. The first 19 requests issued during preparation spanned 2,186 distinct positions. Summing those request sizes would have double-counted overlaps and retries, reporting 3,620.

The corrected release matched all 41,832 pair records and registered 2,831 positions. All 19 sections, 18 mandatory joins and 18 accepted returns matched the reference. The weakest local cut had 72 tracks and the weakest join had 3,474. Of 5,662 lens images, five still lacked observations.

The two versions agreed on measurement identities for all 759,046 landmarks, including 577,941 seen at three or more positions. No track split or merged. Colors agreed. No masked or unprojectable observation survived. Strict coverage recovered to 421,419 landmarks in 825,330 cells. The 95th percentile error on tracks seen at three or more positions was 0.179182°. In both versions, 1,545 tracks passed the four-ray prediction check across 10–60 second gaps and 791 passed across gaps of a minute or longer.

The interior passed 149 of 150 checks. Exact pixel equality failed on 1,596,410 of 3,403,706 observations. Eleven displacements across eight positions exceeded 10⁻⁶ pixels. The largest was 2.726 × 10⁻⁶ pixels and none exceeded 10⁻⁵ pixels. Among those eleven observations, the largest angular residual change was 2.974 × 10⁻⁷°. None crossed the checked thresholds of 0.10°, 0.15°, 0.20°, 0.25°, 0.30°, 0.50° or 1°.

After similarity alignment, center RMS differed by 5.45 × 10⁻⁸% of the reference radius and maximum orientation by 7.46 × 10⁻⁸°. We accepted the coordinate differences for this phase while retaining the failed check. Agreement with the earlier solver cannot establish absolute accuracy on either recording.

### Controls and recovery

The [rendered room replay](../benchmarks/README.md) uses CPU matching and a known camera path. Both cases crossed the single-solve limit. An independent reader checked every exported track.

| Route | Registered | Landmarks | Observations | Center RMS | Endpoint vector error |
| --- | ---: | ---: | ---: | ---: | ---: |
| Closed loop | 289/289 | 51,696 | 747,350 | 0.297 mm | 0.765 mm |
| Open prefix | 257/257 | 45,990 | 663,166 | 0.265 mm | 0.444 mm |

The open route ended 112.483 cm from its start against 112.458 cm in the rendered path. On the [public fountain](../README.md#reproduce-the-five-photo-run), all five images registered with 13,425 landmarks, 7,890 seen at least three times, and median and 95th percentile reprojection errors of 0.08185 and 0.58947 pixels.

A one-lens edit in the 289-position room removed all 76 observations in the excluded area. The cached solve reused one of two sections and took 10.75 s. A clean solve of the same edited revision took 31.86 s. Both retained 51,686 landmarks and 747,068 observations with identical pose, pair, track and color checks. An off-image rectangle and an invalid window file both failed. These edit controls used the first candidate. Both room trajectories and scores were reproduced on the corrected release.

On a private copy of the corrected house project, we excluded a 64 × 64 pixel area on one lens. The repair reused three of four sections. It removed all 56 measurements in the rectangle while keeping all 513 positions. The repair took 42.76 s and a fresh solve of the edited revision took 89.17 s. Both produced 182,537 landmarks and 1,535,779 observations. Poses, pairs, track assignments, geometry and colors agreed exactly. Verification recovered the intact original revision. These times cover the solve from a prepared project, including the global fit. They exclude the mask command and the before and after verification.

To compare an edit with a clean solve, use a copy of a solved project, apply the edit once and record the edited revision from `spatial history` before solving. For the house test we used position 66, lens 0 and rectangle `384 832 64 64`. Keep the binary, image files and backend fixed.

```sh
bin/bsfm spatial solve "$PROJECT" --backend metal --threads 8
bin/bsfm spatial solve "$PROJECT" --revision "$EDITED_REVISION" --fresh --imu require \
  --backend metal --threads 8
bin/bsfm spatial verify "$PROJECT"
```

These checks cover one Apple Silicon Mac, two original X5 recordings, the CPU room paths and a small perspective fixture. This phase did not validate Linux, Windows, Vulkan or a full interior mask repair. A local edit can still require global recomputation.
