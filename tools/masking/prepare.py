#!/usr/bin/env python3
"""Rebuild X5 person masks in a new run, leaving the input manifest and frames intact."""
import argparse
from collections import deque
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import unicodedata


MODES = ("accurate", "balanced", "fast", "x5", "sam")
TOOLS = Path(__file__).resolve().parents[1]


def sam_files():
    """Pass only explicit local files to Spirula. Model IDs can trigger downloads."""
    app = "/Applications/Spirula Studio.app/Contents/MacOS/spirula"
    binary = os.environ.get("BSFM_SPIRULA") or shutil.which("spirula") or app
    root = Path(os.environ.get("BSFM_SAM_MODELS", "~/.cache/spirula-studio/models")).expanduser()
    model = root / "sam2.1_hiera_base_plus_f16.ggml"
    detector = root / "grounding-dino-base.safetensors"
    if not Path(binary).is_file() or not shutil.which("ffmpeg"):
        raise ValueError("SAM requires an installed Spirula CLI (BSFM_SPIRULA) and FFmpeg")
    for path in (model, detector, root / "bert-base-uncased-vocab.txt"):
        if not path.is_file():
            raise ValueError(f"Missing local SAM file {path.name}. Set BSFM_SAM_MODELS to the model directory")
    return binary, model, detector


def check_backend(mode, padding):
    if padding is not None and not 0 <= padding <= 128:
        raise ValueError("Mask padding must be 0–128 working pixels")
    if mode not in MODES:
        raise ValueError("Unknown masking mode")
    if mode == "sam":
        sam_files()
    elif sys.platform != "darwin" or not shutil.which("swiftc"):
        raise ValueError("Vision masking requires macOS and the Swift compiler")


def vision_helper():
    sources = [TOOLS / "person_masks.swift", TOOLS / "masking" / "X5.swift"]
    version = subprocess.check_output(["swiftc", "--version"], stderr=subprocess.STDOUT)
    key = hashlib.sha256(version + platform.platform().encode())
    for source in sources:
        key.update(source.read_bytes())
    cache = TOOLS.parent / ".blood" / "masking"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    binary = cache / ("vision-" + key.hexdigest())
    if not binary.is_file():
        with TemporaryDirectory(dir=cache) as work:
            built = Path(work) / "vision"
            subprocess.run(["swiftc", "-j", "3", "-O", "-module-cache-path", cache / "clang",
                            *sources, "-o", built], check=True)
            built.replace(binary)
    return binary


def check_png(path, side, mask=False):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular PNG file for {path.name}")
    with path.open("rb") as src:
        header = src.read(26)
    if (len(header) < 26 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            or struct.unpack(">II", header[16:24]) != (side, side)
            or (mask and header[24:26] != b"\x08\x00")):
        raise ValueError(f"Expected a {side} × {side} {'grayscale mask' if mask else 'PNG'} for {path.name}")


def sam_progress(command, lens, count):
    """Keep per-image inference progress visible even during long first-lens runs."""
    tail = deque(maxlen=6)
    order_error = False
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as proc:
        for line in proc.stdout:
            tail.append(line.rstrip())
            if match := re.match(r"frame (\d+): (\d+)\.png\b", line):
                index, source = map(int, match.groups())
                order_error |= index != source or index >= count
                print(f"Progress segmentation {lens*count+index+1}/{2*count}", file=sys.stderr, flush=True)
        if proc.wait():
            raise ValueError("Local Spirula segmentation failed.\n" + "\n".join(tail))
    if order_error:
        raise ValueError("Spirula reordered the staged images. Refusing to associate these masks")


def sam_masks(images, output, frames, side, padding):
    """Use one stateless image sequence per lens, with explicit numeric ordering."""
    binary, model, detector = sam_files()
    radius = padding if padding is not None else math.ceil(side * 0.02)
    for lens in range(2):
        with TemporaryDirectory(dir=output) as work:
            inputs, raw = Path(work) / "input", Path(work) / "raw"
            inputs.mkdir()
            for i, names in enumerate(frames):
                target = inputs / f"{i:06d}.png"
                try:
                    target.hardlink_to(images / names[lens])
                except OSError:
                    shutil.copyfile(images / names[lens], target)
            print(f"Segmenting lens {lens+1}/2 with SAM", file=sys.stderr, flush=True)
            cmd = [binary, "sam", "track", "--model", model, "--detector", detector, "--frames", inputs,
                   "--out", raw, "--text", "person", "--mask-mode", "image", "--remove-prompted",
                   "--dilate-ratio", "0", "--max-size", "0"]
            sam_progress(cmd, lens, len(frames))
            if len(list(raw.glob("*.png"))) != len(frames):
                raise ValueError("Spirula did not return one mask per image")
            # The CLI's dilation ratio is relative to each object. A grayscale
            # minimum filter instead expands black by exactly N working pixels.
            masks = raw
            if radius:
                masks = Path(work) / "padded"
                masks.mkdir()
                n = 2*radius + 1
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-f", "image2",
                                "-start_number", "0", "-i", raw / "frame_%05d.png", "-f", "lavfi",
                                "-i", f"color=white:size={n}x{n},format=gray", "-filter_complex",
                                "[0:v][1:v]morpho=mode=erode:structure=first:shortest=1",
                                "-frames:v", str(len(frames)), "-threads:v", "1", "-start_number", "0",
                                masks / "frame_%05d.png"], check=True)
            for i, names in enumerate(frames):
                (masks / f"frame_{i:05d}.png").rename(output / names[lens])
                if lens == 1:
                    print(f"Masking {i+1}/{len(frames)}", file=sys.stderr, flush=True)


def mask_people(images, frames, side, mode="accurate", padding=None, sensors=None):
    """Called only on freshly extracted frames or independent copies."""
    check_backend(mode, padding)
    start = perf_counter()
    pairs = [frame["images"] for frame in frames]
    workers = 1 if mode == "sam" else min(4, len(frames), max(1, 2048**2 // side**2))
    dest = images / "masks"
    dest.mkdir(mode=0o700)
    try:
        if mode == "sam":
            sam_masks(images, dest, pairs, side, padding)
        else:
            batch = dict(frames=pairs, width=side, height=side, mode=mode, padding=padding, workers=workers)
            if mode == "x5":
                batch["sensors"] = sensors
            subprocess.run([vision_helper(), images, dest], input=json.dumps(batch).encode(), check=True)
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"{mode} person masking failed. No reconstruction was started.") from exc
    for pair in pairs:
        for name in pair:
            check_png(dest / name, side, mask=True)
    for frame in frames:
        frame["masks"] = frame["images"].copy()
    report = dict(mode=mode, padding_px=padding, workers=workers, frames=len(frames),
                  images=2*len(frames), elapsed_s=perf_counter()-start)
    (images.parent / "masking.json").write_text(json.dumps(report, indent=2) + "\n")


def prepare(manifest, images, out, mode, padding):
    spec = json.loads(manifest.read_text())
    if not isinstance(spec, dict):
        raise ValueError("Expected a rig manifest")
    side, frames, sensors = spec.get("width"), spec.get("frames"), spec.get("sensors")
    if (not isinstance(side, int) or not 256 <= side <= 3840 or side != spec.get("height")
            or spec.get("layout", "separate") != "separate"
            or not isinstance(sensors, list) or len(sensors) != 2
            or not isinstance(frames, list) or not 2 <= len(frames) <= 256):
        raise ValueError("Expected 2–256 separate, square X5 lens pairs at 256–3840 pixels per side")
    if mode == "x5" and any(not isinstance(s, dict) or s.get("model") != "mei" for s in sensors):
        raise ValueError("X5 seam recovery requires both factory MEI calibrations")
    seen = set()
    for frame in frames:
        names = frame.get("images") if isinstance(frame, dict) else None
        if not isinstance(names, list) or len(names) != 2:
            raise ValueError("Expected two lens images per frame")
        for name in names:
            if (not isinstance(name, str) or Path(name).name != name or "\\" in name
                    or Path(name).suffix.lower() != ".png"):
                raise ValueError("Expected a PNG basename per lens")
            key = unicodedata.normalize("NFC", name).casefold()
            if key in seen:
                raise ValueError("Expected unique lens image names")
            seen.add(key)
            check_png(images / name, side)
    check_backend(mode, padding)
    out.mkdir(mode=0o700, parents=True)
    copies = out / "frames"
    copies.mkdir(mode=0o700)
    for frame in frames:
        for name in frame["images"]:
            shutil.copyfile(images / name, copies / name)
    mask_people(copies, frames, side, mode, padding, sensors)
    # Publish a manifest only after both masks of every pair have been verified.
    pending = out / ".rig.json"
    pending.write_text(json.dumps(spec, indent=2, allow_nan=False) + "\n")
    pending.rename(out / "rig.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Prepared separate-lens rig JSON")
    parser.add_argument("images", type=Path, help="Directory containing the source PNG images")
    parser.add_argument("output", type=Path, help="New directory for rig.json and frames/masks")
    parser.add_argument("--mode", choices=MODES, default="accurate",
                        help="Vision (fast is for previews), calibrated x5 seam recovery or installed SAM + DINO")
    parser.add_argument("--padding", type=int, help="Square expansion radius in working pixels (0–128)")
    args = parser.parse_args()
    try:
        prepare(args.manifest, args.images, args.output, args.mode, args.padding)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
