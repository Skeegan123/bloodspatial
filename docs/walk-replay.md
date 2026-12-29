# Replay and compare a dual-fisheye walk

Use [the pinned release CLI](../README.md#build) and a read-only original
X5 recording. Keep durable projects under `$HOME/BloodSpatial/Projects`. For timing
experiments, [reserve fresh space](../benchmarks/README.md#experiment-storage)
and set `study` to that directory. Set `video` to the original file. Both
output directories must be new. Leave the original in place for verification.

## Compare preview correction

Run these commands sequentially with the same executable, FFmpeg and CPU
settings. Both runs search for returns during mapping. The second also
checks returns during tracking. This option is experimental.

~~~sh
export BLOOD_THREADS=8 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
ffmpeg -version
replay_walk() {
    output=$1
    shift
    bin/bsfm walk "$video" "$output" --step 19 --threads 8 --backend cpu \
        --decoder cpu --mask none --imu auto --loops --retries 8 \
        --slam --keyframes --track-step 4 "$@" || return 1
    bin/bsfm spatial verify "$output/project" || return 1
    bin/bsfm spatial poses "$output/project" > "$output/poses.json"
}
replay_walk "$study/control"
replay_walk "$study/preview" --revisits
~~~

Measure the walk through exit and time project verification separately.
Include failed attempts, peak memory across the process tree and peak and
retained disk usage. Record sampling intervals and count hard links once.
For an end-to-end regression check, change just the executable and use
fresh outputs. To compare backends, change just `--backend` with the same
binary and include device setup, transfers and fallbacks.

## Match evidence first

These optional summaries use `jq`. Keep the complete reports.

~~~sh
for output in "$study/control" "$study/preview"; do
    jq '{status, error, binary_sha256, source_frames, grid, initial,
         selected: (.selected | length), omitted, selection_fallback,
         registered, route_exposures, tracks3, p95_deg, min_cut,
         min_crossing3, cut_support, attempts: [.attempts[] |
         {positions, added, omitted, error, section_work, loop_work}]}' \
        "$output/measurements.json"
done
jq '{available, captured, probes, probe_limited, witness_limited,
     exhausted, corrected_poses, unsupported, spans: [.spans[]? |
     {range, verdict: (.verdict | {status, accepted, passage_count,
         reserved, supported_reserved, max_displacement_m})}]}' \
    "$study/preview/revisits.json"
~~~

* Compare the initial `keyframes.json` selection and the final
  `measurements.json` display numbers separately. The initial images
  are in `prepared/`. When attempt `N` adds exposures, it prepares the
  expanded selection for the next solve in `attempt-N/prepared/`,
  counting from zero. For an accepted run use the last such preparation
  in attempt order, or the initial one if no exposures were added.
  Filter out any later omissions. Check both lenses in that directory's
  `source-frames.json` under `clocks` and `png-manifest.json` under
  `sha256`. Compare calibration,
  mask settings, `recipe.decode` and the FFmpeg version too. If PNG
  hashes differ, compare the decoded RGB bytes. A difference there
  changes the input to matching even with identical presentation times.
* Compare camera poses at common exposure identities. Count missing
  cameras, repeated observations and omissions separately. Each display
  has one rig pose. Use lens-local pixels, with the first pixel centered
  at (0.5, 0.5), and the calibration of the actual stream observing it.
  Compute camera centers from world-to-rig transforms as `-Rᵀt`.
  [Check the units](slam.md#interpret-solved-distances) before quoting
  distances. Report raw metric errors separately from a similarity fit.
* Distinguish a proposal, visual verification and application. For
  preview correction inspect the withheld evidence and verdict in each
  span. A loss can leave one span uncorrected. The mapper checks proposed
  starts again. Inspect [which exposures contributed](slam.md#check-which-camera-positions-were-reused)
  and compare the weakest cut, three-view support and angular errors.
  The section and loop worker counts describe computational work,
  including unsuccessful trials. Inspect the saved model for applied
  closures.

## Distinguish a join from a full correction

A section can register its cameras and join a neighbor using shared
observations. That establishes a local connection. A prefix or a suffix
cannot test evidence outside its time range. For a capture-wide claim,
run the complete input and inspect the saved revision.

~~~sh
bin/bsfm spatial export "$study/preview/project" "$study/preview-export.json"
jq '.walk | {count, section_positions, section_slots, backbone,
    loops: (.loops | {attempted, verified, corroborated,
        applied_to_poses, submitted_to_fusion, fused_visits}),
    track_graph: (.track_graph | {attempted, accepted, reason,
        refinement: (.refinement | {accepted, reason})}),
    discarded_returns}' "$study/preview-export.json"
~~~

`section_slots` counts repeated work in overlapping sections.
`section_positions` counts distinct positions those sections covered.
`loops.applied_to_poses` counts corrections used in pose adjustment.
`loops.attempts[].fused` identifies retained visits when available.
Check the graph and its refinement separately. Each can abstain.
Keep missing diagnostics as unknown. Compare the full saved poses with
independent evidence after the last accepted change.

## Check repair and reuse

Read `attempts` in order. Compare `added`, `omitted`, the individual
`solves` and the `fresh`, `reused`, `failed` and `failed_label` entries
under `section_work` and `loop_work`. In `keyframes.json` inspect each
section's `initialization` and `relative` checks, including the failed
step and scale where available. An older record can omit these fields.

For a warm control use a third new output. This command reuses the
initial preparation. Each retry reuses the preceding preparation from
the warm run itself, so newly added exposures can require decoding again.

~~~sh
replay_walk "$study/warm" --reuse "$study/control/prepared"
~~~

Compare the clocks, image hashes and accepted poses against the cold control. Inspect
`single_decode` and `decode_fallback` before attributing a timing change
to the solver. On a private copy, change one input or interrupt a run,
then verify the previous accepted revision and compare recovery with a
fresh reconstruction. Keep the original recording and prepared PNGs
immutable.

Use the [known room](../benchmarks/README.md#check-equivalent-tracking-work)
and [longer generated walk](../benchmarks/README.md#measure-a-full-walk)
for independent geometry checks. Include an open route with similar
rooms and a route with multiple genuine returns. Measure each region
against held observations. An endpoint distance alone cannot establish
closure. When comparing [raw camera tracks](../benchmarks/README.md#compare-raw-camera-tracks),
keep the rigid and scale-fitted results separate.
