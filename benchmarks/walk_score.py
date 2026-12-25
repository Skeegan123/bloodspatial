"""Score a saved dense house reconstruction on unused pairs from the original selection."""
import argparse
import json
from pathlib import Path

import numpy as np

from engines import matches_calibration
from geometry import alignment, angles, rig_poses, score_bearings, span
from project_reader import Project, Report, require


def score(project, original, bearings):
    ref = Report(original/"run.json").header
    with Project(project) as w:
        arc = w.archive(w.latest)
        cap = w.capture(w.revision(w.latest))
        h = arc.header
        summary = arc.summary
    spec = cap["spec"]
    frames = {tuple(v["images"]): i for i, v in enumerate(h["views"])}
    with np.load(bearings, allow_pickle=False) as data:
        require(matches_calibration(spec, data["calibration_sha256"]) and h["sensors"] == ref["sensors"],
                "Mismatched calibration")
        names = data["images"].tolist()
        require(names == [v["images"] for v in ref["views"]], "Unexpected bearing order")
        require(np.array_equal(data["image_sha256"], [[cap["hashes"][n] for n in row] for row in names]),
                "Bearing archive image identity mismatch")
        selected = [frames[tuple(row)] for row in names]
        index = {i: k for k, i in enumerate(selected)}
        shared = [h["views"][i] for i in selected]
        # Include every attempt, even an unsuccessful bridge, retry or return search.
        used = [dict(a=index[p["a"]], b=index[p["b"]]) for p in h["pairs"]
                if p["a"] in index and p["b"] in index]
        search = h["walk"].get("loops")
        if search:
            scouts = [i for i in search["slots"] if i in index]
            used.extend(dict(a=index[a], b=index[b]) for a in scouts for b in scouts
                        if b-a >= search["min_gap"])
        dense = dict(h, views=shared, pairs=used)
        held = score_bearings(dense, data, [ref])
        baseline = score_bearings(ref, data, [dense])
    _, x = rig_poses(ref["views"])
    consistency, _, _ = alignment(shared, ref["views"], span(x))
    rotations, centers = rig_poses(h["views"])
    steps = np.linalg.norm(np.diff(centers, axis=0), axis=1)
    turns = angles(rotations[1:], rotations[:-1])
    cuts = []
    for row in h["walk"]["joins"]:
        k = row["cut"]-1
        neighbors = steps[max(k-8,0):k+9]
        cuts.append(dict(right_index=k+1, rotation_deg=float(turns[k]),
                         step_over_local_median=float(steps[k]/max(1e-12, np.median(neighbors))),
                         crossing3=summary["crossing3"][k]))
    ok = all(held[k]["evaluated"] > 0 and held[k]["median_deg"] <= .20 and held[k]["p90_deg"] <= .50
             for k in ("short", "long"))
    return dict(registered=h["registered"], rejected_views=len(h["views"])-h["registered"],
                input_sections_rejected_quality=h["quality_rejected_tracks"],
                input_sections_rejected_projection=h["projection_rejected_tracks"],
                fusion=h["walk"]["fusion"], min_crossing3=min(summary["crossing3"]),
                cut_diagnostics=cuts, pose_consistency=consistency,
                dense_held_out=held, baseline_held_out=baseline, meets_house_targets=ok)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("original", type=Path)
    cli.add_argument("bearings", type=Path)
    args = cli.parse_args()
    print(json.dumps(score(args.project, args.original, args.bearings), indent=2, allow_nan=False))
