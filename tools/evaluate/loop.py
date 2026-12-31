"""Render a closed walk with known geometry or score a saved reconstruction.

The solver sees only rendered images and calibration. Keep the positions,
rotations, wall textures and scoring here. All distances use meters.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

from insp import FOCALS, SIDE, render, rotation

COUNT = 81


def path(variant="loop", count=COUNT):
    phase = np.linspace(0, 2*np.pi, count)
    if variant == "oblique":
        # A second route for evaluating generalization. Vary the speed,
        # roll and pitch without asking the solver to model rolling shutter.
        a = phase + .22*np.sin(phase)
        position = np.column_stack([1.1*np.sin(a), .42*np.cos(2*a), 1.85*np.cos(a)])
        orientation = []
        for t in a:
            pitch, roll = .28*np.sin(t+.4), .16*np.cos(3*t)
            c, s = np.cos(pitch), np.sin(pitch)
            p = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
            c, s = np.cos(roll), np.sin(roll)
            r = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
            orientation.append(r @ p @ rotation(12*np.cos(t) + 2*t))
        return position, np.array(orientation)
    position = np.column_stack([1.7*np.sin(phase), .22*np.sin(3*phase), 1.4*np.cos(phase)])
    # Finish at the same position facing a slightly different way.
    orientation = np.array([rotation(10*np.sin(a) + a) for a in phase])
    return position, orientation


def write_truth(file, variant="loop", count=COUNT):
    """Save the exact sensor trajectories separately from the solver inputs."""
    position, orientation = path(variant, count)
    images = np.array([[filename(variant, i, j, count) for j in range(2)] for i in range(count)])
    rotations = np.stack([orientation, np.diag([-1., 1., -1.]) @ orientation], axis=1)
    offsets = np.einsum("si,nij->nsj", [[0., 0., .016], [0., 0., -.016]], orientation)
    with file.open("xb") as output:
        np.savez(output, images=images, rotations=rotations, centers_m=position[:, None]+offsets,
                 room_half_extent_m=np.full(3, 3.))


def filename(variant, i, j, count=COUNT):
    # Distinct names prevent using another route's reference by mistake.
    prefix = "" if variant == "loop" else f"{variant}-"
    if count != COUNT:
        prefix += f"{count}-"
    return f"{prefix}{i:03}-{j}.png"


def generate(root, variant="loop", count=COUNT):
    root.mkdir(parents=True)
    rng = np.random.default_rng(1931 if variant == "loop" else 8039)
    noise = rng.random((6, 800, 800))
    # Central vertical or horizontal strips of all six faces have much
    # fainter detail. Leave hard edges outside the scored inner region.
    contrast = np.full((1, 800, 1), 480.)
    contrast[:, 264:528] = 82.
    walls = np.clip((gaussian_filter(noise, (0, 1.2, 1.2)) - .5)*contrast + 128, 0, 255)
    frames, sensors = [], []
    for j, focal in enumerate(FOCALS):
        sign = 1-2*j
        sensors.append(dict(model="mei", xi=2., fx=focal, fy=focal, cx=SIDE/2, cy=SIDE/2,
                            max_angle_deg=97., d=[0.]*13, r=[sign,0,0,0,1,0,0,0,sign], t=[0,0,-.016]))
    for i, (position, orientation) in enumerate(zip(*path(variant, count))):
        names = []
        for j in range(2):
            names.append(filename(variant, i, j, count))
            pixels = render(walls, position, orientation, j)
            if variant == "oblique":
                gain = 1 + .12*np.sin(.18*i + .4*j)
                pixels = np.clip(pixels*gain + rng.normal(0, 1.5, pixels.shape), 0, 255).astype(np.uint8)
            Image.fromarray(pixels).save(root/names[-1])
        frames.append(dict(name=str(i), images=names))
    spec = dict(width=SIDE, height=SIDE, sensors=sensors, frames=frames)
    (root/"rig.json").write_text(json.dumps(spec, indent=2)+"\n")


def score(file, variant="loop", count=COUNT, prefix=None):
    run = json.loads(file.read_bytes())
    views = run["views"]
    # A prefix ends at its real position on the original path. Never refit
    # it to a complete, shorter loop.
    truth, orientation = (a[:prefix] for a in path(variant, count))
    if any(v["images"] != [filename(variant, i, j, count) for j in range(2)] for i, v in enumerate(views)):
        raise ValueError("Rendered images do not match the requested route")
    if [v["name"] for v in views] != [str(i) for i in range(len(truth))] or not all(v["registered"] for v in views):
        raise ValueError(f"Expected {len(truth)} ordered poses, got {run['registered']} registered")
    rotation_est = np.reshape([v["r"] for v in views], (-1, 3, 3))
    centers = np.array([-r.T@v["t"] for r, v in zip(rotation_est, views)])
    # Least-squares similarity using centers only, never a separate fit per segment.
    a, b = centers-centers.mean(0), truth-truth.mean(0)
    u, s, vt = np.linalg.svd(a.T@b)
    signs = np.array([1, 1, np.linalg.det(u@vt)])
    r = (u*signs) @ vt
    scale = (s@signs) / (a*a).sum()
    def align(x):
        return (x-centers.mean(0))@r*scale + truth.mean(0)
    aligned = align(centers)
    angles = np.degrees(np.arccos(np.clip(
        (np.sum((rotation_est@r)*orientation, axis=(1, 2))-1)/2, -1, 1)))
    points = [p for p in run["points"] if len(p["obs"]) >= 3]
    xyz = align(np.array([p["xyz"] for p in points]).reshape(len(points), 3))
    excess = np.abs(xyz)-3
    err = np.where(excess.max(1) <= 0, -excess.max(1), np.linalg.norm(np.maximum(excess, 0), axis=1))
    # UV[0] is the first remaining coordinate after deleting the face normal.
    faint = np.abs(np.where(excess.argmax(1) == 0, xyz[:, 1], xyz[:, 0])) < .85
    def surface(errors):
        return dict(points=len(errors), within_10cm=int((errors<=.10).sum()),
                    median_cm=float(np.median(errors))*100 if len(errors) else None)
    endpoint = aligned[-1]-aligned[0]
    target = truth[-1]-truth[0]
    return dict(registered=len(centers), scale=scale,
                rmse_cm=100*np.sqrt(np.mean(np.sum((aligned-truth)**2, axis=1))),
                closure_cm=100*np.linalg.norm(endpoint), target_gap_cm=100*np.linalg.norm(target),
                endpoint_error_cm=100*np.linalg.norm(endpoint-target),
                median_rotation_deg=np.median(angles), p95_rotation_deg=np.percentile(angles,95),
                all3=surface(err), faint3=surface(err[faint]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=["loop", "oblique"], default="loop",
                        help="original walk, or new texture, exposure, sensor noise and tilted motion")
    parser.add_argument("--positions", type=int, default=COUNT, help="number of positions in the full loop")
    parser.add_argument("--prefix", type=int, help="score only the first N positions of that loop")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", type=Path, metavar="NEW_DIR")
    mode.add_argument("--truth", type=Path, metavar="NEW_NPZ",
                      help="write ground truth for benchmarking the rendered loop across engines")
    mode.add_argument("--score", type=Path, metavar="RUN_JSON")
    args = parser.parse_args()
    if args.positions < 4:
        parser.error("A closed walk needs at least three distinct positions and a return")
    if args.prefix is not None and (not args.score or not 3 <= args.prefix <= args.positions):
        parser.error("--prefix requires --score and a length between 3 and --positions")
    if args.generate:
        generate(args.generate, args.variant, args.positions)
    elif args.truth:
        write_truth(args.truth, args.variant, args.positions)
    else:
        print(json.dumps(score(args.score, args.variant, args.positions, args.prefix), indent=2, allow_nan=False))
