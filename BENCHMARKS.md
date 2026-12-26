# Reconstruction and training benchmarks

Use [the public example](README.md#reproduce-the-five-photo-run) for a quick
reproduction and [the harness](benchmarks/README.md) for a controlled comparison.
Timings below are measurements on a 48 GiB Apple M4 Pro with Blood 0.0.22.
They are specific to the listed inputs, builds and settings.

## Five photos anyone can run

The [EPFL fountain-P11 subset](datasets/README.md) uses views 0003–0007 at
1,536 × 1,024 working resolution. Each run decoded the original PNGs, detected
features, matched the views, solved and refined the cameras, and wrote the
outputs. The executable used eight CPU threads with no feature or pair cache.
The input files were already local. OS file caches were left alone.

| Measurement | Result |
| --- | ---: |
| Wall times in execution order | 333, 323, 324, 322, 326 ms |
| Median launch through exit | **324 ms** |
| Registered cameras | 5/5 |
| Landmarks / seen in at least three views | 13,425 / 7,890 |
| Median relative rotation error | 0.0464° |
| Camera center RMS error / scene span | 0.0302% |
| Largest peak resident size over five runs | 217.6 MiB |
| Output per run | 7.76 MiB |
| CLI executable | 7,364,785 bytes |

Every run returned the same camera count, point counts and pose scores.
The reference cameras are read only by the scorer. The photo timing excludes
the download, build, scoring, viewer and Gaussian training. The CLI extracted from a local
macOS archive had SHA-256 prefix `ab22c60079ff`. Builds can vary in size and hash.

After building the [CLI](README.md#build) and fetching the photos, install
NumPy for scoring. Choose a new output directory for each trial. On Linux
install GNU time and replace `/usr/bin/time -l` with `/usr/bin/time -v`.

```sh
out=$(mktemp -d)
BLOOD_THREADS=8 /usr/bin/time -l bin/bsfm datasets/fountain-p11.json \
  datasets/local/images "$out/fountain" --backend cpu
python3 tools/evaluate/score.py "$out/fountain/run.json"
```

The wall times above use a monotonic clock around process launch and exit.
Peak RSS is the macOS child-process high-water mark. Use the same binary for
CPU and accelerated backends. Include device startup, transfers and fallback.

## A full indoor walk

One private Insta360 X5 recording contains 39,791 paired exposures at
30000/1001 Hz. The [matched comparison](docs/slam-handoff.md) measures the
whole command from video to saved project, including selection, decoding,
rejected attempts and repair. These are single runs with Metal matching and
VideoToolbox decoding. Each position represents two lens images. The walk
was timed before a review fixed how recovered points affect tied choices
and how the solver verifies a route. The long recording has not been retimed
with those changes.

| Guided walk | End to end | After selection | Registered | Peak RSS | Peak output |
| --- | ---: | ---: | ---: | ---: | ---: |
| Earlier solve | 17m 47s | 631.1 s | 2,815/2,815 | 3.44 GiB | 13.79 GiB |
| Reuse, same selection | 12m 21s | 314.2 s | 2,815/2,815 | 3.54 GiB | 15.67 GiB |
| Reuse and coverage 0.8 | **11m 30s** | **263.8 s** | 2,811/2,811 | 4.00 GiB | 15.29 GiB |

With the original selection, reuse preserved the final camera poses and every
landmark chunk. Coverage selection added **70 positions before mapping** and
needed no repair pass. The previous run added 74 during repair. Together, reuse and coverage reduced the earlier wall time by 35.3%, with
0.4% fewer points and higher memory and disk use. Coverage saved an
additional 50.9 seconds (6.9%) over reuse alone. The comparison uses sampled process-tree RSS. Shared pages can count
twice and short peaks can fall between samples.

The coverage run had 767,321 landmarks and 581,953 tracks seen at least three
times. On 96 common poses withheld from alignment, center RMS was 0.1618%
of span and median orientation difference was 0.1903°. These describe
agreement with a separate reconstruction. They do not establish absolute
accuracy. Parts of the route got worse. See [the per-region analysis](docs/slam-handoff.md#independent-comparison-on-the-interior)
and use a second walk before generalizing.

### What to measure next

- Tracking took 395.6 s **within** 425.9 s of selection. Preparation overlaps it.
- The global track graph took 68.5 s **within** 121.1 s of return-visit work.
- Timing the local camera solver alone misses both of those costs.

For this recording, preserve registration with zero omissions and at least
99.5% of each baseline landmark count. Require at least 60 local tracks over
the weakest cut and a p95 angular residual at most 0.17844°. Compare on at
least 90 common held-out poses and allow at most 0.01 percentage point more
center RMS or 0.01° more median orientation error. Recompute both models on
the same split. These [criteria](docs/slam-handoff.md) apply to this walk. Choose tolerances
for other scenes before running them.

## Regression checks

- **Pull requests.** [Run the checks](CONTRIBUTING.md#run-the-checks) against
  a generated 24-position room. Require all positions, center RMS below 2 cm,
  p95 rotation error below 0.5°, and median error below 5 cm for landmarks
  seen at least three times. Invalid clocks, failed joins and altered inputs
  must remain detectable. Shared runners do not enforce wall-time targets.
- **Geometry or speed.** Set tolerances before changing code. Compare identical
  inputs, seeds, builds and settings, with a clean output directory per trial.
  Report failed attempts and excluded views alongside successful runs. Include
  disk high water, memory, binary size and any output differences. See
  [comparison budgets](benchmarks/README.md#check-a-change-against-a-budget).
- **BloodSplat.** Freeze the input poses and holdout first. Report cap, active
  splats, steps, training time, peak memory and model bytes. Check translated
  views, holes and depth as well as held-out color. In [one generated room](docs/bloodsplat.md#surface-training-in-the-generated-room),
  six translated views scored 18.56 dB with geometry and 19.46 dB with surface
  training. [Fountain exposed a CPU/Metal difference](docs/bloodsplat.md#cpu-and-metal-on-fountain)
  beyond the 0.25 dB tolerance. Keep that limitation visible when comparing
  training settings.

For larger experiments, [reserve disk space](benchmarks/README.md#experiment-storage)
outside the checkout. Share commands, measurements and public fixtures.
Keep original recordings, projects, logs with local paths and photo exports private.
