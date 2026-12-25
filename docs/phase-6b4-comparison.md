# Long X5 comparison with Spirula

Time one job at a time on the same machine. Use [the Blood walk command](phase-6b4.md#reproduce-the-run) for a fresh automatic walk and keep its whole directory. Set `VIDEO` to the source INSV, `WALK` to the new walk directory, `SPIRULA` to the executable and `MASK_MODEL` and `DETECTOR` to local SAM 2.1 Base+ and Grounding DINO Base weights. The [benchmark dependencies](../benchmarks/README.md) include pycolmap. Use a new private output directory per comparison. The commands here exercise [Spirula 2026.12.15](https://github.com/harry7557558/spirula-studio/releases/tag/v2026.12.15) without a SLAM camera track.

## Two timing boundaries

```sh
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
python3 benchmarks/spirula_walk.py runs/matched --spirula "$SPIRULA" --project "$WALK/project"
python3 benchmarks/spirula_walk.py runs/from-video --spirula "$SPIRULA" \
  --video "$VIDEO" --model "$MASK_MODEL" --detector "$DETECTOR" --skip 15
```

* **Measured inputs.** The first command links each original image and effective mask from the saved project, including retry insertions and explicitly omitted frames. It checks the source clocks and hashes, names both lenses by the original frame number and gives Spirula the recording for telemetry. Keep the comparison on the same volume. The input files are hard links to project data. Treat them as read-only. Use `auto.json` wall time for Spirula with these inputs. Its preparation is benchmark setup. Blood chose the frames during reconstruction, so this timing cannot stand in for a run from video.
* **Original video.** The second command uses Spirula's synchronized sharpness selection (best of the last three frames) and JPEG quality 95 on a two-stream X5 recording. A step of 15 on 30000/1001 fps footage gives about two positions per second. Spirula requires separate masking for synchronized tracks. The script runs both models in image mode on each lens. It expands people and equipment masks by 5%, excludes sky and clouds from SfM and applies the automatically detected fisheye border. It checks the logged mapping from output mask numbers to input image names before intersecting the masks. The masks and timestamps can differ from Blood. Compare `through_save_s` in each workflow's `measurements.json`, including selection, extraction, masking and all reconstruction attempts. Verification after saving is excluded.

Both Spirula runs use eight host and decode threads, high quality, 1,024-pixel raw fisheyes, [content retrieval](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/README.md#L545-L566), [rig-mate expansion](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/README.md#L937-L945) and [video telemetry](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/README.md#L704-L719). We explicitly declare the two lenses as an [ordered sequence](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/README.md#L1034-L1069) to supply temporal neighbors in repeated corridors. The saved PC preset had ordering off and a SLAM track on. The CLI skips automatic calibration when input dimensions differ from the recording. Fit each lens to the factory Mei calibration at the working resolution with the [existing angular-grid check](../benchmarks/lenses.py). Spirula can refine its thin-prism parameters and axial rig during mapping.

Inspect `auto.log` for input counts, initial focal lengths, mask counts, sensor checks, pairing policy, registration, warnings and errors. A zero exit code can still leave disconnected components. Report the image count in each and any missing frames. Child peak RSS measures one process high-water mark and excludes GPU allocations. Report Blood's driver and largest child separately. Count linked files only once and distinguish retained output from existing input data.

## Reconstruct on a second machine

On the Mac or Linux host that holds the project, prepare the same inputs without running Spirula.

```sh
python3 benchmarks/spirula_walk.py runs/handoff --prepare-only --project "$WALK/project"
```

Copy `inputs/` and `hashes.json` privately. Verify the SHA-256 of each relative image and mask path on the receiving machine. Use the same original recording for telemetry. For example, on Windows set `$Spirula` and `$Video` to the local executable and recording. From the directory containing `inputs`, run

```powershell
$env:SS_LANG = 'en'
& $Spirula sfm auto inputs/images -o result --manifest inputs/spirula.json `
  --quality high --max-image-size 1024 --threads 8 --decode-threads 8 `
  --masks inputs/masks --telemetry $Video --pairs prefilter
```

Return `result/sparse`, `result/matches.bin`, logs and measurements. You can score the returned model against the original local pixels with `python3 benchmarks/walk_quality.py --spirula runs/returned --inputs runs/handoff/inputs`. Use the returned `result` directory for the pair and pose tools below. Keep machine, GPU, version and timing boundaries with each measurement. Do not infer a same-machine speed ratio from this run.

## Geometry and coverage

```sh
python3 benchmarks/walk_quality.py --project "$WALK/project"
python3 benchmarks/walk_quality.py --spirula runs/matched --check-returns "$WALK/project"
python3 benchmarks/match_compare.py "$WALK/project" runs/matched/result --source-ids \
  --html runs/matched/map.html > runs/matched/map.json
python3 benchmarks/compare_walks.py "$WALK/project" "$REFERENCE" \
  --other runs/matched/result --step 19 --reference-pixels
```

Use a separate reference reconstruction of the same video with numeric source frame names. A folder or a zip containing one `sparse/0/images.bin` works. Keep it out of reconstruction. The comparison uses the midpoint of the registered lenses and the world-to-first-lens orientation. It restricts all estimates to the same exact frame IDs. For the fixed check these are multiples of 19 present in the reference. Report each model's missing count before comparing errors.

Fit one proper similarity to the even rows of the sorted intersection and score the odd rows. Center RMS is a percentage of the largest distance between the common reference centers. Rotation p95 is in degrees. A separate fit using the first quarter scores drift in the last quarter. Inspect `worst_after_first_quarter` for the source frame with the largest center discrepancy anywhere after that fit. A good finish can hide a misplaced room midway through the walk. Check the source range if the intersection is short. These measure agreement with another estimate. They cannot establish absolute accuracy. Use [the match map](match-comparison.md) to distinguish verified pair evidence from landmarks that actually survived.

Score each main component in its own calibrated cameras. Count distinct rig times, even for features on both lenses at once. `p95_3_deg` covers the observations of landmarks seen at three or more positions. The strict 0.15° count additionally requires every measured ray to meet that tolerance and 2–178° of first-to-last parallax. Report any observations inside excluded areas (including gray 128 for Spirula) and the stricter unmasked count. A cell is a 32×32-pixel region in one lens image, counted once even when several landmarks reach it. The totals depend on how many images registered. Useful coverage and long-range support matter alongside residuals.

## Do the same pixels line up on a return?

Use `--reference-pixels` only for raw, square images from the same two lenses with identical orientation, crop and source clock. Uniform resizing is supported. The optional check uses 2D feature observations grouped by landmark ID from a third reconstruction. The solver never receives its coordinates. It ignores duplicate detections of a landmark in one lens, keeps the central disk of radius 42% of image width and applies the Blood project masks. Use the matched inputs for this check.

For every pair of lens images at different times with at least 20 such correspondences, unproject the **same pixels** with each solution's own camera model. Compute the [angular Sampson error](../tools/evaluate/pose_pairs.py) from the two sets of world-space rays and their baseline. Count a zero baseline as degenerate for both. Report the median and p90 of pair medians in degrees. Leave out `--step 19` for additional common timestamps. Include the number of contributing lens pairs. An empty band supplies no evidence.

The worst pair names the original source frame and lens index for each endpoint. This first-order diagnostic can expose local misalignment where route-wide pose agreement looks good. It cannot determine metric scale or certify a correct return. A very short baseline makes its direction uncertain. Reference features reflect the third solver's detector and filtering, and either tested solver may have used the same image pair. Treat this as agreement with external observations. It supplies neither surveyed ground truth nor a reserved test set.

## Would more matches alone suffice?

Use `--check-returns` only for identical inputs. The [point fit](../benchmarks/return_fit.py) takes one set of four observations per Spirula landmark. Pick its widest gap of at least 10 s with two distinct rig positions within 5 s of each other on either side. Resolve simultaneous observations by lens order. Restrict to common exposures, central pixels and unmasked observations. Verify the image and mask hashes. Freeze both sets of cameras and independently refit one 3D point to those four pixels in each system.

Start with tracks that pass the fit on their own Spirula cameras. A positive fit requires first-to-last ray separation of 2–178°, positive depth and at most 0.25° error on every observation. Report how many also fit Blood, how many cannot fit and how many are unresolved. This probes whether the measurements can transfer. It cannot validate their physical identity or predict how adjusting the cameras would change the count.

The impossibility check uses coplanarity. Let `t` be a baseline, `a,b` two unit world rays and `e = 2 sin(0.25° / 2)`. For rays meeting at a single point the scalar triple product vanishes. Each ray may change by at most `e` in Euclidean norm. Expanding the triple product and applying the triangle inequality bounds the original magnitude by `e (|t × a| + |t × b|) + e² |t|`. Exceeding this bound on any of the six pairs rules out a common point within tolerance. A failed fit without this evidence stays unresolved.

## Interior walkthrough, 6B.4

The private recording has 39,791 frames at 30000/1001 fps. Spirula Studio 2026.12.15 (`3b01378`) used the high preset, an 8,192-feature limit, synchronized ordered lenses and telemetry. The measured-input benchmark included the exposure Blood later omitted. Neither reconstruction took a SLAM trajectory as input.

**Interrupted Mac trial.** On the 48 GiB M4 Pro, Spirula read all 5,664 images and confirmed 5,664 masks. We stopped the command after 578.5 s. About 450 s elapsed from the last feature file write to the last scoring update. The prefilter reported 1,572,864 of 32,075,232 directed image pairs scored. At constant throughput that stage alone would take about 153 minutes. This projection excludes subsequent matching and mapping. No Mac completion time, final memory peak or model was measured for Spirula.

**Separate Windows preparation sample.** On a Ryzen 9 7900X with RTX 4080, the first 72 positions at step 15 took 10.72 s to extract. The two masking passes took 14.06 and 12.78 s. First-to-last output spans were 9.43, 9.30 and 9.40 s over 71 intervals. Keeping the startup cost once per process and extrapolating those rates to 2,653 positions gives about 5m 53s for extraction and 11m 47s for masks. This estimate excludes border intersection, remapping and SfM. It assumes the first 36 seconds represent the entire route. These sample images were never used in the matched solve. The prompts and execution schedule differ from Blood's overlapping X5 person masking.

### Final run from video

The M4 Pro took 1,264.58 s to save [the accepted Blood project](phase-6b4.md). Of that, 773.78 s were solving and publication, including 431.40 s on the unsuccessful first attempt. The other 490.80 s include motion-based selection, video and mask preparation, verification of inputs during import and the 76 extra positions. Timing only the successful 342.38 s would hide most of the work. The two attempts used 2,832 distinct exposures, each with two lenses. All 11,328 image and mask digests agreed with the inputs verified on Windows.

The last-quarter reference disagreement improved from 0.949% to 0.447% of the route span. The largest discrepancy anywhere after the initial alignment got worse. It rose from 1.56% at 19m 42s in 6B.3 to 2.77% at 8m 28s in 6B.4. The earlier solution was at 1.30% at that same 8m 28s sample. These are the same 142 source timestamps, aligned using the first 35. They are useful for finding a stretch to inspect, especially where repeated corridors could also mislead the reference.

The very first and last exposures share 1,177 saved points. Of the 374 pairs at least a minute apart with 20 or more shared landmarks, 243 connect the first and last 30 seconds. A strong start-to-finish connection can make the map look healthier than it is in the middle.

### Same images and masks, different computers

One CPU solve workflow on the M4 Pro versus one Vulkan reconstruction on a Ryzen 9 7900X with an RTX 4080. The image, mask and camera manifest hashes matched. Both used the original video for telemetry. Blood selected the images during its two attempts. Spirula received the complete set up front. The clocks below cover every solve attempt, including publication, without image preparation or cross-machine transfer. They describe these runs and do not establish a speed ratio on common hardware.

| Measurement | Blood 6B.4 | Spirula |
|---|---:|---:|
| Reconstruction wall time | 773.78 s | 836.44 s |
| Connected positions in main model | 2,831 | 2,780 |
| Distinct positions across all components | 2,831 | 2,829 |
| Components | 1 | 3 |
| Lens images without observations in main model | 5 | 16 |
| Saved 3D points in main model | 846,268 | 1,257,553 |
| Seen at exactly two positions | 334,183 | 757,812 |
| Seen at three or more positions | 512,085 | 495,489 |
| Seen at three or more of the 2,779 common positions | 508,709 | 495,416 |
| Seen at five or more positions | 143,727 | 184,558 |
| Occupied 32 px cells on three-position tracks | 736,120 | 900,028 |
| Median / p95 residual on those tracks | 0.063° / 0.185° | 0.099° / 0.277° |
| Unmasked tracks meeting the 0.15° test | 357,709 | 204,639 |
| Unmasked tracks meeting the 0.30° test | 499,367 | 395,691 |

Spirula completed without a warning or error. Feature extraction took 34.85 s, matching 302.49 s and mapping 491.30 s. These are internal timers. Mapping includes assembly and five seam repairs. The 18m 54s pair flagged during assembly ended with 60 shared landmarks, versus 69 in Blood. Two smaller components had 59 and 29 rigs, with 39 placements also in the main model. Count each source timestamp only once. Blood omitted one position that Spirula placed. The other 52 main-model omissions were Spirula's.

Spirula exported 4,216,958 observations in the main model. Its CLI reported a median 0.467 px over a subset of 3,924,699. We scored all saved observations, including repeated measurements in one lens. Of those, 598 landed in excluded mask pixels. One outer-rim pixel failed inverse projection. The walk scorer gives each failed ray a 180° penalty, counts it and disqualifies that track from both strict tests. There were no such rays or mask hits in Blood. The ordinary fixture benchmark still rejects an invalid projection. An engine can improve internal residuals by filtering more aggressively.

Blood retained 13.60 GiB with retry history and caches. The PC held 8.17 GiB of matched PNGs plus 2.96 GiB of Spirula results including features. This excludes transfer archives, the original and model weights. Blood's driver and largest child peaked at 1,239 and 2,355 MiB RSS separately. Spirula peaked at 3.75 GiB process working set and 5.02 GiB process commit. Device-wide GPU memory reached 6.05 GiB, 2.12 GiB above its initial value. These measures have different definitions and cannot be added together.

### How much did switching computers matter?

With the same first 96 rig positions, both Spirula builds registered all 192 images. The M4 Pro took 148.02 s and the RTX 4080 PC took 26.77 s. The pair prefilter alone took 112.87 s and 0.59 s respectively. On the full PC run this stage took 40.11 s. Do not extrapolate from the short job to the full one.

The control yielded 45,739 and 45,909 points, 21,631 and 21,697 tracks with three or more observations at distinct times, and p95 angular residuals of 0.2663° and 0.2664°. Held-out center RMS between the control reconstructions was 0.014% of span and rotation p95 was 0.036°. Across the complete 5,664-image extraction logs the median absolute difference in feature counts per rig was 0.067%. This supports using the PC results for comparison. It does not guarantee that both machines would make the same decisions at weak joins.

### Agreement with the separate SLAM estimate

Spirula's main model missed five of the 142 fixed reference timestamps. Use the 137 present in all three estimates and fit on 69 for the following held-out comparison. For the last two rows align on the first 34. Changing the intersection also changes the fit, so compare entries within one table.

| Measure | Blood | Spirula without SLAM |
|---|---:|---:|
| Held-out center RMS | 0.499% | 1.015% |
| Median held-out center discrepancy | 0.283% | 0.282% |
| Held-out lens rotation p95 | 0.686° | 0.820° |
| Last-quarter center RMS | 0.367% | 0.243% |
| Worst position after first quarter | 2.55% at 8m 28s | 5.16% at 15m 44s |

Two held-out positions near 15m 44s accounted for 78.5% of the sum of squared center discrepancies for Spirula. Keeping the alignment and omitting those two observations from **both** scores for diagnosis gives 0.504% for Blood and 0.478% for Spirula. Keep both positions in the primary comparison. The interval from 15m 44s to 15m 50s contains 22 positions. Its boundary pairs retained only 8 and 3 shared points in Spirula despite 483 and 214 verified matches. Blood retained 188 and 36. Conversely, at 8m 28s Spirula was within 1.06% of the reference where Blood was off by 2.55%.

Use all 193 exact timestamps shared with the external model for the image check. The table uses 277,723 eligible pixel observations from the earlier SLAM-assisted estimate and reports median / p90 angular discrepancy. These measurements inherit selection bias from Spirula's feature tracks.

| Gap | Lens pairs | Correspondences | Blood | Spirula without SLAM |
|---|---:|---:|---:|---:|
| Under 10 s | 214 | 21,247 | 0.064° / 0.129° | 0.057° / 0.093° |
| 10 to 60 s | 85 | 5,200 | 0.143° / 0.667° | 0.063° / 0.102° |
| 60 s or more | 34 | 2,398 | 0.479° / 2.773° | 0.064° / 0.091° |

As a sensitivity check only, replacing Blood's ray intrinsics at scoring time with Spirula's refined ones while keeping all lens poses fixed moved the long-gap median to 0.476°. This cannot substitute for joint calibration and pose optimization. No external measurements or refinements entered the saved Blood reconstruction.

### Where connections are lost

The [match comparison](match-comparison.md) counts pairs of rig times with at least 20 common 3D landmarks. Binning both times into five-second intervals limits the effect of repeated exposures near a single doorway.

| Evidence in the main model | Blood | Spirula |
|---|---:|---:|
| Pairs 10 to 60 s apart | 890 | 21,416 |
| Pairs 60 s or more apart | 374 | 9,380 |
| Distinct interval pairs 60 s or more apart | 16 | 311 |
| Landmarks observed twice on each side of a gap of at least a minute | 2,540 | 22,241 |

Spirula covered every long pair in Blood. Of its 295 additional interval pairs, 243 had no direct pair record in Blood, 22 had a record without 20 verified inliers, and 30 reached that verification threshold but lacked the final landmark support. This identifies losses at both search and reconstruction. The earlier appearance-only proposals added no accepted constraints on this recording.

The four-pixel test had 62,472 candidate tracks and 43,061 eligible after common-frame, lens and mask checks. For each time band below the denominator counts only observations that already fit the source cameras.

| Gap | Fit Spirula | Also fit Blood | Incompatible with fixed Blood cameras | Unresolved |
|---|---:|---:|---:|---:|
| 10 to 60 s | 24,209 | 12,707 | 9,250 | 2,252 |
| 60 s or more | 10,136 | 3,735 | 5,546 | 855 |

Improving retrieval alone could recover some connections. The 5,546 incompatible long returns cannot meet the four-ray tolerance under the existing fixed cameras. Test a wider search **before** freezing section poses, then use independent measurements to validate corrections and refit the affected landmarks. Check both weak intervals and the distribution of connections across the route, along with end-to-end time and false joins.
