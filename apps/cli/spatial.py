#!/usr/bin/env python3
"""Import, inspect and revise a private BloodSpatial project."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
from workspace import (BINARY, MAX_IMAGE, MAX_METADATA_BYTES, MAX_THREADS, Workspace, bounded,
                       directory, mask_pixels, read, require)


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)

    def action(name, description, revision=True):
        sub = commands.add_parser(name, help=description)
        sub.add_argument("project", type=Path)
        if revision:
            sub.add_argument("--revision", type=int, help="Input revision (default latest)")
        return sub

    init = action("init", "Reference prepared inputs and optionally ingest a saved rig solution", False)
    init.add_argument("--run", type=Path, help="Directory with a schema 2 run.json")
    init.add_argument("--cache-mib", type=int, default=512, help="Retained native cache budget, 0 disables")
    insert = action("insert", "Import a superset of the rig and inherit existing edits")
    for command in (init, insert):
        command.add_argument("rig", type=Path)
        command.add_argument("images", type=Path)
        command.add_argument("--video", type=Path, help="Original INSV for timestamp recovery or verification")

    action("history", "List committed revisions and their parents", False)
    info = action("info", "Show provenance and geometry summary, optionally for one frame")
    info.add_argument("--frame", type=int, help="One-based frame number")
    track = action("track", "Read one landmark and its source samples")
    track.add_argument("index", type=int, help="Zero-based landmark index")
    mask = action("mask", "Save a one-lens mask edit without solving")
    mask.add_argument("--frame", type=int, required=True, help="One-based rig frame, as displayed in Studio")
    mask.add_argument("--lens", type=int, required=True, help="Zero-based sensor slot")
    region = mask.add_mutually_exclusive_group(required=True)
    region.add_argument("--png", type=Path, help="Working-resolution mask (white keeps pixels)")
    region.add_argument("--exclude", type=int, nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"),
                        help="Exclude a rectangle in local lens pixels, starting at zero")
    solve = action("solve", "Append a checked reconstruction to this project")
    solve.add_argument("--binary", type=Path, default=BINARY)
    solve.add_argument("--backend", choices=("cpu", "metal", "vulkan", "auto"), default="cpu")
    solve.add_argument("--threads", type=int, default=min(8, MAX_THREADS))
    solve.add_argument("--window", type=int, default=5)
    solve.add_argument("--detector", choices=("default", "standard", "adaptive", "detail"), default="default")
    solve.add_argument("--fresh", action="store_true", help="Bypass the native cache for this solve")
    solve.add_argument("--all-sections", action="store_true",
                       help="Finish local diagnostics even if a section cannot register the entire walk")
    solve.add_argument("--loops", action="store_true",
                       help="Try one geometrically verified revisit on a long dual-lens walk")
    solve.add_argument("--windows-from", type=Path, help="Retain source intervals from a rejected --all-sections solve")
    action("poses", "Read the registered camera trajectory, joins and attempted pairs")
    verify = action("verify", "Check all revision data, or one revision if selected")
    verify.add_argument("--offline", action="store_true", help="Skip external image and video checks")
    export = action("export", "Write a derived schema 2 report outside the project")
    export.add_argument("output", type=Path)
    export.add_argument("--align-floor", action="store_true",
                        help="Transform cameras and points together into the fitted Z-up frame")
    action("clear-cache", "Evict disposable descriptors and matches", False)
    return cli


def run(args):
    action = args.action
    if action == "init":
        # Make an interrupted or rejected import retryable at the same path.
        dest = args.project.absolute()
        require(not dest.exists() and not dest.is_symlink(), "Choose a new project path")
        with tempfile.TemporaryDirectory(dir=directory(dest.parent, create=True)) as tmp:
            with Workspace(Path(tmp)/"project", create=True, budget=args.cache_mib) as w:
                first = w.import_rig(args.rig, args.images, video=args.video, run=args.run)
                w.root.rename(dest)
                return first
    with Workspace(args.project) as w:
        if action == "history":
            return [w.revision(i) for i in range(w.latest+1)]
        if action == "clear-cache":
            return dict(cache_bytes=w.trim(clear=True))
        number = w.latest if args.revision is None else args.revision
        if action == "verify":
            numbers = range(w.latest+1) if args.revision is None else [number]
            return [w.verify(i, images=not args.offline) for i in numbers]
        if action == "insert":
            return w.import_rig(args.rig, args.images, video=args.video, parent=number)
        if action == "solve":
            settings = {k: getattr(args, k) for k in ("window", "threads", "detector", "backend")}
            if args.loops:
                settings["loops"] = True
            previous = json.loads(read(args.windows_from, MAX_METADATA_BYTES)) if args.windows_from else None
            evidence = {}
            try:
                return w.solve(number, args.binary, settings, fresh=args.fresh, evidence=evidence,
                               all_sections=args.all_sections, previous=previous)
            except (ValueError, OSError, subprocess.CalledProcessError) as exc:
                if evidence:
                    print(json.dumps(dict(evidence, status="rejected", reason=str(exc)), allow_nan=False))
                raise
        if action == "export":
            w.export(number, args.output, align_floor=args.align_floor)
            return dict(output=str(args.output), revision=number)
        rev = w.revision(number)
        capture = w.capture(rev)
        frames = capture["lenses"]
        if action == "poses":
            h = w.archive(number).header
            views = [dict(name=v["name"], registered=v["registered"], r=v.get("r"), t=v.get("t"),
                          frame=row[0]["frame"], pts=row[0]["pts"], time_base=row[0]["time_base"])
                     for row, v in zip(frames, h["views"], strict=True)]
            return dict(h.get("walk", {}), status="accepted", views=views, sensors=h["sensors"],
                        pairs=h.get("pairs", []), registered=sum(v["registered"] for v in views), revision=number)
        if action == "track":
            point = w.archive(number).point(args.index)
            for o in point["obs"]:
                o["sample"] = frames[o["i"]][o["sensor"]]
            return point
        if action == "info":
            result = dict(revision=rev, frames=len(frames), cache_mib=w.info["cache_mib"])
            if rev["solution"]:
                archive = w.archive(number)
                summary = archive.buffers(summary_only=True)[2]
                result["ground"] = archive.ground
                result["summary"] = {k: v for k, v in summary.items() if not isinstance(v, list)}
            if args.frame is not None:
                result["samples"] = frames[bounded(args.frame, 1, len(frames), "Frame")-1]
            return result
        frame = bounded(args.frame, 1, len(frames), "Frame")
        lens = bounded(args.lens, 0, len(frames[frame-1])-1, "Sensor")
        width, height = capture["spec"]["width"], capture["spec"]["height"]
        if args.png:
            pixels = mask_pixels(read(args.png, MAX_IMAGE), (width, height))
        else:
            x, y, dx, dy = args.exclude
            bounded(x, 0, width-1, "X")
            bounded(y, 0, height-1, "Y")
            bounded(dx, 1, width-x, "Width")
            bounded(dy, 1, height-y, "Height")
            pixels = bytearray(w.mask(rev, frame-1, lens))
            for i in range(y, y+dy):
                pixels[i*width+x:i*width+x+dx] = bytes(dx)
        return w.edit(number, frame, {lens: bytes(pixels)})


if __name__ == "__main__":
    os.umask(0o077)
    cli = parser()
    try:
        print(json.dumps(run(cli.parse_args()), allow_nan=False, indent=2))
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError, OverflowError) as exc:
        cli.error(str(exc))
