"""Serial long-walk replay. Prefixes share all prepared images and the source clock sidecar."""
import argparse
import json
import os
from pathlib import Path

from project_reader import BINARY, Project, Report, digest, require
from project_replay import run_stage


def verify_export(project, path):
    """Read the derived report back without loading all observations in memory."""
    report = Report(path)
    with Project(project) as w:
        archive = w.archive(w.latest)
        require(report.header == archive.header, "Export changed the camera or pair table")
        for i, (stored, exported) in enumerate(zip(archive.points(), report.points(), strict=True)):
            require(stored == exported, f"Changed exported track {i}")
        return archive.count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prep", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--window", type=int, default=5)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--no-export", action="store_true")
    parser.add_argument("--loops", action="store_true", help="Search for a verified nonlocal revisit")
    parser.add_argument("--windows-from", type=Path, help="Keep the source windows of an earlier rejection")
    args = parser.parse_args()
    os.umask(0o077)
    binary = args.binary.resolve(strict=True)
    prep, out = args.prep, args.out
    out.mkdir(exist_ok=True, parents=True)
    project = out / "project"
    require(not project.exists() and not (out/"measurements.json").exists(), "Choose a fresh destination")
    rig = prep/"rig.json"
    images = prep/"frames" if (prep/"frames").is_dir() else prep
    spec = json.loads(rig.read_bytes())
    if args.limit is not None:
        require(2 <= args.limit <= len(spec["frames"]), "Invalid prefix")
        spec["frames"] = spec["frames"][:args.limit]
        rig = out/"rig.json"
        with rig.open("x") as f:
            json.dump(spec, f)
        if (prep/"source-frames.json").exists():
            os.link(prep/"source-frames.json", out/"source-frames.json")
    inputs = {}
    for frame in spec["frames"]:
        for name in frame["images"]:
            st = (images/name).stat()
            inputs[st.st_dev, st.st_ino] = st.st_size
    stats = dict(positions=len(spec["frames"]), distinct_images=len(inputs), image_bytes=sum(inputs.values()),
                 binary_sha256=digest(binary), binary_bytes=binary.stat().st_size,
                 window=args.window, threads=args.threads,
                 loops=args.loops, stages={})

    def stage(action, *options):
        row = run_stage(binary, out, action, action, *options, interval=.05)
        stats["stages"][action] = row
        print(action, row, flush=True)
        (out/"measurements.json").write_text(json.dumps(stats, indent=2)+"\n")
        if row["exit_code"]:
            if action == "solve" and (out/"solve.json").stat().st_size:
                os.link(out/"solve.json", out/"poses.json")
            raise SystemExit(f"Failed {action}, see {out}/{action}.log")

    stage("init", rig, images, *(["--video",args.video] if args.video else []))
    stage("solve", "--backend", "cpu", "--threads", str(args.threads),
          "--window", str(args.window), "--all-sections", *(["--loops"] if args.loops else []),
          *(["--windows-from", args.windows_from] if args.windows_from else []))
    stage("poses")
    stage("verify", "--revision", "1")
    with Project(project) as w:
        a = w.archive(1)
        stats.update(points=a.count, observations=a.observations,
                     registered=a.header["registered"], tracks3=a.header["tracks3"], p95_deg=a.header["p95_deg"],
                     native_peak=a.header.get("walk", {}).get("child_peak_bytes", a.header["peak_bytes"]))
        track = a.count - 1
    stage("track", str(track))
    if not args.no_export:
        stage("export", out/"run.json")
        stats["export_bytes"] = (out/"run.json").stat().st_size
        stats["verified_export_tracks"] = verify_export(project, out/"run.json")
    (out/"measurements.json").write_text(json.dumps(stats, indent=2)+"\n")


if __name__ == "__main__":
    main()
