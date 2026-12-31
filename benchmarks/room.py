"""Render a closed walk through a known room, or score a reconstruction of it.

The solver sees only rendered images and calibration. The path, textures and
scoring stay here. All distances use meters. Two back-to-back Mei lenses look
at the walls of a 6 m cube from a rig 32 mm deep.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

if __package__:
    from .source_clock import read_clocks, seal
else:
    from source_clock import read_clocks, seal

COUNT = 81
SIDE = 500
FOCALS = (425, 410)
HALF = .016
FLIP = np.diag([-1., 1., -1.])
# One prepared position every 16 video frames at 59.94 fps, like a real X5 selection.
STEP, TICKS, TIMESCALE = 16, 1001, 60000


def _yaw(i):
    c, s = np.cos(.04*i), np.sin(.04*i)
    return np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]])


def path(variant="loop", count=COUNT):
    """Return rig centers and world-to-rig rotations."""
    phase = np.linspace(0, 2*np.pi, count)
    if variant == "oblique":
        # A second route with varying speed, roll and pitch. Rolling shutter
        # is not modeled by the solver and not rendered here.
        a = phase + .22*np.sin(phase)
        position = np.column_stack([1.1*np.sin(a), .42*np.cos(2*a), 1.85*np.cos(a)])
        orientation = []
        for t in a:
            pitch, roll = .28*np.sin(t+.4), .16*np.cos(3*t)
            c, s = np.cos(pitch), np.sin(pitch)
            p = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
            c, s = np.cos(roll), np.sin(roll)
            r = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
            orientation.append(r @ p @ _yaw(12*np.cos(t) + 2*t))
        return position, np.array(orientation)
    position = np.column_stack([1.7*np.sin(phase), .22*np.sin(3*phase), 1.4*np.cos(phase)])
    # Finish at the same position facing a slightly different way.
    return position, np.array([_yaw(10*np.sin(a) + a) for a in phase])


def frame(variant, i, count=COUNT, clock=False):
    """Clocked routes use X5 names and distinguish recordings in the sidecar."""
    if clock:
        name = f"frame-{i*STEP:08d}"
        return dict(name=name, images=[f"{name}-{j}.png" for j in range(2)])
    prefix = "" if variant == "loop" else f"{variant}-"
    if count != COUNT:
        prefix += f"{count}-"
    return dict(name=str(i), images=[f"{prefix}{i:03}-{j}.png" for j in range(2)])


def recording(variant, count):
    return seal(["rendered-room", variant, count])


def clocks(i):
    return [[j, i*STEP*TICKS, [1, TIMESCALE]] for j in range(2)]


def check_recording(sidecar, source, frames):
    table = read_clocks(sidecar, source)
    if any(table.get(f["name"]) != clocks(i) for i, f in enumerate(frames)):
        raise ValueError("Missing or mismatched room clocks")


def _texture(variant):
    from scipy.ndimage import gaussian_filter

    rng = np.random.default_rng(1931 if variant == "loop" else 8039)
    noise = rng.random((6, 800, 800))
    # Central vertical or horizontal strips of all six faces have much
    # fainter detail. Leave hard edges outside the scored inner region.
    contrast = np.full((1, 800, 1), 480.)
    contrast[:, 264:528] = 82.
    return np.clip((gaussian_filter(noise, (0, 1.2, 1.2)) - .5)*contrast + 128, 0, 255), rng


def render(walls, position, orientation, lens):
    from scipy.ndimage import map_coordinates

    # Analytic zero-distortion omnidirectional model, xi = 2, sampled at pixel centers.
    axis = (np.arange(SIDE) + .5 - SIDE/2) / FOCALS[lens]
    x, y = np.meshgrid(axis, axis)
    q = x*x + y*y
    k = (2 + np.sqrt(np.maximum(0, 1-3*q))) / (1+q)
    sign = 1 - 2*lens
    d = np.stack([sign*k*x, k*y, sign*(k-2)], axis=2) @ orientation
    center = position + np.array([0, 0, sign*HALF]) @ orientation
    hit = (np.sign(d)*3 - center) / d
    wall = np.argmin(hit, axis=2)
    p = (d*np.min(hit, axis=2, keepdims=True) + center + 3)*132
    im = np.zeros_like(x)
    for j in range(3):
        for face in (-1, 1):
            keep = (wall == j) & (np.sign(d[:, :, j]) == face)
            uv = np.delete(p[keep], j, axis=1)
            im[keep] = map_coordinates(walls[2*j + (face > 0)], uv.T, order=1)
    im[k-2 < np.cos(np.deg2rad(97))] = 0
    return im.astype(np.uint8)


def sensors():
    return [dict(model="mei", xi=2., fx=f, fy=f, cx=SIDE/2, cy=SIDE/2, max_angle_deg=97., d=[0.]*13,
                 r=[s, 0, 0, 0, 1, 0, 0, 0, s], t=[0, 0, -HALF]) for f, s in zip(FOCALS, (1, -1))]


def generate(root, variant="loop", count=COUNT, *, prefix=None, clock=False):
    root.mkdir(parents=True)
    walls, rng = _texture(variant)
    frames = []
    for i, (position, orientation) in enumerate(list(zip(*path(variant, count)))[:prefix]):
        frames.append(frame(variant, i, count, clock))
        for j, name in enumerate(frames[-1]["images"]):
            pixels = render(walls, position, orientation, j)
            if variant == "oblique":
                gain = 1 + .12*np.sin(.18*i + .4*j)
                pixels = np.clip(pixels*gain + rng.normal(0, 1.5, pixels.shape), 0, 255).astype(np.uint8)
            Image.fromarray(pixels).save(root/name)
    spec = dict(width=SIDE, height=SIDE, sensors=sensors(), frames=frames)
    (root/"rig.json").write_text(json.dumps(spec, indent=2)+"\n")
    if clock:
        # Synthetic clocks in the sidecar format of a prepared X5 recording.
        data = dict(version=1, source=recording(variant, count),
                    clocks={f["name"]: clocks(i) for i, f in enumerate(frames)})
        (root/"source-frames.json").write_text(json.dumps(dict(data, sha256=seal(data)), separators=(",", ":")))


def write_truth(file, variant="loop", count=COUNT, *, prefix=None, clock=False):
    """Save the exact sensor trajectories separately from the solver inputs."""
    position, orientation = (a[:prefix] for a in path(variant, count))
    images = np.array([frame(variant, i, count, clock)["images"] for i in range(len(position))])
    rotations = np.stack([orientation, FLIP @ orientation], axis=1)
    offsets = np.einsum("si,nij->nsj", [[0., 0., HALF], [0., 0., -HALF]], orientation)
    metadata = dict(room_source=recording(variant, count)) if clock else {}
    with file.open("xb") as output:
        np.savez(output, images=images, rotations=rotations, centers_m=position[:, None]+offsets,
                 room_half_extent_m=np.full(3, 3.), **metadata)


def score(file, variant="loop", count=COUNT, *, prefix=None, clock=False, source_frames=None):
    run = json.loads(file.read_bytes())
    views = run["views"]
    # A prefix ends at its real position on the original path. Never refit
    # it to a complete, shorter loop.
    truth, orientation = (a[:prefix] for a in path(variant, count))
    expected = [frame(variant, i, count, clock) for i in range(len(truth))]
    if clock:
        check_recording(source_frames or file.with_name("source-frames.json"), recording(variant, count), expected)
    if ([dict(name=v["name"], images=v["images"]) for v in views] != expected
            or not all(v["registered"] for v in views)):
        raise ValueError(f"Expected {len(truth)} ordered poses of this route, got {run['registered']} registered")
    rotation = np.reshape([v["r"] for v in views], (-1, 3, 3))
    centers = np.array([-r.T @ v["t"] for r, v in zip(rotation, views)])
    # Least-squares similarity using centers only, never a separate fit per segment.
    a, b = centers-centers.mean(0), truth-truth.mean(0)
    u, s, vt = np.linalg.svd(a.T @ b)
    signs = np.array([1, 1, np.linalg.det(u @ vt)])
    r = (u*signs) @ vt
    scale = (s @ signs)/(a*a).sum()

    def align(x):
        return (x-centers.mean(0)) @ r*scale + truth.mean(0)

    aligned = align(centers)
    trace = np.sum((rotation @ r)*orientation, axis=(1, 2))
    angles = np.degrees(np.arccos(np.clip((trace-1)/2, -1, 1)))
    xyz = align(np.reshape([p["xyz"] for p in run["points"] if len(p["obs"]) >= 3], (-1, 3)))
    excess = np.abs(xyz)-3
    # Interior points use the nearest face. Outside an edge or corner,
    # the closest point is the projection onto the closed box.
    error = np.where(excess.max(1) <= 0, -excess.max(1), np.linalg.norm(np.maximum(excess, 0), axis=1))
    # The first remaining coordinate after deleting the face normal selects the faint strip.
    faint = np.abs(np.where(excess.argmax(1) == 0, xyz[:, 1], xyz[:, 0])) < .85

    def surface(errors):
        return dict(points=len(errors), within_10cm=int((errors <= .10).sum()),
                    median_cm=float(np.median(errors))*100 if len(errors) else None)

    end, target = aligned[-1]-aligned[0], truth[-1]-truth[0]
    return dict(registered=len(centers), scale=scale,
                rmse_cm=100*np.sqrt(np.mean(np.sum((aligned-truth)**2, axis=1))),
                closure_cm=100*np.linalg.norm(end), target_gap_cm=100*np.linalg.norm(target),
                endpoint_error_cm=100*np.linalg.norm(end-target),
                median_rotation_deg=np.median(angles), p95_rotation_deg=np.percentile(angles, 95),
                all3=surface(error), faint3=surface(error[faint]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--variant", choices=["loop", "oblique"], default="loop",
                     help="original walk, or new texture, exposure, sensor noise and tilted motion")
    cli.add_argument("--positions", type=int, default=COUNT, help="number of positions in the full loop")
    cli.add_argument("--prefix", type=int, help="render or score only the first N positions of that loop")
    cli.add_argument("--clock", action="store_true",
                     help="use X5 frame names and synthetic source clocks, for the walk comparisons")
    cli.add_argument("--source-frames", type=Path, help="source-frames.json for --clock --score (default beside report)")
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", type=Path, metavar="NEW_DIR")
    mode.add_argument("--truth", type=Path, metavar="NEW_NPZ", help="write ground truth for rig.py --truth")
    mode.add_argument("--score", type=Path, metavar="RUN_JSON")
    args = cli.parse_args()
    if args.positions < 4:
        cli.error("A closed walk needs at least three distinct positions and a return")
    if args.prefix is not None and not 3 <= args.prefix <= args.positions:
        cli.error("--prefix requires a length between 3 and --positions")
    if args.source_frames and not (args.score and args.clock):
        cli.error("--source-frames requires --clock --score")
    options = dict(prefix=args.prefix, clock=args.clock)
    if args.generate:
        generate(args.generate, args.variant, args.positions, **options)
    elif args.truth:
        write_truth(args.truth, args.variant, args.positions, **options)
    else:
        result = score(args.score, args.variant, args.positions, source_frames=args.source_frames, **options)
        print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
