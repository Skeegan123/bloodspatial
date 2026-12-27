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
On Linux, install GNU time (`sudo apt-get install time` on Ubuntu) for
memory measurements. Run these commands from the repository root.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python3 -m pip install --only-binary=:all: -r tools/ci/requirements.txt
sh tools/ci/verify.sh --unit
```

[CI](.github/workflows/checks.yml) checks public paths and local Markdown
links on pull requests and pushes to `main`. Markdown-only changes skip builds.
Other changes run the command above on Ubuntu. It checks the lock, runs Blood
checks, tests and lint, builds development versions of `bsfm` and `bsplat`,
probes `bsplat --devices` without a plugin and runs Python unit tests.

Changes to Studio, native adapters, project storage, platform bindings, package manifests,
the lockfile or CI also build both CLIs on
[Windows](docs/workflows.md#windows-x86-64) and Apple silicon, plus Studio
on Apple silicon, in parallel with Linux. Both platforms run `bsfm --devices`
and `bsplat --devices` without requiring a GPU. Windows also runs the
storage tests. When the offline Metal compiler is available the Apple
job checks all three shader policies. The optional
[Vulkan trainer](docs/bloodsplat.md#vulkan-on-windows-and-linux) needs a
separate build and a hardware check. The existing
required check named `macOS arm64` reports the combined result of the selected jobs.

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
