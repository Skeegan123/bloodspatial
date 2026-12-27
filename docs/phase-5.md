# Phase 5 · Repairing a break in a walk

An eight-frame omission split a masked X5 walk. The ordinary solve registered 74 of 248 remaining frames. Each side worked independently, 174/174 and 74/74. With those two saved runs and the missing frames, Blood SfM produced a connected 256/256 result. The intact reconstruction was reserved for scoring.

The test used a controlled omission in a real recording, with the frame
order and both sections supplied in advance. The gap location was never
confirmed as a physical doorway. Recovery from an unknown camera cut was
outside the test. A separate [synthetic doorway](../tools/evaluate/doorway.py) checks repeated texture.

## What changed

- `bsfm rig` saves stable per-frame feature keys and per-observation detector indices. An optional cache stores features and tentative descriptor matches. Geometry is verified again in the local time order. A changed image, mask, detector mode or calibration invalidates the corresponding entries. Treat the cache and the runs as private.
- `bsfm repair` reads two complete snapshots as the prefix and suffix of one calibrated manifest. Old runs lacking feature identities must be regenerated once. The solver rechecks the boundary pixels and masks, and otherwise treats the snapshots as immutable. A change outside the gap requires refreshing the affected section. Keep previews and input media available.
- The solver first reconstructs the inserted frames with five neighbors per side. It fits a similarity from this local solve to the left, then from the right to the aligned local solve. Camera orientations constrain roll on straight paths. Each fit needs three or more poses with translation, positive scale, at most 1° orientation discrepancy and at most 3% center discrepancy relative to the corresponding boundary span.
- For walks over 64 frames, the default return search compares selected distant keyframes across the two sections. A robust fit can adjust scale and rotation around the boundary center. It needs support at two distinct right camera positions and a lower capped angular cost. The boundary limits still apply. Set `"revisits": false` in the ordered manifest for local alignment alone.
- The left poses stay exact. A single similarity places the right poses without bending their path. Only inserted poses move during constrained bundle adjustment. The signed camera convention is `rig_from_world`, with calibrated lens offsets in rig coordinates. Transforming the scene cannot scale those physical offsets. Refit affected landmarks against rays in the new coordinates and verify projections, positive depth, angular error and parallax.
- Local tracks with restored observations own their detections. A shared detector index can extend an old track if the combined fit explains every observation. Discard conflicting links and test remaining evidence separately. The result needs distributed support in both directions for every inserted pose, at least eight distinct tracks linked to each saved component and at least 20 three-view tracks spanning every cut across the gap. These are provisional engineering thresholds.
- Studio shows the gap, track support and inserted frames. The chart counts every spanning track once. The minimum in the summary counts only three-view and longer tracks. The CLI writes a new directory and publishes `run.json` last. Rejection can leave previews and reusable cache entries. Original snapshots are never committed over.

## Evidence

The aggregate results use the working tree based on `90da9ad57684dbcf2c832b0c40341b21d6759e18`, Blood 0.0.19 `#54f5e63e`, release mode, seed 3571, eight CPU workers on an Apple M4 Pro running macOS 27.2.1. The final CLI is 2,275,985 bytes. The timed build preceded a small value-type annotation and the final test. The final release reproduced both real repair clouds byte for byte.

| Full walk, same ordered input | Wall time | Peak RSS | Points | In 3+ frames | Occupied cells in 3+ frames |
| --- | ---: | ---: | ---: | ---: | ---: |
| Repair from two saved sections with cache | 3.68 s | 634 MiB | 131,444 | 85,935 | 99,307 |
| Repair from two saved sections without cache | 4.72 s | 680 MiB | 131,444 | 85,935 | 99,307 |
| Full solve with the same starting cache | 20.05 s | 1,057 MiB | 132,131 | 86,839 | 99,673 |
| Full solve without cache | 28.71 s | 1,063 MiB | 132,131 | 86,839 | 99,673 |

One process per row, timed from launch through output. This measures the incremental cost after both sections already exist. Excludes video extraction, masks, building those two sections, scoring and Studio packing. Both cached runs began with the same 248 frame feature sets and 1,210 pair entries. The clouds were identical within each method with and without cache. The full solve also matched Phase 4.6. Occupancy counts unique frame, sensor and 32 × 32 pixel cells hit by three-view tracks.

The 18-frame local solve reused ten feature sets and 20 of 75 candidate lists. Eight frame feature sets and 55 local matches were new. The return check compared another 38 pairs using 35 cached keyframes. The merged cloud kept 128,107 prior landmarks, replaced or dropped 2,507 and contributed 3,337 from the local solve. These counts include reprojected right-side landmarks. The local solver rejected 6,114 tracks on quality grounds. All 496,826 observations had unique frame-feature identities, landed on allowed mask pixels and matched their pair counts. The weakest cut was between frames 178 and 179 with 285 three-view tracks.

### Accuracy

Measure center RMSE after one global similarity as a fraction of the clean trajectory diameter. Require all frames, under 1% center RMSE, under 1° p95 rotation discrepancy, at least 90% of the clean three-view support and under 0.15° median held-out error. The independent [scorer](../tools/evaluate/repair.py) excludes the union of all attempted training pairs and compares the same matched bearings. Errors below are median and 90th percentile across per-pair median angular Sampson errors.

| 256 frames | Center RMSE / span | Held-out median | Held-out p90 |
| --- | ---: | ---: | ---: |
| Five-frame overlap, local only | 1.009% | 0.601° | 2.112° |
| Nine-frame overlap, local only | 0.780% | 0.462° | 1.699° |
| Five-frame overlap with returns | 0.151% | 0.115° | 0.232° |
| Clean full solve | Reference | 0.061° | 0.118° |

The return fit changed the right scale factor from 1.0222 to 0.9694. The final p95 rotation discrepancy was 0.220°. The discrepancies in the boundary step vectors were 0.017% and 0.116% of the full span. All 174 left poses were unchanged. The 74 right poses matched one similarity to numerical precision. The 52 held-out lens pairs contain 6,585 matches involving the gap or spanning the two sections. They helped diagnose the initial drift, so a second unseen walk is needed before treating these numbers as generalization evidence. The clean solve still fits these matches better. Neither run gives absolute ground truth.

The shorter section, frames 159–198 inclusive, fell to 16/32 with the same omission. Restoring just frame 178, frames 177 and 180, or frames 176, 178, 180 and 182 failed safely. Restoring all eight produced 40/40, 13,951 three-view tracks versus 13,921 clean, center RMSE 0.116% of span and 0.048° versus 0.043° on eight held-out pairs. None of these eight pairs spans both sections directly. Extra points alone do not establish better geometry.

## Replay

Use fresh outputs. The original recording is unavailable in the repository. The test used 256 masked dual-fisheye frames, 1024 pixels per lens, sampled every 16 source frames. Use the [X5 preparation instructions](workflows.md#insta360-x5) or set `RIG` and `IMAGES` to prepared inputs. `BEARINGS_NPZ` is optional and follows the [Phase 4.6 procedure](phase-4.6.md#reproduce). The scoring command needs NumPy.

~~~sh
export BLOOD_THREADS=8
mkdir -p bin
blood build --release bsfm.main -o bin/bsfm
w=runs/gap-5
python3 tools/split_rig.py "$RIG" "$w" --gap 175 182
for side in left right; do
  bin/bsfm rig "$w/$side.json" "$IMAGES" "$w/$side" --window 5 --cache "$w/cache"
done
cp -R "$w/cache" "$w/full-cache"
bin/bsfm rig "$w/broken.json" "$IMAGES" "$w/broken" --window 5 || test "$?" = 3
bin/bsfm repair "$w/full.json" "$IMAGES" "$w/repaired" --left "$w/left" --right "$w/right" --cache "$w/cache"
bin/bsfm rig "$w/full.json" "$IMAGES" "$w/clean" --window 5 --cache "$w/full-cache"
python3 tools/evaluate/repair.py "$w/repaired/run.json" "$w/clean/run.json" \
  --left "$w/left/run.json" --right "$w/right/run.json" --archive "$BEARINGS_NPZ"
python3 apps/studio/pack.py "$w/repaired" --masks "$IMAGES/masks"
~~~

Omit `--archive` and its value without independent matches. Repeat with `--range 159 198` on the split command for the short section. Omit `--cache` and its value on the final repair and full solve for the uncached measurements. Use a new output directory each time.

For a public test using only generated data, install NumPy, Pillow and SciPy. The two unrelated rooms have different walls except for a copy of the same 1 × 2.1 m print. Both sections individually register 8/8. The true join registered 24/24. The false join reached the boundary checks but failed two-sided refinement. Check the exit status and the absence of a published result.

~~~sh
d=runs/door-5
python3 tools/evaluate/doorway.py "$d"
for side in left right unrelated full; do
  bin/bsfm rig "$d/$side.json" "$d" "$d/$side" --window 5 --cache "$d/cache"
done
bin/bsfm repair "$d/full.json" "$d" "$d/join" --left "$d/left" --right "$d/right" --cache "$d/cache"
python3 tools/evaluate/repair.py "$d/join/run.json" "$d/full/run.json" --left "$d/left/run.json" --right "$d/right/run.json"
rc=0
bin/bsfm repair "$d/repeated.json" "$d" "$d/rejected" --left "$d/left" --right "$d/unrelated" --cache "$d/cache" || rc=$?
test "$rc" = 3 && test ! -e "$d/rejected/run.json" && test ! -e "$d/rejected/cloud.ply"
~~~

For the known-geometry check, generate the [closed walk](../tools/evaluate/loop.py) and split it at frames 37–45. All 81 poses registered. After one similarity alignment, center RMSE was 1.51 mm, closure error 2.04 mm and median wall distance 1.63 cm for the three-view points. These distances apply only to the rendered room.

~~~sh
d=runs/loop-5
python3 tools/evaluate/loop.py --generate "$d"
python3 tools/split_rig.py "$d/rig.json" "$d/split" --gap 37 45
for side in left right; do
  bin/bsfm rig "$d/split/$side.json" "$d" "$d/$side" --window 5 --cache "$d/cache"
done
bin/bsfm repair "$d/split/full.json" "$d" "$d/join" --left "$d/left" --right "$d/right" --cache "$d/cache"
python3 tools/evaluate/loop.py --score "$d/join/run.json"
~~~

## Review checkpoint

All 24 tests passed in debug and release. Workspace check, lint and the release build passed with the same 31 advisory messages as Phase 4.6. The perspective replay and cancellation, synthetic INSP, AIST panorama, short X5 and unstable-scale checks passed. Reversed or partial inputs, a changed boundary mask, incompatible settings, unrelated frames and insufficient overlap produced no new reconstruction. The original component reports retained their hashes. Offline Studio checks covered masked images, support filters, boundary navigation and narrow screens.

**Scope.** The experimental workflow covered one contiguous gap, two
complete snapshots, matching camera calibration and detector settings,
at most 64 local and 256 total frames. It lacked automatic recovery of
both sides from one partial report, interactive correspondence editing,
cross-visit merging and verified absolute scale. A second real walk with
repeated rooms and independent poses remained untested.

The [performance and Studio study](performance.md#repair-and-failure-cases)
revisited the same gap. See the [repair guide](workflows.md#repair-a-gap-in-a-walk)
for the current commands.
