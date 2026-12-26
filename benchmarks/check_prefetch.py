"""Replay the X5 prefetch worker with every decoder watermark already available.

This macOS benchmark isolates the child. It includes startup, Vision, transfers,
feature detection, ordered matching and writes. It does not time video decode.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from PIL import Image

from project_reader import BINARY, digest, require
import room

COUNT, SIDE = 257, 1024  # Four full batches and a one-position tail.


def fixture(root, backend):
    room.generate(root, count=COUNT, clock=True)
    spec = json.loads((root/"rig.json").read_text())
    for sensor in spec["sensors"]:
        for key in ("fx", "fy", "cx", "cy"):
            sensor[key] *= SIDE/room.SIDE
    images = [leaf for item in spec["frames"] for leaf in item["images"]]
    for leaf in images:
        with Image.open(root/leaf) as source:
            rgb = source.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BILINEAR)
        rgb.save(root/leaf, compress_level=1)
    request = dict(grid=[i*room.STEP for i in range(COUNT)], side=SIDE, target=.8,
                   sensors=spec["sensors"], padding=14, backend=backend,
                   source_sha256=digest(root/"source-frames.json"))
    return images, json.dumps(request, separators=(",", ":"))


def measure(binary, width, root, images, request, stage, missing=False):
    for name in images:
        if not missing or name != images[2*68+1]:
            shutil.copyfile(root/name, stage/name)
    work = stage/"prefetch"
    work.mkdir()
    (stage/"masks").mkdir()
    (work/"input.json").write_text(request)
    (work/"ready").write_text(str(COUNT))
    (work/"done").touch()
    env = dict(os.environ, BLOOD_THREADS=str(width), OPENBLAS_NUM_THREADS="1")
    with (work/"input.json").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        start = time.perf_counter()
        result = subprocess.run(["/usr/bin/time", "-l", binary, "walk-early", stage, "--prefetch"],
                                env=env, capture_output=True, text=True, timeout=600)
        wall = time.perf_counter()-start
    output, receipt = work/"result.json", work/"hashes.json"
    if missing:
        require(result.returncode and images[2*68+1] in result.stderr, result.stderr)
        require(not output.exists() and not receipt.exists(), "accepted a partial batch")
        return
    require(result.returncode == 0 and output.is_file(), result.stderr)
    report = json.loads(output.read_text())
    require(not report["discarded"] and report["frames"] == report["masked"] == COUNT, "discarded frames")
    require(not report["write_failures"] and not report["gpu_fallbacks"], "fallback or partial cache")
    require(report["pairs"] == sum(min(i, 12) for i in range(COUNT)), "pair coverage changed")
    require(report["windows"] == COUNT-4 and report["batches"] == 5, "incomplete coverage")
    require(report["request_sha256"] == digest(work/"input.json") and report["receipt"] == digest(receipt),
            "prefetch receipt mismatch")
    leaves = images+[f"masks/{name}" for name in images]
    require(json.loads(receipt.read_text()) == {name: digest(stage/name) for name in leaves}, "changed pins")
    cache = hashlib.sha256()
    cached = 0
    for path in sorted((work/"cache").rglob("*")):
        if path.is_file():
            cached += path.stat().st_size
            cache.update(str(path.relative_to(work)).encode()+b"\0"+bytes.fromhex(digest(path)))
    require(cached > 0 and report["feature_bytes"] > 0 and report["link_bytes"] > 0, "empty cache")
    stable = {k: v for k, v in report.items() if not k.endswith("_s")}
    stable["cache_sha256"] = cache.hexdigest()
    disk = sum(p.stat().st_size for p in stage.rglob("*") if p.is_file())
    rss = int(re.search(r"(\d+)\s+maximum resident set size", result.stderr)[1])
    phys = int(re.search(r"(\d+)\s+peak memory footprint", result.stderr)[1])
    return stable, dict(wall_s=wall, peak_rss_bytes=rss, footprint_bytes=phys, stage_bytes=disk,
                        threads=width, binary_sha256=digest(binary), report=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="fresh path in an experiment directory")
    parser.add_argument("--control", required=True, type=Path)
    parser.add_argument("--binary", default=BINARY, type=Path)
    parser.add_argument("--backend", choices=("cpu", "metal"), default="metal")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--threads", type=int, choices=range(1, 7))
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("at least one round required")
    if not Path("/usr/bin/time").is_file() or os.uname().sysname != "Darwin":
        parser.error("requires Apple Vision and macOS time -l")
    candidate = args.threads or (4 if args.backend == "metal" else 5)
    choices = [(args.control.resolve(strict=True), 6), (args.binary.resolve(strict=True), candidate)]
    args.output.mkdir(mode=0o700)
    reference = None
    with TemporaryDirectory(dir=args.output) as tmp:
        root = Path(tmp)/"room"
        images, request = fixture(root, args.backend)
        for i in range(2*args.rounds):
            idx = (0, 1, 1, 0)[i % 4]
            with TemporaryDirectory(dir=tmp) as stage:
                stable, row = measure(*choices[idx], root, images, request, Path(stage))
            if reference is None:
                reference = stable
            require(reference == stable, "measurements or cache changed")
            label = ("control", "candidate")[idx]
            (args.output/f"{i}-{label}.json").write_text(json.dumps(dict(row, stable=stable), indent=2))
            print(label, round(row["wall_s"], 3), row["peak_rss_bytes"], row["footprint_bytes"],
                  row["stage_bytes"], stable["cache_sha256"][:12], flush=True)
        with TemporaryDirectory(dir=tmp) as stage:
            measure(*choices[1], root, images, request, Path(stage), missing=True)
        print("Verified identical receipts, measurements and cache. Interrupted the second batch safely.")


if __name__ == "__main__":
    main()
