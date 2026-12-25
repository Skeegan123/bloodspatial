"""Compare trajectories on exact X5 source frames, without giving either solver a reference."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial.distance import cdist
from scipy.spatial.transform import Rotation

from match_compare import image_index, model_files, source_rate
from project_reader import Project, require


def blood_poses(project):
    with Project(project) as w:
        h = w.archive(w.latest).header
        samples = w.capture(w.revision(w.latest))["lenses"]
    source_rate(samples)
    sensors = h["sensors"]
    require(len(sensors) == 2 and h["registered"] == len(samples), "Expected a registered dual-lens rig")
    lenses = np.array([s["r"] for s in sensors]).reshape(-1, 3, 3)
    midpoint = np.mean([-r.T @ s["t"] for r, s in zip(lenses, sensors)], axis=0)
    poses = {}
    for row, view in zip(samples, h["views"], strict=True):
        r = np.reshape(view["r"], (3, 3))
        poses[row[0]["frame"]] = (r.T @ (midpoint-view["t"]), lenses[0] @ r)
    require(len(poses) == len(samples), "Repeated exposure")
    return poses


def spirula_poses(path):
    cells = {}
    def visit(key, camera, pose, data):
        cells[key] = pose

    with model_files(path) as member, member("sparse/0/images.bin") as stream:
        frames, _ = image_index(stream, None, visit=visit)
    p = np.array([cells[t, s] for t in frames for s in (0, 1)])
    require(np.isfinite(p).all() and np.allclose(np.linalg.norm(p[:, :4], axis=1), 1, atol=1e-6),
            "Bad external camera pose")
    r = Rotation.from_quat(p[:, [1, 2, 3, 0]]).as_matrix()
    centers = -np.einsum("nji,nj->ni", r, p[:, 4:])
    return {int(t): (c, q) for t, c, q in zip(frames, centers.reshape(-1, 2, 3).mean(axis=1), r[::2])}


def fit(x, y):
    """Row-vector centers transform by s X Q + t. World-to-lens rotations transform by R Q."""
    a, b = x.mean(axis=0), y.mean(axis=0)
    u, singular, vh = np.linalg.svd((x-a).T @ (y-b))
    require(singular[1] > 1e-7*singular[0], "Insufficient motion to align trajectories")
    signs = np.array([1, 1, np.linalg.det(u @ vh)])
    q = (u*signs) @ vh
    scale = (singular @ signs) / np.square(x-a).sum()
    return q, scale, b-scale*(a @ q)


def agreement(models, reference, step):
    eligible = {t for t in reference if t % step == 0}
    frames = sorted(eligible.intersection(*models.values()))
    require(len(frames) >= 12, "Not enough common source timestamps")
    fit_rows = np.arange(len(frames)) % 2 == 0
    quarter = max(3, len(frames)//4)

    def arrays(model):
        return tuple(np.stack(column) for column in zip(*(model[t] for t in frames)))

    y, target = arrays(reference)
    span = max(cdist(y[i:i+128], y).max() for i in range(0, len(y), 128))
    require(span > 0, "Reference trajectory has no extent")
    result = {}
    for name, model in models.items():
        x, rotations = arrays(model)
        q, s, t = fit(x[fit_rows], y[fit_rows])
        errors = np.linalg.norm((s*(x @ q)+t-y)[~fit_rows], axis=1) * (100/span)
        delta = (rotations @ q - target)[~fit_rows]
        angle = np.degrees(2*np.arcsin(np.clip(np.linalg.norm(delta, axis=(1, 2))/np.sqrt(8), 0, 1)))
        q, s, t = fit(x[:quarter], y[:quarter])
        # A loop can bring the finish back into agreement while a detour still drifts.
        after = np.linalg.norm(s*(x[quarter:] @ q)+t-y[quarter:], axis=1) * (100/span)
        peak = int(np.argmax(after))
        result[name] = dict(registered=len(model), missing=len(eligible.difference(model)),
                            center_rms_percent=float(np.sqrt(np.mean(errors**2))),
                            center_median_percent=float(np.median(errors)),
                            rotation_p95_degrees=float(np.percentile(angle, 95)),
                            last_quarter_rms_percent=float(np.sqrt(np.mean(after[-quarter:]**2))),
                            worst_after_first_quarter=dict(frame=int(frames[quarter+peak]),
                                                           percent=float(after[peak])))
    return dict(reference_positions=len(reference), eligible=len(eligible), common=len(frames),
                source_range=[frames[0], frames[-1]], held_out=len(frames)//2, models=result)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("reference", type=Path, help="Spirula output or zip with numeric source frame names")
    cli.add_argument("--other", type=Path, help="Score a second Spirula reconstruction on the same anchors")
    cli.add_argument("--step", type=int, default=1, help="Restrict source indices to multiples of this step")
    cli.add_argument("--reference-pixels", action="store_true",
                     help="Score reference tracks on raw, uncropped X5 lenses from the same video")
    args = cli.parse_args()
    if args.step < 1:
        cli.error("Step must be positive")
    models = {"blood": blood_poses(args.project)}
    if args.other:
        models["spirula"] = spirula_poses(args.other)
    reference = spirula_poses(args.reference)
    result = agreement(models, reference, args.step)
    if args.reference_pixels:
        from walk_pixels import compare
        common = {t for t in reference if not t % args.step}.intersection(*models.values())
        result["reference_pixels"] = compare(args.project, args.reference, args.other, common)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
