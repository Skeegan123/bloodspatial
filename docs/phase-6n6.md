# 6N.6 · Native application and offline reports

Use the [build commands](../README.md#build) from the workspace root with Blood 0.0.19. Install only the executables you need. Keep private recordings, projects, generated reports and caches out of Git.

| Executable | Input and output | Runtime requirements |
| --- | --- | --- |
| `bsfm` | Original video, prepared rigs and photos to sparse models and versioned projects | FFmpeg for video and high-resolution still decoding. Accelerate on macOS, OpenBLAS on Linux. |
| `studio` | Open a saved project or start from a rig, inspect, edit and run jobs | macOS, with `bsfm` beside it or supplied by `--binary`. |
| `bmap` | Solved project revision to JSON and an optional offline match map | A browser only for viewing the HTML. |
| `bpack` | Directory with `run.json` to a single interactive `studio.html` | A browser with WebAssembly only for viewing the HTML. |

Blood owns the project, preparation, solve, repair and display code. [Native adapters](../apps/cli/native/README.md) handle Apple Vision, Metal and the optional Vulkan plugin. [Studio](../apps/studio/README.md) uses an AppKit window and OS drawing and image services. The [masking guide](../tools/masking/README.md) covers the optional local Spirula CLI and SAM weights. VideoToolbox and Vision require a Mac. If the optional disk-space check via `/bin/df` is unavailable, detector recovery runs one range at a time. The Mac is the measured platform. Porting the window to another OS is separate work.

[WebAssembly](../apps/viewer/README.md) runs the shared Blood viewport, point picking, filtering, observation lookup and PLY export on the saved report. Inline JavaScript handles input events, the canvas, photographs, overlays, tables and downloads. The [match map](match-comparison.md) uses its own HTML and JavaScript for the pair matrix and cut selection. Neither export opens a server. Both include private information. A mask excludes image features while leaving the original photos visible. For long walks, prefer opening the project in Studio. The single-file viewer embeds all included images and records and needs enough browser memory for the decoded scene.

## Moving existing commands

The earlier Python commands, Swift helpers, web assets and tests remain in their original source locations as runnable [comparison references](#replay-the-reference). The four executables above run independently of those sources. Historical reports describe the checkout they measured. Check saved projects with `bsfm spatial verify PROJECT` before changing them. Use new paths for derived files.

| Earlier entry point | Native workflow |
| --- | --- |
| `apps/cli/walk.py` | `bsfm walk VIDEO NEW_WALK --loops` for the full adaptive route. Use `--strict` to forbid omissions. |
| `apps/cli/spatial.py` | `bsfm spatial` with the same project actions. See [projects](phase-6n1.md) and [long walks](phase-6n4.md). |
| `tools/insta360.py`, `tools/long_insv.py` | `bsfm x5 inspect`, then `bsfm x5 prepare`. Choose `--every`, `--step` or `--indices` explicitly. Use `--limit 8` for a short sample. Then run `bsfm rig`, `bsfm spatial init` or `studio`. |
| `tools/masking/prepare.py` | `bsfm mask-all RIG FRAMES NEW_DIR --mode x5 --padding 14`. The default mode is accurate. |
| `tools/split_rig.py` | `bsfm split-rig RIG NEW_DIR --gap FIRST LAST`, with optional `--range FIRST LAST` and `--stride N`. See [gap repair](workflows.md#repair-a-gap-in-a-walk). |
| `tools/walk_infill.py` | `bsfm infill PREPARED REJECTED.json NEW_SELECTION.json`. |
| `apps/studio/serve.py` | `studio PROJECT` or `studio RIG FRAMES NEW_PROJECT`. No localhost port, browser launch or server process. |
| `apps/studio/pack.py` | `bpack RUN [--masks DIR]`. A complete page replaces the earlier page atomically. |
| `apps/studio/match_map.py` | `bmap PROJECT [--revision N] [--max-gap N] -o NEW.json --html NEW.html`. Omit `-o` for stdout. |

A single rig solve and the legacy Studio repair flow still fit at most 256 positions. A gap plus the two overlaps must fit in 64. `walk` and versioned projects solve longer captures in sections. Split ranges and repair endpoints start at one. A retry selection uses zero-based display indices in the original recording, so keep it with the original preparation and rejection diagnostics.

### Plan a local insertion

`walk` schedules its own retries. For a manual replay, retain the rejected JSON from `bsfm spatial solve PROJECT --all-sections`. Use a prepared selection with matching lens clocks. A targeted pass first inserts exposures at weak intervals. For a subsequent failure, supply one `--after` per failed retry in order. Each must identify the same source and exact selection from the preceding step. A stale rejection cannot choose the next exposures. Omit `--targeted` to use all proposed subdivisions of failed sections.

~~~sh
bin/bsfm infill runs/prepared runs/rejected.json runs/next.json --targeted
bin/bsfm x5 prepare "$VIDEO" runs/added --indices runs/next.json \
  --reuse runs/prepared --decoder videotoolbox --mask-mode x5 --mask-padding 14
~~~

Match the first preparation's decoder, dimensions and mask settings. Verify the new result before accepting it. Keep shared PNGs immutable and edit project masks through the project interface. With reuse, Blood verifies linked pixels against their recorded digests before inference or handoff and checks file stamps before publication. Matching files no longer need a second full digest pass. During an overlapping video solve the importer signals ready sections as soon as each complete batch is checked. Remasking processes Vision inputs in batches of up to 16 pairs, with at most four workers and a lower cap at larger resolutions. It retains calibration, frame identities and the source-clock sidecar, writes a separate set of masks and publishes the rig manifest last.

## Verification

The [benchmark harness](../benchmarks/README.md) uses its own read-only project and archive readers. The native CLI creates the test projects. The scored tracks, camera comparisons, timestamps and external-model checks can be evaluated separately. The room fixture renders known poses and excludes them from solver inputs. Python and its scientific packages are development dependencies for these checks, fixture generation and separate comparisons. The optional Vulkan plugin builder also uses Python at build time.

~~~sh
blood test
blood check
blood lint
python3 -m unittest discover -s benchmarks
python3 benchmarks/check_fusion.py --binary bin/bsfm
~~~

Run the [five-photo control](../README.md#reproduce-the-five-photo-run) and [headless Studio replay](phase-6n5.md) in new directories. For timing, count every attempt from reading the original through publishing the accepted solution. Compare all registered and omitted positions, exact lens identities, masks, track membership, strict coverage and reprojection. The [6N.4 protocol](phase-6n4.md) explains the earlier coordinate differences. Agreement with a reference reconstruction measures repeatability. Physical accuracy needs a separate control.

### Replay the reference

For development, use the Python environment from the [benchmark guide](../benchmarks/README.md) with NumPy, SciPy and Pillow. Use a private, closed copy of a solved project and a fresh output directory. The old and new packers both write `studio.html`, so give them separate copies of the same run. The example assumes a self-contained run with local preview images.

~~~sh
mkdir -p runs
out=$(mktemp -d runs/reference.XXXXXXXX)
python3 apps/studio/match_map.py "$PROJECT" -o "$out/old.json" --html "$out/old.html"
bin/bmap "$PROJECT" -o "$out/new.json" --html "$out/new.html"
cmp "$out/old.json" "$out/new.json"
cmp "$out/old.html" "$out/new.html"
cp -R "$RUN" "$out/old"
cp -R "$RUN" "$out/new"
python3 apps/studio/pack.py "$out/old"
bin/bpack "$out/new"
~~~

Pass the same `--masks DIR` to both packers when applicable. Compare visible tracks, observation rows, photos, masks and exported vertices. The pages use different rendering code. The [earlier video replay](phase-6b13.md) records the historical driver settings. The shipped applications require none of the reference toolchain.

### Focused checks on Apple Silicon

- The public five-photo Fountain control registered every view and produced 13,425 points, 7,890 seen in at least three views. Median relative rotation error was 0.0464° and center RMSE was 0.0302% of the trajectory span. The synthetic X5 photo control at 2,976 and 5,952 pixels per lens stayed within 1.6 mm and 0.116° on the reported poses.
- With an empty executable search path, a scripted gap repair registered 24 of 24 views with 11,865 points. A false join published no solution. Twelve split manifests and eight infill selections agreed with the earlier tools. The CLI refused stale retries, a different source and insufficient overlap.
- A standalone copy of the benchmark directory plus `bin/bsfm` ran a 289-position rendered walk and 4,097-position fusion check. The comparison outputs and both match-map pages matched the earlier scripts byte for byte. Two changed-input cases failed as expected. The Spirula preparation check verified both lens clocks and linked six positions with their masks. It did not run a competitor solve or train splats.

### Complete X5 walks

These are single fresh runs on the same Apple Silicon Mac. The reference is the 6B.13 Python driver with a native solver. Repeat the [6N.4 command](phase-6n4.md) with step 8 on the house and 19 on the interior, eight workers, Metal matching, VideoToolbox decoding, X5 masks, automatic IMU, loops and up to eight retries. The wall timer includes input selection, decoding, masks, every rejected attempt, retries and final storage. Independent verification and scoring followed each timed run. Sampled peak is the largest sum of resident bytes across the process tree at roughly one-second intervals. Shared pages may count twice and short spikes can fall between samples. Retained size counts logical file bytes once per inode.

| Recording | 6B.13 wall | 6N.6 wall | 6B.13 peak | 6N.6 peak | 6B.13 retained | 6N.6 retained |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| House | 150.84 s | 102.38 s | 2,422 MiB | 1,918 MiB | 2.621 GB | 2.609 GB |
| Interior | 966.40 s | 826.18 s | 5,466 MiB | 4,016 MiB | 14.629 GB | 13.251 GB |

The house took 32.1% less wall time and the interior 14.5% less. During these runs only Blood SfM and FFmpeg were observed in the process tree. Preparation and section solving overlap. Initial preparation took 41.79 s and 401.60 s respectively. The interior retry shared 11,020 original image and mask files (8.50 GB), added about 238 MB and spent 27.5 s on additional preparation. Allow space for intermediates and independent exports beyond the retained figures. These trials compare the two application versions. They cannot isolate compiler, language, scheduling or thermal effects.

| Recording | Registered | Omitted | Points | Seen at 3+ positions | Strict | Weakest local cut | 3+ residual p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| House | 513 | 0 | 182,518 | 169,066 | 109,828 | 966 | 0.179960° |
| Interior | 2,831 | 1 | 759,046 | 577,941 | 421,419 | 72 | 0.179182° |

Both preserved frame identities, clocks, decoded image and mask pixels, track membership and support. PNG encodings differ. The interior selected 2,756 original positions and inserted 76. Both versions omitted the same unsupported position. No masked or unprojectable observations survived. Strict counts require three positions, 2–178° first-to-last parallax and every residual at most 0.15°. The independent house long-baseline check scored 70 of 85 pairs at a median 0.04815°.

**One check failed on each recording.** Exact measured feature coordinates differed on 397,538 of 1,534,503 house observations (maximum 3.433 × 10⁻⁹ px) and 1,596,410 of 3,403,706 interior observations (maximum 2.726 × 10⁻⁶ px). Eleven interior differences exceeded 10⁻⁶ px. The discrepancies already occurred in 6N.4. No track assignment changed. The other 81 house and 149 interior checks passed. The data support agreement at these tolerances without establishing greater pose accuracy than another solver.

### Repair, reuse and inspection

On the house project a one-lens mask edit removed all 56 affected observations. The edited solve reused three of four sections, 455 of 456 feature entries and 2,768 of 2,954 match entries. It took 40.91 s against 85.79 s for a forced fresh solve of the same prepared data. Both registered all 513 positions, retained 182,537 landmarks and agreed exactly on observations, coordinates, poses and the solution fingerprint. The earlier revision remained intact. These times exclude initial video preparation.

Three alternating runs per build reused the same 2,052 private PNGs across 513 positions. Median wall time for preparation with full reuse fell from 2.04 s in 6N.5 to 1.37 s. Peak RSS ranged from 18.2 to 20.4 MiB across the six runs. All manifest bytes agreed. Corrupting either an input image or a mask stopped publication. Separately, remasking six positions reproduced all twelve masks pixel for pixel.

After warm-up, five scripted Studio launches per scene gave interactive and full-load times of 194 and 430 ms on the house and 236 and 895 ms on the interior. The 95th percentile motion step took 14.83 and 17.63 ms respectively over 112 steps per scene. These are scripted measurements. They do not measure physical gesture latency. A two-lens mask edit survived save, solve and reopening with the earlier reader. Three operations with pending edits were refused.

The match map produced byte-identical JSON and HTML on six project copies through 2,831 positions. An offline test with reordered fields exercised 24 views, 10,811 points, 71,583 observations, all 31 filter cases, original photos, two masks and a byte-identical 8,303-point strict PLY. The actual inline script and WebAssembly ran with a simulated DOM and canvas. A live browser was not tested.

One older joined run without stored floor axes exposed a difference in the two deterministic plane samplers. Both found 1,336 supporting points. The derived display frames differed by 0.2501° and 0.547 scene units in origin (0.124% of camera height). World-coordinate PLY files matched byte for byte. Aligned exports matched when given the same axes. Use world coordinates for comparisons across tools.

### Distribution

Release builds used `--release --opt 3 --lto full`. Sizes below exclude system libraries, FFmpeg and optional external plugins and models. The 130,905-byte WebAssembly module has no imports and is included in the packer size. The solver and editor have no viewer build dependency.

| Program | Bytes | SHA-256 prefix |
| --- | ---: | --- |
| `bsfm` | 5,579,905 | `0cc5caf0` |
| `studio` | 3,251,603 | `36e7d020` |
| `bmap` | 2,815,617 | `5b178bcc` |
| `bpack` | 1,259,250 | `b9cb495a` |

The solver grew by 99,101 bytes over 6N.4. Rebuilding after integrating the separate report readers gave an identical solver digest. The earlier 4,144 MiB peak split between two solver processes (2,669 and 1,475 MiB). We retained the one-producer overlap during detector recovery. A later memory experiment should measure that overlap against a serial producer on the same data.
