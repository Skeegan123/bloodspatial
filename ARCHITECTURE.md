# How BloodSpatial fits together

The [workspace](workspace.blood) builds several applications from shared
Blood packages. Start with the command that produces the result you want
to change. Keep numerical work in packages and file handling in the application
or storage boundary. The [workflow guide](docs/workflows.md) gives complete commands.

## Follow a capture

1. **Read the inputs.** [X5](packages/x5/src) reads container data, calibration,
   exposure clocks and motion samples. The [CLI](apps/cli/src) coordinates
   Smear or FFmpeg decoding, masks and synchronized lens images. Still-photo input
   starts directly with calibrated images. One rig position can have several
   lenses. Preserve the source timestamp and exposure ID when inserting frames.
2. **Select views.** Optional [SLAM](docs/slam.md) follows a video-rate preview.
   The [walk package](packages/walk/src) tracks features and motion. The
   [coverage pass](apps/cli/src/temporal_coverage.blood) can add positions
   before mapping. Estimates carry evidence and can be rejected. The solver
   can accept some starting positions on a short route. The tested long walk
   uses rotation guidance and re-estimates translations.
3. **Solve locally.** [Vision](packages/vision/src) extracts features and finds
   candidate matches. [SfM](packages/sfm/src) verifies geometry, forms tracks,
   registers cameras and refines the solution. [Geometry](packages/geometry/src)
   and [camera](packages/camera/src) define rays, transforms and lens models.
   [Native matching adapters](apps/cli/native/README.md) expose optional GPU work.
4. **Assemble the walk.** The [section controller](apps/cli/src/walk_sections.blood)
   solves overlapping sections, checks their joins and retries weak connections.
   The [track graph](apps/cli/src/track_graph.blood), [adjustment](packages/adjust/src)
   and [sparse solvers](packages/sparse/src) relate sections and verified returns.
   [Fusion](apps/cli/src/walk_fusion.blood) produces the saved map. The limit
   of 256 positions applies to individual solves. Long walks span many sections.
5. **Keep a revision.** [Storage](packages/storage/src) owns project records,
   validation, saved measurements and solution blocks. [Session](packages/session/src)
   coordinates project work for Studio. A rejected candidate must leave the
   accepted revision accessible.

The exported transform maps world to camera or rig with `R X + t`. Rotations
are row-major and the center is `−Rᵀt`. Camera axes point right, down and
forward. Record image scale, pixel-center convention and units for each input.
Visual reconstruction can have arbitrary scale. Check [distance interpretation](docs/slam.md#interpret-solved-distances)
before treating a measurement as metric.

## Choose the right output

| Need | Where to start |
| --- | --- |
| Calibrated photo reconstruction | [bsfm](apps/cli/src/main.blood) writes a run containing `run.json`, `cloud.ply` and previews. |
| Reopen, edit or repair | A [versioned project](docs/project-storage.md) contains `project.json` and revisions. [Studio](apps/studio/README.md) opens it and uses the adjacent `bsfm` for solves. |
| Trace a feature or compare connections | [Inspection](packages/inspection/src) and [viewport](packages/viewport/src) supply shared viewing logic. [bmap](docs/match-comparison.md) reports track evidence. |
| Share an offline view | [bpack](apps/pack/README.md) embeds the [WebAssembly viewer](apps/viewer/README.md) and photographs in HTML. Masks affect feature detection. The original images can still be visible. |
| Train a Gaussian scene | [bsplat](apps/splat/src) reads a solved rig project and prepared photographs. [Splat](packages/splat/src) implements the CPU reference. [Metal](apps/splat/native) and an optional [Vulkan plugin](apps/splat/native/vulkan) accelerate training and replay. The resulting Gaussian PLY differs from an SfM point cloud. |

[BloodSplat and Studio share a checked binary PLY reader](packages/splatfile/src).
Studio renders it in the solved coordinate frame using the CPU renderer.

A still-photo run alone cannot serve as a solved rig project for the trainer.
A referenced project may still depend on external images. Localize and
verify a copy before moving it. Keep the source video for later extraction.

## Boundaries worth protecting

- The [pinned compiler and packages](package.lock) build the native entry points.
  Python, Swift and web [reference tools](docs/phase-6n6.md#replay-the-reference)
  stay independent. The production executables never dispatch to these references.
- CPU is the numerical reference. Report device setup, transfers and fallback.
  Studio uses AppKit on macOS, GTK 3 on Linux and Win32 on Windows. GPU features, video
  decoding and the command-line CPU solver have different platform requirements.
- Preserve identities, timestamps, masks and provenance across retries. A frame
  number in a solver array is local to that solve. Verify reused inputs before
  accepting cached work. Never manufacture IMU data when a stream is absent.
- The [benchmark harness](benchmarks/README.md) owns synthetic scenes, external
  comparisons and independent scoring. Keep reference poses out of the solver.

Start a change with [the current priorities](ROADMAP.md), [measured baselines](BENCHMARKS.md)
and [contribution checks](CONTRIBUTING.md). [Earlier design notes](docs/plan.md)
describe proposals and may use older package names.
