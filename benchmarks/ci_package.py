"""Use the five extracted executables together without a development PATH."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import room


def snapshot(project):
    return {p.relative_to(project): hashlib.sha256(p.read_bytes()).digest()
            for p in project.rglob("*") if p.is_file()}


def exercise(binaries, root):
    frames, project, fit = (root / name for name in ("frames", "project", "fit"))
    threads = str(min(3, os.cpu_count() or 1))
    env = dict(os.environ, PATH="/usr/bin:/bin", BLOOD_THREADS=threads)

    def run(tool, *args):
        subprocess.run([binaries / tool, *args], cwd=root, env=env, check=True,
                       stdout=subprocess.DEVNULL, timeout=120)

    room.generate(frames, prefix=24, clock=True)
    run("bsfm", "spatial", "init", project, frames / "rig.json", frames)
    run("bsfm", "spatial", "solve", project, "--backend", "cpu", "--threads", threads, "--window", "5")
    initial = snapshot(project)
    run("bsfm", "spatial", "export", project, root / "run.json")
    score = room.score(root / "run.json", prefix=24, clock=True)
    if score["registered"] != 24 or not score["rmse_cm"] < 2:
        raise RuntimeError(f"Unexpected room reconstruction: {score}")

    run("bmap", project, "-o", root / "map.json", "--html", root / "map.html")
    run("bpack", root)
    run("studio", project, "--smoke", root / "ui")
    # The Finder app must discover both helpers from inside its own bundle.
    # Running the standalone tools cannot catch a missing bundled trainer.
    app = binaries.parent / "BloodSpatial Studio.app" / "Contents" / "MacOS"
    script = root / "train.json"
    script.write_text(json.dumps([
        {"op": "settings", "value": "train", "preset": "detail", "backend": "cpu",
         "pixels": 96, "steps": 4, "interval": 2, "capacity": 24000, "threads": int(threads)},
        {"op": "start"}, {"op": "wait"}, {"op": "expect", "value": "done"},
    ]))
    run(app / "studio", project, "--smoke", root / "desktop", "--script", script, "--training-root", root)
    model = root / "project-splat" / "fit"
    training = json.loads((model / "run.json").read_text())
    if (training["steps"], training["sh_degree"], training["backend"]) != (4, 3, "cpu"):
        raise RuntimeError("Studio training settings did not reach the bundled trainer")
    if not (model / "checkpoint.bspc").stat().st_size or not (model / "model.ply").stat().st_size:
        raise RuntimeError("The bundled trainer did not publish both outputs")
    # This checks the model handoff and replay, not training quality.
    run("bsplat", "train", project, fit, "--backend", "cpu", "--steps", "4", "--size", "128", "--limit", "4096")
    run("bsplat", "render", project, root / "replay", "--backend", "cpu", "--size", "128",
        "--model", fit / "model.ply")
    for path in ("map.json", "map.html", "studio.html", "ui/report.json", "fit/model.ply", "replay/run.json"):
        if not (root / path).stat().st_size:
            raise RuntimeError(f"Empty package output: {path}")
    if snapshot(project) != initial:
        raise RuntimeError("Reading the saved reconstruction changed its files")
    print("The Mac app and all five tools passed the 24-position room replay")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="installed tools ") as folder:
        exercise(Path(sys.argv[1]).resolve(strict=True), Path(folder).resolve())
