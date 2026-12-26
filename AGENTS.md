# Working on BloodSpatial

Use one issue, one branch and one observable outcome per thread. Start from
public `main` in a clean checkout. Check the current branch, diff and relevant
code before editing. Leave other worktrees and unrelated edits alone.
Read [contributing](CONTRIBUTING.md) for the PR process. Find priorities in
[the roadmap](ROADMAP.md), package boundaries in [the architecture](ARCHITECTURE.md),
and acceptance criteria in [benchmarks](BENCHMARKS.md).
Past phase reports describe their own revisions.

## Ownership

- For coordinated work, agree on scope with the user, brief the lead and review the result with the user.
- The lead defines one observable outcome, a baseline, tolerances and a failure case. The lead owns shared interfaces, manifests, dependency locks, integration and the integration commit.
- Use up to three workers when tasks are independent. Give each the same base revision, exclusive paths and a verification command. Workers return changes and evidence to the lead without delegating further.
- Serialize writes to a shared Blood store and run expensive benchmarks one at a time. Use separate output directories.
- Keep durable projects in `$HOME/BloodSpatial/Projects`. For generated benchmarks, [check the budget and reserve a fresh directory](benchmarks/README.md#experiment-storage) in `$HOME/BloodSpatial/Experiments`. Review retained outputs after each run. Never automatically delete user data.

## Implementation

- Implement new production code in Blood. Keep numerical kernels reusable. Isolate OS and cross-vendor APIs and shaders behind small adapters. Document temporary runtime dependencies and which stage removes them.
- Keep the existing Python workflows available as independent references. Never dispatch to them from a native entry point. Keep comparison tools, fixtures and experiments outside the shipped application. The video, project, solver and Studio workflows must run without Python, NumPy, SciPy or Pillow.
- Check compatibility both ways on private copies. Read originals only. Exercise a changed input or interrupted operation before trusting a faster path. Preserve exposure IDs, timestamps, measurements, lineage and earlier accepted revisions.
- Match `blood --version` to [workspace.blood](workspace.blood). Use the pinned `blood guide`, `blood map --sig` and `blood show` for API questions. Keep toolchain changes separate.
- Encode invariants in types and contracts. Keep I/O and presentation outside numerical kernels. Reserve comments for public contracts, non-obvious math and external constraints.
- Reproduce bugs first. Keep a test only if it catches a plausible regression in results or behavior. Use `*_tests.blood` beside the code. State assumptions for finite proofs.
- Preserve originals, user edits and accepted solutions. Keep private media, caches, generated runs and local paths out of Git. Verify provenance and redistribution rights for fixtures.

## Verify and commit

1. For geometry, specify transform direction, units, pixel centers and scale. Check a known solution and a degenerate case. Keep scoring and reference poses independent. Count rejected views and tracks alongside errors.
2. For performance, set a quality floor before tuning. Match inputs, seeds, settings and builds. Compare backends against the CPU reference using the same binary. Include GPU setup and transfers. Recheck a known room and a public fixture. Measure disk use as well as time and peak memory.
3. For code changes, run focused checks, then [the same checks as CI](CONTRIBUTING.md#run-the-checks) including `blood test`, `blood check`, `blood lint` and a release CLI build. Build other affected entry points. Exercise the integrated workflow and its failure case.
4. Inspect the staged diff and commit the verified work on the working branch. Get an independent review of the final changes before merging. Return the commit ID, replay command, results, skipped checks and remaining risks to the coordinator. Pause at the agreed review boundary. Push or merge only when authorized.
