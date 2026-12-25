# Sparse camera refinement in Blood

Phase 6N.3 provides two CPU libraries and a separate comparison command. Both global refinements start from measured rig poses and calibrated observations. They run in Blood without Python, SciPy, a native solver dependency or a GPU. The application still uses the [6B.13 workflow](phase-6b13.md) for long walks. Section scheduling, track selection, joining the section graph, retries and repair belong to 6N.4.

## Numerical contracts

- [Geometry](../packages/geometry/src/blocks.blood) acts on column vectors. A pose maps world to rig by `R X + t`. The internal center is `-Rᵀ t` and the rig-to-world rotation is `Rᵀ`. The first pose stays fixed. Rotational increments multiply on the left, in radians. Reports give degrees.
- [Observations](../packages/adjust/src/types.blood) are unit directions and physical optical centers in rig axes. Back-project calibrated pixel centers for the correct lens before calling these functions. Share one pose across both lenses. Keep the baseline fixed. The probe takes rays, so there is no implicit pixel-center shift or second inversion of the camera model.
- [Section alignment](../packages/adjust/src/similarity.blood) maps the right section into the left. Relative camera orientations constrain roll even for collinear centers. A robust fit needs a measurable baseline, distinct centers and consistent rotations, including the worst overlap. Call it on short overlaps only. Its initial median uses pairwise distances within the overlap. After refinement, `seed_similarity` updates the initial guess for triangulation.
- [Section motion](../packages/adjust/src/metric.blood) uses complete interior force triplets. It estimates metres per scene unit and a local vertical only when acceleration varies enough. `metric_gauge` and its residual support a shared log scale and vertical across observed sections. The walk caller owns the minimum section coverage test.

## Global adjustment

The [visual-inertial fit](../packages/adjust/src/sensor.blood) starts with consecutive three-view samples. It estimates scale and gravity, accounts for rotation around the IMU lever arm and can incorporate multiple independent return constraints. Each return estimates its own scale on each visit and measures the relative displacement. Returning to a room does not imply that the camera returns to the same spot. Every seventh original sample, if usable, is held out of the global fit.

The [visual fit](../packages/adjust/src/graph.blood) optimizes inverse depth and bearing relative to a moving anchor. Points reaching infinity retain their conditioned bearing correction. The first fit interpolates similarity increments between knots. A warm fit supplies both the last accepted poses and the original measured motion. It recovers per-step gains at the initial poses before fitting. Every seventh supported landmark in each population is withheld with all its observations.

Both paths anchor the first pose, eliminate each landmark independently, damp the reduced system and try successively shorter steps. Each checks its own held-out errors, motion limits and consistency before publishing the result. On failure the caller gets the original poses and a report with `accepted=false`. Fields beyond the failed check retain defaults. A warm pass can reject even when the training objective decreased.

[Normal assembly](../packages/adjust/src/normal.blood) accumulates seven-coordinate camera blocks and drops its index before factorization. [Sparse Cholesky](../packages/sparse/src/solve.blood) orders each six-coordinate pose separately from its gain, leaving the four shared inertial variables until last. Adjacent columns with the same trailing pattern share a packed row list. Storage depends on input edges and factor fill. A highly connected graph can still be expensive.

The solver expects symmetric positive definite systems. It checks the original system after each solve, requiring `||A x − b||₂ ≤ 1e-8 max(||b||₂, 1e-12)`. If needed it refines the solution and retries with diagonal equilibration. The report's `pivot_fallbacks` counts solves using either recovery. The reference can fall back to a general pivoted solve. Blood rejects unsafe or nonpositive pivots and retains the prior solution if recovery fails.

## Reproduce

Use Blood 0.0.19 from the repository root. The normal test suite includes constructed camera motion, derivative checks, a deliberately contradictory holdout and all 1,024 undirected five-row patterns with a fixed strictly dominant diagonal and known solution. That enumeration checks permutation and fill for those inputs only.

~~~sh
blood test --release spatial.sparse spatial.adjust
blood test spatial.sparse spatial.adjust --guard
mkdir -p runs
blood build --release --opt 3 --lto full adjust_probe.main -o runs/adjust
printf '%s\n' '{"n":2,"offsets":[0,1,3],"columns":[0,0,1],"values":[4,1,3],"rhs":[6,7]}' > runs/step.json
runs/adjust runs/step.json
~~~

Expect `x` close to `[1,2]`. The sparse input uses the sorted, zero-based lower triangle including the diagonal. An unsafe system returns JSON null. Use `--rig` only when the reduced columns are the first gain, then six pose components and a gain per subsequent knot, then optionally three gravity components and scale.

The [comparison adapter](../tools/evaluate/adjust/src/probe.blood) also accepts one object with these fields.

| Field | Representation |
| --- | --- |
| `kind`, `poses` | `"graph"` or `"sensor"` and a list of poses. Each pose has a row-major, flat nine-number `r` and three-number `t`. |
| `slots`, `rays`, `origins` | Parallel arrays of zero-based pose indices, unit directions and lens origins. Each vector is a three-number array. |
| Graph | `ids` groups consecutive observations by dense zero-based landmark ID. `remote` has one boolean per landmark. Omit `measured` for the first fit. Supply the original pose list for a warm fit. |
| Sensor | Observations form consecutive groups of three, in increasing slot order within each group. `motion` holds `times` in seconds, 3×3 `rotations` by row, `lever` in metres, `keyframes` and one `key_forces` vector in m/s² for each interior key. Optional `returns` entries pair equally sized visits in `slots` and `views`. |

The output contains `poses`, `report` and monotonic `seconds` from numerical setup through acceptance. Decode and serialization are outside this timer. The solver never reads scores or ground truth.

## Reference checks

All 12 controlled decisions and six real decisions agreed with 6B.13. All seven rejections retained every input pose value. The maximum real center and rotation differences were 3.53 × 10⁻⁹ scene units and 1.51 × 10⁻⁹ degrees, within 10⁻⁵ and 10⁻⁴ respectively. On the separate 183-position synthetic return, RMS center error against known coordinates fell from 0.178 m to 0.0165 m. The real trajectories have no surveyed truth.

The sensor checks used the saved section geometry and sampled rays. Independent SVD triangulation confirmed the held-out p95 angles and rejected zero of 547 house validation tracks and one of 2,551 interior tracks. The visual checks replayed final stored observations starting from fixed sensor-adjusted poses. Each warm run started from the same fixed first-pass result in both implementations. These rows are separate experiments. The withheld tracks may have contributed to the earlier local reconstructions.

| Capture and solve | Fit rays | Held-out tracks | Held-out angle before → after |
| --- | ---: | ---: | ---: |
| House sensor | 9,897 | 547 | 0.158711° → 0.144312° |
| Interior sensor | 45,825 | 2,551 | 0.165560° → 0.157666° |
| House visual | 145,638 | 4,174 | 0.127976° → 0.084559° |
| Interior visual | 614,779 | 19,896 | 0.213084° → 0.092758° |
| House warm | 145,638 | 4,174 | 0.084559° → 0.084193° |
| Interior warm | 628,909 | 20,247 | 0.092123° → 0.091961° |

The visual angle is the median on withheld return landmarks. The sensor angle is the p95 over held-out triplets. The separate section check matched 21 overlap fits, 23 measurements and 23 reseeding transforms. The largest absolute difference across these fields and the normalized prior residuals was 2.13 × 10⁻¹¹.

## Diagnostic cost on Apple Silicon

These are single, sequential runs using identical serialized inputs. Each pair gives Python/SciPy first and Blood second. Wall time and peak process RSS include the test adapter, input and output. None of the runs includes video ingestion, local section solving, matching, selection or project I/O.

| Capture and solve | Numerical seconds | Process seconds | Peak RSS in MiB |
| --- | ---: | ---: | ---: |
| House sensor | 0.474 / 0.153 | 0.727 / 0.162 | 258.7 / 36.5 |
| Interior sensor | 1.362 / 0.517 | 1.692 / 0.537 | 652.8 / 116.0 |
| House visual | 3.448 / 1.297 | 3.941 / 1.342 | 773.4 / 134.7 |
| Interior visual | 12.072 / 4.455 | 13.429 / 4.631 | 1,898.9 / 401.9 |
| House warm | 2.330 / 1.304 | 2.812 / 1.348 | 817.5 / 224.2 |
| Interior warm | 10.238 / 7.685 | 11.586 / 7.866 | 2,683.2 / 892.6 |

The largest visual refit still spends most of its time on fill. Blood's sampling profiler attributed 69% of samples to the packed column updates. On the first interior refit step, 19,811 unknowns and 6.48 million lower entries took 2.283 s in Blood and 2.059 s in SciPy. The largest relative residual on the three interior first steps was 2.05 × 10⁻¹². The independent linear checks used averaged symmetric entries for tiny input asymmetries. The reference times used the original matrices.

The release comparison command was 515,283 bytes and the existing CLI was 3,943,905 bytes. The numerical functions need no disk scratch. The separate probe reads a complete JSON input into memory, up to about 101 MiB in these checks, and writes JSON to standard output. No private solver inputs ship with the repository.
