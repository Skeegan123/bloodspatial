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
silicon macOS. Install Python 3.13 and FFmpeg with libx264 for the independent
tests. On Linux, install GNU time (`sudo apt-get install time` on Ubuntu) for
memory measurements. Run these commands from the repository root.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python3 -m pip install --only-binary=:all: -r tools/ci/requirements.txt
sh tools/ci/verify.sh
```

[CI](.github/workflows/checks.yml) checks public paths and local Markdown
links on pull requests and merges to `main`. For a Markdown-only PR, run
`python3 tools/ci/check_docs.py`. All other PRs and every merge to `main`
run the full verification command above on Ubuntu. It builds in a temporary folder,
leaves `bin/bsfm` untouched and uses Python for independent measurements.
The tests generate a room and a video locally. No private capture, EPFL
download or GPU is required.

After Linux verification, changes beyond Markdown also build the
[Windows x86-64 CLI](docs/workflows.md#windows-x86-64) and run
`python benchmarks/ci_windows.py bin/bsfm.exe` with the same Python dependencies.
This checks a generated room in a path with spaces and rejection of invalid
calibration. The full harness uses Unix file locks. The Windows smoke test
does not cover Studio or project storage.

Outside Markdown-only PRs, changes to Studio, native adapters, platform-specific
Blood bindings, package manifests, the lockfile or CI also build
`bsfm`, `bsplat` and `studio` on Apple silicon and run `bsfm --devices`.
Dispatch the workflow manually to run all three
jobs on any branch. The device probe does not require an available GPU.
The required `macOS arm64` check also reports Linux failures from an Ubuntu
runner so a skipped Apple build cannot hide a failed verification.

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
