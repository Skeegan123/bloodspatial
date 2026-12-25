# Reproduce the Blood SfM performance measurements

Use the same CPU count for all solvers. Supply your own calibrated capture
and external binaries as described in the [benchmark guide](README.md). Compare with the
[recorded results](../docs/performance.md).
Use a fresh destination on each replay. The private recording, masks and
evaluation archive are excluded from the repository.

~~~sh
export BLOOD_THREADS=8
mkdir -p bin runs
blood pkg fetch
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
blood bench -k spatial.vision.bench --hw --samples 11

# Prepare the original mask comparison on a Mac. Skip for an existing prepared rig.
bin/bsfm x5 prepare "$VIDEO" runs/walk --decoder cpu \
  --every 16 --limit 256 --size 1024 --mask-people

# Build the reference from the images, independent of the solve.
python3 benchmarks/prepare_pairs.py runs/walk/rig.json runs/walk/frames runs/pairs \
  --colmap "$COLMAP" --threads 8
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/local \
  --archive runs/pairs/bearings.npz --window 5 --threads 8 --timeout 1800 \
  --engines blood colmap spirula --binary bin/bsfm --backend cpu --backend metal \
  --colmap "$COLMAP" --spirula "$SPIRULA" --protocol matched --colmap-rig both \
  --warmup 0 --repeat 3 --label '9c9c254 Blood 0.0.19 --release --opt 3 --lto full'
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/usual \
  --archive runs/pairs/bearings.npz --window 5 --threads 8 --timeout 1800 \
  --engines blood colmap spirula --binary bin/bsfm --backend cpu --backend metal \
  --colmap "$COLMAP" --spirula "$SPIRULA" --protocol recommended --colmap-rig refine \
  --warmup 0 --repeat 3 --label '9c9c254 Blood 0.0.19 --release --opt 3 --lto full'
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/video-loops \
  --archive runs/pairs/bearings.npz --window 5 --threads 8 --timeout 1800 \
  --engines blood spirula --binary bin/bsfm --backend cpu --backend metal \
  --spirula "$SPIRULA" --protocol recommended --spirula-pairs sequential \
  --warmup 0 --repeat 3 --label '9c9c254 Blood 0.0.19 --release --opt 3 --lto full'
python3 benchmarks/report.py --out runs/review.html \
  --suite 'Local pairs' runs/local/summary.json --suite 'Recommended' runs/usual/summary.json \
  --suite 'Video loops' runs/video-loops/summary.json
~~~

For the CPU comparison, save the Phase 5 binary built with the same flags
as `bin/phase5`. The older command uses CPU unconditionally. The harness
sends the CPU selection flag only to the new executable.

~~~sh
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/before-after \
  --legacy-cpu bin/phase5 --binary bin/bsfm --backend cpu \
  --protocol recommended --warmup 0 --repeat 3 \
  --archive runs/pairs/bearings.npz --window 5 --threads 8 \
  --label 'Earlier CPU 5b69289, current CPU 9c9c254, Blood 0.0.19 --release --opt 3 --lto full'
python3 benchmarks/compare.py runs/before-after/summary.json blood-legacy blood-cpu \
  --max wall_seconds=0.95x --max rss_mib=1x --min strict=1x --max long_p90_deg=1.05x --max masked=0
~~~

For the device check, [build the Vulkan plugin and select the driver](../apps/cli/native/README.md#vulkan).
Keep the same executable for the automatic choice and the three explicit paths.

~~~sh
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/devices \
  --binary bin/bsfm --protocol recommended --warmup 1 --repeat 3 \
  --archive runs/pairs/bearings.npz --window 5 --threads 8 \
  --backend cpu --backend metal --backend vulkan --backend auto
python3 benchmarks/compare.py runs/devices/summary.json blood-cpu blood-metal \
  --max match_ms=0.9x --max wall_seconds=1x --min strict=1x --max masked=0
blood build --release --opt 3 --lto full --symbols bsfm.main -o bin/bsfm-symbols
blood profile --sample --lines --bin bin/bsfm-symbols --limit 80 \
  --runs 1 --warmup 0 --folded runs/walk.folded -- --profile rig \
  runs/walk/rig.json runs/walk/frames runs/profile --backend cpu --window 5
~~~

The second `--profile` lets the CLI allocate a distinct destination for
every replay the sampler launches. Without it a later process will hit
the existing output guard. Check that the profile actually contains
samples and that the runs agree. Keep profiler overhead out of the wall
time comparison.

## Check geometry with known cameras

Generate the reference outside the solver input directory. For each
route, use a fresh directory and the same renderer variant for the
images and reference. Each solver receives only the calibration and
images. Use these results to check accuracy. The single timing sample
per solver on each route is a smoke test.

~~~sh
for variant in loop oblique
do
  python3 benchmarks/room.py --variant "$variant" --generate "runs/$variant"
  python3 benchmarks/room.py --variant "$variant" --truth "runs/$variant-truth.npz"
  python3 benchmarks/rig.py "runs/$variant/rig.json" "runs/$variant" "runs/$variant-check" \
    --truth "runs/$variant-truth.npz" --window 5 --threads 8 --timeout 1800 \
    --engines blood colmap spirula --binary bin/bsfm --backend cpu --backend metal \
    --colmap "$COLMAP" --spirula "$SPIRULA" --protocol matched --colmap-rig both \
    --warmup 0 --repeat 1 --label 'Known room 9c9c254 Blood 0.0.19 --release --opt 3 --lto full'
done
~~~

## Change only the masks

On a supported Mac, keep the original archive fixed when changing masks.
It checks the image bytes and calibration. The changed masks can change
which pair checks remain outside the reconstruction.

~~~sh
bin/bsfm mask-all runs/walk/rig.json runs/walk/frames runs/x5 --mode x5 --padding 14
python3 benchmarks/rig.py runs/x5/rig.json runs/x5/frames runs/x5-check \
  --archive runs/pairs/bearings.npz --window 5 --threads 8 --timeout 1800 \
  --binary bin/bsfm --backend auto --protocol recommended --warmup 0 --repeat 3
~~~

The X5 rolling-shutter behavior, factory lens offsets, and survey accuracy
of a real walk still need external validation. The next useful capture
would be a longer route with a measured distance, an intentional return
to a recognizable area, a tight doorway and a separate section that never
appears in tuning. Check worst-case depth and failed registrations along
with speed on that route before changing the defaults.

## Restore a skipped frame

Keep the densely sampled manifest and its images, including the reserve
frames you may want to reinsert. In this example the initial selection
keeps odd-numbered positions. Source frame 180 falls between positions
90 and 91 of that selection. The repaired manifest has 129 entries and
the extra image pair occupies slot 91. Choose the source position from
your own loss of tracking. All frame numbers here start at one.

~~~sh
work=runs/extra-frame
images=runs/x5/frames
bin/bsfm split-rig runs/x5/rig.json "$work" --stride 2 --gap 180 180
for side in left right
do
  bin/bsfm rig "$work/$side.json" "$images" "$work/$side" \
    --window 5 --cache "$work/cache" --backend cpu
done
bin/bsfm repair "$work/full.json" "$images" "$work/repaired" \
  --left "$work/left" --right "$work/right" --overlap 5 --window 5 \
  --cache "$work/cache" --backend cpu
bin/bsfm rig "$work/full.json" "$images" "$work/fresh" --window 5 --backend cpu
python3 tools/evaluate/repair.py "$work/repaired/run.json" "$work/fresh/run.json" \
  --left "$work/left/run.json" --right "$work/right/run.json"
~~~

`broken.json` represents the original sparse selection. Compare it to
`full.json` with the same flags and separate output directories. If
you already have valid runs that cover both sides exactly, reuse them
instead of recomputing the two sections.
