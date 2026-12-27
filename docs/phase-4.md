# Phase 4 review

**Both initial sequences registered 8/8 frames.** The X5 run uses two original video streams. A separate indoor walk uses stitched panoramas. A [longer X5 evaluation](#longer-x5-walk) tests person exclusion and low-contrast surfaces. None of these walks have surveyed reference poses.

## What more points mean

On the five fountain photos, changing one COLMAP mapper setting accounts for 4,866 of the 5,624 additional Blood points. Both mapper runs started from the same saved features and matches. The [COLMAP FAQ](https://colmap.github.io/faq.html) explains its policy on two-view tracks.

| Run | Total | Exactly 2 | ≥3 | ≥4 | All 5 | 3+ grid coverage | p95 px |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Blood Phase 3.5](phase-3.5.md) | 13,423 | 5,527 | 7,896 | 4,317 | 1,932 | 80.1% | 0.656 |
| COLMAP default | 7,799 | 55 | 7,744 | 4,595 | 2,231 | 77.5% | 0.459 |
| COLMAP including two-view tracks | 12,665 | 4,921 | 7,744 | 4,595 | 2,231 | 77.5% | 0.433 |
| Blood Phase 4 | 13,423 | 5,526 | 7,897 | 4,316 | 1,932 | 80.1% | 0.656 |

Two views suffice for triangulation. With little change in viewing direction, a large depth change can leave almost the same projection. A third observation adds another consistency check. Extra points can cover new surfaces, but weak points cost time and memory and can seed spurious structure. Even the COLMAP p95 improved when adding two-view points, while support through three or more photos did not change. Review the **3+ views** and **5+ views** filters, coverage and reference errors together. The filter changes only the cloud and photo overlays. It never changes the solve or the full-run statistics.

The [earlier comparison](phase-3.5.md) used automatic CPU thread counts and three trials. For this controlled check use COLMAP 4.2.1 with one mapper thread, a copy of the five-photo database from the [reference runner](../tools/evaluate/benchmark.py), and new output folders. Do not compare timings across these setups.

```sh
python3 tools/evaluate/benchmark.py runs/reference --dataset fountain-p11 --colmap "$(command -v colmap)"
mkdir -p runs/two-view
cp runs/reference/fountain-p11/1/db.db runs/two-view/db.db
for ignore in 1 0; do
  mkdir "runs/two-view/$ignore"
  colmap mapper --database_path runs/two-view/db.db --image_path datasets/local/images \
    --output_path "runs/two-view/$ignore" --default_random_seed 3571 \
    --Mapper.random_seed 3571 --Mapper.num_threads 1 --Mapper.min_model_size 2 \
    --Mapper.ba_refine_focal_length 0 --Mapper.ba_refine_principal_point 0 \
    --Mapper.ba_refine_extra_params 0 --Mapper.ba_use_gpu 0 \
    --Mapper.tri_ignore_two_view_tracks "$ignore"
  PYTHONPATH=tools/evaluate python3 -c 'import sys,pycolmap,colmap_reference as c
s=c.score_model(pycolmap.Reconstruction(sys.argv[1]))
print({k:v for k,v in s.items() if "pairs" not in k})' "runs/two-view/$ignore/0"
done
```

## Incremental edits

The original measurements used Blood 0.0.19. For a comparison with the
current build, [build the CLI](../README.md#build) and
[fetch the five photos](../README.md#reproduce-the-five-photo-run) first.

```sh
python3 tools/evaluate/replay.py
python3 datasets/fetch.py fountain-11
python3 datasets/fetch.py herzjesu-8
python3 tools/evaluate/benchmark.py runs/check
bin/bsfm datasets/fountain-11.json datasets/local/fountain-11/images runs/nearby --window 2
python3 tools/evaluate/score.py runs/nearby/run.json --dataset fountain-11 -o runs/nearby/scores.json
```

The optional perspective cache keys features by input bytes, mask, working dimensions and a version. Each ordered pair key includes filenames, both feature keys, calibration, a stable seed and its own version. In Phase 4 the seed followed filenames through a middle insertion. This accounts for small changes from Phase 3.5. Changing an algorithm requires updating its version in [cache.blood](../apps/cli/src/cache.blood) to invalidate old entries. A digest and bounds checks catch corrupt entries. Use private local storage, since cache contents are derived from photos. The run manifest is published atomically after previews and PLY. A fresh directory without a manifest is incomplete.

| Change | Feature sets reused | Pair jobs reused | Result |
| --- | ---: | ---: | --- |
| Start with four photos | 0/4 | 0/6 | 11,794 points |
| Insert 0005.png | 4/5 | 6/10 | 13,423 points |
| Mask the right quarter of 0005.png | 4/5 | 6/10 | 13,482 points |
| Adjust fx by one source pixel | 5/5 | 0/10 | All pairs reverified |

For both edits, cached and cold runs matched on view records, pairs, poses, tracks and byte-for-byte PLYs. Interrupting a new run left the accepted snapshot unchanged and published no new manifest. Images were still decoded. Cycle checks, track assembly, poses and bundle adjustment reran globally. This experiment covered perspective inputs. The later [rig cache](../apps/cli/src/rig_cache.blood) reuses features and candidate matches and repeats geometric verification.

All three perspective fixtures passed the independent reference checks. On fountain-11, using the two nearest future neighbors reduced 55 pairs to 19. All 11 cameras registered. The shorter window produced 24,183 points versus 23,934 exhaustive, but 14,642 versus 14,813 in 3+ views. Coverage fell from 78.84% to 78.57%. Herz-Jesu registered 8/8 with 14,816 points and 8,780 in 3+ views.

## Rig inputs

The settings below describe the Phase 4 baseline. [Phase 4.5](phase-4.5.md)
introduced a default five-frame window above 64 frames and landmark
refinement after mapping. [Phase 4.6](phase-4.6.md) added adaptive detection
and optional return-visit matching outside the local window on long walks. Use `"raw_tracks": true` in a rig manifest or pass `--raw-tracks` to the X5 helper to reproduce the previous output with the same window.

`bin/bsfm rig CONFIG IMAGE_DIR NEW_RUN [--window N]` accepts 2–256 ordered frames. Above 64 frames, specify a window of 1–63 to bound matching. Shorter inputs still default to all pairs. File names are unique basenames. Supply one image per sensor at the declared per-sensor resolution, in sensor order. For a small side-by-side JPEG the optional `layout: "insp"` selects a single image per frame with two square sensors. Use the [X5 importer](../tools/insta360.py) for the full camera workflow.

An optional frame field `"masks":["front.png","rear.png"]` names one grayscale PNG per sensor under `IMAGE_DIR/masks/`, in lens order at working resolution. Values below 128 exclude a center from both detector octaves. Missing, malformed or mismatched masks stop the run. Omit the field for an unmasked frame. For a panorama use one mask in its original, unpadded coordinates. A top-level `"high_detail":true` lowers the minimum corner response from 64 to 16, corresponding to half the gradient magnitude for equal texture. Feature budgets, descriptor thresholds and geometric acceptance stay fixed.

```json
{
  "width": 1920, "height": 960, "threshold_deg": 0.5,
  "sensors": [{"model":"equirectangular"}],
  "frames": [
    {"name":"first","images":["0630.png"]},
    {"name":"second","images":["0642.png"]}
  ]
}
```

Each sensor may provide a row-major rotation `r` and translation `t` mapping rig to sensor, defaulting to identity. With center C in the rig frame, t = −R C. A frame pose maps world to rig. The axes point right, down and forward. Pixel centers start at (0.5, 0.5). Equidistant fisheyes use `f`, `cx`, `cy` in pixels and `max_angle_deg` measured from the optical axis. The Mei model uses `fx`, `fy`, `cx`, `cy`, `xi`, 13 V6 coefficients in `d`, and the same angular limit. A panorama wraps horizontally. Reported observations use the joined preview's coordinates and a zero-based sensor index. Angular errors are in degrees. The threshold controls robust estimation and can be exceeded in final projections.

The solver matches each sensor across time. Each track contributes at most one observation per rig frame. A sensor group seeds an essential matrix from bearings. Other sensors constrain relative scale where observable. Triangulation and joint angular refinement use the individual sensor origins. Phase 4 did not include cross-lens feature matching, synchronization by IMU, rolling-shutter compensation, rig mask editing or loop closure.

## Replay the 360° runs

Use the [dataset notes](../datasets/README.md#360-inputs) for provenance. The optional X5 sample is about 580 MiB. This is a short, fast motorcycle sequence. Its frame interval is a diagnostic choice, not a general walking preset.

```sh
python3 datasets/walk.py
bin/bsfm rig datasets/local/walk/rig.json datasets/local/walk runs/aist --window 3
python3 apps/studio/pack.py runs/aist
mkdir -p datasets/local/x5
curl -fL --no-clobber https://cdn.bennetts.co.uk/bikesocial/1745586212-vid_20250416_143628_00_005.insv -o datasets/local/x5/bennetts.insv
shasum -a 256 datasets/local/x5/bennetts.insv
python3 tools/insta360.py datasets/local/x5/bennetts.insv runs/bike --start 30 --every 1 --limit 8
python3 apps/studio/pack.py runs/bike/result
python3 tools/insta360.py datasets/local/x5/bennetts.insv runs/unstable --start 0 --every 3 --limit 8
```

Expected video SHA-256 is `d28d879d44bae5a4c37835e878b2be3e40ffa68545c36b05ad0ea01217afedc7`. Metadata identifies an Insta360 X5 on firmware v0.8.50_build1. Both HEVC tracks contain 611 frames of 3840 × 3840 at 25 fps. Frame numbers are zero-based. The importer compares the original presentation timestamps of selected frames, disables display rotation and scales each lens to 1024 × 1024 by default. No stitched image enters the X5 solver.

| Input | Registered | Points | ≥3 frames | Median | p95 | Fewest shared tracks on adjacent frames |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AIST Living Lab 1, 630–714 every 12 | 8/8 | 4,387 | 1,537 | 0.106° | 0.417° | 798 |
| Bennetts X5, 30–37 | 8/8 | 6,193 | 1,880 | 0.098° | 0.352° | 1,197 |
| Bennetts X5, 0–21 every 3 | 4/8 | 822 | 283 | 0.119° | 0.370° | 0 |

Both lenses contributed throughout the successful X5 run, with 7,880 and 8,030 observations. The final row is an intentional failure replay. Most scene ranges collapsed below the lens spacing. The CLI returns 3 and Studio shows **Check scale**. This warning catches an extreme failure. Its absence says nothing about metric accuracy. Frame selection changes both time and interval between these two examples. Do not infer a universal stride from them.

### X5 photo validation

The [Insta360 format guide](https://onlinemanual.insta360.com/x5/en-us/operating-tutorials/storage/fileformat) and [Orbis X5 format notes](https://github.com/Schabo/orbis-reframe/blob/main/docs/formats/insta360-x5.md) guided the importer. It reads the type-1 metadata record from a version 3 trailer and requires the X5 model, a known square sensor window and V6 calibration. Photos use left then right. Supported video uses reversed blocks as signaled by field 80. Focal lengths scale with the crop, principal points with the sensor size. The model assumes bare lenses, a 96° half angle and uses the calibrated axial separation, ignoring small lateral offsets. Guarded profiles and mixes of different photo calibrations are rejected. Do not use stitched exports.

Camera-original X5 photos were unverified in this study. The public photo link returned 404. The [synthetic replay](../tools/evaluate/insp.py) requires NumPy, SciPy, Pillow and FFmpeg. Run `python3 tools/evaluate/insp.py` after building. It creates a textured room with two different lens intrinsics and no distortion, four translated and rotated poses, and minimal metadata. The textures are upscaled to exercise actual container sizes. The 18 MP path decodes in Blood. The pinned image library limits a single raster to 67,108,864 pixels before scaled JPEG decoding, so the 72 MP path uses FFmpeg to split and resize the original into two lens PNGs.

Both paths registered 4/4, with worst relative rotation errors of 0.108° and 0.116°. Worst center errors after fitting one scale were 0.0012 m and 0.0016 m. Scale corrections were **3.46× and 4.24×**. Treat saved clouds as arbitrary scale. A short overlapping X5 INSP sequence with a known distance and a turn would provide a scale check on camera originals.

## Initial checkpoint

Working tree on base `90da9ad`, Blood 0.0.19, Apple M4 Pro, macOS 27.2.1, serial CPU solver, seed 3571. The release executable measured 1,743,953 bytes with SHA-256 `612056a65f99b0253849302478add9204ebcd6c83bf50ba39cfe33cc4cadbee4`. The single-trial perspective measurements are regression checks only. Rig stage times exclude the Python importer, FFmpeg and Studio packaging.

All 14 tests passed in default and release modes. Workspace check, lint and the release CLI build succeeded with the same 31 advisory diagnostics as before. Offline Studio checks covered perspective, panorama, paired lenses, partial registration, support filters, overlay counts and narrow screens.

## Longer X5 walk

A 68-second X5 video provided two synchronized 2880 × 2880 streams at 60000/1001 fps. Sample frames 0 through 4080 every 16 frames and keep 1024 × 1024 pixels per lens. The original video, masks and outputs are unavailable in the repository. On macOS with Swift installed, reproduce the workflow with a new output folder and a suitable original clip.

```sh
python3 tools/insta360.py "$VIDEO" runs/long-x5 --every 16 --limit 256 --size 1024 --window 5 --mask-people --high-detail
python3 apps/studio/pack.py runs/long-x5/result --masks runs/long-x5/frames/masks
bin/bsfm rig runs/long-x5/rig.json runs/long-x5/frames runs/replay-x5 --window 5
cmp runs/long-x5/result/cloud.ply runs/replay-x5/cloud.ply
```

The optional [person detector](../tools/person_masks.swift) runs Apple Vision separately on each unrotated lens. It excludes probabilities of about 25% or higher with a two-percent margin on each side of the silhouette. Check **Show excluded areas** in Studio. False detections can hide furniture. Edit individual masks and rerun the rig command into a new directory. Repack with the same masks used for that solve. A run stores mask names, so changes to external masks can change a later overlay. Both Studio and the working previews still contain people.

A longer walk uses multiword track membership, scores the initial pair by support and parallax, and refines registered frames periodically during growth. An earlier trial that only increased the frame limit registered 230/256 and disagreed with the gyro by about 90° in net turn magnitude. Short collections keep the previous initialization. The solver receives no inertial measurements.

| Same 256 inputs | Window | Registered | Points | ≥3 frames | Median | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Default | 3 | 256 | 251,097 | 128,713 | 0.119° | 0.498° |
| Person masks | 3 | 251 | 220,356 | 118,153 | 0.114° | 0.491° |
| Masks and high detail | 3 | 252 | 315,782 | 154,583 | 0.127° | 0.509° |
| Masks and high detail | 5 | 256 | 318,046 | 158,783 | 0.133° | 0.541° |

Of 904,035 unmasked observations, 87,287 fell inside the later exclusion masks. The final run kept zero of 1,125,211 observations in excluded pixels. This checks mask enforcement. Segmentation accuracy remains unmeasured. Adjacent frames shared at least 769 points. Projection rejected 126 tracks and 358 observations. The four missing registrations at window 3 were near the end. Window 5 recovered all four, with a small rise in angular residuals. Integrated gyro and visual rotation magnitudes between neighboring frames differed by 0.077° median and 0.301° p95. Their net turn magnitudes differed by 3.55° over the walk. The gyro check can reveal major orientation failures but does not validate translation or metric scale.

Six manually selected floor patches in the first 64 pairs had 312 observations of 3+ frame tracks without masks, 311 with masks and 484 with masks and high detail at window 3. In a separate consistency check, hold out each patch and fit a plane to points from the others. Refit after excluding distances above 5% of the median estimated camera height, for four fits. Counts near the plane were 274, 269 and 372 respectively. This exploratory tolerance has no surveyed reference. The higher sensitivity increased both support and off-plane points. One low-texture patch still had no 3+ view track.

### Walk checkpoint

Working tree on base `90da9ad`, Blood 0.0.19, Apple M4 Pro, macOS 27.2.1, serial solver, seed 3571. Release CLI size 1,760,529 bytes, SHA-256 `f5a29523785b155fff57485599cb540a0b5f72c4e18e8050094160af017d0fb4`. The window-5 replay reproduced the PLY byte for byte in 149.0 seconds with peak process RSS 1.49 GiB. Import and masking were measured separately at about 45 and 34 seconds respectively. Mask timing includes 16 extra diagnostic pairs. These single runs exclude Studio packaging and do not establish end-to-end performance. The offline Studio file was 327 MiB.

All 15 Blood tests passed in both modes. Check, lint and the release build succeeded with the same 31 advisories. The initial two 8-frame replays and the intentionally unstable selection reproduced the original counts and scale warning behavior. A fully excluded sequence produced zero points. Mismatched, missing and incomplete masks failed. Offline Studio verified the masked walk and an unmasked panorama, including mask inspection and 3+ view filtering. Coverage alone cannot establish accuracy without more captures with known distances and low-texture areas. [Phase 4.5](phase-4.5.md#known-room) checked point distances in a rendered room.
