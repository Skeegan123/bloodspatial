# 6N.5 · Native Studio on macOS

[Build and open Studio](../apps/studio/README.md#native-app-on-macos-and-linux) with the same Blood 0.0.19 toolchain as the CLI. The app opens a prepared rig or project directly, renders the saved reconstruction, edits masks and starts the native solver. It runs without a server, Python, Node or a Swift application. Keep the [earlier browser workflow](../apps/studio/README.md#python-and-browser-reference) available on separate copies for comparison.

## What changed

- [Inspection](../packages/inspection/src/reader.blood) reads indexed project blocks and legacy reports. A preview samples up to 24 blocks. The full read validates the data before enabling track selection, filters and PLY export. A late read failure cannot promote the preview to an accepted result.
- [Viewport](../packages/viewport/src/raster.blood) projects the cloud in Blood on the CPU. The depth and identity buffers support occlusion and point picking. During motion it samples up to 135,000 points, then redraws the full selection after 125 ms of inactivity. Export always uses the full filter. Orbit subtracts horizontal drag from yaw and adds downward drag to pitch at 0.005 radians per logical pixel. Zoom keeps the point on the target plane beneath the cursor fixed.
- [Sessions](../packages/session/src/project.blood) distinguish the mask input, displayed solution and running job. Both lenses of a frame save in one revision. A cancelled or failed run leaves the earlier solution available. Studio starts a separate trusted sibling `bsfm` and requests progress with `BSFM_STUDIO_PROGRESS=1`. The solver and its numerical packages have no dependency on Studio. The [mask command](../apps/cli/src/mask_all.blood) copies prepared PNGs to a new job directory and publishes the new rig after masking.
- [Studio](../apps/studio/src/main.blood) owns layout, controls, event handling, photo overlays and the render loop. The [macOS adapter](../apps/studio/native/desktop.m) supplies the window, native events, bitmap, text, system dialogs and PNG snapshots. On the pinned UI package (`2d107f13`), the Mac shell forwards right clicks to AppKit and lacks the middle drag, click count and magnification events needed for these interactions. The native adapter keeps them outside the portable code. It uses macOS system fonts.

Versioned projects support long walks and solve again from edited masks. Gap repair and automatic masking are legacy session operations. Legacy solves still accept 2–256 positions. Use a versioned walk for longer inputs. Local SAM masking depends on the external Spirula installation, models and FFmpeg. Video preparation stays in the CLI. The separate match map, standalone HTML and single-camera photo pack remain reference workflows.

## Replay without opening a window

Build the two executables as in the [guide](../apps/studio/README.md#native-app-on-macos-and-linux). Use a new output directory for each replay. The memory host uses the app's draw and command paths. It writes `preview.png`, `studio.png`, any named snapshots and `report.json`. Scripts can write actual revisions and launch jobs. Use disposable copies and protect screenshots like the source photos.

~~~sh
bin/studio runs/scene --smoke runs/inspect --size 1440x900
~~~

The following check uses the independent [doorway generator](../tools/evaluate/doorway.py), which needs Python, NumPy, Pillow and SciPy. Start in a fresh directory under `runs`. The script repairs frames 9–16, masks a point on frame 4, repairs again and compares the results.

~~~sh
mkdir -p runs
python3 tools/evaluate/doorway.py runs/door
cat >runs/repair.json <<'JSON'
[
  {"op":"start","value":"repair","first":9,"last":16,"overlap":5,"threads":2,"backend":"cpu"},
  {"op":"wait"},{"op":"expect","value":"done"},{"op":"solution","id":1},
  {"op":"select","id":3},{"op":"brush","x":50,"y":50},{"op":"save"},
  {"op":"start","value":"repair","first":9,"last":16,"overlap":5,"threads":2,"backend":"cpu"},
  {"op":"wait"},{"op":"expect","value":"done"},{"op":"solution","id":3},
  {"op":"compare","id":1},{"op":"panel","value":"review"},{"op":"snapshot","name":"compared"},
  {"op":"solution","id":1},{"op":"panel","value":"log"},{"op":"snapshot","name":"history"}
]
JSON
bin/studio runs/door/full.json runs/door runs/legacy --smoke runs/repaired --script runs/repair.json
bin/studio runs/legacy --size 800x540 --smoke runs/reopened
~~~

Both results should register 24 positions. Job 3 should reuse the saved right section and compute the left. To test an ambiguous connection, use `repeated.json` instead of `full.json` with new project and output directories. Use only the first start and wait, then expect `failed`. No joined cloud should be published.

The [script commands](../apps/studio/src/actions.blood) use zero-based frame, lens, point and cut indices. Project revisions and job numbers use their stored IDs. Repair endpoints are one-based and inclusive.

| Operation | Fields |
| --- | --- |
| `orbit`, `pan`, `scroll`, `pinch` | `dx`, `dy` for movement. Positive scroll `dy` zooms out and positive pinch `dy` zooms in. |
| `select`, `lens`, `pick`, `cut`, `input`, `solution`, `compare`, `revision` | `id` |
| `filter` | `value` of `all`, `3`, `strict`, `cut` or `prior` |
| `brush`, `restore` | Lens pixels `x`, `y`, `radius` and optional drag endpoint `x2`, `y2`. Use `undo`, `discard` or `save` to finish editing. |
| `start` | `value` of `reconstruct`, `repair` or `automask`. Optional `threads`, `backend`, `detector`, `window`, `first`, `last`, `overlap`, `reuse`, `mode`, `padding` as applicable. |
| `wait`, `cancel`, `expect` | Finish the job, then check `expect` with `value` of `done`, `partial`, `cancelled` or `failed`. |
| `snapshot`, `export` | Unique base `name` without extension. Use `aligned: true` for floor-aligned PLY. |

## What was verified

The acceptance criteria were the same camera and observation identities, strict membership, support counts and colors as the reference, preservation of prior revisions, and rejection of an unrelated doorway. The comparison measures reader and UI fidelity. It makes no claim of improved reconstruction accuracy.

| Saved project | Registered | Omitted before final solve | Points | 3+ views | Strict | Observations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| House | 513/513 | 0 | 182,518 | 169,066 | 109,828 | 1,534,503 |
| Interior | 2,831/2,831 | 1 | 759,046 | 577,941 | 421,419 | 3,403,706 |

The last column counts stored observations. The interior's omitted exposure is visible in the overview and Quality. Its registration fraction uses the retained positions. A prior import at revision zero also reopened with 256 positions and 130,024 points.

Independent checks on eight project copies matched all 3+ cut counts and 32 point probes. The interior strict export included 421,419 points. Coordinates in the export checks, including floor alignment, agreed within 7.28 × 10⁻¹² world units with exact RGB. Synthetic events exercised both axes of orbit and pan, wheel, pinch, thumbnail and lens selection, mask undo, last-row clipping and the unsaved quit guard at 800×540 and 1440×900. Separate nonactivating AppKit checks covered event translation. Physical trackpad feel remains unmeasured.

The final release passed the doorway replay in both readers. The independent reader checked every pixel of two 500×500 lens masks in one revision. Cancellation followed by a fresh solve gave 24/24, and the CLI verified the project. The unrelated doorway failed and a separate partial reconstruction reported 2/7. Checks also covered corrupt data, read access during a write lock, refusal of locked edits and reopening an interrupted legacy job. Apple Vision failed in a restricted sandbox and succeeded on the same synthetic project with native access. SAM and Vulkan were not independently rerun in this phase.

## Loading and motion

Medians of five fresh release processes on the same Mac with warm files. Studio used a 1440×900 memory surface at 1×. The Python reference measured the server loader alone, before HTTP transport, browser rendering and browser memory. These are different boundaries. No solver ran during the timing comparisons.

| Project | Native first draw | Native full data | Native peak RSS | Python preview data | Python full data | Server peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| House | 170 ms | 404 ms | 147.19 MiB | 385 ms | 525 ms | 133.06 MiB |
| Interior | 214 ms | 818 ms | 266.16 MiB | 334 ms | 1,345 ms | 245.67 MiB |

The report clock starts before opening the session and probing devices. `metadata_ms` covers opening metadata, `preview_ms` includes reading preview points and `interactive_ms` includes the first scene drawn with the selected photo. `full_ms` counts through full data verification, excluding preview PNG encoding and the final redraw. `peak_bytes` uses the app process high-water mark including the bitmap, thumbnails and snapshot work. Child process memory is separate.

Across 112 scripted moves, median and p95 draw times were 12.74 and 13.12 ms for the house, 15.96 and 17.19 ms for the interior. These measure sampled navigation without display presentation or physical input latency.

The timing binaries had SHA-256 prefixes `72b45e81` (Studio) and `0b17d77e` (CLI). The final verified builds were `cc098156` (3,251,619 bytes) and `d374cc26` (5,513,825 bytes). Later changes included two-lens revision handling, legacy streaming, event normalization, thumbnails, overlays and reporting. The table describes the earlier builds. Recheck the distributed binaries in 6N.6.

## Next boundary

6N.6 should exercise the full application without Python installed, including preparation, failed attempts, storage, peak memory and distribution size. Preserve an independent reference before removing old production paths. For other platforms, reuse the inspection, viewport and session packages and provide a window, text, bitmap and input adapter. Verify the same event signs, selections, colors and exports on each host. Linux and Windows desktop hosts and a complete browser application remain unverified.
