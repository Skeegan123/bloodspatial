# Visual SLAM on a dual-fisheye walk

The visual tracker builds its own 3D map in exposure order. Use `--slam --keyframes` to track the original video and guide image selection. Use plain `--slam` to track the full prepared selection. Both modes are optional.

Build [the native CLI](../README.md#build) with Blood 0.0.26. Default video commands need FFmpeg on `PATH`. For dual HEVC, see [native X5 video](workflows.md#native-x5-video). Choose a new output directory for each walk or replay. Keep the input files in place and unchanged.

~~~sh
bin/bsfm walk VIDEO.insv PREVIEW --slam --keyframes --preview-only --step 19 --track-step 4 --limit 2400
bin/bsfm walk VIDEO.insv SEGMENT --slam --keyframes --preview-only --start 1200 --limit 800
bin/bsfm walk VIDEO.insv OUT --slam --keyframes --step 8 --imu off
bin/bsfm walk VIDEO.insv DENSE --slam --step 8 --imu off
bin/bsfm walk VIDEO.insv REGULAR --fixed-interval --step 12 --imu auto --live --loops
bin/bsfm slam PREPARED/rig.json PREPARED/frames REPLAY --track-only
bin/bsfm slam PREPARED/rig.json PREPARED/frames SOLVED
bin/bsfm spatial verify SOLVED/project
bin/bsfm spatial export OUT/project report.json
~~~

Use `--imu off` to disable inertial assistance throughout the video workflow. Prepared replay respects order, masks and available clocks, with no frame insertion. A full replay saves the project and, for up to 256 positions, `run.json`. Tracking alone saves an import and a trajectory without a solved revision.

For the same initial exposure IDs with and without motion assistance, use
`--fixed-interval` and change only `--imu auto` to `--imu off`. This samples
display frames 0, N, 2N and so on, where N is the step. It skips preview
tracking. The automatic setting can use recorded motion during mapping.
Use `--imu require` when loading the motion record is mandatory. Geometric
checks can still reject that evidence. A repair can add positions or omit
an unsupported one. Compare the initial and accepted lists separately.

Studio shows preparation and early mapping together when their times
overlap. The path label identifies live estimates, stabilized tracking
and local section coordinates. An estimated vertical uses measured
specific force. The reference grid passes through the camera anchor and
does not locate the floor. Open the saved project for the accepted poses.

For a paired experiment, [replay a walk and compare the evidence](walk-replay.md).

## Resume an interrupted fixed walk

In Studio, choose **Resume** on the interrupted walk in Projects or open
its walk folder, then select the original recording. Studio still verifies
the completed project before opening it. **Verify** retries only that final
check. For a CLI walk, use the original recording and existing walk directory.

~~~sh
bin/bsfm walk VIDEO.insv REGULAR --resume
~~~

Resume uses the saved settings. Keep the recording and walk folder in place
and use the same solver build, decoder and mask models. A replacement
recording, changed selection, incompatible recipe or edited project can
prevent recovery. Keep the old folder and choose a new destination to
change settings. Only one process can resume a walk at a time. A rejected
walk keeps its original measurements and cannot be resumed. Source-relative
sizes such as `--size full` are resolved before the first checkpoint.

Recovery starts with the fixed grid. It checks finished lens and person-mask
batches, skips a committed import, and reuses verified section reports and
available keyed matches. It repeats incomplete batches, provisional work,
section joins, alignment and return checks. A completed global track decision
can be reused with identical inputs. Interrupted optimization restarts that
pass. Fusion and archive writing replay until the solution is published.
Keep the entire folder, including `recovery` and `sections`, until completion.
Studio counts in-progress matching files toward its cache budget and protects
them from cleanup. A zero budget keeps the stage checkpoints but disables
new matching cache writes. After success or rejection the solver releases
disposable matching files left in the recovery cache. On resume, completed
batches are checked in place.
Remaining images are prepared from the recording without relinking other walks.

This applies to new `--fixed-interval` walks without `--mask-sky`.
SLAM keyframe selection, older partial folders and interrupted changes to
the project between retry checkpoints can require a new walk.

## Check the global route before mapping

Studio's tracked walk and `bsfm walk --slam --keyframes` check for drift after preparing the selected X5 lens images. This step needs measured scale, gravity and gyro timing. The preview-only and fixed-interval workflows skip it. The solver reads both lenses with the original calibration, shutter identities and masks. Its CPU detector uses half-integer pixel centers and up to 650 descriptors per lens. For longer inputs, the sample stride spreads the search over the walk within a budget of 1,024 exposure pairs of lenses.

The global pass measures each feature’s dominant gradient direction and rotates its descriptor into that frame. Retrieval, adjacent depth matching and return verification use these rows on every image. Pixel coordinates and calibrated rays stay in the original lens frame. This is separate from the local section solver’s roll search.

Appearance retrieval considers either lens order and favors detours after keeping the closest appearance match. A local depth needs parallax from an adjacent selected image in the same measured interval. The two visits must use disjoint depth neighborhoods. The solver rejects inconsistent similarities and checks a proposed change of origin on camera pairs excluded from that fit. It optimizes position, rotation about the measured vertical and log scale together. Each connected component has a fixed first knot. Smoothness stops at a tracking break.

Read `global.json` for the decision, tested lens pairs, used exposure IDs and the reserved-pair costs. Several lens pairs can describe the same return. The solver keeps the original guidance for components with inadequate support or a failed reserved-pair check. The log counts the camera pairs tested, including any rejected components. An accepted fit saves the original measured intervals in `global-before.json`, in span order starting at each zero-based `before_index`. The span transform `scale * q * X + d` takes a corrected local point into the indicated common origin. The mapper receives corrected poses in their original interval coordinates. A shared origin never supplies an unmeasured pose or authorizes a rotation across a tracking break.

### Check a return on an X5 walk

Use an original X5 `.insv` with synchronized dual-fisheye streams, factory calibration and usable IMU data. The experimental `--revisits` option checks whether seeing the same place again can correct drift in the **preview**. It is off by default and requires all three flags `--slam --keyframes --track-step 4`, even when the default interval would be four. On a mapping run an explicitly requested preview correction takes precedence when verified. If it declines, the global fit still checks the prepared images. Only one correction can change the route. A full `bsfm walk` searches for returns by default. Pass `--no-loops` to skip the full solve’s loop and track graph passes. The preview and its global alignment still run as configured. Prepared `bsfm slam` replays keep their existing matching policy.

~~~sh
video="/path/to/walk.insv"
out="$HOME/BloodSpatial/Projects/courtyard"
bin/bsfm walk "$video" "$out" --slam --keyframes --step 19 --track-step 4 --loops --revisits
bin/bsfm spatial verify "$out/project"
bin/bsfm spatial poses "$out/project" | jq '{revision, registered, scene_units}'
jq '{status, tracking, guidance, seeded_pairs, omitted, overlap, seconds}' "$out/measurements.json"
jq '{probes, seconds, verdict}' "$out/revisits.json"
~~~

The report examples use `jq`. For a control, choose a second fresh directory and omit only `--revisits`. Keep the same matcher for both runs, either the CPU default or `--backend metal` on a supported Mac. Leave `--reuse` off for cold comparisons. To check tracking alone, add `--preview-only` and skip the project commands.

The tracker samples paired detections on a quarter-second grid. A correction needs one continuous metric span, observations at least a minute apart and at least three distinct supported passages. When the full grid would exceed the 1 GiB descriptor budget, the tracker samples two-second intervals distributed across the shutter clock, including both ends. Each interval can contribute both training and withheld observations. The fit checks every measured step, including those between sampled images.

In `revisits.json`, compare `available` and `captured` for descriptor coverage. `probe_limited` and `witness_limited` count sampled positions where the allotted comparisons or observations limited the search. All spans share one descriptor archive, probe budget, witness budget and time limit. Unused work carries forward. The search stays within each continuous metric interval and uses the original shutter clock. It never aligns independent map origins. See `unsupported` for unposed or unscaled displays and `spans` for the decision on each measured interval.

After a successful command, a true `verdict.accepted` means at least one span passed. Read `spans[].verdict` for individual decisions. The fit checks separate exposures and repeats the fit with each passage withheld. Compare `original` and `withheld` in each span's `verdict.passages` entries. Repeated rooms can fool matching, and a better pooled score can hide a poor return. Check endpoint drift and image support against the control. Disabled IMU, a span shorter than a minute, insufficient support or a timeout leaves the affected span unchanged.

Acceptance updates metric `r` and `t` in `keyframes.json`. For a fully scaled map these are the view poses. For a locally scaled interval they are in `submaps[range.map].metric_spans[range.local].poses`. In `revisits-before.json` each accepted span's original poses start at `before_index` and cover source frames `range.first` through `range.last`, inclusive. Selected frames, raw visual poses and direct image rotations stay unchanged. A complete, calibrated map can offer metric starts. Inside a separately measured interval, the mapper can use its corrected shape with unknown scale. The final solve tests both kinds of proposals against image measurements.

### Interpret solved distances

On a solved walk, look for `scene_units` in `spatial poses` or `walk.scene_units` in a native export. When its `status` is `estimated`, multiply the distance between two registered rig centers by `estimated_metres_per_scene_unit` for approximate metres. For world-to-rig poses the center is `-Rᵀt`. If the diagnostic is missing, `unavailable` or `uncertain`, there is no conversion.

**The estimate applies only to distances between rig centers.** It reuses the same IMU and sampled image measurements, leaves all coordinates unchanged and carries no guarantee of survey accuracy. Never apply it to points, lens offsets or IMU calibration.

Before moving a walk, close Studio, finish writers and run both commands while the original inputs are available.

~~~sh
bin/bsfm spatial localize "$out/project"
bin/bsfm spatial verify "$out/project"
~~~

Keep the [whole project and external records](project-storage.md#what-still-lives-outside-the-project), including the original video at its recorded path. Repeat both commands after moving. `bin/bsfm spatial verify "$out/project" --offline` skips images and video.

## Track at video rate

A new `bsfm walk` on original X5 video defaults to `--slam --keyframes`. Specify both flags to pin that behavior. Use `--no-slam` for motion-based frame selection without tracking or `--fixed-interval` for a regular starting grid. `--step` sets the candidate grid. The default interval is 19 source frames. The IMU policy may add candidates for motion. Each decision covers both lenses. The full trajectory includes intermediate frames independently of this grid. The tracker sees 384 × 384 grayscale samples with scaled factory calibration, up to 640 features per lens and up to 12 keys per local map. It uses no control poses or finished reconstruction. Person masks apply to the retained high-resolution images. The preview itself is unmasked.

Use `--preview-only` to check clocks, visual support and proposed selection on the same candidate grid. It requires original video, `--slam --keyframes` and a fresh directory. Set the same step, IMU, decoder, backend and prefix as the solve. Read `keyframes.json`, `selected.json` and `measurements.json` plus any [revisit reports](#check-a-return-on-an-x5-walk). This mode extracts grayscale previews and skips all full-resolution preparation, masking, project creation and solving. Its status is `preview only`. The optional `--limit` counts source frames. For a preview segment, `--start` sets a zero-based display index. A segment starts its own empty map and retains absolute source numbers.

The mapping interval `--track-step` is 1 to 8 frames, defaulting to the smaller of four and `--step`. Mapping exposures detect features and match against retained keys. Between them, the tracker follows mapped points with subpixel differential alignment, coarser pyramid retries and a forward/backward check. The center of the first pixel is (0.5, 0.5). A quarter of the tracked bearings check a pose fitted on the others. At least eight checks and half of those held out must pass. Final support must reach 24 distinct bearings and at least half of all ties. Rejected measurements cannot vote again on the next frame. Failed flow triggers an early mapping attempt. After the first bootstrap, each unposed frame gets a fresh visual localization attempt, including the first good exposure after a loss.

A local mapping proposal needs at least 24 verified landmarks before and after pose refinement. A separate fit uses three quarters of the mapped links from the chosen reference, including for its pose initializer. Both that fit and the full proposal must explain at least six and at least a third of the withheld bearings. A multi-key update instead checks landmarks with matching identities in recent keys against separate withheld bearings. It skips the single-key attitude adjustment. A weak descriptor update can use verified optical tracks at their measured centers. The updated map must retain at least 24 and three quarters of the accepted tracks, with a rotation within 0.012 radians of the independently measured flow pose.

With `--adaptive-track`, the tracker can request an extra mapping measurement halfway through a four-frame interval. Use `--slam --keyframes --track-step 4` and leave the gyro enabled. Two consecutive flow fits against the same key must each differ from the predicted turn by more than 0.3 degrees. Each fit must agree with at least eight withheld bearings and at least three quarters of all withheld bearings. The extra fit uses the usual visual checks. The regular mapping schedule and extraction grid stay in place. The resulting poses can affect which candidates the tracker keeps.

The extra measurement must independently localize in the active map and agree with the verified flow rotation within 0.012 radians. If it fails, the tracker keeps the previously measured flow pose and leaves the map unchanged. Scheduled updates still use the ordinary rejection and recovery rules. Checks may resume after recovery when consecutive measured flow poses use the same reference in the new span. If gyro data is unavailable in automatic mode, the regular tracker continues.

If local tracking and a measured flow retry both fail, the tracker can check older keys of the active map at that same exposure. It defers even a previously queried alternative until flow finishes. It requires a separately verified fit, agreement with competing visual support and agreement with any measured turn. A recovery starts a separate span. In `keyframes.json`, `archive` counts attempts, additional key searches, recoveries and refusals. A `rotation_only` view can propose a relative attitude for full-resolution verification. It cannot authorize omission or supply a metric position.

Inspect `flow_checks` in `keyframes.json` for each attempt's source and reference frames, angular differences, withheld support, decision and reason. Read the resulting pose on the corresponding view.

With valid X5 motion data, calibrated gyro increments predict the patch search and constrain rotation after visual localization. A verified visual turn more than 0.025 radians from the measured turn rules out that pose and a flow bridge. Only a local conflict during continuous preview tracking can trigger a second visual fit. The gyro guides the search. Images determine all six pose parameters.

The tracker excludes ambiguous matches and reserves a quarter of the distinct landmarks to check the fit. At least half the withheld landmarks, with a minimum of ten, must agree before they can join refinement. The tracker repeats this check before and after joint refinement. Both times, the pose must explain at least half the landmarks (minimum 32), with at least eight inliers per lens and support from two recent keys. Its rotation must differ from the measured turn by less than 0.018 radians. Only a verified pose can extend the map.

The tracker estimates local metres per visual unit and gravity from measured accelerations, exposure times and the IMU lever arm over 32 observations spaced eight source frames apart, advancing 16 observations at a time. Consistent windows can change the scale inside the active map. Camera centers move while the physical lens separation stays fixed. Retriangulation must preserve at least 24 landmarks and three quarters of the newest key's support. The working origin moves near the camera without moving the reported origin.

### Read the trajectory

During tracking, the camera path is provisional. When accepted force windows cover a continuous active map, the live writer integrates scaled camera displacements and aligns measured up to the first supported vertical. It transforms active landmarks around the current camera with the same local scale and rotation. The short detailed history and the compact trail share a coordinate system. A loss of support invalidates the cached metric trail. The final publication includes the validated scale timing and the last verified image pair when available.

If a force gap prevents one conversion for the whole map, `metric_spans` retains eligible intervals in separate local metric coordinates. Each starts at its own origin and ends within the measured windows. These estimates supply no translation across the gap. Main poses on that map stay in their common visual coordinates. The tracker always uses its original measured poses.

The last preview can include `local_intervals`. In Studio, the submap and the start of the local interval together identify the origin. When a camera is outside a measured interval, it belongs to the visual map. Compare coordinates only within the same origin. The final preview can update both history and recent cameras after selection. If `selection_source` names `keyframes.json`, use that file for the exact selected displays. The live history samples the walk and can omit selected rows.

A full solve can verify image pairs between visits that live tracking could not connect. Check whether tracks in the accepted model contain observations from both visits, counting distinct exposures on each side. A retry, a proposed return or a pair of nearby displayed endpoints alone gives no such evidence. Even a verified pair can be filtered out later. The final model may connect separate preview maps without ever measuring the motion during a gap.

Version 2 of `keyframes.json` contains one `views` record per source frame. Read `lenses` for both clocks, `mapping` for a mapping attempt, `key` for insertion into the tracker, `candidate` for membership in the extraction grid and `keep` for final selection. Check `inliers`, `checks`, `held` and `confirmed` alongside `state` and `reason`. The `continuous` flag requires one unbroken span after bootstrap through the last frame. It measures coverage only. Check `longest_span`, `post_bootstrap_missing`, `losses`, `recoveries`, `scale_windows` and trajectory error independently. The missing count includes every unposed exposure after the first measured pose. No pose is interpolated across a gap.

For a flow-assisted mapping update, `bridge` records the original descriptor reason, verified support, gyro disagreement in degrees, source key, measured track count, held-out checks and final retained support. `longest_flow_update_run` counts consecutive such updates on the mapping clock. Intermediate frames do not break the run. `peak_gyro_error_deg` is the largest recorded difference at a mapping exposure before any single-key attitude adjustment. Inspect rejected descriptor differences separately in `bridge.source_gyro_error_deg`.

For a second pose trial, inspect `views[].second` in `keyframes.json`. Compare `source_error_deg` with `error_deg` and check `confirmed` against `held`. A successful update reports `verified second pose`. A rejected trial records the failed check in `second.reason`.

When overlap falls below 80 common landmarks or one eighth of the new rays, a successfully localized preview immediately triangulates fresh correspondences. After loss, the preview retains the origin map and the most recently suspended map, in addition to the active map. Recovery checks held-out bearings on the suspended maps before a new bootstrap. Ambiguous matches remain unposed. Without recovery the tracker can form a new local baseline and replaces an unsuccessful seed after four mapping intervals.

Read `submap` as the display number of the local origin and `span` as the start of a continuous block of poses. Each independent map has its own world-to-rig poses and scale. A recovery can resume an earlier map but starts a new span. Waiting and lost exposures have no pose. The top-level anchor and scale describe the first map only. Each entry in `submaps` gives its own anchor, first baseline endpoint, pose count and scale when observable. The `solver_input` field describes the pose information offered to the solver. On short and long walks a section can also [start from checked camera positions](#check-which-camera-positions-were-reused). Those positions remain free to move. The solver never imports a transform between maps.

For world point X, the rig coordinates are R X + t. The camera center is −Rᵀt. With adequate force coverage over a single span, `scale_source` is `visual-inertial`, `r` and `t` give the corrected trajectory in metres and `visual_r` and `visual_t` preserve the original local fit. This fit can already include gyro assistance and can accumulate substantial scale drift. Three-window medians limit isolated scale and gravity outliers. A large transition can be shortened if both surrounding plateaus have measured support and the proposed timing reduces acceleration error on both fitting and validation samples. The search uses single-frame increments and integrates each measured displacement with the same scale used in the corrected trajectory. Every fourth force triplet fits the timing. Validation uses triplets offset by two, with one unused row between them so the acceleration intervals do not overlap. The two sets still share boundary poses and the visual map. The `ramps` entries report the original and chosen intervals in frames from the start of the span, plus the ratios of new to original error. The correction scales center increments using interpolated log scale and aligns the measured gravity to the initial vertical. Heading remains visual with local gyro assistance. Inadequate support leaves the map in local units. The diagnostic `map_units` field describes the internal lens conversion and gives no guarantee of metric trajectory accuracy.

For a map resumed after a gap, `scale_source` is `span-local` when at least one span is supported. The main poses retain their shared visual units. Each entry in `metric_spans` gives an inclusive display range, its own corrected poses relative to the first center, and any ramps. These metric origins are independent. No correction crosses the gap. The submap diagnostics `min_scale`, `max_scale` and `largest_scale_change` report the range of raw measured metres per unit and the largest factor between successive measurements within a span. Large values indicate drift in the underlying visual map. The metric estimate is a diagnostic for the walk and does not establish survey accuracy or global loop closure.

For repeated preview checks, `--spool DIR` accepts trusted grayscale copies of a source prefix starting at display index zero. Each lens needs a raw 384 × 384 byte stream (`0.gray`, `1.gray`) and the corresponding FFmpeg pre-encode clock log (`0.txt`, `1.txt`, format `{ni} {ptsi} {tbi}`). The complete log and both lengths must match the source timeline. This validates clocks and lengths only. Pixel provenance remains the caller's responsibility. The full-resolution solve refuses spooled data.

## Select before extraction

An omission requires a run of at least five consecutive reliable candidates in one continuous map. The last four candidates remain provisional across decode boundaries. The two surviving neighbors must also have direct map correspondences, with at least 20 on each hemisphere, low parallax and a modest turn. The selector protects endpoints, uncertain intervals, recoveries, returns and fast turns. It preserves short baselines as rotation or travel accumulates and never skips consecutive candidates. Retained gaps can reach twice the nominal step. Inspect `keyframes.json` for absolute frame numbers, lens clocks, poses, common landmarks, flanking support (`bridge_front`, `bridge_rear`), parallax as the sine of the measured angle and each decision. An absent scale factor means the trajectory has arbitrary units.

On Windows a fresh FFmpeg walk without an explicit decoder probes the
recording with NVDEC and then D3D11VA. The first candidate that can download
an NV12 frame from each video stream wins. If both fail, the walk uses the CPU.
The selected decoder is fixed before tracking starts and recorded in
`measurements.json` under `options.decoder`. To reproduce the choice, pass
`--decoder nvdec`, `--decoder d3d11va` or `--decoder cpu`. An explicitly selected
decoder must work. Specify the original decoder for hardware-prepared
`--reuse` inputs. The Windows default for reuse and diagnostic spools stays
CPU. The hardware paths keep the existing software scaling, PNG encoding
and two-lens clock checks. A later failure cannot silently change the recipe.

The temporal tracker decodes up to 384 grayscale pairs per batch. On a fresh full run with at most half the source exposures on the candidate grid, the same decode can stage candidate color PNGs. The tracker checks both lens clocks before publishing each complete batch. Only the selected pairs reach the initial project. VideoToolbox, NVDEC and D3D11VA can run two batches concurrently on inputs of at least 768 frames. During parallel preparation the tracker can hold one verified batch while the next two decode. Allow up to 324 MiB for those grayscale pairs in addition to the candidate PNGs. Lens order and display order stay fixed.

For denser grids or `--reuse`, the temporal tracker leaves color preparation until after selection. If a combined decode fails with `--track-overlap`, the tracker retries that batch once with both grayscale and color. A second failure stops the run because coverage needs full-resolution matches. Without coverage selection, the tracker can continue with verified grayscale pairs and retry color extraction separately. Check `single_decode` and `decode_fallback` in `keyframes.json`. Unresolved grayscale clock errors stop the run.

With both intervals set to one, IMU off and no segment or spool, a different path can produce grayscale and Lanczos RGB streams in private batches of up to 96 pairs. At 1,024 pixels per lens this uses up to 603 MiB of temporary raw data. The input clock logs for both streams and the staged encoder indices must match. The first PNG per lens and batch must match a direct encode byte for byte, including color tags. This verification pair and the provisional tail stay in scratch unless selected for reconstruction.

### Inspect coverage before mapping

Before adding tracked exposures for a full solve, the CLI checks free
space on the output volume. A combined decode can reuse its staged grid.
A separate color pass also needs space for original selections that still
need decoding or copying. Local hard links can save image storage. Leave
room for import and solving even if every frame can be linked.

If the estimate exceeds available space or capacity is unknown, automatic
turn coverage keeps the original selection. Check `selection_fallback`
in `measurements.json` and `fallback` in `keyframes.json`. Explicit
`--track-turns` and `--track-overlap` requests stop if the proposed
additions cannot fit. A capacity estimate cannot guarantee enough space
for the entire job or protect against concurrent writers.

For a diagnostic pass on an adaptive walk, add `--track-turns` to
`--slam --keyframes`. The tracker looks for weak turns and sustained
stretches where few landmarks survive across three candidate images.
The latter need measured parallax on both adjacent triples, observations
in both lenses, and a break in direct pair support within one continuous map.
The selector chooses at most two additional tracked displays per original
interval, using their presentation timestamps. It does this once, before
mapping. Shorter steps can increase decode, extraction and matching time.
Check `supplement` and the per-display `decision` in `keyframes.json`.
The full-resolution solve still has to register and verify these positions.

Add `--track-overlap 0.8` to a full solve to check feature coverage before mapping. This is an experimental selection rule. The number sets a target for the fraction of active quadrants with persistent tracks. It does not measure literal field-of-view overlap or reproduce a specific third-party selector.

For every five consecutive candidates, the worker splits each middle lens image into four quadrants. A quadrant is active if any feature there matches a neighbor. It is covered if a feature in it can be followed through all five images in the same lens. A window is weak when fewer than eight tracks persist and the covered fraction is below the requested target. Zero tracks always counts as weak. These raw matches only inform scheduling. The solver checks the geometry independently.

Once three consecutive windows are weak, the selector checks the gaps before, between and after their centers. When two such runs share images, it also checks the gaps between them. Several matches clustered in a corner can still leave most of the view uncovered.

A midpoint is eligible when its endpoints were retained, their exposure indices differ by at least six and the tracker followed the same continuous span through the midpoint. A verified direct rotation protects its gap from subdivision.

The selector makes one more pass over the midpoint grid. If a five-image chain breaks completely in a sustained weak run, it checks the three intervals on either side. When overlapping weak runs meet at an uncertain pose, it uses the local repair spacing there. Overlapping requests subdivide each interval once, using the closest requested spacing. Only eligible midpoints can supply initial pose guidance. Further subdivisions supply visual measurements only.

All extra positions must be tracked within the same span. The selector respects verified direct rotations and does not restore rejected frames. Only the supplements need a separate color decode and mask. Short, well-separated ranges can share a pair of hardware decoders. Each output must pass the clock checks before the ordered batch is published. The first section plan keeps the original boundaries where possible.

With X5 masks the option requires the parallel measurement path below. An unmasked solve can use CPU decoding with the IMU off. It needs a fresh grid of at least five candidates covering at most half the source frames. It checks the staged images after decoding. In `measurements.json`, `prefetch.windows` counts measured windows. Each `prefetch.weak` record includes a zero-based center index into the original motion-adjusted grid, the absolute source `frame`, and counts for `shared`, `occupied` and `covered`. `supplement` lists extra positions measured before the first solve. `attempts[].added` lists later repairs. Overlap selection implies `--strict`. A retry can add images or trim a duplicate section boundary, but it must retain every selected exposure. The solver can still reject a join.

If the coverage check adds no positions, the solver keeps the ordinary section boundaries, patch policy and cache keys. When the check adds images and motion data is available, the solver can also recover tracks whose reference patches failed. A track with at least three views can try one more measured reference. A track with four or more views can try a third reference if both earlier ones failed. The solver checks the surrounding texture and waits until it has finished adjusting the local cameras. Each track can accept at most one recovered pair.

The new pair needs at least 2° of parallax. The triangulated point must stay within 3.5% of the original range and predict an unadjusted third bearing to within 0.12°. Pairing that third bearing with either endpoint must independently give a similar depth. The correction must preserve every other usable observation. Below 5° of parallax, at least half of the other usable bearings must agree within 0.12°.

The section report records accepted corrections in `recovered` and the number that survived filtering in `recovered_tail`. The solver keeps those points at the end of the section. The per-lens observation totals include them. When any survive, `recovered_by_view` counts their observations at each position so the solver can exclude them when ordering retries and choosing return sites. They also stay out of the section joins and inertial adjustment. Once the cameras and existing tracks are fixed, the solver refits each proposal against the final poses. It accepts only tracks with at least three observations, all still unused. An earlier section or accepted addition has first claim on a detection.

The solver bounds pending proposals at 131,072 observations. Excess or conflicting proposals count as rejected. In the final report, `walk.fusion.recovered_candidates` counts all proposals and `walk.fusion.recovered_added` counts those actually published. The saved walk plan preserves the option for repairs. Older plans use the original alignment rule.

### Prepare and solve in parallel

For a fresh sparse X5 walk, the tracker and a second process can share the same decode. The tracker sees small grayscale images. The worker masks the candidate color images, detects features at the requested reconstruction resolution and matches up to twelve earlier positions. It retains ordered lens matches, including unsuccessful roll searches. The selection still decides which images to keep. A dropped image cannot supply a pose or bridge a track.

As soon as one batch has verified images and masks, the worker can match it while preparing the next batch. It reads up to 64 source positions per batch. One task owns the ordered match history, including the neighbors that cross a batch boundary. It joins before matching the next batch. The child uses up to four threads for GPU matching or five for CPU matching, bounded by the requested thread count. A stopped decoder or a failed batch leaves no usable receipt.

In `measurements.json`, `prefetch.mask_match_overlap_s` counts the time masking and hashing a new batch overlapped feature detection and matching of the preceding batch. Waiting for more decoder output is excluded. The two stages can contend for compute and memory, so use the final `prefetch.drain_s` and `through_save_s` to measure the effect on a walk.

This path requires VideoToolbox, gyro prediction, X5 masks, 1,024 pixels per lens, at least four threads, a step of at least eight, 257–8,192 candidates, an average gap above 0.2 seconds and enough free space. The worker processes up to eight positions at once and keeps at most twelve from the previous batches. During tracking it reserves up to 6.5 GiB for descriptors and 512 MiB for match lists. If the descriptor cache fills, smaller match lists can still be saved. If the match cache fills or writes fail, an overlap check can finish by comparing just the adjacent images without saving more cache entries. The solver recomputes missing measurements on demand.

The worker packs large lens descriptors before writing its cache. Six bits per value encode the common range. A correction stream preserves every higher bit. The decoded descriptors, feature identities and match order are unchanged. The graph reader can retrieve individual rows without expanding a whole lens. The current reader also accepts uncompressed entries. An older reader treats the packed layout as a cache miss and can recompute that lens from the source images.

During the first solve, sections can also reuse the three color bytes sampled at each detection. A hit requires both original detector lists, the same calibration and matching file contents for both images and masks. The solver rebuilds calibrated rays in detector order. Missing or changed inputs take the ordinary decode path, including its validation. Inserted frames can share a batch with cached frames.

The worker reserves room for descriptors and matches first. If a later batch or section needs the space, it discards the whole set of color samples. Otherwise it removes them before publishing the project cache. A failed color write disables further sample writes while descriptor and match storage remain available. Failure to clean up the private cache stops the operation.

The parent checks the worker’s request against the source recording, both lens clocks, calibration and preparation settings. It verifies the selected frame IDs again before preparation. The image and mask hashes must match the imported capture before the project becomes visible. Each detection key depends on the detector settings, camera model, pixels and mask. If the speculative matcher is unavailable the ordinary solve can recompute its measurements. An explicit `--track-overlap` request requires complete measurements. A bad receipt or changed input stops the import.

The import and each retry check their rig descriptions, exposure clocks and image hashes. For newly inserted frames, the solver also verifies the prepared masks. Existing exposures keep their project mask edits. If the recording or solver changes during the operation, restart with a fresh output directory.

On a long guided walk, keep space for a private measurement cache across attempts. Its target is 7 GiB. A running section can temporarily exceed the target. The worker writes its own files only. After the global graph finishes, the project can keep verified sections and measurements under its usual 4 GiB cache budget.

The global graph checks each full section while indexing. When the same executable supplies the index and matching code, each detector pass checks the section digest, loads the owning frame’s detector rows and consumes them in bounded batches. The index is still written once. `walk.track_graph.streamed_frames` counts repeat visits during a second pass too. `detector_seconds` counts loading or recovering the detector rows. `detector_peak_bytes` describes the separate detector files, so it is zero on this path. A custom solver executable still supplies its own detector files.

On eligible VideoToolbox runs with staged color, more than 256 selected positions and no pending route adjustment, the solver can start complete sections while later frames are being masked. Import checks the exact route, exposure order, file hashes and section records. The last section waits for preparation to finish.

Read `prefetch` in `measurements.json` for speculative masks, frames, pairs, bytes and the wait after tracking. In `attempts[].native_reuse`, `matches` counts upright lens match hits. `roll_requests` and `roll_reused` count extra searches for a rolled camera and hits for those searches. A pair contributes to `pairs` only if all required lists came from cache. `overlap.requests` and `overlap.positions` count early section solves. These can be zero even if the worker matched the entire grid. Plain `--slam` tracks the entire prepared selection first. For the final source indices, check the accepted attempt.

At handoff, `prefetch.color_bytes` is included in `feature_bytes`. The `color_reclaimed_bytes` field in `prefetch`, `section_work` or `loop_work` shows which stage discarded samples under storage pressure. Check `color_write_failures` separately from descriptor failures. In each attempt, `section_work.color_frames_reused` and `loop_work.color_frames_reused` count complete two-lens loads served by these samples. Repeated visits count again. Reopening an entire cached section contributes no loads. Compare the sum of `decode_s` and `features_s` because validating a hit is part of feature loading.

### Check rotation guidance

Reliable poses can guide a pair only within the same continuous span. When one pose lacks that support, `direct` can supply a separately measured adjacent rotation, including a bootstrap from its own seed. Each such record gives the earlier display number, rotation from that rig into the current rig, parallax, fitted and held-out support and both lens counts. It requires at least 64 one-to-one correspondences, 32 fitted inliers, 12 confirmed on a withheld quarter, at least half of each group and 12 per lens overall. Stationary views and pure turns cannot establish a baseline. An inserted or omitted frame that breaks adjacency invalidates this hint. Direct rotation evidence alone never authorizes a drop.

The full solver verifies the selected full-resolution measurements. It tries the measured relative rotation first and refines the pair on full-resolution bearings. Skipping unrestricted search requires at least 40 inliers, at least half the candidate links and sufficient parallax. Weak or missing hints use ordinary verification. A sparse, well-tracked section with few direct adjacent checks can start with a wider search. A bad join can still try the original narrow window. If a guided section fails registration or disagrees with a neighbor, the scheduler can retry it without guidance. Cached guided sections include the exact route bytes in their identity. The detector stays adaptive when the original candidate count exceeds 64. No second tracker runs. Earlier project revisions and later ordinary solves do not depend on the preview.

### Check the first start and any targeted retry

Guided sections offering positions allow the matcher to try rotated descriptors on weak nearby lens pairs from the first pass. These are proposals. The same visual, scale and gyro checks decide whether the start succeeds.

With retries available, a rejected first start can request one follow-up. The planner picks one gap per contiguous stretch of weak cuts, preferring the weakest adjusted depth. At a registration break it also tries the approach and departure. A disputed boundary can defer the outer camera to visual resection while retaining its rotation. An inserted exposure receives no pose prior. These decisions use source display numbers.

Inspect `attempts[].start_probes` in `measurements.json`. The trial stays in scratch until it verifies the requested starts, original cameras in the affected sections and previously supported joins. A previously accepted pilot also requires agreement of the camera paths, at least 95% of its three-view tracks and no more than a 5% rise in p95 angular error. Rejected trials leave ordinary repair available. An accepted trial consumes one retry. Use `--retries 0` to skip added-exposure retries.

### Check which camera positions were reused

In Studio, open **Quality → Timing** on the saved walk. **SLAM selection**
shows the initial number of positions. **Full grid kept** means the
fallback kept every candidate. **After retries** shows the final count
if the solver tried again. A position can stay in the selection even
when the solver rejects its proposed pose.

**SLAM-assisted** counts each position once across the accepted sections.
It includes approved starting poses and both ends of retained rotation
pairs. The solver refines the final poses. Older reports may show only
how many sections verified rotations. Verification alone cannot tell you
which rotations survived. Missing or conflicting records leave assistance
unknown. Re-solving the same photos does not carry this count forward.

For an ordinary dual-fisheye walk with three or more exposures, the same checks apply whether the mapper uses one section or several. Each section uses its own image measurements. Good preview coverage does not guarantee that a proposed start will survive. The [original handoff measurements](slam-handoff.md) show why a translation must be checked before it influences the result.

A reliable pose in a fully calibrated map can offer a metric start. A separate trial can use relative shape, including when metric scale is unobservable. This trial can use a tracked pose whose rotation is suitable only for placing its own camera. It cannot turn that rotation into an independent constraint on other cameras. With calibrated motion, a local interval contributes its corrected rotation and translation together. The starting poses on opposite sides of a gap have independent origins, even if the selected frames skip the gap entirely.

The mapper checks the proposed motion against full-resolution image pairs and places remaining cameras from image correspondences. It tests calibrated scale against the physical separation of the lenses where the geometry allows it. A free-scale trial must also support the connections between groups of cameras. The mapper can compare that trial with an ordinary reconstruction using measurements withheld from the fit. Missing evidence can leave the ordinary solution in place.

Inspect `initialization.relative.status` for the free-scale trial, including any reason for rejection. When it succeeds, `relative.metric_status` preserves the earlier metric decision. Check which camera positions actually contributed, then examine the weakest connections after adjustment. A successful relative start does not assign metres to the final model.

The relative trial records the common change in distance between starting cameras at each completed fit. Read `core_scale` for the initial subset, `training_scale` before withheld measurements enter, and `adjusted_scale` after they join. Each value compares that stage directly with the same starting positions. A fit can still fail the geometry checks. When a displacement fails, `failed_step.a` and `b` identify the section indices. Compare `initial` with `normalized`, the fitted distance divided by that stage's scale. Both distances and the tolerance reference use the starting scene's units. Older records may report an earlier scale in `adjusted_scale` on failure.

In `keyframes.json`, find the accepted entry in `attempts` and read `sections[].initialization`. `offered` counts positions supplied to the metric trial. If the free-scale trial runs, `relative.offered` counts positions supplied to that trial. The same exposure can appear in both counts. Never add them. Only `status == "accepted"` with a nonempty `seeded` array means the section actually started from SLAM camera positions. Each index identifies an exposure in that section's `frames`. A rotation-only section can still reuse feature matches.

For a count across overlapping sections, read the accepted attempt's `exposures`. Its sets use source display numbers. `position_inputs` combines metric and relative inputs, counting each exposure once. `metric_inputs` is the metric subset. `initialized` is the union of accepted starts. Distinguish verified pair endpoints from `retained_endpoints` that survived the rotation checks. `used` combines registered starts with the endpoints of retained pairs whose cameras both registered. The counts in `measurements.json` under `route_exposures` use the same union. Earlier records can lack these fields.

If a short solve discards its first result, the project revision can retain `settings.discarded_slam_route` for diagnosis. Compare its `sha256` with `settings.slam_route_sha256` and read `initialization.status` there. A true `settings.route_fallback` means the published solution used none of those route hints. A true `settings.roll_retry` records an additional search for camera roll.

An `accepted` status describes the reconstruction. Read `tracking` separately and check `guidance` for the actual contribution to the accepted solve. A dense fallback with zero guided pairs is an ordinary reconstruction. `seeded_pairs` and `direct_seeded_pairs` count uses in the final sections, including their overlaps. `reliable_poses` counts candidates in supported runs. A shorter run can retain every view and still provide independently checked adjacent rotations.

Use the accepted attempt's `frames` for final source indices. Section `seeded` entries and their `direct` subset encode local pairs as `256*a+b`. Look up the source numbers in the section's `frames`. `attempted` includes rejected seeds. `unguided_sections` counts accepted sections using ordinary search throughout. A failed attempt cannot supply completed section results. `preview_s` includes overlapped processing, so do not sum its component times. Compare `measurements.json` through save and total elapsed.

## Track the full selection

Plain `--slam` runs after ordinary frame selection, extraction and masking. It adds a full tracking pass and supplies additional correspondences to reconstruction. Prepared replay uses this mode too.

Check `measurements.json` for the command outcome and attempts. Inspect `slam.json` for the last tracking pass. A retried attempt keeps its trace in `attempt-N/`.

~~~sh
jq '.views[] | {index,name,state,reason,reference,inliers,landmarks,keys}' DENSE/slam.json
jq '{status,calibrated_scale,localized,lost,recovered,verified_edges,verified_links}' DENSE/slam.json
~~~

* Version 1 records the executable, capture and submitted link SHA-256 digests, backend and fallbacks. Each view has the original lens identities including available frame, PTS and time base, mask names and feature key. Indices refer to positions within this attempt. A solve records the link digest in its lineage when supplied.
* The first usable key becomes the origin only when a translating pair bootstraps the map. Its original `waiting` row stays empty. Use `anchor` for the identity pose. `localized` counts `tracked` and `recovered` poses after bootstrap. A `lost` row has empty pose arrays. The tracker never fills gaps by interpolation.
* The online world-to-rig transform is `R X + t` with row-major `r` and center `-Rᵀ t`. Rays originate at each lens center and use calibrated lens-local pixel centers. The side-by-side report adds one lens width to the second lens’s x coordinate. The first pose pair sets the trajectory units. **Distances have unknown scale when `calibrated_scale` is false.** Otherwise multiply distances by `calibration_units_per_unit` for an estimate in the lens calibration units. Treat that estimate as uncertain, especially on short, nearly parallel motion.
* Each `scale_trials` entry gives forward consistent matches, support from each origin, the ratio of lens spacing to motion, its estimated standard error and the decision. The fit needs eight inliers per origin and a positive ratio above 2.5 standard errors. Low-parallax rays can constrain rotation even when depth is unreliable. The map uses stricter parallax checks for triangulation. A later keyframe can resolve scale if its motion agrees and retriangulation retains at least 75% of the latest key's support. Earlier trajectory rows stay unchanged.
* `checks` records attempted references and rejection reasons. `constraints` samples original detector indices. Each extra pair supplies 16–192 links outside the five-position window. The solver checks feature identities, refits relative motion from measured rays and checks cycles before mapping. In long walks both ends must lie in a selected section and outside its ordinary pairs. A null `verified` means no corresponding extra row, zero means rejected. Overlapping sections count once at their strongest support. `shared_tracks` can include ordinary matches too.
* `map constraints verified` means additional measurements passed. `local solve only` records a successful solve with none verified. `tracking only` stops before reconstruction. `insufficient visual tracking` or `reconstruction rejected` indicates failure. A measured recovery can coexist with a rejected full reconstruction. Check the command exit status before using an output.

## What the tracker retains

The fixed-selection map holds up to 12 keyframes with at most 1,600 features per lens. It keeps the origin and recent keys, thinning closely spaced older keys. Traces and submitted links grow with the recording. A translating baseline needs 24 triangulated points. The tracker fits each new pose to measured bearings from the true lens centers and refines it with landmark depths while keeping older poses fixed. New keys follow recovery, parallax, falling overlap or age. Tracking checks recent keys and rotates through older ones. After loss it tries all retained keys. Distant and recovery hypotheses must predict held-out map bearings. Ambiguous returns stay lost. A place discarded from this bounded map may be missed.

## Focused checks

~~~sh
scratch=$(python3 benchmarks/experiments.py slam-check --reserve-gib 1 --create) || exit 1
TMPDIR="$scratch" BSFM_BINARY="$PWD/bin/bsfm" python3 -m unittest discover -s benchmarks -p test_harness.py -k slam
~~~

### Short X5 control

A single paired check used the first 960 source frames of an indoor X5 recording. Both fresh release runs used `--slam --keyframes --step 19 --track-step 4 --threads 8 --backend metal --decoder videotoolbox --mask x5 --imu auto --loops --retries 8 --limit 960`. Only the candidate added `--revisits`. The clip was under one minute, so it recorded zero probes and kept the original route. Missing prerequisites or a tracking step of two caused refusal before output creation.

| Measurement | Baseline `2fae122` | Integrated candidate |
| --- | ---: | ---: |
| Wall time through process exit | 30.642 s | 16.906 s |
| Peak sampled process-tree RSS | 646.0 MiB | 831.5 MiB |
| Retained files, counted once per inode | 311.37 MiB | 311.37 MiB |

The candidate used combined decoding. The runs agreed exactly on selected exposures, prepared images, masks, calibration, preview measurements, 64 solved poses, 31,428 points, 103,681 observations and 305 pairs. Both CLI versions verified both projects. Process-tree sampling can miss short peaks and count shared pages twice. These single runs cover the short-clip skip path. General throughput, accepted corrections, guided overlap and the long-walk distance estimate need separate checks.

### Full X5 interior walk

Revisits helped most in the preview. Compared with the guided control, the corrected solve took 45 seconds longer and improved the weakest local cut from 63 to 67 tracks. The ordinary solve had 72 at its weakest cut. The distance check declined to report metres for the corrected run.

To replay, set `VIDEO` to the original recording and `OUT` to a fresh directory under a [reserved experiment](../benchmarks/README.md#experiment-storage). Use a release build with full LTO. For the guided control omit only `--revisits`. For the ordinary control stop after `--retries 8`. Keep `--loops` and use a different destination each time.

~~~sh
BLOOD_THREADS=8 bin/bsfm walk "$VIDEO" "$OUT" --step 19 --threads 8 --backend metal \
  --decoder videotoolbox --mask x5 --imu auto --loops --retries 8 \
  --slam --keyframes --track-step 4 --revisits
bin/bsfm spatial verify "$OUT/project"
bin/bsfm spatial poses "$OUT/project" | jq '{registered, revision, scene_units}'
jq '{status, tracking, guidance, seeded_pairs, omitted, overlap, min_cut}' "$OUT/measurements.json"
jq '.verdict | {status, accepted, passage_count}' "$OUT/revisits.json"
~~~

Each column below is one fresh run of the same binary on the same 39,791-frame recording. Wall time includes preparation, failed attempts, retries and publication through process exit. Independent scoring followed. Peak RSS samples the process tree once a second and can double-count shared memory or miss short peaks. Retained size counts each inode once.

| Measurement | Ordinary | Guided | Guided with revisits |
| --- | ---: | ---: | ---: |
| Wall time (s) | 770.433 | 1,023.063 | 1,068.092 |
| Peak sampled RSS (MiB) | 4,182.34 | 4,349.30 | 3,988.59 |
| Retained (GiB) | 12.341 | 12.365 | 12.374 |
| Registered / measured positions | 2,831 / 2,832 | 2,815 / 2,815 | 2,815 / 2,815 |
| Points | 759,046 | 770,655 | 770,384 |
| Tracks with at least three views | 577,941 | 585,274 | 584,693 |
| [Weakest local cut](phase-6b4.md) | 72 | 63 | 67 |
| Angular residual p95, all observations | 0.17585° | 0.17661° | 0.17644° |
| Independent p95, tracks with at least three views | 0.17918° | 0.18002° | 0.17982° |
| Sections using guidance | 0 | 18 / 19 | 17 / 19 |
| Verified rotation seed uses | 0 | 10,820 | 10,285 |

Both previews tracked frames 40–39,790 in one span with no loss after initialization. Both selected 2,741 of 2,756 candidates, started 14 section requests covering 1,465 positions during preparation and retried after an inconsistent section overlap. They added the same 74 exposures and registered the same final sequence. The ordinary run omitted frame 30,609. The preview correction passed checks on 13 return passages. The corrected solve had 581 fewer tracks with at least three views than the guided control. Both guided solves had zero masked or unprojectable observations in the independent check.

Across the 2,774 timestamps common to these three runs and the two earlier controls, both lens images, masks and exposure identities agreed. Count only unmasked observations within 0.15° on tracks supported at three or more distinct shared times. The corrected run covered 914,031 distinct cells of 32 × 32 pixels across times and lenses on 532,170 tracks. The ordinary run covered 902,859 cells on 524,401 tracks. Cell coverage exceeded the ordinary control in all eight time intervals. The preselected floors were 90% overall cell coverage, 80% in each interval and 85% of the track count.

The earlier guided run at `2fae122` took 1,771.973 s with three attempts and 2,825 registered positions. The earlier ordinary run took 802.642 s with 2,831 registered positions. The guided workload changed between builds. These single runs cannot isolate how much time overlapping preparation saved.

#### Replaying revisit matches

Metal batches the four lens searches for each eligible revisit probe. A replay of 5,311 saved descriptor pairs from this walk measured `matching_s` only, excluding video preparation and the full solve. The first and last Metal runs used separate searches (30.74 and 30.66 s). The middle two used batches (25.89 and 25.65 s). A CPU replay took 33.82 s. All five agreed on 10,541 probes, 152 witnesses and the verdict. Each Metal run completed 42,164 lens searches without fallback. When the driver deliberately refused one batch, `--backend metal` stopped before publication and `--backend auto` retried four searches on CPU with identical evidence.

#### Memory during long walks

The tracker resolves competing claims on each detection before building descriptors. It checks the digest of each section index on every reread, including rows it discarded. Upright and rotated searches reuse the same descriptor buffer. Fusion reads landmarks in 1 MiB blocks and carries incomplete records across reads. A single large landmark can span multiple blocks.

On the Mac, a follow-up run of the Interior command above with `--revisits` reached 3.37888 GiB peak sampled process-tree RSS, compared with 3.89511 GiB for the guided run with revisits. Wall time through exit was 1,074.25 s versus 1,068.09 s. The follow-up build also included a second visual pose estimate for conflicts with the measured turn. This recording never triggered it. One run per build cannot isolate the effect of the memory changes or establish a speed trend.

Both previews tracked frames 40–39,790 without a gap. The inputs, masks, exposure identities, poses, 42,128 pairs and all 753 measurement chunks matched exactly. Both runs registered 2,815 positions with 770,384 points and 3,438,255 observations.

#### Agreement with the PC trajectories

The adjusted PC trajectory and all compared routes shared 194 timestamps. Sort by time, fit on alternating rows and score the other 97. Fit each trajectory globally with a proper rotation and translation, first at scale one and then with a single fitted positive scale. The fixed-scale errors have physical meaning only if the units already agree. There is no per-section adjustment or interpolation. Center RMS uses reference units. The percentage divides fitted-scale RMS by the 60.100-unit reference span.

| Trajectory | Scale | RMS at scale 1 | RMS at fitted scale | RMS / span | Rotation p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary solve | 1.20005 | 2.4680 | 0.1257 | 0.209% | 0.410° |
| Guided preview | 1.00225 | 0.6546 | 0.6527 | 1.086% | 3.534° |
| Preview with revisits | 1.01711 | 0.3967 | 0.3003 | 0.500% | 1.229° |
| Guided solve | 1.17274 | 2.1821 | 0.1183 | 0.197% | 0.485° |
| Solve with revisits | 1.18586 | 2.3200 | 0.1124 | 0.187% | 0.485° |

With revisits, fitted-scale center RMS fell about 54% in the preview and 5% in the final solve. Final RMS at fixed scale rose, as did fitted-scale endpoint displacement error (0.0551 to 0.0657 reference units). Against the raw PC track, using 1,385 held-out rows among 2,771 shared timestamps, fitted-scale solve RMS was 0.4410 ordinary, 0.4457 guided and 0.4449 with revisits. Raw-track preview rotation p95 worsened from 3.131° to 5.266°. Both PC references use the same recording and sensors. Agreement cannot establish survey accuracy or rule out a mistaken return.

Keep coordinates in **scene units**. The fitted scales serve only to compare trajectories. Only the guided control reported `estimated` (1.16274 metres per scene unit for [rig-center distances](#interpret-solved-distances)). Both other solves reported `uncertain`. With revisits, hypothetical rescaling raised held-out image-ray p95 from 0.15943° to 0.16537°, beyond the allowed increase of 0.005°. All three left the published geometry unchanged.

#### Recovery after a turn conflict

On a private Windows Vulkan port, both normal and exact pixel rounding triggered the second fit once in 39,791 frames at `--track-step 4`. At frame 25,640 both confirmed 50 of 94 withheld landmarks, three above the minimum. Frame 25,664 tracked normally. The second fit rejected all 10,526 false turns that reached it. These challenges share footage and exclude 132 small perturbations accepted by the ordinary fit.

| Full solve, normal rounding | Original | With second fit |
| --- | ---: | ---: |
| Tracking losses / missing frames after startup | 2 / 5 | 0 / 0 |
| Registered / measured positions | 2,968 / 2,968 | 2,958 / 2,958 |
| Points / seen in at least three views | 845,035 / 653,673 | 840,416 / 650,498 |
| Ray error p95 | 0.1790° | 0.1780° |
| Weakest cut | 89 | 87 |
| Accepted revisits | 13 | 15 |
| Wall time including failed attempts | 2,632 s | 2,574 s |

The first retry added 54 frames instead of 64. Held-out error rose 0.00390° against the unchanged 0.0050° limit. The new run peaked at 3.74 GB and passed on the third attempt. Both builds reused 2,743 decoded frames and most masks. One warm run each cannot establish a speed gain.

Against a trajectory from the same video at 204 shared frames, position RMSE fell from 0.150 to 0.134 reference units and orientation RMSE from 0.391° to 0.380°. Fitting on the first half gave worse results in the last tenth, from 0.101 to 0.120 and 0.47° to 0.51°. Fitted scale differed by 1.8% between builds. These comparisons cannot establish absolute accuracy.

On the Mac, a separate 960-frame House check with the memory and pose changes, `--step 8` and `--track-step 4` registered all 87 selected positions with 46,081 points.

### Fixed-selection controls

The fixed-selection CPU control uses 24 clocked room positions, four threads, seed 3571 and a five-position window. The test scores online and final poses independently after similarity alignment. It requires at least 20 localizations, online center RMSE below 10 cm and rotation p95 below 3°, all final cameras, at least 90% of control three-view tracks, final errors below 2 cm and 0.5°, and extra verified measurements. The release replay localized 22 with 0.107 cm and 0.089°, then registered 24 with 0.065 cm and 0.101°. It produced 8,285 three-view tracks versus 8,308 in the control and added 27 verified pairs with 3,926 inlier links. Tests also exercise a five-exposure blackout, ambiguous returns, pure rotation, repeated source times and indices beyond 256.

An independent fixed-selection X5 check used 768 source frames, step 8, X5 masks, IMU off, Metal, VideoToolbox, eight threads and loop search. Both runs registered 96 cameras. The control at `b3ff94c` and the new ordinary solve agreed on poses, tracks and pairs. Tracking localized all 91 after bootstrap and added 94 verified pairs with 14,247 links. Three-view tracks fell from 40,999 to 40,584. Single runs took 12.54 s ordinary and 18.64 s with SLAM, including 5.38 s tracking. Online center RMS was 0.0493% of span and rotation p95 was 0.173°. Final values were 0.0638% and 0.108°. These are agreement measurements against a frozen Spirula trajectory with alternating alignment and evaluation at shared timestamps, without surveyed truth.

A 265-position check across two sections registered all 265 and reconciled 241 unique extra pairs and 32,937 links. In separate masked-gap checks five missing poses stayed empty. The first visible exposure localized against key 32 on continuation and key 14 on an earlier-path return. Full reconstruction rejected the gap. These small controls do not establish general throughput or a quality improvement.

### Loss and recovery checks

Run these focused checks with a fresh binary and the benchmark dependencies. Use the scratch directory reserved above.

~~~sh
blood test -k 'thin preview' -k 'adjacent rotation' -k 'direct evidence survives' \
  -k 'an ambiguous return' -k 'only the published' -k 'temporal' -k 'intermediate tracking' -k 'gyro prior' -k 'recenter' \
  -k 'weak local map' -k 'plausible local pose' -k 'guarded force timing' -k 'short change'
TMPDIR="$scratch" BSFM_BINARY="$PWD/bin/bsfm" python3 benchmarks/test_harness.py \
  NativeWalk.test_slam_temporal_poses_use_intermediate_images_and_exact_segment_clocks \
  NativeWalk.test_slam_preview_keeps_a_new_room_separate_and_recovers_the_original \
  NativeWalk.test_slam_selects_video_before_preparation_and_verifies_the_route
~~~

The thinning fixture keeps just 24 of the initial landmarks, then removes all of them. In the repeated-room test either stored map alone can explain the current view. Together they must yield no pose. The two-room video uses independent textures separated by eight black frames in each direction. It checks that the new room has a distinct origin, that both gaps remain unposed and that returning to the original room resumes its coordinates in a different span. One-frame and five-frame substitutions from a different room exercise the mapping and intermediate clocks. Neither may join the original map. The first good frame back must recover the old map in a new span. A separate curved walk compares the preview and solve frame by frame and checks which hints survive geometric verification. Its blackout variants check the exact missing counts and the first recovered frame.

A synthetic rotating rig exercises the same 248-frame observation intervals and 128-frame increments used for the scale profile. For each accepted change it checks the endpoint displacement and every one-second displacement around the transition against the known rig centers. The control has the same measurement noise and constant scale. A separate test corrupts only the reserved force measurements and requires the timing refinement to abstain.

### Earlier video-selection checks at `2485e87`

The harness builds a curved out-and-back video from the room fixture, checks the known poses and compares every retained PNG, source clock and image manifest to ordinary extraction. A stationary side-by-side clip exercises the color fallback and must leave only its unsolved import. Separate tests cover wrong rotations, missing or reordered preview frames, nonuniform intervals and weak returns.

On the same short X5 prefix described above, the matched ordinary and adaptive runs took 12.382 s and 10.229 s through completion. Solving took 3.193 s and 2.211 s. These are single observations including preview, preparation and masking. The adaptive run registered all 73 selected exposures. Full-resolution features fell from 754,871 to 573,248, pairs from 477 to 361 and match candidates from 1,070,902 to 659,692. Of 350 local pairs, 297 tried a preview rotation and 295 accepted it. Retained storage fell from 394.2 to 298.5 MB. The raw scratch peaked at 603 MiB and was removed.

Fewer images reduced total three-view tracks from 40,999 to 32,299. At shared timestamps the adaptive run retained 30,097 stable tracks against 29,318 in the control and covered 34,586 image cells against 34,803. On 26 shared Spirula poses, center RMS was 0.1093% of span and rotation p95 was 0.1266°. These checks use one recording and do not establish an improvement on other scenes.

A two-batch check with automatic IMU support selected 85 of 112 previews and registered all 85 with 46,065 points. All 353 accepted rotation seeds had shared tracks. A repeated RGB clock was rejected. A changed reference PNG triggered ordinary decoding and the retained images and masks matched the control.

A denser step-4 check over 576 source frames failed in both modes. The adaptive attempt selected 108 of 144 and could not register the full selection with route guidance, ordinary search or a roll retry. Ordinary solving of all 144 also failed. Both runs rejected the reconstruction.
