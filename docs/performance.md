# Performance and Studio checkpoint

For current end-to-end measurements see the [native application report](phase-6n6.md). This earlier comparison covers reconstruction from prepared images.

The Phase 5 follow-up build registered all 256 sampled camera poses from
one private Insta360 X5 house walk. At eight CPU workers the median solve
fell from **26.51 s to 6.20 s** since [Phase 5](phase-5.md). Peak process
memory fell from 1,069 to 650 MiB. The executable grew from 1.99 to
2.13 MiB. Metal helped most during local matching. Most of the change
came from the CPU solver.

- [Exact replay commands](../benchmarks/replay.md) and [benchmark options](../benchmarks/README.md)
- [Open a Studio project](../apps/studio/README.md) and [inspect X5 masks](../tools/masking/README.md)

## Reconstruction on the same frames and masks

These are medians of three runs per solver on a 14-core Apple M4 Pro,
using both 1024-pixel lenses, the original masks and a five-frame
same-lens window without loop closure. A strict track spans three or more
distinct capture times with 2–178° of parallax and all bearing errors at
or below 0.15°. Each solver registered all frames.

| Solver | Seconds | Peak RSS | 3+ tracks | Strict tracks |
| --- | ---: | ---: | ---: | ---: |
| Blood CPU | 5.81 | 610 MiB | 87,321 | 61,972 |
| Blood Metal | 5.63 | 619 MiB | 87,321 | 61,972 |
| Spirula GPU | 27.71 | 715 MiB | 60,302 | 42,530 |
| COLMAP CPU, fixed rig | 129.51 | 2,626 MiB | 60,210 | 38,400 |
| COLMAP CPU, refined rig | 178.77 | 2,629 MiB | 60,209 | 38,477 |

The clock starts with prepared images. It includes process startup,
device work and sparse export. RSS omits separate GPU allocations.
Camera models, calibration refinement and feature pipelines differ.
Changing the search window or enabling loop closure can change the amount of matching substantially.

## Which result to use

- **Keep return visits enabled on walks.** On the same 85 distant lens
  pairs the p90 angular disagreement fell from 0.809° to 0.076°.
- **Use five-view points to check depth.** On two rendered routes,
  Blood placed 18,424 and 17,320 three-view points within 1 cm of a
  known surface. Requiring five views cut the number over 10 cm away
  from 473 and 600 to 46 and 59. Use the PLY button to export a subset.
  Neither scene establishes physical accuracy on real footage.
- **Inspect the seam masks.** The X5 mode excluded all 247 sampled
  person pixels, up from 210, at a cost of one more excluded static
  sample. Photos still show people. With VideoToolbox decoding, X5 masks
  and Metal, one full run from the original INSV took 38.55 s.
- **Compare repairs with a full run.** Restoring frames 175–182 recovered
  the gap but left higher angular disagreement on checks that spanned it.
  Studio can overlay both camera paths and isolate the tracks connecting
  the two sides of a cut.

## Open questions

The house walk informed tuning. An independent capture with surveyed
distances and another camera would provide a stronger test. Absolute scale,
original X5 stills, native Linux and Windows GPU performance, and reliable
bridges across repeated interiors remain open. Vulkan was tested through
MoltenVK on the Mac. The next optimization should retain a CPU reference,
a shared pose archive and a clear budget for accuracy and coverage.

## Implementation notes

The recorded builds used Blood 0.0.19. For current builds use the
[workspace version](../README.md#build). Leave the optional [Vulkan plugin](../apps/cli/native/README.md)
out of the process for a CPU or Metal run. Choose a specific backend to measure
it. Automatic selection prefers Metal on supported Macs.

~~~sh
mkdir -p bin
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
bin/bsfm --devices
BLOOD_THREADS=8 bin/bsfm rig runs/walk/rig.json runs/walk/frames runs/check-cpu \
  --window 5 --backend cpu
~~~

The GPU computes bidirectional nearest neighbors on byte descriptors. The
program checks the device on startup. CPU and GPU share matching policy,
geometric verification and reconstruction. The backend and accelerated search
counts in the run report distinguish device work from a cache hit.

The CPU path overlaps decoding, image preparation and feature extraction in
bounded batches. The guided search uses a smaller initial set of descriptors.
The camera solver forms one triangle of the reduced system in parallel and
factors the active bands. Local plane estimates from nearby multi-view landmarks
help align patches viewed at different angles. The original orientation is used
where there is too little support. No class of surface has priority.

### Confidence in a depth estimate

For a rig, sample a 17 × 17 pixel cutout. A 9 × 9 interpolated patch can
move up to three pixels, so the 7 × 7 area of possible centers must be
unmasked. The alignment must converge with a two-dimensional gradient
and normalized correlation of at least 0.75. The lower contrast limit
also admits weak texture. These tolerances apply only when carrying a
precision estimate into the solve. The unweighted photo path retains
the two-pixel limit, stronger gradient and 0.85 correlation check.

Use the residual brightness variance times the trace of the inverse
gradient matrix as a proxy for translation variance. Add half a gray
level RMS for quantization and 0.1 px RMS for imperfect photometry.
Store the relative inverse variance in one byte, capped at 255. A raw
corner gets 1/64 of the maximum weight. Both pose fitting and point
refitting use the weights, including short tracks with only one aligned
pair. The weights express relative trust. They are not calibrated error
bars.

Refined rig output needs two observations supported by image alignment
in addition to the geometric checks. `patch_rejected_tracks` counts
otherwise acceptable tracks removed by this extra requirement. This is
a subset of `quality_rejected_tracks`. Read these as local solve counts
during a repair. Old saved sections keep their original measurements.
The raw diagnostic path is unchanged.

### Repair and failure cases

[Phase 5](phase-5.md) snapshots can still supply the fixed ends of a gap.
After merging, count the supported tracks seen at three or more times across
every cut in the gap. In addition to the minimum of 20, reject a join if the
crossing support loses over three quarters of **both** the count and directional
variance relative to **both** neighbors. A single repeated print can supply
many consistent local matches without tying the rest of a scene together.

For a set of unit bearings, directional variance is one minus the squared
length of their mean. Measure each crossing landmark once from the midpoint
of the adjacent rig centers. Measure each neighboring view from its own center.
The rule is scale and rotation invariant. It is a conservative ambiguity check.
A genuine view through a small opening can still need extra frames, and a
repeated scene spanning a broad angle can fool the check.

See the [doorway replay](phase-6n5.md#replay-without-opening-a-window),
[masking evaluation](../tools/masking/README.md) and
[rig comparison protocol](../benchmarks/README.md). Use original masks for a
solver comparison. Change them in a separate run to measure their effects.
