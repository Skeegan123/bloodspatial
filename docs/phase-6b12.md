# 6B.12 · Match a long walk on Metal and reuse checked inputs

Use the [6B.8 command](phase-6b8.md#reproduction) first with CPU matching and then with `--backend metal` on a supported Mac. Give each invocation a new output directory. Compare the same release executable, worker count, selection, decoder, masks, inertial settings and retry budget. Include device startup, transfers, failed attempts and publication. Verify the exported project and require the same source identities, decisions, poses, track and measurement files. CPU remains the default.

A separate warm run can add `--reuse PREVIOUS/prepared`. The original video must still be available. Use a single volume and treat prepared pixels as immutable. Each shared filename is a hard link. Deleting one reference leaves the other intact. Overwriting a file in place would change both. The command validates the recording, exposure times, calibration, extraction recipe, mask settings and PNG hashes before sharing. Old preparations without verified pixels are ineligible. Mask edits from a project are outside the preparation. Reuse only affects initial selection. Adaptive insertions still come from the video.

The new preparation records shared and new PNG bytes. The run's retained size counts distinct files within that run, including links to previous runs. These logical bytes do not measure the change in free space on a copy-on-write volume.

## From the original recordings

The two commands differed only in the requested matcher and output directory. Both adaptively selected 2,756 positions, added 76 and omitted one. Each saved all remaining 2,831 positions, 759,046 points and 3,386,737 observations. The source IDs, clocks, masks, retry decisions, all camera poses and all 742 geometry and measurement chunks matched. The ground transform was identical. Changing the backend changes the settings record.

| Interior measurement | CPU | Metal |
|---|---:|---:|
| Original video to saved project | 1,063.69 s | 939.73 s |
| Selection through import, including overlapped work | 445.50 s | 427.17 s |
| First pass remaining after import | 109.47 s | 31.77 s |
| First-round requests solved during preparation | 17 / 23 | 21 / 23 |
| Match time summed over accepted sections | 222.27 s | 128.68 s |
| Driver peak RSS | 4,925 MiB | 4,895 MiB |
| Largest child peak RSS | 1,345 MiB | 1,340 MiB |
| Sampled sum of resident sizes | 5,368 MiB | 5,313 MiB |
| Logical size of run | 14.63 GB | 14.63 GB |

The Metal result recorded 38,271 GPU pairs and zero GPU fallbacks in the accepted sections. These counters describe the final solve. The elapsed time includes the failed first attempt, recovery, setup and transfers. Stage timings can overlap. Sampling can miss peaks and double-count shared pages. GPU allocations can fall outside these RSS figures.

On the shorter house video, both saved all 513 poses, 182,518 landmarks and identical measurements. Total time was 145.76 seconds on CPU and 145.56 seconds with Metal. The sampled resident sum rose from 2,281 to 2,486 MiB. Treat this as a tie on time. The whole-recording results are one run each on the same Mac. Fresh runs used neither shared preparations nor persisted matching caches.

## Repeating a solve

The house repeat linked all 2,052 initial image and mask PNGs (1.31 GB) and added zero PNG bytes. Preparation took 2.88 seconds after 38.76 seconds on the fresh Metal run. The whole repeat took 118.63 seconds after 145.56 seconds. These times include verifying the shared pixels. Import and solving still create their own data. All 39 identity checks matched the fresh run and both projects reopened.

A different recording, an altered image and an unverified legacy preparation were rejected before the first solve. The unavailable Vulkan backend failed its device check before creating a run. Vulkan performance remains unmeasured. To evict intermediate descriptors and matches after verification, close the project in Studio and run `python3 apps/cli/spatial.py clear-cache PATH/TO/project`. Future solves may regenerate these files.
