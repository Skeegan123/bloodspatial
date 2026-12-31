"""Manual end-to-end check of one lens correction and a masked fallback."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

import numpy as np
from PIL import Image

import room


def require(ok, message):
    if not ok:
        raise ValueError(message)


def matching(report):
    # The publication pass recounts shared tracks after re-triangulation.
    return [{k: v for k, v in pair.items() if k != "shared_tracks"}
            for pair in report["pairs"]]


def compare(binary, root, spec, masked):
    prefix = "masked" if masked else "overlap"
    config = root / (prefix + ".json")
    config.write_text(json.dumps(spec), encoding="utf-8")
    reports, scores = [], []
    for mode in ("fixed", "refined"):
        out = root / (prefix + "-" + mode)
        cmd = [binary, "rig", config, root / "images", out, "--window", "5",
               "--project-masks", root / "masks", "--backend", "cpu"]
        if mode == "refined":
            cmd.append("--refine-lenses")
        subprocess.run(cmd, check=True, env=dict(os.environ, BLOOD_THREADS="8"))
        path = out / "run.json"
        report = json.loads(path.read_bytes())
        metrics = room.score(path, variant="oblique", clock=True, source_frames=root / "images" / "source-frames.json")
        print(prefix, mode, json.dumps(dict(
            **metrics, points=len(report["points"]), tracks3=report["tracks3"],
            rejected={k: v for k, v in report.items() if k.endswith("_rejected_tracks")},
            stereo=report.get("stereo")), allow_nan=False))
        reports.append(report)
        scores.append(metrics)
    fixed, trial = reports
    require(matching(fixed) == matching(trial), "Different matching budget")
    if masked:
        require(not trial["stereo"]["accepted"], "Accepted a calibration without overlap")
        for key in ("sensors", "views", "pairs", "points"):
            require(fixed[key] == trial[key], f"Fallback changed {key}")
        return

    before, after = scores
    require(trial["stereo"]["accepted"], "Missed the injected calibration error")
    require(abs(after["scale"] - 1) < min(.02, abs(before["scale"] - 1)),
            "Failed to recover the known translation scale")
    require(after["rmse_cm"] < 2 and after["p95_rotation_deg"] < min(.5, before["p95_rotation_deg"])
            and after["all3"]["median_cm"] < 5, "Generated room regressed")
    require(len(trial["points"]) >= .995 * len(fixed["points"])
            and trial["tracks3"] >= .995 * fixed["tracks3"], "Lost landmark support")
    for lens, truth in zip(trial["sensors"], room.sensors(), strict=True):
        require(lens["r"] == truth["r"] and lens["t"] == truth["t"], "Mount changed")
        require(max(abs(lens[k] - truth[k]) for k in ("cx", "cy")) < .03,
                "Incorrect recovered principal point")


def check(binary, root):
    root.mkdir()
    # Two 864 px Mei images, 35 mm between centers. Only the scorer sees
    # the analytic camera path. Both arms see the same biased calibration.
    with patch.multiple(room, SIDE=864, FOCALS=(742.9, 726.7), HALF=.0175):
        images = root / "images"
        room.generate(images, variant="oblique", clock=True)
        spec = json.loads((images / "rig.json").read_bytes())
        for lens, (dx, dy) in zip(spec["sensors"], [(.68, .25), (.56, -.11)], strict=True):
            lens["cx"] -= dx
            lens["cy"] -= dy
            lens["fx"] *= 1.0008
            lens["fy"] *= 1.0008
        masks = root / "masks"
        masks.mkdir()
        compare(binary, root, spec, False)
        y, x = np.indices((room.SIDE, room.SIDE)) + .5 - room.SIDE / 2
        mask = Image.fromarray(np.uint8(x*x + y*y < 335**2) * 255)
        for frame in spec["frames"]:
            frame["masks"] = frame["images"]
            for name in frame["images"]:
                mask.save(masks / name)
        compare(binary, root, spec, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    check(args.binary.resolve(strict=True), args.new_directory)
