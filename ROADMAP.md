# BloodSpatial roadmap

The native tools can reconstruct and inspect a walk, repair a weak section and
train a splat. The next work should improve one measurable result at a time.
Start with [the architecture](ARCHITECTURE.md) and [current baselines](BENCHMARKS.md).
Each issue includes a test case and a way to tell whether the change helped.

## Next experiments

| Priority | Question | Keep fixed |
| --- | --- | --- |
| 1 · [Video tracking](https://github.com/Skeegan123/bloodspatial/issues/2) | Where can we save time during the first pass? | Selection policy, source clocks and coverage |
| 2 · [Global alignment](https://github.com/Skeegan123/bloodspatial/issues/3) | Can we build and fit the track graph faster? | Pair measurements and section solutions |
| 3 · [Keyframe selection](https://github.com/Skeegan123/bloodspatial/issues/4) | Can we extract fewer images and still finish in one attempt? | Registration, local support and pose checks |
| 4 · [Memory](https://github.com/Skeegan123/bloodspatial/issues/5) | Which live buffers drive the peak on longer walks? | Frame schedule, output quality and disk accounting |

The first two experiments isolate different parts of the same reconstruction.
Measure them separately before combining changes. Test on a second capture
before changing a default.

## Other independent projects

- [BloodSplat geometry](https://github.com/Skeegan123/bloodspatial/issues/6). Reduce floating surfaces and holes on views away from the training path.
- [Studio on macOS](https://github.com/Skeegan123/bloodspatial/issues/1). Reproduce the reported window-close and quit failure both idle and during a solve.
- [Local repair](https://github.com/Skeegan123/bloodspatial/issues/8). Repair one weak section, verify which work was reused and preserve the accepted revision on failure.

## What already works

- [Native workflows](docs/phase-6n6.md) cover source clocks, prepared images, sparse reconstruction, saved projects, repair, Studio and the offline viewer. Python tools remain independent references.
- [Visual SLAM](docs/slam.md) selects video keyframes and supplies verified measurements to the mapper. [Coverage selection](docs/slam-handoff.md) remains opt-in.
- [BloodSplat](docs/bloodsplat.md) trains on CPU, Metal or an optional Vulkan plugin. Growth, measured ranges, surface constraints and clearance have separate controls and known limits.
- [Windows x64](docs/workflows.md#windows-x86-64) supports calibrated photos and prepared rigs in `bsfm.exe`.
  [PR #13](https://github.com/Skeegan123/bloodspatial/pull/13) closed [issue #7](https://github.com/Skeegan123/bloodspatial/issues/7) for CPU reconstruction.
  Optional Vulkan plugins support [descriptor matching](apps/cli/native/README.md#vulkan)
  and [BloodSplat training and replay](docs/bloodsplat.md#vulkan-on-windows-and-linux).
  [Standalone Studio](apps/studio/README.md) runs on macOS, Linux with GTK 3 and Windows x64. The Windows CLI workflow excludes video preparation.

Longer-term directions include better interchange with other renderers,
multi-visit alignment, and merging ground and drone captures.

The [early reconstruction studies](docs/implementation.md) and
[later milestones](docs/milestones.md) record earlier goals and results.
Check the revision before comparing numbers.
