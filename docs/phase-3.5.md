# Phase 3.5 review

**All cameras registered on all three fixtures.** On the five photos, the model grew from 3,921 sparse points in [Phase 3](phase-3.md) to 13,423 in Phase 3.5. Of those, 7,896 appear in at least three photos, close to COLMAP's 7,749. COLMAP retains more points through all five views and has smaller errors in the worst 5% of observations.

## How much of the scene survived?

Each column counts distinct photos per landmark. Grid coverage is the fraction of 64 × 64 working-pixel cells containing at least one observation of a 3+ view point, averaged across all expected images. Neither count establishes 3D surface completeness. The [full fountain](../datasets/README.md) includes the original five images. Herz-Jesu is the second scene.

| Scene | Solver | All points | ≥3 photos | ≥4 photos | ≥5 photos | Coverage |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Fountain 5 | Phase 3 | 3,921 | 2,453 | 1,464 | 775 | 72.0% |
| Fountain 5 | Phase 3.5 | 13,423 | 7,896 | 4,317 | 1,932 | 80.1% |
| Fountain 5 | COLMAP | 7,794 | 7,749 | 4,594 | 2,233 | 77.5% |
| Fountain 11 | Phase 3 | 7,237 | 4,486 | 2,986 | 2,039 | 70.0% |
| Fountain 11 | Phase 3.5 | 23,939 | 14,812 | 9,805 | 6,509 | 78.8% |
| Fountain 11 | COLMAP | 14,313 | 14,200 | 9,599 | 6,551 | 75.1% |
| Herz-Jesu 8 | Phase 3 | 4,475 | 2,764 | 1,597 | 929 | 66.5% |
| Herz-Jesu 8 | Phase 3.5 | 14,816 | 8,783 | 5,051 | 2,766 | 79.2% |
| Herz-Jesu 8 | COLMAP | 7,250 | 7,189 | 4,169 | 2,283 | 76.1% |

On the five photos, 5,527 Blood points have exactly two observations. COLMAP has 45. Its mapper defaults to ignoring two-view tracks during triangulation. Comparing the longer tracks is more informative than the raw point count. The two tools can also detect different numbers of features at the same physical corner.

## Accuracy and cost

Errors use the withheld EPFL camera poses and independent reprojection of the saved points. Rotation is the median relative rotation error across all registered pairs. Center error is the camera-center RMSE after one global similarity alignment, divided by the largest reference baseline. Pixel units are at 1536 × 1024. The 3+ median uses observations on points seen in at least three distinct images. Each method scores its own observations.

| Scene | Solver | Median px | 3+ median px | p95 px | Rotation | Center | Wall | Peak RSS |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fountain 5 | Phase 3 | 0.202 | 0.234 | 0.951 | 0.0502° | 0.0354% | 0.97 s | 114 MiB |
| Fountain 5 | Phase 3.5 | 0.090 | 0.100 | 0.656 | 0.0465° | 0.0302% | 1.54 s | 150 MiB |
| Fountain 5 | COLMAP | 0.110 | 0.110 | 0.458 | 0.0467° | 0.0301% | 3.82 s | 2,335 MiB |
| Fountain 11 | Phase 3 | 0.254 | 0.297 | 1.173 | 0.0407° | 0.0211% | 3.39 s | 308 MiB |
| Fountain 11 | Phase 3.5 | 0.139 | 0.155 | 0.723 | 0.0390° | 0.0170% | 6.12 s | 278 MiB |
| Fountain 11 | COLMAP | 0.146 | 0.146 | 0.642 | 0.0390° | 0.0188% | 8.96 s | 4,983 MiB |
| Herz-Jesu 8 | Phase 3 | 0.265 | 0.303 | 1.102 | 0.0222° | 0.0242% | 1.99 s | 138 MiB |
| Herz-Jesu 8 | Phase 3.5 | 0.142 | 0.158 | 0.738 | 0.0218° | 0.0222% | 2.68 s | 185 MiB |
| Herz-Jesu 8 | COLMAP | 0.153 | 0.152 | 0.706 | 0.0245° | 0.0217% | 4.93 s | 3,658 MiB |

Blood's median improved on all three inputs. On longer tracks COLMAP still has a lower median on the two larger sets. Low error can hide missing data. With a black mask on the middle fountain photo, Blood returned status 3, registered 4/5 and the median fell to 0.082 px. The scorer correctly failed that reconstruction.

The serial Blood solver checks every image pair. Going from five to eleven images increased pair count from 10 to 55 and matching time from 0.26 to 2.85 seconds. Weak overlap can trigger a full descriptor search. The Phase 3.5 implementation kept resized photos, grayscale buffers and feature sets in memory. Eleven real views exercise these costs but say little about long walks. All inputs use a shared calibrated perspective camera and mostly upright images. No GPU, 360° or repair behavior was tested.

## Reproduce

The reported build used Blood 0.0.19. For a new comparison, follow the
[release build instructions](../README.md#build) for the current workspace. Use NumPy, Python 3.10 or newer and a new output directory per command. The [benchmark runner](../tools/evaluate/benchmark.py) checks image hashes before timing and stores commands, logs, poses, scores, executable hash and medians. Add `--dataset fountain-p11` for a quick single-scene run. One trial is the default. With multiple trials, directory 0 is an excluded warm-up.

```sh
python3 datasets/fetch.py
python3 datasets/fetch.py fountain-11
python3 datasets/fetch.py herzjesu-8
python3 tools/evaluate/benchmark.py runs/quality --trials 3
python3 apps/studio/pack.py runs/quality/fountain-p11/1/result
```

The optional native comparison uses the [conda-forge COLMAP 4.2.1 CPU build](https://anaconda.org/conda-forge/colmap) and PyCOLMAP 4.2.1 to read completed models. With that CLI on PATH, run `python3 tools/evaluate/benchmark.py runs/reference --colmap "$(command -v colmap)" --trials 3`. To compare a previous Blood release, use `--binary PATH` with a fresh directory.

The measurements above are medians of three separate warm-file trials on a 14-core Apple M4 Pro with 48 GiB, macOS 27.2.1. Blood 0.0.19 used a release build and seed 3571. COLMAP used automatic CPU threads, the same seed, standard SIFT with first octave −1, exhaustive image pairing and incremental mapping. Both use the original PNGs, 1536-pixel working width and fixed intrinsics. COLMAP timings sum extraction, matching and mapping in separate processes. Memory is the maximum per-process resident high-water mark. Includes process launches, decoding and output writes, excludes fetching, scoring and Studio packaging. The native executables measure 1,478,753 bytes for Blood and 29,711,728 for COLMAP. They package different functionality and sizes exclude shared libraries.

## Checkpoint

The baseline used binaries built from the working tree on base `90da9ad`. All nine Blood tests passed in default and release builds. Workspace check and lint completed with the same advisory output as Phase 3. Three release replays produced byte-identical PLYs per input on this machine.

The main accuracy limitation was the high-error tail. Studio overlays
help identify long tracks and locate large residuals. Pair selection on long walks
with limited overlap still needed a short exhaustive reference to detect
lost connections. [Phase 4](phase-4.md#incremental-edits) compared a
smaller window with exhaustive matching on Fountain.
