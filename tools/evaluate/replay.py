"""Verify that refreshing one photo or mask is equivalent to a cold solve."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
import zlib


def mask(w, h):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data)))
    # Mask out the right quarter, including some previously matched features.
    row = b"\0" + b"\xff" * (3*w//4) + b"\0" * (w - 3*w//4)
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(row * h)) + chunk(b"IEND", b""))


def replay(binary, root):
    config = Path("datasets/fountain-p11.json")
    fixture = json.loads(config.read_bytes())
    images = root / "images"
    images.mkdir()
    edited = "0005.png"
    for name, digest in fixture["images"].items():
        source = Path("datasets/local/images") / name
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Fixture checksum mismatch for {name}")
        if name != edited:
            shutil.copyfile(source, images / name)

    def solve(label, hits=None, camera=config):
        out = root / label
        args = [binary, camera, images, out]
        if hits is not None:
            args += ["--cache", root / "cache"]
        result = subprocess.run(args, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        data = json.loads((out / "run.json").read_bytes())
        reuse = data["features_reused"], data["pairs_reused"]
        expected = hits or (0, 0)
        if reuse != expected or data["cache_write_failures"]:
            raise RuntimeError(f"{label}: reused {reuse}, expected {expected}, "
                               f"cache write failures {data['cache_write_failures']}")
        print(label, reuse, "points", len(data["points"]), flush=True)
        return data["views"], data["pairs"], data["points"], (out / "cloud.ply").read_bytes()

    solve("accepted", (0, 0))
    accepted = root / "accepted"
    before = {path.name: path.read_bytes() for path in accepted.iterdir()}
    shutil.copyfile(Path("datasets/local/images") / edited, images / edited)
    inserted = solve("insert", (4, 6))
    if inserted != solve("insert-cold"):
        raise RuntimeError("Inserting a photo disagrees with the cold solve")
    (images / "masks").mkdir()
    k = fixture["calibration"]
    (images / "masks" / edited).write_bytes(mask(k["width"], k["height"]))
    masked = solve("mask", (4, 6))
    if masked == inserted:
        raise RuntimeError("Masking did not change the result")
    if masked != solve("mask-cold"):
        raise RuntimeError("Masking disagrees with the cold solve")
    k["fx"] += 1
    camera = root / "changed.json"
    camera.write_text(json.dumps(fixture))
    solve("intrinsics", (5, 0), camera)

    cancel = root / "cancel"
    with subprocess.Popen([binary, config, images, cancel, "--cache", root / "cache"],
                          stderr=subprocess.PIPE) as process:
        if not process.stderr.readline() or process.poll() is not None:
            raise RuntimeError("Solve ended before cancellation")
        process.terminate()
        if process.wait(timeout=10) == 0:
            raise RuntimeError("Cancelled solve reported success")
    if (cancel / "run.json").exists():
        raise RuntimeError("Cancelled solve published a run")
    if subprocess.run([binary, config, images, accepted], capture_output=True).returncode == 0:
        raise RuntimeError("Solver accepted an existing output directory")
    if {p.name: p.read_bytes() for p in accepted.iterdir()} != before:
        raise RuntimeError("Replay modified the accepted run")
    print("Cold replay, invalidation, cancellation and preservation passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("bin/bsfm"))
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        replay(args.binary, Path(directory))
