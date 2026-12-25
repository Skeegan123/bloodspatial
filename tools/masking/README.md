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
edited masks remain in the source run. Reapply any manual edits you want
on the new revision. `masking.json` records mode, requested radius, worker
count and masking time, including helper setup and verification but excluding
the input copies. A directory without `rig.json` is incomplete. Above 256 positions, use
`bsfm spatial init` and `bsfm spatial solve` for a sectioned reconstruction.

To mask during extraction, add `--mask-mode x5 --mask-padding 14` to
[the X5 importer](../../docs/phase-6n2.md). Either option enables person masking.
`--mask-people` alone retains the original accurate mode and automatic margin.

| Mode | What runs locally |
| --- | --- |
| `accurate` | Apple Vision on each lens, compatible with the earlier masks. |
| `balanced` | Lower-cost Vision pass. Check partially visible people at the rim. |
| `fast` | Preview only. It missed much of the operator in the X5 test. |
| `x5` | Balanced Vision on both lenses and two additional views spanning the seams. Requires the factory MEI calibrations. |
| `sam` | User-installed Spirula CLI running Grounding DINO Base and SAM 2.1 Base+. Slower, useful for checking difficult frames. |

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
Vision request. Use existing masks or the external SAM backend on other hosts.

## Optional SAM backend

Install FFmpeg with the `morpho` filter and a Spirula CLI supporting
`sam track --mask-mode image`. Set `BSFM_SPIRULA` to the executable path
if it is neither on PATH nor in the standard macOS app location. Supply the
following local files in `~/.cache/spirula-studio/models` or set
`BSFM_SAM_MODELS` to the directory containing all three.

- `sam2.1_hiera_base_plus_f16.ggml`
- `grounding-dino-base.safetensors`
- `bert-base-uncased-vocab.txt`

The adapter passes file paths and the `person` prompt to the external
program. It runs each lens independently in manifest order without video
tracking and checks output counts, names, resolution and grayscale format.
The tested CLI was Spirula Studio 2026.11.12 on Apple Silicon. No model,
third-party application or automatic model download is included here.

[Spirula Studio](https://github.com/harry7557558/spirula-studio) uses GPL-3.0.
The [SAM 2 checkpoint terms](https://github.com/facebookresearch/sam2#license)
and [Grounding DINO Base model card](https://huggingface.co/IDEA-Research/grounding-dino-base)
identify Apache-2.0 for the upstream models. Check the provenance of any
converted checkpoint you install.

The separate [Spirula Vision Models](https://github.com/harry7557558/spirula-vision-models)
release lists Apache-2.0 for the weights, and the
[2026.12.15 masks-small pack](https://github.com/harry7557558/spirula-vision-models/releases/tag/v2026.12.15)
identifies the same license in its metadata. The matching official macOS
CLI produced empty masks on visible people and an 83% exclusion on another
image in a 16-image M4 Pro check. That combination is omitted pending a
reliable local result. This observation does not isolate the cause.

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
