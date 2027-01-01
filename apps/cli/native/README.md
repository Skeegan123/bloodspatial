# Compute backends

Each `bsfm` solver command accepts `--backend auto|cpu|metal|vulkan`. The same
setting is available in [Studio](../../studio/README.md). The default
`auto` tries Metal, then a configured Vulkan plugin, then the CPU. A named
GPU must initialize and complete its requests successfully. Use `cpu` for
a reproducible reference or for small jobs where startup costs dominate.

Run `bin/bsfm --devices` to check this machine. It evaluates an actual
search on each GPU backend and emits JSON with `cpu`, `metal`, `vulkan`
and the `preferred` choice for automatic dispatch. Studio uses the same
check when opening a project.

Only descriptor search runs on the GPU. Blood performs image preparation,
feature extraction, guided search around seeds, filtering, verification,
tracking and the camera and point solves. Cached pairs and pairs without
enough features need no GPU work. The CPU path uses the same search extent,
second-neighbor ratio, mutual check and tie order as the GPU paths.

On Apple silicon with macOS 15 or newer, large walk graph searches with
`--backend metal` or `auto` can also use [track.metal](track.metal).
The shader proposes two indices per row using single-precision products.
[Blood](../../../packages/walk/src/track_device.blood) repeats uncertain
rankings, computes reciprocal scores and resolves all ties. Small workloads,
unsupported devices and unsuccessful proposals use the complete CPU search.
This optional step runs after the ordinary descriptor matcher.

## Build

From the workspace root, with the pinned Blood toolchain and a native compiler
installed, build the command-line application. This includes the CPU matcher.
On macOS the build also links Foundation and Metal and embeds the shader source.
It does not require a separately installed Metal shader compiler.

~~~sh
mkdir -p bin
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
BLOOD_THREADS=8 bin/bsfm rig runs/walk/rig.json runs/walk/frames runs/cpu \
  --window 5 --backend cpu
~~~

### Metal

The runtime probe requires Apple GPU family 7 or later, a 32-lane SIMD
group and support for the matrix operations in [nearest.metal](nearest.metal).
The pipeline is compiled once per process. Use a fresh output directory for
each run.

~~~sh
BLOOD_THREADS=8 bin/bsfm rig runs/walk/rig.json runs/walk/frames runs/metal \
  --window 5 --backend metal
~~~

### Vulkan

The optional plugin needs a C++17 compiler, Vulkan headers, the loader, a
working Vulkan 1.1 GPU driver, and `glslc` to compile the two compute shaders.
Run [the build helper](../../../tools/build_vulkan.py) in the SDK environment.
It accepts `--sdk` or separate `--include`, `--lib` and `--glslc` paths. The
SPIR-V is embedded in the plugin. Set `BSFM_VULKAN_LIBRARY` to the absolute
path of the library you built. The CLI never searches a capture directory
for native code.

~~~sh
python3 tools/build_vulkan.py
# On Linux use bsfm-vulkan.so. On macOS use a configured MoltenVK driver.
export BSFM_VULKAN_LIBRARY="$PWD/bin/bsfm-vulkan.dylib"
BLOOD_THREADS=8 bin/bsfm rig runs/walk/rig.json runs/walk/frames runs/vulkan \
  --window 5 --backend vulkan
~~~

The Vulkan preview matcher combines up to 16 lens searches into one queue
submission. Each search keeps its own result rows and tile storage. The
startup check tests unequal tiles and ties in both directions. With an older
plugin or a refused batch the dispatcher runs the individual Vulkan searches.

The Vulkan probe skips software CPU devices. Development checks used
MoltenVK on Apple silicon and an RTX 4080 on Windows. Native Linux GPU
execution remains unverified.

On [Windows x86-64](../../../docs/workflows.md#windows-x86-64), use the same
x64 developer shell with Python 3 and the Vulkan SDK. Check that `VULKAN_SDK`
points to the SDK root, then run the following from the repository root.

~~~powershell
python tools/build_vulkan.py
$env:BSFM_VULKAN_LIBRARY = (Resolve-Path bin\bsfm-vulkan.dll).Path
.\bin\bsfm.exe --devices
clang -O3 -Iapps/cli/native tools/evaluate/gpu.c apps/cli/native/dispatch.c -o bin/check-gpu.exe
.\bin\check-gpu.exe vulkan
.\bin\bsfm.exe datasets/fountain-p11.json datasets/local/images "runs\Fountain Vulkan" --backend vulkan
if ($LASTEXITCODE -ne 0) { throw "Vulkan reconstruction exited with $LASTEXITCODE" }
~~~

The last command uses the [five downloaded photos](../../../README.md#reproduce-the-five-photo-run).
Check the exit status even when the files exist. A driver call during Windows
DLL teardown could previously crash after export. Compare `views` and `points`
in both reports and check for ten GPU pairs and zero fallbacks.

## Correctness and timing

A matcher call takes two arrays of 128-byte descriptors and returns the best
index and two smallest squared distances for every descriptor on both sides.
Equal distances prefer the lower index, including across tile boundaries.
The second distance can equal the first. The maximum distance is
`128 × 255² = 8,323,200`. All individual bytes fit exactly in binary16 and
the sum of two squared norms stays below 2²⁴. Metal uses half inputs with
float accumulation. Vulkan accumulates squared differences in float. Both
reduce 32×32 tiles without allocating a full pairwise distance matrix.
Three independently locked slots retain reusable buffers and bound the
number of in-flight jobs.

During Metal and Vulkan preview tracking, up to four reference frames can
share one command buffer per mapping exposure. The searches use the same two kernels
and separate result rows for each lens and each orientation. This path
requires 2–640 descriptors per lens. Larger recovery sets and augmented
keys outside this range retain the ordinary search. The preview advances
serially, so only one slot retains the larger batch scratch buffers.

The runtime probe checks an uneven tile, ties and maximum distance on the
actual device. Invalid results or submission failures are retried on CPU in
automatic mode. Inspect `backend_requested`, `backend`, `backend_ms`,
`gpu_pairs`, `gpu_expanded` and `gpu_fallbacks` in `run.json`. Rigs also
report `gpu_revisit_pairs`. These count lens searches, so one frame pair
can contribute more than once. A run with zero GPU pairs may have reused
cached matches.

After changing a shader or driver, compare every returned index, best and
second distance with the independent [scalar check](../../../tools/evaluate/gpu.c).
It exercises uneven sizes, duplicate descriptors across tiles and the extreme
byte values. On Metal and Vulkan it also checks mixed-size batches and invalid requests.
A device that cannot initialize returns status 77.

~~~sh
src=apps/cli/native
cc -O3 -I"$src" tools/evaluate/gpu.c "$src/dispatch.c" "$src/metal.m" \
  -fobjc-arc -framework Metal -framework Foundation -o bin/check-gpu
bin/check-gpu metal
bin/check-gpu vulkan
~~~

On Linux omit the Metal source and framework flags, link with `-ldl`, and
run the Vulkan check with the configured plugin.

Use the [benchmark harness](../../../benchmarks/README.md) to compare
the same binary with fresh feature state. The wall timer includes startup,
transfers and export. Driver memory can fall outside process RSS. Remove
any backend you do not have.

~~~sh
python3 benchmarks/rig.py runs/walk/rig.json runs/walk/frames runs/backends \
  --binary bin/bsfm --backend cpu --backend metal --backend vulkan \
  --threads 8 --repeat 3 --protocol recommended
~~~

## X5 image preparation

The [X5 preparation command](../../../docs/phase-6n2.md) has separate controls. `vision.m` bridges a single unrotated PNG or RGBA image to Apple Vision and returns the raw foreground plane. It can also return RGB pixels so Blood can sample the overlapping fisheye views. Blood owns the sensor transforms, seam projection, prediction threshold, dilation, scheduling and PNG output. The non-Apple stub reports Vision unavailable. CPU decoding and unmasked preparation do not require Vision. [Native SAM 2.1](../../../tools/masking/README.md#native-sam-21) uses a separate optional ONNX Runtime adapter for the detector and prompt graphs. The shared Blood catalog, pixel transforms, prompt selection and output logic remain independent of that SDK. FFmpeg provides video decode and scaling, including optional VideoToolbox acceleration.
