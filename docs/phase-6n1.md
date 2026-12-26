# Native spatial projects

Build `bsfm.main` with the [pinned workspace](../README.md#reproduce-the-five-photo-run). Run `bin/bsfm spatial --help` to list the project commands. This CLI works on prepared rigs with one image per lens. It opens the same directories as Studio and the Python reference. Close Studio before issuing a command against its project.

## Start and inspect a scene

Choose a new directory and leave the source images in place. Paths recorded in the capture refer to the original prepared files. The project stores image digests and independent copies of masks. Use `--video original.insv` to recover or verify the original presentation timestamps. The initial version used `ffprobe`. [6N.2](phase-6n2.md) reads the presentation tables directly in Blood. A prepared rig with its `source-frames.json` sidecar can be imported without the video. A plain image rig without either uses still-image identities.

```sh
bin/bsfm spatial init runs/scene runs/prepared/rig.json runs/prepared/frames --cache-mib 512
bin/bsfm spatial solve runs/scene --backend cpu --threads 8 --window 5
bin/bsfm spatial history runs/scene
bin/bsfm spatial info runs/scene --frame 1
bin/bsfm spatial poses runs/scene
bin/bsfm spatial track runs/scene 0
bin/bsfm spatial export runs/scene runs/report.json
```

To import a saved schema 2 solution, add `--run DIR` to `init`. The importer checks the calibration, frame order and mask names against `DIR/run.json`. It records the report digest. A legacy report cannot prove which image pixels made the solution. Export writes a new schema 2 file outside the project. Add `--align-floor` for a Z-up copy of a scene with a reliable ground estimate. Stored camera poses, points and observations remain unchanged.

## Edit and revisit

The example below starts with revision 0 for import and revision 1 for the first solve. Frame numbers start at 1. Sensor indices and track indices start at 0. The rectangle uses working-resolution pixels in the selected lens. A mask changes detection eligibility, leaving the original image visible.

```sh
bin/bsfm spatial mask runs/scene --frame 1 --lens 0 --exclude 10 10 20 20
bin/bsfm spatial solve runs/scene
bin/bsfm spatial solve runs/scene --revision 2 --fresh
bin/bsfm spatial info runs/scene --revision 1
bin/bsfm spatial clear-cache runs/scene
bin/bsfm spatial verify runs/scene
```

Use `--png mask.png` in place of `--exclude` for an opaque grayscale or RGB PNG. The first edit on an unmasked frame gives each other lens a white mask. A no-op leaves history untouched. To add frames, use `bin/bsfm spatial insert runs/scene RIG IMAGES --revision N` with a strict superset in the same order. Inherited lens IDs, clocks, calibration, pixels and edits must still agree. A brush or insertion revision has no solution until you solve it.

A new revision points to both the state it extends and the preceding committed record. Every command takes the same exclusive directory lock as Studio. A writer syncs the immutable files and their directories before replacing the manifest. A rejected solve may leave reusable cache entries or unreachable objects. It cannot replace an accepted solution. `clear-cache` only removes regular digest-named cache entries. Set `--cache-mib 0` at initialization to disable reuse, or pass `--fresh` for one solve.

## Migration boundary

The CLI can inspect and verify projects larger than an individual rig solve. Version 1 and 2 archives keep separate measurement and geometry blocks. A point query reads one pair. Export streams them in order. Verification recomputes track support, ownership and summary data. `verify --offline` skips external media. Without `--revision`, verification visits the whole history.

The native solver accepts up to 256 prepared positions. It invokes the same Blood binary's `rig` entry with the requested thread count. Pass `--binary` only to select a trusted alternate build. There is no automatic fallback to Python. The migration schedules global numerical work for 6N.3, long-walk solve, insertion retries and repair for 6N.4, and Studio for 6N.5. Continue to use the [existing long-walk workflow](workflows.md#longer-x5-walks) for those solves during migration.

## Replay and checks

The benchmark invokes the native CLI, then uses the earlier Python reader independently. Supply the same prepared 256-position house rig, its existing CPU result and the original recording. Set `PREPARED` and `VIDEO` to their paths. Use a new output directory for each replay.

```sh
blood test
blood check
blood lint
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
python3 benchmarks/project_replay.py "$PREPARED" "$VIDEO" runs/replay --binary bin/bsfm
```

One sequential Apple Silicon replay used Blood 0.0.19, eight threads, CPU matching and a five-position window. The reference ran the Python project CLI and native solver from `a0a81fd`. Times include validation and storage for each command. The total includes three solves and excludes frame preparation and the separate reader comparison. It measures this editing sequence on one machine.

| Operation | Reference seconds | Native seconds |
| --- | ---: | ---: |
| Import prepared images, video clocks and report | 4.870 | 2.337 |
| First solve and cache population | 9.884 | 7.177 |
| Edit frame 129, lens 0 | 0.201 | 0.050 |
| Solve with cache reuse | 7.819 | 5.132 |
| Solve the same revision with a fresh cache bypass | 9.420 | 6.852 |
| Remove cache | 0.265 | 0.196 |
| Verify five revisions | 8.749 | 2.833 |
| **Total** | **41.208** | **24.577** |

The largest reported process peak was 666.6 MiB on the native path, about 1.5% higher in this sample. The measurement does not sum simultaneous memory across processes. The native binary grew from 2,485,329 to 3,594,163 bytes. These figures exclude the Python environment and external tools. Native project storage after eviction was 57,743,385 bytes, with a peak sampled scratch size of 102,529,884 bytes. Cache files peaked at 333,386,436 bytes. Compressed bytes and object names can differ between writers. The comparison checks decoded data.

- All 256 views registered. The imported and replayed 130,024 landmarks matched. Changing the mask reused 511 of 512 lens feature sets and 2,520 of 2,530 local lens matches. Both edited solves retained identical poses, 130,020 points and 517,587 observations. They rejected 77 tracks at projection and 99,817 on quality.
- A seven-revision doorway test covered insertion, branching and recovery, with 10,787 points after solving. A damaged cache entry recomputed only the missing link in a separate small test. Changed source bytes, a stale write, an existing output, a busy project, a failed solver and a truncated block all left accepted revisions intact.
- All 11 saved revisions across the 256-, 513- and 2,831-position projects verified offline. The two larger latest revisions also verified against images and video clocks. The 513-position Z-up export matched the reference on all poses, section transforms, 182,518 points and 1,534,503 observations. The 2,831-position solution retained 759,046 points.
- One early 6A revision had no saved ground frame. Re-estimation with Blood's deterministic sample sequence differed by 0.002445° and 0.000074 scene units with the same 3,187 supporters. Feeding the same triples to the independent fit reduced the rotation difference below 6e-14°. This affects a derived overlay. Stored coordinates remain unchanged.
- The public fountain run registered all five images, retained 13,425 points including 7,890 seen in three or more views, and reproduced the previous median and 95th-percentile reprojection errors of 0.08185 and 0.58947 pixels.
