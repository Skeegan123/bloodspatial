"""Replay a single-lens edit on a prepared walk and check what it invalidated.

BASELINE holds rig.json, frames/ and result/run.json from one CPU solve
at window 5. The Phase 6A case is the 256-position house sampled every 16
source frames. Without a video, supply its source-frames.json beside rig.json.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import os
from pathlib import Path
import stat
import subprocess
from threading import Event
import time

from process_stats import rss_command
from project_reader import BINARY, Project, digest, require

WINDOW = 5


def usage(folder):
    """Logical bytes of regular files, counting each file identity once."""
    files = {}
    for directory, _, names in os.walk(folder):
        for name in names:
            try:
                st = os.stat(Path(directory)/name, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(st.st_mode):
                files[st.st_dev, st.st_ino] = st.st_size
    return sum(files.values())


def run_stage(binary, out, label, action, *args, interval=.02):
    """Wait for this child directly so the scratch sampling interval doesn't quantize fast commands."""
    project = out/"project"
    stop = Event()

    def sample_scratch():
        peak = 0
        while not stop.is_set():
            peak = max(peak, usage(project/"scratch"))
            stop.wait(interval)
        return peak

    with (out/f"{label}.log").open("x") as log, (out/f"{label}.json").open("x") as result:
        cmd = [binary, "spatial", action, project, *args]
        with rss_command(cmd) as (launch, peak), ThreadPoolExecutor(max_workers=1) as sampler:
            scratch = sampler.submit(sample_scratch)
            try:
                start = time.perf_counter()
                with subprocess.Popen(launch, stdout=result, stderr=log) as process:
                    _, status, ru = os.wait4(process.pid, 0)
                    seconds = time.perf_counter() - start
                    process.returncode = os.waitstatus_to_exitcode(status)
                    rss = peak(ru)
            finally:
                stop.set()
    cache = usage(project/"cache")
    return dict(seconds=round(seconds, 4), durable_bytes=usage(project)-cache, cache_bytes=cache,
                peak_scratch_bytes=scratch.result(), exit_code=process.returncode,
                peak_rss_bytes=rss)


def measure(binary, out, label, action, *args):
    stage = run_stage(binary, out, label, action, *args)
    if stage["exit_code"]:
        log = out/f"{label}.log"
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 4096))
            detail = stream.read().decode(errors="replace").strip()
        raise RuntimeError(f"Failed {label} ({stage['exit_code']}), see {log}: {detail}")
    row = dict(seconds=stage["seconds"], retained=stage["durable_bytes"], cache=stage["cache_bytes"],
               peak_scratch=stage["peak_scratch_bytes"], peak_rss_bytes=stage["peak_rss_bytes"])
    print(label, row, flush=True)
    return row


def poses(header):
    return [(v["name"], v["registered"], v["r"], v["t"]) for v in header["views"]]


def verify(out, baseline):
    # Read the original independently of the streaming importer. Compare
    # every ordered observation, including lens, feature index and doubles.
    with Project(out/"project") as project:
        raw = json.loads((baseline/"result/run.json").read_bytes())
        original = project.archive(0)
        points = raw.pop("points")
        require(raw == original.header and len(points) == original.count, "Import changed the report")
        require(all(a == b for a, b in zip(points, original.points(), strict=True)), "Import changed a track")
        n = len(raw["views"])
        target = n//2
        require(raw["registered"] == n and WINDOW <= target < n-WINDOW, "Expected a fully registered walk")
        capture = project.capture(project.revision(0))
        exposures, width = capture["lenses"], capture["spec"]["width"]
        require(width >= 496 and capture["spec"]["height"] >= 496, "The edited region lies outside the lens image")
        require(all(s["frame"] == 16*i and s["sensor"] == j and s["pts"] == 16*i*1001
                    and s["time_base"] == [1, 60000]
                    for i, row in enumerate(exposures) for j, s in enumerate(row)), "Incorrect X5 source clocks")
        warm, edited, clean = (project.archive(i) for i in (1, 3, 4))
        require(poses(raw) == poses(warm.header) and original.chunks == warm.chunks,
                "CPU replay changed baseline poses or point data")
        require(poses(edited.header) == poses(clean.header) and edited.chunks == clean.chunks
                and edited.header["pairs"] == clean.header["pairs"], "Edited geometry differs from clean solve")
        require(edited.header["registered"] == n and not clean.header["cache_enabled"], "Invalid replay")
        require(project.revision(2)["changed"] == [exposures[target][0]["id"]], "Unexpected lens edit")
        # Editing one lens recomputes its features and its links to WINDOW neighbors
        # on each side. The same-lens schedule has WINDOW n - WINDOW (WINDOW+1)/2 pairs.
        links = 2*(WINDOW*n - WINDOW*(WINDOW+1)//2)
        expected = (2*n-1, links-2*WINDOW, 0)
        reused = project.revision(3)["reused"]
        require((reused["features"], reused["matches"], reused["write_failures"]) == expected,
                "Unexpected cache invalidation")
        changed = [(i, j) for i, (before, after) in enumerate(zip(warm.header["views"], edited.header["views"]))
                   for j, (a, b) in enumerate(zip(before["lens_feature_keys"], after["lens_feature_keys"], strict=True))
                   if a != b]
        require(changed == [(target, 0)], "Unexpected feature key change")

        def inside(p):
            return any(o["i"] == target and o["sensor"] == 0 and 240 <= o["x"] < 496 and
                       240 <= o["y"] < 496 for o in p["obs"])
        removed = sum(inside(p) for p in points)
        require(removed > 0 and not any(inside(p) for p in edited.points()), "Mask edit was ineffective")
        require(not usage(project.cache), "Cache data remains")
        result = {"positions": n, "masked_observations_before": removed, "reused": reused}
        for k, archive in (("original", original), ("warm", warm), ("edited", edited), ("fresh", clean)):
            h = archive.header
            archive.audit()
            result[k] = dict(points=archive.count, observations=archive.observations,
                             tracks3=h["tracks3"], registered=h["registered"], peak_rss=h["peak_bytes"],
                             rejected_views=len(h["views"])-h["registered"],
                             rejected_projection=h["projection_rejected_tracks"],
                             rejected_quality=h["quality_rejected_tracks"], p95_deg=h["p95_deg"])
        return result


def replay(baseline, video, out, binary, *, threads=None):
    if threads is None:
        threads = min(8, os.cpu_count() or 1)
    out.mkdir(parents=True)
    binary = binary.resolve(strict=True)
    masks = usage(baseline/"frames/masks")
    base = dict(report=(baseline/"result/run.json").stat().st_size, result=usage(baseline/"result"),
                lens_images=usage(baseline/"frames")-masks, masks=masks, source=video.stat().st_size if video else None)
    target = len(json.loads((baseline/"rig.json").read_bytes())["frames"])//2+1
    stats = {}
    stage = partial(measure, binary, out)
    settings = ("--threads", str(threads), "--backend", "cpu", "--window", str(WINDOW))
    stats["import"] = stage("import", "init", baseline/"rig.json", baseline/"frames",
                            "--run", baseline/"result", *(["--video", video] if video else []))
    stats["warm"] = stage("warm", "solve", *settings)
    stats["mask"] = stage("mask", "mask", "--frame", str(target), "--lens", "0",
                          "--exclude", "240", "240", "256", "256")
    stats["edited"] = stage("edited", "solve", *settings)
    stats["fresh"] = stage("fresh", "solve", "--revision", "2", "--fresh", *settings)
    stats["evict"] = stage("evict", "clear-cache")
    stats["verify"] = stage("verify", "verify")
    metrics = verify(out, baseline)
    data = dict(baseline=base, stages=stats, metrics=metrics, threads=threads, binary_sha256=digest(binary),
                binary_bytes=binary.stat().st_size,
                incremental=stats["edited"]["retained"]-stats["warm"]["retained"],
                manifest=(out/"project/project.json").stat().st_size)
    (out/"measurements.json").write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps(metrics, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("video", type=Path, help="Original INSV, or - to rely on the source-frames.json sidecar")
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", type=Path, default=BINARY)
    args = parser.parse_args()
    os.umask(0o077)
    replay(args.baseline, None if str(args.video) == "-" else args.video, args.out, args.binary)


if __name__ == "__main__":
    main()
