# Native X5 preparation

Build the [release CLI](../README.md#reproduce-the-five-photo-run) with Blood 0.0.19. Use an unstitched Insta360 X5 recording from the bare lenses. Each selected display frame becomes a synchronized pair in encoded camera order. Native preparation and project verification run without Python, Swift or ffprobe. The existing Python [long-walk solver](phase-6b.md) and Studio still have their own dependencies.

## Inspect, prepare and insert

Choose fresh output directories. `inspect` only reads file metadata, presentation tables, a sampled fingerprint and motion records. It does not decode images.

~~~sh
bin/bsfm x5 inspect "$VIDEO" --step 19 --imu require > selection.json
bin/bsfm x5 prepare "$VIDEO" runs/first --every 8 --limit 32 --size 1024
bin/bsfm spatial init runs/project runs/first/rig.json runs/first/frames --video "$VIDEO"
printf '[4,12,20]\n' > extra.json
bin/bsfm x5 prepare "$VIDEO" runs/denser --every 8 --limit 32 --size 1024 \
  --extra extra.json --reuse runs/first
bin/bsfm spatial insert runs/project runs/denser/rig.json runs/denser/frames --video "$VIDEO"
bin/bsfm spatial verify runs/project
~~~

- `--step N` uses regular anchors, both endpoints and additional positions during turns or changing acceleration. The default step is 19. With no usable IMU it selects a regular grid starting at zero. `--imu auto` records why a profile was rejected. `--imu off` skips motion and `--imu require` rejects the input if the profile fails. Missing attitudes and measurements are reported as JSON null.
- `--every N [--start I]` selects a fixed stride. `--indices FILE` selects an exact sorted JSON array. Indices are zero-based display numbers. Choose one selection method. `--limit N` caps selected positions before merging `--extra FILE` in sorted order without duplicates. The older `walk.py --limit` counts source frames instead. Prepare at least two positions.
- `--size N` sets the square lens side in pixels, from 256 to 3840. The default is 1024. CPU decode and no masks are the portable defaults. `--local-only`, `--high-detail` and `--raw-tracks` configure the rig for a subsequent solve. Preparing a long walk does not remove the standalone solver's 256-position limit.
- For an INSP folder, use `bin/bsfm x5 prepare "$PHOTOS" runs/stills --every 1 --limit 8`. Sorted filenames define the sample order. All selected originals must share calibration and dimensions. The 18 MP rig references the original photos with layout `insp`. The 72 MP path uses reduced-resolution JPEG decoding and writes two PNGs per position under `frames`. Only separate lens images can be imported into a spatial project.

## Decode and mask

The video and 72 MP paths use an installed FFmpeg CLI as a codec and scaler. The video path needs input-clock logging via `-stats_enc_pre`. The checked build was FFmpeg 9.0.2. The CLI selects the earlier filter-script syntax for 6.x. On macOS use the following settings to accelerate compatible 8-bit 4:2:0 videos and include seam-aware person masking.

~~~sh
BLOOD_THREADS=8 bin/bsfm x5 prepare "$VIDEO" runs/masked --step 19 \
  --decoder videotoolbox --mask-mode x5 --mask-padding 14
~~~

Blood constructs frame predicates, groups sparse requests across gaps of at most five seconds and checks each decoded frame number, integer PTS and time base against its original lens. For a seek, the display-number origin can move. The spacing and timestamps must still agree. An unsuccessful seek retries by display index. Large requests can overlap two hardware decoders with masking and hashing the preceding batch. At most 512 pairs enter a batch. The first batch is capped at 192. The internal section handoff advances only after both lens images and requested masks are verified. Public results become visible together on successful directory rename.

`--mask-people` selects accurate Apple Vision. `--mask-mode fast|balanced|accurate|x5` selects a Vision mode on macOS. X5 uses additional projected seam views. The small [Apple adapter](../apps/cli/native/README.md#x5-image-preparation) returns raw predictions. Blood handles reprojection, thresholding, dilation and scheduling. `--mask-padding` takes 0–128 working pixels. Black excludes a feature and white keeps it. Masks do not redact the saved images.

`--mask-mode sam` is opt-in. It needs a separate local Spirula installation and its SAM 2.1, Grounding DINO and vocabulary files. Set `BSFM_SPIRULA` and `BSFM_SAM_MODELS` if installed outside the usual locations. The adapter uses image mode for each lens, checks the reported order and hashes the executable and model files. Blood handles dilation. No assets are downloaded or bundled.

## Files and conventions

- `rig.json` stores factory MEI calibration and paths relative to `frames/`. The rig uses right, down, forward axes. Each pose maps rig coordinates to the sensor. Translations are metres. Pixel coordinates use centers, with the first center at (0.5, 0.5). Frames retain encoded orientation.
- `source-frames.json` stores the v1 sampled media identity, stream numbers, signed presentation ticks and rational time bases. Native project import checks these against an optional original without launching a subprocess.
- `motion.json` is the inspection document. It includes source count, indices, lens IDs and clocks, sensors and IMU status. Shutter centers in seconds differ from video presentation times. Rotation matrices map an arbitrary world frame into the rig at each selected exposure. `forces[i]` corresponds to the middle exposure of positions i through i+2, in m/s². `lever` is the rig-origin-to-IMU displacement in metres. The timing and mounting priors are fixed. This data does not establish ground truth or metric accuracy.
- `preparation.json` reports wall time, decoder windows, masking, hashing, retry and reuse counts, shared bytes and new bytes. Windows include waiting for the prior batch and can overlap. Do not add these stage times. `masking.json` counts newly masked positions. `png-manifest.json` ties per-file SHA-256 digests to the decoding and masking recipes.

## Reuse and limits

Pass `--reuse PREPARED` one or more times. A replay validates calibration, sidecar digest, ordered exposures, source identity, lens size, decoder recipe and hashes of the requested PNGs. The new run hard-links verified files on the same filesystem. Changing mask mode or padding preserves compatible RGB images and reruns masking. Changing the decoder or lens size requires a fresh run. Never edit a prepared PNG in place. Hard links refer to the same contents. Store edits in the project.

The v1 identity samples five 64 KiB regions and includes the byte length. For v2 preparations the reuse check also binds the original file's volume, inode, size, modification time and status-change time. A metadata-only change or copy can cause conservative rejection. In that case prepare again without `--reuse`. Verified 6B.13 v1 preparations with the known recipes can also supply frames. Their source identity lacks the extra file stamp. Neither version hashes every byte of the recording. Only reuse preparations from a trusted original. Older Python preparation caches do not consume v2 manifests. The rig and clock sidecar remain interoperable.

The native container reader accepts nonfragmented MOV with one local media box, a single sample description per lens, up to one million samples per lens and a single unit-rate edit with an optional leading empty edit. It reads two square tracks or one side-by-side track. It supports v3 X5 trailers and the checked factory profiles. Lens guards, dive cases and unsupported crops are rejected. The current raw IMU profile requires the supported 30 or 60 fps modes. Preparation memory includes the presentation index and motion timeline, proportional to the recording length. Working images and masks dominate storage. The selected rig, source sidecar and PNG table are each limited to 64 MiB.

## Verification

The independent oracle was 6B.13 (`a0a81fd`). Checks required exact source indices, both integer lens clocks, source IDs and selected RGB and mask pixels. Tolerances were 1e-9 working pixels for intrinsics, 1e-8 s for timestamps, 1e-5 degrees for relative attitudes and 1e-4 m/s² for specific force. These measure implementation agreement on two walks.

| X5 recording | Display frames | Step | Initial positions | Maximum rotation coefficient difference | Maximum force component difference |
| --- | ---: | ---: | ---: | ---: | ---: |
| House | 4,086 | 8 | 513 | 2.42e-14 | 1.41e-9 m/s² |
| Interior | 39,791 | 19 | 2,756 | 6.54e-14 | 2.77e-8 m/s² |

Calibration, selection, clocks, IDs, shutter times and lever matched exactly. Worst measured relative rotation was below 5e-12 degrees. The later repaired interior project has 2,831 positions. Both that project and the house project verified against saved inputs with an empty PATH.

With the settings above, the house check covered all 1,026 lens images and masks. All RGB PNG bytes matched. Mask compression differed, with the same decoded pixels. The earlier masks occupied 9,125,555 bytes and the native masks 3,379,834. The interior check prepared 12 positions distributed across the recording, including both endpoints. All 24 images and masks agreed. A complete interior decode and long-walk reconstruction were outside this stage.

On CPU, a four-position unmasked preparation matched all eight PNG hashes plus the rig and source clocks. A later insertion preserved the four pairs and added two, and both revisions verified. A changed padding test reused the RGB inputs and regenerated masks. Camera and preparation checks also rejected duplicate clocks, out-of-range indices and damaged masks without publishing the failed preparation.

The synthetic INSP room passed both 18 and 72 MP checks with maximum center errors of 1.2 and 1.6 mm after a single scale fit and maximum heading errors of 0.106 and 0.116 degrees. The public fountain fixture registered all five views with 13,425 points and 0.08185 px median residual. Original INSP stills and non-Apple execution remain unverified.


## Preparation cost

These are single-run checks on the same Apple Silicon machine with 1,024-pixel lenses, VideoToolbox, X5 masking, padding 14 and eight Blood workers. The older preparation received the selected list. Native preparation includes motion import and selection. No solver ran in the timed commands. See the [replay commands](../benchmarks/README.md).

| House, 513 positions | Wall time | High-water RSS | Sampled process tree RSS |
| --- | ---: | ---: | ---: |
| 6B.13 with indices supplied | 41.07 s | 309.7 MiB | 590.9 MiB |
| Native from original | 38.14 s | 316.9 MiB | 810.5 MiB |
| Native replay, 2,052 PNGs shared | 1.96 s | 18.9 MiB | — |

Native preparation saved about 2.9 seconds in this check. Peak summed resident memory was higher with Vision and two decoder processes active together. Summed RSS sampled at one-second intervals can miss short peaks and double-count shared pages. Replay added metadata and zero new PNG bytes. The sparse interior preparation took 4.56 s. The release CLI was 3,943,911 bytes, excluding external codecs, frameworks and optional SAM assets. The previous CLI was 3,594,163 bytes. These results cover preparation only.

Replay the public checks after building the release binary.

~~~sh
blood test
blood check
blood lint
python3 tools/evaluate/insp.py --binary bin/bsfm --compare-raw
bin/bsfm datasets/fountain-p11.json datasets/local/images runs/fountain-6n2 --backend cpu
python3 tools/evaluate/score.py runs/fountain-6n2/run.json -o runs/fountain-6n2/scores.json
~~~
