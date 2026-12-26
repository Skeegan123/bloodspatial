"""Measure a fresh native video walk and verify any saved project separately.

The sampler follows only the launched process and its descendants. RSS is
sampled concurrently and can double-count shared pages. A process that exits
between samples may only contribute to the separate wait4 high-water mark.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
import time

from process_stats import rss_command
from project_reader import BINARY, digest
from project_replay import usage


def tree(root, table, *, timer=False):
    """Return the simultaneous resident bytes of the root and its descendants."""
    children = {}
    sizes = {}
    for pid, parent, kib in table:
        children.setdefault(parent, []).append(pid)
        sizes[pid] = kib * 1024
    if root not in sizes:
        return None
    if timer:
        # GNU time is the process we wait for. Its only child is the CLI.
        if len(children.get(root, ())) != 1:
            return None
        root = children[root][0]
    members = {root}
    pending = [root]
    for parent in pending:
        for pid in children.get(parent, ()):
            if pid not in members:
                members.add(pid)
                pending.append(pid)
    return dict(rss_bytes=sum(sizes[p] for p in members), root_bytes=sizes[root], processes=len(members))


def process_table():
    result = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss="])
    return [tuple(map(int, line.split())) for line in result.splitlines() if line.strip()]


def sample_memory(pid, walk, log, stop, start, interval):
    stages = {}
    errors = 0
    # These are progress markers, not disjoint timers. The last stage
    # includes the final fusion worker and the subsequent save.
    prefixes = {b"Tracking ": "tracking", b"Selected ": "preparation", b"Round ": "mapping",
                b"Solving section": "sections", b"Solving loop": "loops",
                b"Connecting measured ": "graph", b"Checking additional ": "revisit"}
    stage = "startup"
    with log.open("rb") as progress:
        while not stop.is_set():
            now = time.monotonic()
            try:
                sample = tree(pid, process_table(), timer=sys.platform != "darwin")
            except (OSError, subprocess.SubprocessError, ValueError):
                # A transient fork failure under memory pressure must not
                # erase earlier observations or the worker's exit status.
                errors += 1
                sample = None
            if sample is None:
                stop.wait(interval)
                continue
            for line in progress:
                for prefix, label in prefixes.items():
                    if line.startswith(prefix):
                        stage = label
                        break
            if any((walk/"project/scratch").glob(".spatial-*/fused.json")):
                stage = "fusion_and_save"
            sample["seconds"] = now-start
            row = stages.setdefault(stage, dict(samples=0))
            row["samples"] += 1
            row["last"] = sample
            if row["samples"] == 1 or row["peak"]["rss_bytes"] < sample["rss_bytes"]:
                row["peak"] = sample
            stop.wait(max(0, now+interval-time.monotonic()))
    return stages, errors


def sample_disk(walk, stop, interval):
    peak = scratch = errors = 0
    while not stop.is_set():
        now = time.monotonic()
        try:
            peak = max(peak, usage(walk))
            scratch = max(scratch, usage(walk/"project/scratch"))
        except OSError:
            errors += 1
        stop.wait(max(0, now+interval-time.monotonic()))
    return peak, scratch, errors


def seconds(value):
    x = float(value)
    if not math.isfinite(x) or not .01 <= x <= 3600:
        raise argparse.ArgumentTypeError("Expected a sampling interval from 0.01 to 3600 seconds")
    return x


def measure(binary, video, output, options, interval, disk_interval):
    binary = binary.resolve(strict=True)
    video = video.resolve(strict=True)
    # Fail before a long solve if the caller cannot inspect process sizes.
    process_table()
    output.mkdir(mode=0o700)
    walk = output/"walk"
    log = output/"walk.log"
    summary = dict(binary_sha256=digest(binary), binary_bytes=binary.stat().st_size,
                   options=options, threads=os.getenv("BLOOD_THREADS"),
                   rss_interval_s=interval, disk_interval_s=disk_interval)
    stop = Event()
    command = [binary, "walk", video, walk, *options]
    with log.open("xb") as stream, rss_command(command) as (launch, high_water), ThreadPoolExecutor(2) as pool:
        start = time.monotonic()
        with subprocess.Popen(launch, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream) as process:
            try:
                memory = pool.submit(sample_memory, process.pid, walk, log, stop, start, interval)
                disk = pool.submit(sample_disk, walk, stop, disk_interval)
                _, status, ru = os.wait4(process.pid, 0)
                elapsed = time.monotonic()-start
                process.returncode = os.waitstatus_to_exitcode(status)
                try:
                    peak = high_water(ru)
                except (OSError, ValueError):
                    peak = None
            finally:
                stop.set()
    stages, rss_errors = memory.result()
    peak_disk, scratch, disk_errors = disk.result()
    try:
        retained, project = usage(walk), usage(walk/"project")
        peak_disk = max(peak_disk, retained)
    except OSError:
        disk_errors += 1
        retained = project = None
    summary.update(exit_code=process.returncode, wall_s=elapsed, peak_process_bytes=peak,
                   sampled_tree_bytes=max((v["peak"]["rss_bytes"] for v in stages.values()), default=None),
                   sampled_disk_bytes=peak_disk, sampled_scratch_bytes=scratch,
                   sample_errors=dict(rss=rss_errors, disk=disk_errors, high_water=int(peak is None)),
                   retained_bytes=retained, project_bytes=project, stages=stages)
    if process.returncode == 0 and "--preview-only" not in options:
        with (output/"verify.log").open("xb") as f:
            start = time.monotonic()
            check = subprocess.run([binary, "spatial", "verify", walk/"project"], stdout=f, stderr=f)
            summary.update(verify_s=time.monotonic()-start, verify_exit=check.returncode)
    (output/"resources.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--interval", type=seconds, default=.5)
    parser.add_argument("--disk-interval", type=seconds, default=10)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path, help="Fresh directory inside a reserved experiment")
    parser.add_argument("options", nargs=argparse.REMAINDER, help="Remaining bsfm walk flags")
    args = parser.parse_args()
    os.umask(0o077)
    summary = measure(args.binary, args.video, args.output, args.options, args.interval, args.disk_interval)
    print(json.dumps(summary, indent=2))
    if summary["exit_code"] or summary.get("verify_exit"):
        raise SystemExit(f"Walk or verification failed, see {args.output}")


if __name__ == "__main__":
    main()
