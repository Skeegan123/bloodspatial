#!/usr/bin/env python3
"""Run Blood SfM on a folder of original X5 INSP photos or a single INSV video."""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
from time import perf_counter

from insv import DECODERS, extract, split_stills
from masking.prepare import MODES, check_backend, mask_people
from source_frames import write_sidecar


def metadata(path):
    """Read only the type-1 protobuf. Skip thumbnails and large IMU records by seeking."""
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        if end < 78:
            raise ValueError("Truncated Insta360 file")
        stream.seek(end - 40)
        length, version, magic = struct.unpack("<II32s", stream.read(40))
        if (magic != b"8db42d694ccc418790edff439fe026bf" or version != 3
                or not 78 <= length <= end):
            raise ValueError("Expected an original X5 file with an intact version 3 trailer")
        start = end - length
        pos = end - 72
        for _ in range(256):
            if pos < start + 6:
                break
            stream.seek(pos - 6)
            fmt, kind, n = struct.unpack("<BBI", stream.read(6))
            pos -= 6 + n
            if pos < start:
                break
            if kind == 1 and fmt == 1 and 0 < n <= 1024 * 1024:
                stream.seek(pos)
                return fields(stream.read(n))
            if kind == 0 and n <= 10000 and n % 10 == 0:
                stream.seek(pos)
                for typ, form, size, offset in struct.iter_unpack("<BBII", stream.read(n)):
                    if (typ, form) == (1, 1) and start + offset + size + 6 <= pos:
                        pos = start + offset + size + 6
                        break
                else:
                    break
        raise ValueError("Missing or malformed Insta360 metadata record")


def fields(data):
    """Decode scalar and length-delimited protobuf fields in the selected record."""
    i = 0

    def varint():
        nonlocal i
        value = 0
        for shift in range(0, 70, 7):
            if i == len(data):
                break
            byte = data[i]
            i += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError("Invalid variable-length integer in X5 metadata")

    result = {}
    while i < len(data):
        key, wire = divmod(varint(), 8)
        if not key or wire not in (0, 1, 2, 5):
            raise ValueError("Unsupported X5 metadata encoding")
        if wire == 0:
            result[key] = varint()
        else:
            n = varint() if wire == 2 else (4 if wire == 5 else 8)
            if i + n > len(data):
                raise ValueError("Incomplete X5 metadata")
            result[key] = data[i:i+n]
            i += n
    return result


def sensor(block, index, reverse, crop, size, separation):
    """Convert factory MEI parameters to sensor_from_rig in right/down/forward axes."""
    side = block[25]
    sign = -1 if reverse else 1
    yaw, pitch, roll = map(math.radians, (sign*block[5], sign*block[6], block[7]-90))
    # Transpose of Rz(roll) Rx(yaw) Ry(pitch), followed by the back lens mount.
    x, y, z = map(math.cos, (yaw, pitch, roll))
    a, b, c = map(math.sin, (yaw, pitch, roll))
    mount = 1 if index == 0 else -1
    r = [mount*(y*z-a*b*c), y*c+a*b*z, -mount*x*b,
         -mount*x*c, x*z, mount*a,
         mount*(b*z+a*y*c), b*c-a*y*z, mount*x*y]
    # Place the origin midway between the pupils. Use the measured axial
    # spacing, ignoring the much smaller, unverified transverse offsets.
    t = [-mount*separation*r[i]/2 for i in (2, 5, 8)]
    cx = block[3] - (1-index if reverse else index)*side
    if not 0 < cx < side or not 0 < block[4] < side:
        raise ValueError("Invalid X5 principal point")
    return dict(model="mei", xi=block[0], fx=block[1]*size/crop, fy=block[2]*size/crop,
                cx=cx*size/side, cy=block[4]*size/side, d=block[11:24],
                max_angle_deg=96, r=r, t=t)


def calibration(path, size):
    """Read X5 V6 factory calibration. Never substitute another unit's profile."""
    m = metadata(path)
    video = path.suffix.lower() == ".insv"
    if m.get(2) != b"Insta360 X5":
        raise ValueError("Expected camera model Insta360 X5")
    if m.get(68, 0) != 0:
        raise ValueError("Lens guards and dive cases require a separate calibrated profile")
    order = m.get(80, 0)
    if (video and order != 1) or (not video and order != 0):
        raise ValueError("Unsupported X5 lens order")
    window = m.get(27)
    calib = m.get(111) or m.get(112)
    if not isinstance(window, bytes) or not isinstance(calib, bytes):
        raise ValueError("Missing X5 sensor window or lens calibration")
    window = fields(window)
    crop = window.get(3)
    if (window.get(1) != 5376 or window.get(2) != 5376 or crop not in (5312, 5376)
            or window.get(4) != crop or window.get(5, 0) or window.get(6, 0)):
        raise ValueError("Unsupported X5 sensor crop")
    values = calib.split(b"_")
    if len(values) != 56 or values[0] != b"2" or values[-1] != b"394240":
        raise ValueError("Expected X5 dual-lens V6 calibration")
    blocks = [list(map(float, values[i:i+27])) for i in (1, 28)]
    for block in blocks:
        if (not all(map(math.isfinite, block)) or block[24:] != [10752, 5376, 113]
                or block[0] != 2 or min(block[1:3]) <= 0):
            raise ValueError("Unsupported X5 lens calibration")
    spacing = abs(blocks[1][10] - blocks[0][10])
    if not 0 < spacing < 0.1:
        raise ValueError("Invalid X5 lens spacing")
    if order:
        blocks.reverse()
    return [sensor(b, i, bool(order), crop, size, spacing) for i, b in enumerate(blocks)]


def photo_side(path):
    """Read the JPEG frame dimensions without applying Exif orientation."""
    with path.open("rb") as f:
        if f.read(2) != b"\xff\xd8":
            raise ValueError(f"Expected an INSP JPEG in {path.name}")
        for _ in range(512):
            if f.read(1) != b"\xff":
                break
            marker = f.read(1)
            while marker == b"\xff" and f.tell() < 16777216:
                marker = f.read(1)
            count = int.from_bytes(f.read(2), "big")
            if count < 2 or marker in (b"\xda", b"\xd9"):
                break
            if marker in (b"\xc0", b"\xc1", b"\xc2") and count >= 8:
                bits, h, w = struct.unpack(">BHH", f.read(5))
                if bits == 8 and h in (2976, 5952) and w == 2*h:
                    return h
                break
            f.seek(count - 2, 1)
    raise ValueError(f"Expected a dual-lens 18 or 72 MP X5 JPEG in {path.name}")


def run(args):
    if args.start < 0 or args.every < 1 or not 2 <= args.limit <= 256:
        raise ValueError("Use a nonnegative start, positive interval and a limit of 2–256")
    if not 256 <= args.size <= 3840 or (args.window is not None and not 1 <= args.window <= 63):
        raise ValueError("Use a lens size of 256–3840 and a window of 1–63")
    source, out = args.source, args.output
    started = perf_counter()
    video = None
    masking = args.mask_people or args.mask_mode is not None or args.mask_padding is not None
    mode = args.mask_mode or "accurate"
    if masking:
        if not source.is_file() or source.suffix.lower() != ".insv":
            raise ValueError("Person masking requires an INSV video")
        check_backend(mode, args.mask_padding)
    if not args.prepare_only and not args.binary.is_file():
        raise ValueError(f"Build the CLI first, missing {args.binary}")
    if source.is_dir():
        if args.decoder != "cpu":
            raise ValueError("VideoToolbox decoding requires an INSV video")
        images = source
        files = sorted(p for p in images.iterdir() if not p.name.startswith(".")
                       and p.suffix.lower() == ".insp" and p.is_file() and not p.is_symlink())
        files = files[args.start::args.every][:args.limit]
        if len(files) < 2:
            raise ValueError("Select at least two overlapping .insp photos")
        side = photo_side(files[0])
        if args.size > side:
            raise ValueError("Requested lens size exceeds source resolution")
        sensors = calibration(files[0], args.size)
        for path in files[1:]:
            if photo_side(path) != side or calibration(path, args.size) != sensors:
                raise ValueError(f"Lens calibration changed at {path.name}. Split the capture.")
        out.mkdir(mode=0o700, parents=True)
        if side == 5952:
            images = out / "frames"
            frames = split_stills(files, images, args.size)
            layout = "separate"
        else:
            frames = [dict(name=p.name, images=[p.name]) for p in files]
            layout = "insp"
    elif source.is_file() and source.suffix.lower() == ".insv":
        sensors = calibration(source, args.size)
        out.mkdir(mode=0o700, parents=True)
        images = out / "frames"
        decoding = perf_counter()
        clocks = []
        frames = extract(source, images, every=args.every, limit=args.limit,
                         size=args.size, start=args.start, decoder=args.decoder, clocks=clocks)
        decoded = perf_counter()
        if len(frames) < 2:
            raise ValueError("The selection contains fewer than two video frames")
        if masking:
            mask_people(images, frames, args.size, mode, args.mask_padding, sensors)
        video = dict(decoder=args.decoder, frames=len(frames), lens_size=args.size,
                     start=args.start, every=args.every, extraction_s=decoded-decoding,
                     mask_mode=mode if masking else None, masking_s=perf_counter()-decoded if masking else 0)
        layout = "separate"
    else:
        raise ValueError("Expected a folder of X5 .insp photos or one .insv video")
    spec = dict(width=args.size, height=args.size, sensors=sensors, layout=layout,
                frames=frames, high_detail=args.high_detail, raw_tracks=args.raw_tracks,
                revisits=not args.local_only)
    config = out / "rig.json"
    if video:
        write_sidecar(out / "source-frames.json", spec, source, clocks)
    config.write_text(json.dumps(spec, indent=2, allow_nan=False) + "\n")
    if video:
        video["preparation_s"] = perf_counter() - started
        (out / "preparation.json").write_text(json.dumps(video, indent=2) + "\n")
    window = args.window if args.window is not None else (5 if len(frames) > 64 else 3)
    if args.prepare_only:
        print(f"Prepared {len(frames)} frames in {config}. Images in {images}.")
        return 0
    options = ["--window", str(window), "--backend", args.backend]
    if args.cache:
        options.extend(["--cache", args.cache])
    if args.studio:
        studio = Path(__file__).resolve().parents[1] / "apps/studio/serve.py"
        return subprocess.run([sys.executable, studio, config, images, out / "studio",
                               "--binary", args.binary, "--name", out.name, "--open", *options]).returncode
    return subprocess.run([args.binary.absolute(), "rig", config, images, out / "result", *options]).returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="New directory for manifest, extracted frames and result")
    parser.add_argument("--binary", type=Path, default=Path("bin/bsfm"))
    parser.add_argument("--decoder", choices=DECODERS, default="cpu",
                        help="INSV decoding before reconstruction (VideoToolbox needs macOS and 8-bit 4:2:0 input)")
    parser.add_argument("--backend", choices=("auto", "cpu", "metal", "vulkan"), default="auto",
                        help="Descriptor matcher for the CLI or initial Studio settings")
    parser.add_argument("--cache", type=Path, help="Private feature and pair cache")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--prepare-only", action="store_true",
                        help="Write the prepared rig for later use without running the solver")
    action.add_argument("--studio", action="store_true",
                        help="Open local Studio after extraction and start the solve there")
    parser.add_argument("--size", type=int, default=1024, help="Working pixels per lens side")
    parser.add_argument("--start", type=int, default=0, help="Zero-based index")
    parser.add_argument("--every", type=int, help="Stride in frames (default 1 photo or 10 video frames)")
    parser.add_argument("--limit", type=int, default=8, help="Maximum selected captures (2–256)")
    parser.add_argument("--mask-people", action="store_true",
                        help="Exclude people on both INSV lenses using accurate Apple Vision")
    parser.add_argument("--mask-mode", choices=MODES,
                        help="Enable Vision, calibrated x5 seam recovery or installed SAM 2.1 + Grounding DINO")
    parser.add_argument("--mask-padding", type=int,
                        help="Enable masking and expand exclusions by 0–128 working pixels")
    parser.add_argument("--high-detail", action="store_true",
                        help="Search for lower contrast corners at extra compute and memory cost")
    parser.add_argument("--raw-tracks", action="store_true",
                        help="Keep unpolished tracks for diagnostics, including weak two-frame points")
    parser.add_argument("--local-only", action="store_true",
                        help="Skip return-visit matching outside the local window on long walks")
    parser.add_argument("--window", type=int,
                        help="Maximum frame distance for local matching (default 3, or 5 above 64 frames)")
    options = parser.parse_args()
    if options.every is None:
        options.every = 1 if options.source.is_dir() else 10
    try:
        raise SystemExit(run(options))
    except (ValueError, OSError, struct.error) as exc:
        parser.error(str(exc))
