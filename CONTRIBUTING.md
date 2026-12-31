# Contributing to BloodSpatial

Start from [public main](https://github.com/Skeegan123/bloodspatial). Choose one
[issue](https://github.com/Skeegan123/bloodspatial/issues) or propose a small reproducible
change. A useful goal specifies a visible result, an input, how to measure it and
one case that must still fail safely.

## Start clean

Use a new branch for each change. If you work in parallel, use separate worktrees.
Fork the public repository if you lack write access.

```sh
git fetch origin main
git switch -c fix/short-description origin/main
git status --short --branch
```

Never push a branch descended from a private clone. Start from public history
and transfer only the reviewed file changes. Check **every commit** for local paths,
credentials, raw research, captures and build output before pushing. Run `sh tools/ci/check-public-files.sh origin/main` to
check the index and intervening commits for common private paths. A later
deletion leaves data in the earlier commit. A feature mask does not remove
photographs from a project or HTML export.

## Run the checks

Follow the [build instructions](docs/workflows.md#build) for x86-64 Linux or Apple
silicon macOS. Install Python 3.13 for the independent tests.
On Linux, install GNU time for memory measurements and GTK 3 development
files for the offscreen Studio tests. On Ubuntu, run
`sudo apt-get install time libgtk-3-dev pkg-config`. Run these commands from the repository root.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python3 -m pip install --only-binary=:all: -r tools/ci/requirements.txt
sh tools/ci/verify.sh --unit
```

[CI](.github/workflows/checks.yml) checks public paths and local Markdown
links on pull requests and pushes to `main`. Markdown-only changes skip builds.
For an ordinary Blood-only PR, Ubuntu checks the lock, checks and lints the
workspace and runs tests reaching the changed files with `--all-reaching`.
An empty selection runs the full Blood suite. Blood 0.0.26 can also refuse
to compute test reach through standalone programs in the pinned Smear
archive. If those are the only refusals, the same full suite runs. Other
compiler refusals and test failures still fail the check.
To replay a focused check
without installing the Python scoring packages, give it paths from the root.

```sh
sh tools/ci/verify.sh --focused packages/splat/src/project.blood
```

When iterating locally, put `--reuse` before `--focused` or `--unit` to keep
Blood's store in `.blood/verify` in this checkout. For example, repeat this
command after editing a test.

```sh
sh tools/ci/verify.sh --reuse --focused packages/splat/src/sampling_tests.blood
```

Every invocation checks the current sources and lockfile. Blood can reuse
verdicts for unchanged inputs. Look for `cached` and `executed` in the test
summary. Only one invocation can use the store at a time. If another run
owns the lock or an interruption left it behind, omit `--reuse` for an
isolated run. Use the isolated command for final verification and after
changes to native dependencies or compiler settings. CI always starts fresh.

Code pushes to `main`, changes to either CLI entry point, source deletions,
renames and changes outside the [focused scope](tools/ci/check-scope.sh)
run `--unit` on Ubuntu. Automatic runs divide the work across seven isolated
jobs. Four split the complete Blood test list by source path. `cli-tests`
covers the main CLI, `solver-tests` covers SfM, adjustment, vision and walk,
`package-tests` covers the other packages, and `app-tests` covers everything
else, including Studio.
Two build `bsfm` and `bsplat` with `--dev` and probe each with
`--devices` without a plugin. The last runs lint and the independent Python
tests. Every job checks the workspace and lockfile. Replay one job with
`sh tools/ci/verify.sh --unit package-tests`, substituting any of the seven
task names, including `bsfm`, `bsplat` and `lint-python`. Omit the task
name to run all unit checks with release builds of both CLIs, as in a
manual Linux unit run.

Changes to Studio, native adapters, project storage, platform bindings, package
manifests, the lockfile or CI also run three [Windows](docs/workflows.md#windows-x86-64)
jobs in parallel with Linux. One runs the storage tests and then runs the
tracking tests in release mode. The other two each build one CLI (`bsfm` or
`bsplat`) and probe it with `--devices` without requiring a GPU. Windows uses
`--dev` for automatic probes and `--release` for manual runs, which can also
reconstruct a room.
The existing required check named `macOS arm64` runs on Ubuntu and reports
the combined result of the selected jobs.

Use **Checks → Run workflow** for the hosted Apple silicon build. This
also runs the Windows checks and builds Studio on Windows and Linux.
The Apple job builds both CLIs and Studio, probes devices, tests AppKit
input and checks all three shader policies when the offline Metal compiler
is available. Run `sh tools/macos/test-input.sh` in a logged-in Mac session
to check title-bar clicks, canvas input and movement keys. Release shortcut
modifiers during the tests. Test affected adapters locally before merging. The optional
[Vulkan trainer](docs/bloodsplat.md#vulkan-on-windows-and-linux) needs a
separate build and a hardware check.

### Optional reconstruction checks

In **Checks → Run workflow**, select **Run generated room and video reconstructions**
to include the Linux integration suite and Windows room test. Automatic checks
on all platforms skip reconstruction. The separate [macOS alpha workflow](docs/releases.md)
runs only on manual dispatch.

For the full local suite on Linux or macOS, install FFmpeg with libx264 and
run `sh tools/ci/verify.sh`. It builds a release binary in a temporary directory
and generates a room and video without downloading a dataset. On Windows, run
`python benchmarks/ci_windows.py bin/bsfm.exe` with the Python dependencies above
to check room geometry in a path with spaces, rejection of invalid calibration
and project lock contention.

For manual checks, run `blood check apps packages tools` and
`blood --frozen lint apps packages tools`. These roots cover every workspace
member. Without paths Blood 0.0.26 also checks unused standalone programs
and fuzzers in the pinned Smear packages, which cannot provide host services
as external dependencies. Builds still check the transitive calls they use.

Run focused tests while iterating. Build and exercise any other entry point you
change using the [build instructions](docs/workflows.md#build-the-other-tools). For geometry
or performance changes, use the [benchmark guide](benchmarks/README.md).
Include failed attempts and rejected views. Check the same inputs before and
after, record the settings, and report both quality and cost. Run full captures
locally only when they answer the question in the issue.

## Review and merge

1. Describe the outcome and failure case. Link the issue and provide a replay
   command, results, and anything you could not check.
2. Ask an independent person or agent to review the actual diff against the
   base revision. Give them the acceptance criteria. Ask for specific regressions,
   missing tests and risks to saved data. Summarize what they found and how
   you addressed it on the PR. Recheck any changed behavior after review.
3. A maintainer resolves discussions, checks the final revision and merges the
   PR once the required checks pass. An agent review is evidence for the
   maintainer. It grants no merge access.

Small documentation fixes can describe their verification in one sentence.
See [AGENTS.md](AGENTS.md) for the implementation and data handling rules.

## Releases

Maintainers can [rehearse a macOS build and prepare an alpha draft](docs/releases.md).
Publishing requires a separate decision after the packaged tools have been tested.
