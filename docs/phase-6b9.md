# Solve sections during extraction

The complete interior walk took **18 min 03 s**, down from 22 min 39 s. Solving sections during extraction changed when work ran. All 2,831 poses and 759,046 landmarks stayed identical.

The first pass can start when its first complete section has decoded images, masks, timestamps and file hashes. The decoder and masker continue with later frames while a single worker runs the usual Blood solver in the original order. This path applies to a fresh X5 recording with VideoToolbox, X5 masks and more than 256 selected positions. Short walks and other preparation modes retain their existing order.

## What is reused

[Preparation](../tools/long_insv.py) hands over metadata for finished batches. The image files remain in a private directory. A section can start only after every requested exposure is ready. At the end of preparation the worker finishes its active section, including its regular fallback if needed, and stops before the directory moves.

The [adaptive driver](../apps/studio/adaptive_walk.py) imports the complete capture, checks image digests and recreates the section requests. Every earlier result must match the ordered request, matching budget and mask identities. The driver checks each report digest before linking it into the solve. Failed sections count toward the same attempt. The complete pass still owns retry selection, alignment, refinement and publication.

## Timing

These runs used an Apple M4 Pro with 48 GiB of unified memory, Blood 0.0.19 and eight CPU workers for reconstruction. Follow the [6B.8 reproduction steps](phase-6b8.md#reproduction) with a new destination. Keep `measurements.json` and measure wall time around the entire command.

- `preparation.preparation_s` includes the portion of reconstruction completed before import. `preparation.section_wait_s` measures the final wait for the worker.
- `overlap.native_s` is time spent on those early requests. Their rows have `early_s` and a separate `seconds` value for checking the report. They count as first computations. Only later reuse counts as a cache hit.
- Each attempt's `solve_s` starts after preparation or the previous insertion. Adding `overlap.native_s` to total wall time would count part of the recording twice.

## Checks

Check for the same exposures, lens clocks, pixel and mask hashes, solver requests, outcomes, poses, match map, ground transform and all saved landmark and observation blocks. Verify all revisions. Compare the peak of the main process separately from the largest child. The simultaneous sum samples all live processes once a second and can miss brief peaks or count shared pages twice.

| Interior recording | 6B.8 | 6B.9 |
|---|---:|---:|
| Elapsed time | 1,358.52 s | 1,082.88 s |
| Preparation | 391.63 s | 423.69 s |
| First pass after import | 417.56 s | 108.85 s |
| Second pass, including publication | 505.50 s | 508.03 s |
| Main process | 5,197.52 MiB | 5,289.88 MiB |
| Largest child | 1,181.36 MiB | 1,181.36 MiB |
| Simultaneous sample | 6,270.53 MiB | 5,812.52 MiB |
| Retained files | 13.62 GiB | 13.62 GiB |

On the interior recording, 17 requests covering the first 2,043 positions ran during preparation. The complete workflow saved 275.6 seconds (20.3%). Both attempts, including the initial rejected work, are in the totals. Both runs registered 2,831 positions and produced 759,046 landmarks. All 742 saved chunks matched.

The 513-position house control took 158.47 s and 145.20 s including process startup. All 182,518 landmarks and scores on 256 common anchors matched. These are individual measurements on the same machine. Wall time can vary with temperature and system load.

The main process peaked 92 MiB higher on the interior. The simultaneous sample fell by 458 MiB. Memory use can vary with the overlap between a decoder batch and a native solve.

All four project revisions verified. Both the empty-input and worker-failure trials stopped without publishing a solution. A decoder failure joined the worker before cleanup, and changing a hashed image before import rejected the project. The five-image Fountain control registered all views at 0.5895 px p95. The synthetic 4,097-position walk kept all 28 joins. The 256-position mask edit reproduced a clean solve on 130,020 points.
