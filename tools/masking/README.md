# X5 person masks

Use the two original unrotated lens PNGs per rig frame. Regenerate masks
without extracting the video again or changing an accepted run.

~~~sh
bin/bsfm mask-all runs/walk/rig.json runs/walk/frames runs/remasked \
  --mode x5 --padding 14
bin/bsfm rig runs/remasked/rig.json runs/remasked/frames runs/remasked/result --window 5
~~~

The first command accepts at least two separate lens pairs at 256–3840 pixels per
side and requires a new output directory. It copies the exact image bytes,
replaces every mask reference in the new manifest, writes 8-bit grayscale
PNGs in `frames/masks/`, preserves a matching `source-frames.json` when present
and publishes `rig.json` last. Original and manually
edited masks remain in the source run. Vision regenerates masks from scratch. `masking.json` records mode, requested radius, worker
count and masking time, including helper setup and verification but excluding
the input copies. A directory without `rig.json` is incomplete. Above 256 positions, use
`bsfm spatial init` and `bsfm spatial solve` for a sectioned reconstruction.

To mask during extraction, add `--mask-mode x5 --mask-padding 14` to
[the X5 importer](../../docs/phase-6n2.md). Either option enables person masking.
`--mask-people` preserves accurate Vision on macOS and selects an installed SAM model elsewhere. It uses an automatic margin.

| Mode | What runs locally |
| --- | --- |
| `accurate` | Apple Vision on each lens, compatible with the earlier masks. |
| `balanced` | Lower-cost Vision pass. Check partially visible people at the rim. |
| `fast` | Preview only. It missed much of the operator in the X5 test. |
| `x5` | Balanced Vision on both lenses and two additional views spanning the seams. Requires the factory MEI calibrations. |
| `sam-tiny` | Local YOLOX-S person detection and SAM 2.1 Tiny. |
| `sam` | The same detector with SAM 2.1 Base+. |
| `semantic` | Optional PP-MobileSeg people and sky layers on prepared rigs. |

**These masks exclude feature centers. They do not redact images.**
Black excludes a center and white permits it. Studio still displays the
source photos. Check its excluded-area overlay for misses and for furniture
or reflections misclassified as people.

## Padding and seam recovery

`--padding N` expands the excluded region by a square radius of 0–128 working
pixels per side, clipped at the image edge. Zero leaves the detections alone.
Omitting it preserves Vision's automatic margin of 2% of the probability map
width, rounded up on that grid. The native grid can be rectangular even for
a square lens, so the resulting horizontal and vertical margins can differ.
SAM defaults to 2% of the working side. Try 14 px on 1024-pixel X5 lenses
as a starting point and check the person's hands and the background.

[The Blood seam sampler](../../apps/cli/src/seams.blood) uses the per-capture sensor rotations and V6 distortion
to sample two upright 512² views on opposite sides of the rig. Both span the
seam and overlap at the poles. Each ray samples the lens facing it most
directly. The extra detections extend the two native predictions on a 320²
grid outside the central 45° of each lens. This treats every part of the
seam equally. It assumes distant rays during the auxiliary projection,
so close objects can still show parallax. The original rasters and camera
geometry remain unchanged for reconstruction.

On macOS, the [Vision adapter](../../apps/cli/native/vision.m) returns a foreground
plane for each image. Blood builds the seam maps for each batch and runs the
first pair before starting concurrent inference. The number of workers drops
with image size, with at most four pairs in flight. Each image has its own
Vision request.

## Native SAM 2.1

The Studio welcome screen and `bsfm walk --mask auto` choose X5 seam recovery on
macOS. On other systems they prefer installed Tiny, then Base+. With no walk
model Studio offers Off and setup guidance. The CLI rejects an unavailable
requested model, including `auto` when no model is installed. Omitting `--mask`
on the walk CLI keeps its previous platform default (X5 on Mac, off elsewhere).
`mask-all` defaults to `auto`. It prefers accurate Vision on Mac and can also
use the optional PP-MobileSeg model on prepared rigs.
Use `bsfm mask-all --models` to see the available choices for each job and
the required file names, sizes and SHA-256 values. Discovery checks paths and
sizes. The selected job verifies the weights before starting inference.

On Windows, build the release CLI and Studio, then run this once in an x64
developer PowerShell with Clang on PATH. The [setup script](setup-sam.ps1)
downloads verified SDKs and Tiny weights, builds an optional DirectML adapter
in `bin/sam` and sets variables for the current shell. Add `-BasePlus` for
both sizes, `-Models ABSOLUTE_DIRECTORY` for another model location or
`-Cpu` to use CPU inference.

~~~powershell
.\tools\masking\setup-sam.ps1 -BasePlus
.\bin\bsfm.exe mask-all --models
.\bin\studio.exe
~~~

For later sessions set `BSFM_SAM_LIBRARY` to the absolute path of the built
library and `BSFM_SAM2_MODELS` to the absolute weights directory (default
`~/BloodSpatial/Models`). `BSFM_SAM_DEVICE` defaults to `cpu`. Use `directml` on
Windows with the DirectML build. Keep the accompanying runtime DLLs beside
`sam.dll`. The solver's backend is independent.

For Linux use the ONNX Runtime 1.22.1 C SDK and set `ORT` to its absolute
directory. On macOS use `-dynamiclib` and a `.dylib` output instead.

~~~sh
cc -std=c11 -O3 -shared -fPIC -I"$ORT/include" apps/cli/native/onnx/sam.c \
  -L"$ORT/lib" -Wl,-rpath,"$ORT/lib" -lonnxruntime -o bin/sam.so
export BSFM_SAM_LIBRARY="$PWD/bin/sam.so"
bin/bsfm mask-all --models
~~~

Place [YOLOX-S](https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0)
at `yolox_s.onnx` in the model root. From the `onnx` directory of
[Tiny](https://huggingface.co/onnx-community/sam2.1-hiera-tiny-ONNX/tree/b9034919d2d898944252ac8984061e0efa48ed21/onnx)
or [Base+](https://huggingface.co/onnx-community/sam2.1-hiera-base-plus-ONNX/tree/d5b7de42af8e81934c516f391925cc7aad95f507/onnx),
put `vision_encoder.onnx`, `prompt_encoder_mask_decoder.onnx` and their
two `.onnx_data` files under `tiny/` or `base-plus/` respectively.
Only the selected set is required. The application does no downloads.
The independent Python reference still uses `BSFM_SAM_MODELS` for its
legacy GGML and Grounding DINO files. Keep those separate from these graphs.

Blood processes one unrotated lens at a time, filters person detections,
retries weak fisheye detections once at 90 degrees, encodes a lens once
for all its boxes and combines the highest-scoring
foreground masks before padding. The minimum detector score is 0.30, rising
to 0.50 for boxes covering more than half a lens to reduce false exclusions
of the entire image circle. Empty detections skip SAM entirely. The
[adapter](../../apps/cli/native/onnx/sam.c) keeps sessions open within the
job and shares a bounded thread pool. It runs without Spirula or Python.
Preparing video still uses FFmpeg. There is no temporal tracking or seam
reprojection in SAM mode. Check the operator at the rim, small people and
reflections. The detector differs from older SAM runs. A lens with more than
64 distinct person prompts stops the job and identifies the image for review.

~~~sh
bin/bsfm mask-all runs/walk/rig.json runs/walk/frames runs/tiny --mode sam-tiny
bin/bsfm x5 prepare video.insv runs/base --mask-mode sam --mask-padding 14
bin/bsfm walk video.insv runs/auto --mask auto --loops
~~~

`masking.json` records the resolved recipe, model and adapter hashes, device,
encoded image count and prompt count. Changing models invalidates cached
masks. Compatible photographs can still be reused with `--reuse`. For a
clean comparison of two models run each from the same original unmasked
rig. SAM and semantic jobs keep existing exclusions when given prior masks.

## Check a result

The [mask evaluator](../evaluate/masking.py) requires Pillow and NumPy.
Give it the candidate manifest, an optional comparison folder with the same
mask filenames and optional hand labels keyed by **image** filename.

~~~sh
python3 tools/evaluate/masking.py runs/remasked/rig.json \
  --reference runs/walk/frames/masks --labels runs/labels.json
~~~

~~~json
{"left.png":{"person":[[81,210],[110,255]],"background":[[63,190]]}}
~~~

Use zero-based `[x,y]` pixels in each working lens. Label clear interior
points and nearby static detail on the original photos, before looking at
predictions. Keep labels private alongside the input. Reserve different
frames to check the chosen settings. Blank masks can be correct on an
empty scene. Pixel agreement with an earlier model measures change.
The sparse labeled points give a separate diagnostic and cannot establish
whole-image accuracy.

## Sky masks

Build [the segmentation adapter](../../apps/cli/native/onnx/segment.c)
against the full ONNX Runtime C SDK 1.22 or newer as a shared library.
Set `BSFM_SEGMENT_LIBRARY` to the absolute library path and ensure its runtime
dependencies are available. Set `BSFM_SEMANTIC_MODEL` to the absolute path of
[PP-MobileSeg Base ADE20K](https://huggingface.co/srom5/pp-mobileseg-base-ade20k-onnx/blob/3d2263fef56e6e9ad46292c76df5bde354ff9261/pp-mobileseg-base.onnx).
The expected SHA-256 is
`7ce5e6dd5ca4496bab5b995dc14b6c5218d48f75c0abbb5c90093473614c033f`.
Start Studio from that environment. Check availability with
`bsfm mask-all --models`.

The [video workflow](../../docs/workflows.md#exclude-sky-from-one-reconstruction)
uses the sky layer for geometry only. For prepared rigs, `mask-all --mode semantic`
writes separate people and sky layers. Pass its `geometry-masks` directory
to the solver with `--geometry-masks`.
