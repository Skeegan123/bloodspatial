# BloodSpatial [![Checks](https://github.com/Skeegan123/bloodspatial/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/Skeegan123/bloodspatial/actions/workflows/checks.yml)

> [!WARNING]
> **BloodSpatial is still in very early development.** I’m actively working on issues that can cause distorted or inaccurate reconstructions. Please double-check results before relying on them.

Reconstruct a 3D scene from photos or an unstitched 360° video. Inspect camera paths, repair gaps and train Gaussian splats locally. The [Blood](https://github.com/anomalyco/blood) reconstruction CLI is about 7 MiB on Apple silicon.

<a href="docs/media/studio.mp4">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/studio-still.jpg">
    <img alt="BloodSpatial Studio shows a sparse point cloud, successive training checkpoints and a walk through a glass-walled interior." src="docs/media/studio.webp" width="768">
  </picture>
</a>

[Watch the 12-second Studio demo](docs/media/studio.mp4) · Windows · 2 million Gaussians. The demo cuts between training checkpoints. Playback speed is independent of rendering time.

| Reconstruction on an Apple M4 Pro | Wall time | Result |
| --- | ---: | --- |
| [5 photos from EPFL Fountain](#reproduce-the-five-photo-run) · CPU | **0.324 s** | 5/5 cameras · 13,425 points |
| [22-minute Insta360 X5 walk](docs/slam-handoff.md) · Metal | **11m 30s** | 2,811/2,811 selected positions · 767,321 points |

The photo time is the median of five runs. The walk is an earlier single run from video to saved project, with no repair pass. Both timings exclude splat training. [See accuracy, memory and settings →](BENCHMARKS.md)

## Build

On Windows x86-64, follow the [PowerShell setup and five-photo example](docs/workflows.md#windows-x86-64).

Use [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26) with the Xcode Command Line Tools on Apple silicon or [Clang, LLD and OpenBLAS on x86-64 Linux](docs/workflows.md#build). Run from the repository root.

```sh
blood pkg fetch
mkdir -p bin runs
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
```

## Reproduce the five-photo run

The downloader uses Python 3 and curl to fetch about 70 MB. Choose a fresh output folder.

```sh
python3 datasets/fetch.py
BLOOD_THREADS=8 bin/bsfm datasets/fountain-p11.json datasets/local/images runs/fountain --backend cpu
```

Open `runs/fountain/cloud.ply` in a point cloud viewer or [explore it in your browser](docs/workflows.md#explore-the-result).

[Process an X5 walk](docs/workflows.md#longer-x5-walks) · [Use Studio](apps/studio/README.md) · [Repair a gap](docs/workflows.md#repair-a-gap-in-a-walk) · [Train a splat](docs/bloodsplat.md)

Experimental · [All workflows](docs/workflows.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Project history](docs/milestones.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
