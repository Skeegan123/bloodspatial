#!/usr/bin/env python3
"""Run a fresh X5 walkthrough, including selection, preparation, retries and publication."""
import argparse
import json
import os
from pathlib import Path
import resource
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/"apps/studio"), str(ROOT/"tools")]


def peak(who):
    return resource.getrusage(who).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def usage(root):
    """Logical bytes of regular files, counting multiple links only once."""
    seen = set()
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        s = path.stat()
        key = (s.st_dev, s.st_ino)
        if key not in seen:
            total += s.st_size
            seen.add(key)
    return total


def main():
    start = time.perf_counter()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path, help="New private directory, never an existing project")
    cli.add_argument("--binary", type=Path, default=ROOT/"bin/bsfm")
    cli.add_argument("--step", type=int, default=19, help="Maximum interval in source frames")
    cli.add_argument("--threads", type=int, default=8)
    cli.add_argument("--backend", choices=("cpu", "auto", "metal", "vulkan"), default="cpu",
                     help="Descriptor matcher for every section and retry (default cpu)")
    cli.add_argument("--reuse", type=Path, metavar="PREPARED", default=argparse.SUPPRESS,
                     help="Share verified frame and mask files from a prior prepared directory by hard link")
    cli.add_argument("--decoder", choices=["videotoolbox", "cpu"],
                     default="videotoolbox" if sys.platform == "darwin" else "cpu")
    cli.add_argument("--mask", choices=["x5", "none"], default="x5" if sys.platform == "darwin" else "none")
    cli.add_argument("--imu", choices=["auto", "require", "off"], default="auto")
    cli.add_argument("--strict", action="store_true", help="Never omit even a single unregistered exposure")
    cli.add_argument("--loops", action="store_true", help="Test a visually corroborated return")
    cli.add_argument("--retries", type=int, default=8, help="Additional rounds of adaptive measurement (default 8)")
    cli.add_argument("--limit", type=int, help="Only consider this many source frames")
    args = cli.parse_args()
    os.umask(0o077)
    from source_frames import packet_cache
    from workspace import MAX_THREADS
    from masking.prepare import check_backend

    if not 1 <= args.threads <= MAX_THREADS or not 1 <= args.step <= 255 or not 0 <= args.retries <= 10:
        cli.error(f"Use 1–{MAX_THREADS} threads, a step of 1–255 and 0–10 retries")
    if args.mask == "x5":
        check_backend("x5", 14)
    with packet_cache():
        run(args, start)


def run(args, start):
    from source_frames import frame_count
    from workspace import file_hash, publish, encode
    args.source = args.source.resolve(strict=True)
    args.binary = args.binary.resolve(strict=True)
    if args.backend in ("metal", "vulkan"):
        from project import available_devices
        devices = available_devices(args.binary)
        if not devices or not devices[args.backend]:
            raise ValueError(f"The {args.backend} matcher failed its device check")
    args.out = args.out.absolute()
    reuse = []
    if hasattr(args, "reuse"):
        previous = args.reuse.resolve(strict=True)
        if not previous.is_dir():
            raise ValueError("Use the prepared directory of an earlier walk")
        if args.out.resolve().is_relative_to(previous):
            raise ValueError("Keep the new walk outside the reused preparation")
        reuse.append(previous)
    args.out.mkdir(parents=True, exist_ok=False)
    before = args.source.stat()
    report = dict(status="incomplete", attempts=[], binary_sha256=file_hash(args.binary),
                  options={k:v for k,v in vars(args).items() if not isinstance(v, Path)})

    def save():
        report.update(seconds=time.perf_counter()-start, process_peak_bytes=peak(resource.RUSAGE_SELF),
                      child_peak_bytes=peak(resource.RUSAGE_CHILDREN))
        publish(args.out/"measurements.json", encode(report))

    def unchanged():
        s = args.source.stat()
        if (s.st_ino, s.st_dev, s.st_size, s.st_mtime_ns, s.st_ctime_ns) != (
                before.st_ino, before.st_dev, before.st_size, before.st_mtime_ns, before.st_ctime_ns):
            raise ValueError("Source recording changed during the run")
        if file_hash(args.binary) != report["binary_sha256"]:
            raise ValueError("Solver changed during the run")

    try:
        n = frame_count(args.source)
        stop = args.limit if args.limit is not None else n
        if not 2 <= stop <= n:
            raise ValueError("Invalid recording prefix")
        motion = None
        if args.imu != "off":
            from x5_motion import read_motion
            try:
                motion = read_motion(args.source, n)
            except ValueError as exc:
                if args.imu == "require":
                    raise
                report["imu_rejected"] = str(exc)
        grid = list(range(0, stop, args.step))
        indices = grid if motion is None else [i for i in motion.select(args.step) if i < stop]
        if len(indices) < 2:
            raise ValueError("Use a smaller step to select at least two exposures")
        report.update(source_frames=n, grid=len(grid), initial=len(indices), selected=indices,
                      motion=motion.summary if motion is not None else None, selection_s=time.perf_counter()-start)
        save()
        print(f"Selected {len(indices)} positions from {stop} source frames", flush=True)
        selected = args.out/"selected.json"
        selected.write_text(json.dumps(indices))
        prepared = args.out/"prepared"
        prepared.mkdir()
        opts = argparse.Namespace(source=args.source, indices=selected, reuse=reuse, size=1024, every=None,
                                  decoder=args.decoder, mask_mode="x5" if args.mask=="x5" else None,
                                  mask_padding=14 if args.mask=="x5" else None)
        from adaptive_walk import reconstruct
        reconstruct(args, report, motion, grid, save, unchanged, opts)
        report.update(status="accepted", through_save_s=time.perf_counter()-start)
    except Exception as exc:
        report.update(status="rejected", error=str(exc))
        raise
    finally:
        report["retained_bytes"] = usage(args.out)
        save()
    print(json.dumps({k:report[k] for k in ("status","through_save_s","retained_bytes")}), flush=True)


if __name__ == "__main__":
    main()
