#!/usr/bin/env python3
"""Time a non-SLAM X5 reconstruction from original video or the exact measured Blood frames."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import signal
import struct
import subprocess
import sys
import time

from PIL import Image

from engines import basename, calibrate, write_json
from project_reader import BINARY, Project, digest, require
from project_replay import usage
from rig import deadline_expired, environment, probe, stage


def output(argv):
    result = subprocess.run(list(map(str, argv)), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            errors="replace")
    require(result.returncode == 0, f"{argv[0]} failed: {result.stderr.strip()[-800:]}")
    return json.loads(result.stdout)


def lens_width(video):
    """Return the native width of two equal square video streams, ignoring cover art."""
    rows = output(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-select_streams", "v",
                   "-show_entries", "stream=width,height:stream_disposition=attached_pic", "-of", "json", video])
    shapes = [(s["width"], s["height"]) for s in rows["streams"] if not s["disposition"]["attached_pic"]]
    require(len(shapes) == 2 and shapes[0] == shapes[1] and shapes[0][0] == shapes[0][1] > 0,
            "Expected two equal square video streams")
    return shapes[0][0]


def check_clocks(blood, video, lenses, scratch):
    """Reread the recording's identity and sample clocks with the native demuxer."""
    expected = sorted(lenses, key=lambda row: row[0]["frame"])
    with scratch.open("w") as f:
        json.dump([row[0]["frame"] for row in expected], f)
    try:
        actual = output([blood, "x5", "inspect", video, "--imu", "off", "--indices", scratch])
    finally:
        scratch.unlink()
    require(actual["lenses"] == expected, "Recording or sample clock changed")


def link_capture(w, revision, root, paths, blood, selected=None):
    """Keep original frame numbers for telemetry and use the effective masks, including edits."""
    rev = w.revision(revision)
    cap, spec = w.capture(rev), w.spec(rev)
    require(cap["video"] and len(spec["sensors"]) == 2, "Expected an X5 video project")
    video = Path(cap["video"])
    check_clocks(blood, video, cap["lenses"], root/"indices.json")
    for frame, row in zip(spec["frames"], cap["lenses"], strict=True):
        if selected is not None and row[0]["frame"] not in selected:
            continue
        require(len(frame.get("masks", [])) == 2, "Both lenses need effective masks")
        for sample, mask in zip(row, frame["masks"], strict=True):
            image = sample["image"]
            name = f"cam{sample['sensor']}/{sample['frame']:08d}.png"
            for folder, source, expected in (
                ("images", Path(cap["images"])/basename(image), cap["hashes"][image]),
                ("masks", w.masks/basename(mask), Path(mask).stem),
            ):
                require(digest(source) == expected, f"Changed input in {folder} for {name}")
                path = root/folder/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.hardlink_to(source)
                paths[path] = expected
    return video, spec


def measured(project, root, blood):
    # An omission can precede later insertions. Neither the last revision
    # nor the largest previous revision necessarily contains every attempt.
    paths = {}
    with Project(project) as w:
        rev = w.revision(w.latest)
        require(rev["solution"], "Expected a saved walk")
        video, spec = link_capture(w, w.latest, root, paths, blood)
        while rev["parent"] is not None:
            if rev["kind"] == "omit":
                dropped = {o["frame"] for o in rev["omitted"]}
                previous, old = link_capture(w, rev["parent"], root, paths, blood, dropped)
                require(previous == video and old["sensors"] == spec["sensors"], "Incompatible omitted frames")
            rev = w.revision(rev["parent"])
    return video, spec, paths


def name_masks(images, masks, log):
    """sam track numbers masks by read order. The log binds that order to source frame IDs."""
    seen = re.findall(r"frame (\d+): (\d+\.jpg) -- kept ", log)
    files = sorted(images.glob("*.jpg"))
    require(files and len(files) == len(seen) and
            [p.name for p in files] == sorted(name for i, name in seen) and
            {int(i) for i, _ in seen} == set(range(len(files))), "Missing or ambiguous mask provenance")
    for i, name in seen:
        raw = masks/f"frame_{int(i):05d}.png"
        path = masks/Path(name).with_suffix(".png")
        require(raw.is_file() and not path.exists(), "Missing or duplicated mask")
        raw.rename(path)
    return [p.name for p in files]


def extract(args, root, run):
    video = args.video.resolve(strict=True)
    native = lens_width(video)
    size = 1024
    # The factory calibration needs no decoding. Two exposures are the smallest selection.
    lenses = output([args.binary, "x5", "inspect", video, "--imu", "off", "--size", size, "--limit", 2])
    spec = dict(width=size, height=size, sensors=lenses["sensors"])
    run("extract", ["sam", "extract", video, "--out", root/"images", "--sync", "--360", "off",
                    "--no-autorotate", "--skip", args.skip, "--scale", size/native,
                    "--quality", 95, "--keep", 3, "--threads", args.threads])
    names = []
    for cam in ("cam0", "cam1"):
        images, masks = root/"images"/cam, root/"masks"/cam
        name = f"mask-{cam}"
        run(name, ["sam", "track", "--model", args.model, "--detector", args.detector,
                   "--frames", images, "--out", masks, "--mask-mode", "image", "--remove-prompted",
                   "--text", "tourist; visitor; pedestrian; photographer; child; person; hand; backpack; "
                   "selfie stick; shadow of person", "--neg-text", "painting; statue; poster",
                   "--feature-text", "sky; cloud", "--dilate-ratio", 0.05, "--cpu-threads", args.threads])
        names.append(name_masks(images, masks, (args.output/(name+".log")).read_text()))
        with Image.open(images/names[-1][0]) as image:
            require(image.size == (size, size), "Unexpected frame resolution")
    require(names[0] == names[1], "Unsynchronized lenses")
    # sam mask intersects existing <stem>.png files. Only after this step
    # give SfM its unambiguous <image-name>.png convention.
    run("border", ["sam", "mask", root/"images", "--out", root/"masks", "--shrink", 0])
    for cam, files in enumerate(names):
        folder = root/"masks"/f"cam{cam}"
        for name in files:
            path = folder/(name+".png")
            require(not path.exists(), "Unexpected additional mask after border intersection")
            (folder/Path(name).with_suffix(".png")).rename(path)
    return video, spec, {}


def benchmark(args):
    dest = args.output
    binary = args.spirula.resolve(strict=True) if args.spirula else None
    root = dest/"inputs"
    dest.mkdir(parents=True, exist_ok=False)
    root.mkdir()
    env = dict(os.environ, SS_LANG="en")
    report = dict(status="incomplete", mode="video" if args.video else "measured", reader_sha256=digest(args.binary),
                  environment=environment(True), stages=[])
    if binary:
        report.update(build=probe([binary, "--help"]).splitlines()[0], binary_sha256=digest(binary))
    if args.video:
        report["mask_model_sha256"] = digest(args.model)
        report["detector_sha256"] = digest(args.detector)
    start = time.monotonic()

    def checkpoint():
        report["elapsed_s"] = time.monotonic()-start
        pending = dest/"measurements.tmp"
        write_json(pending, report)
        pending.replace(dest/"measurements.json")

    def run(name, argv):
        report["stage"] = name
        checkpoint()
        try:
            row = stage(name, [binary, *argv], dest, env, start + args.timeout)
        except RuntimeError:
            record = dest/(name+".json")
            if record.is_file():
                report["stages"].append(json.loads(record.read_text()))
            raise
        report["stages"].append(row)

    try:
        video, spec, paths = extract(args, root, run) if args.video else measured(args.project, root, args.binary)
        if paths:
            hashes = {str(p.relative_to(root)): value for p, value in paths.items()}
            write_json(dest/"hashes.json", hashes)
            report["input_sha256"] = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        report["camera_fit"] = calibrate(spec, root, masked=True, dual_fisheye=True)
        count = sum(1 for p in (root/"images").glob("cam0/*"))
        if args.project:
            require(len(paths) == 4*count, "Incomplete measured rig")
        report.update(positions=count, preparation_s=time.monotonic()-start)
        if args.prepare_only:
            report.update(status="prepared")
            print(f"Prepared {count} rig positions in {root}. Check hashes.json after transfer.")
            return
        run("auto", ["sfm", "auto", root/"images", "-o", dest/"result", "--manifest", root/"spirula.json",
                     "--quality", args.quality, "--max-image-size", spec["width"], "--threads", args.threads,
                     "--decode-threads", args.threads, "--masks", root/"masks", "--telemetry", video,
                     "--pairs", "prefilter"])
        report["through_save_s"] = time.monotonic()-start
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        report["driver_peak_bytes"] = peak*(1 if sys.platform == "darwin" else 1024)
        report["peak_child_bytes"] = max(row["peak_rss_bytes"] for row in report["stages"])
        with (dest/"auto.log").open(errors="replace") as stream:
            require(any(f"Masks matched: {2*count}/{2*count} images" in line for line in stream),
                    "Spirula did not confirm all masks")
        require(all(digest(p) == expected for p, expected in paths.items()), "Input modified during run")
        components = {}
        for path in sorted((dest/"result"/"sparse").glob("*/images.bin")):
            with path.open("rb") as f:
                components[path.parent.name], = struct.unpack("<Q", f.read(8))
        require(components.get("0"), "No main model")
        report.update(status="completed", images_per_component=components)
    finally:
        report["retained_bytes"] = usage(dest)
        if args.project:
            report["linked_input_bytes"] = usage(root/"images")+usage(root/"masks")
        checkpoint()
    print(json.dumps(report, indent=2))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path, help="New private directory on the project volume")
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--spirula", type=Path)
    action.add_argument("--prepare-only", action="store_true",
                        help="Prepare and hash a project's inputs for reconstruction on another machine")
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--project", type=Path, help="Use the project's images and masks, including omissions")
    group.add_argument("--video", type=Path, help="Extract from a dual-video X5 INSV using Spirula")
    cli.add_argument("--binary", type=Path, default=BINARY,
                     help="Native bsfm used only to read the recording's calibration and clocks")
    cli.add_argument("--model", type=Path, help="Local SAM 2.1 Base+ weights for --video")
    cli.add_argument("--detector", type=Path, help="Local Grounding DINO Base weights for --video")
    cli.add_argument("--skip", type=int, default=15, help="Interval in source frames for --video")
    cli.add_argument("--threads", type=int, default=8)
    cli.add_argument("--quality", choices=["low", "medium", "high", "extreme"], default="high")
    cli.add_argument("--timeout", type=int, default=86400, help="Total seconds available for all stages")
    args = cli.parse_args()
    if args.prepare_only and not args.project:
        cli.error("--prepare-only requires --project")
    if any(bool(v) != bool(args.video) for v in (args.model, args.detector)):
        cli.error("Supply --model and --detector together with --video only")
    if min(args.skip, args.threads, args.timeout) < 1:
        cli.error("Intervals, threads and timeout must be positive")
    try:
        args.binary = args.binary.resolve(strict=True)
    except OSError as exc:
        cli.error(str(exc))
    args.output = args.output.absolute()
    os.umask(0o077)
    signal.signal(signal.SIGALRM, deadline_expired)
    benchmark(args)


if __name__ == "__main__":
    main()
