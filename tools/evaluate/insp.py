"""Exercise both X5 photo resolutions using a synthetic four-frame walk.

Only the container dimensions are full resolution. Render the texture at
working resolution. A small parallax and different lens intrinsics expose
incorrect sensor order, principal point scaling and timeline indexing.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates

FOCALS = (425, 410)
SIDE = 500
STEP = np.array([0.22, 0.05, 0.03])


def mei_sensors():
    return [dict(model="mei", xi=2., fx=f, fy=f, cx=SIDE/2, cy=SIDE/2, max_angle_deg=97.,
                 d=[0.]*13, r=[sign,0,0,0,1,0,0,0,sign], t=[0,0,-.016])
            for f, sign in zip(FOCALS, (1, -1), strict=True)]


def trailer():
    def varint(n):
        return bytes([n]) if n < 128 else bytes([128 + n % 128]) + varint(n >> 7)

    def field(k, v):
        return varint(8*k + 2) + varint(len(v)) + v

    window = b"".join(varint(i*8) + varint(5376) for i in range(1, 5))
    values = [2]
    for i, f in enumerate(FOCALS):
        fx = f * 5376 / SIDE
        values += [2, fx, fx, 2688 + 5376*i, 2688, 0, 0, 90, 0, 0, -0.032*i]
        values += [0]*13 + [10752, 5376, 113]
    lens = "_".join(map(str, values + [394240])).encode()
    body = field(2, b"Insta360 X5") + field(27, window) + field(111, lens)
    return (body + struct.pack("<BBI", 1, 1, len(body)) + bytes(32) +
            struct.pack("<II", len(body)+78, 3) + b"8db42d694ccc418790edff439fe026bf")


def rotation(i):
    c, s = np.cos(.04*i), np.sin(.04*i)
    return np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]])


def render(walls, position, orientation, lens):
    # Analytic zero-distortion omnidirectional model, xi = 2.
    axis = (np.arange(SIDE) + .5 - SIDE/2) / FOCALS[lens]
    x, y = np.meshgrid(axis, axis)
    q = x*x + y*y
    k = (2 + np.sqrt(np.maximum(0, 1-3*q))) / (1+q)
    sign = 1 - 2*lens
    d = np.stack([sign*k*x, k*y, sign*(k-2)], axis=2) @ orientation
    center = position + np.array([0, 0, sign*.016]) @ orientation
    # Intersect rays with a 6 m cube centered on the initial rig position.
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


def wall_errors(report, first_center, first_rotation, scale):
    """Exact distance to the surface of the rendered 6 m cube, after pose alignment."""
    xyz = np.array([p["xyz"] for p in report["points"]])
    room = scale * (xyz - first_center) @ first_rotation.T
    excess = np.abs(room) - 3
    # Interior points use the nearest face. Outside an edge or a corner,
    # the closest point is the projection onto the closed box.
    error = np.where(excess.max(axis=1) <= 0, -excess.max(axis=1),
                     np.linalg.norm(np.maximum(excess, 0), axis=1))
    support = np.array([len(p["obs"]) for p in report["points"]])
    for label, distances in [("all", error), ("3+ frames", error[support >= 3])]:
        if not len(distances):
            raise ValueError(f"No {label} points on the synthetic walk")
        median, p95 = np.percentile(distances, [50, 95])
        print(f"  {label} · {len(distances)} points · {sum(distances <= .1)} within 10 cm "
              f"· wall error {median*100:.2f} cm median, {p95*100:.2f} cm p95")


def check(root, side, compare_raw, binary):
    source = root / "photos"
    source.mkdir()
    walls = gaussian_filter(np.random.default_rng(912).random((6, 800, 800)), (0, 1, 1))
    walls = np.clip((walls - .5)*550 + 128, 0, 255)
    for i in range(4):
        image = Image.fromarray(np.hstack([render(walls, STEP*i, rotation(i), j) for j in range(2)]))
        with (source / f"{i}.insp").open("xb") as f:
            image.convert("RGB").resize((2*side, side), Image.Resampling.BILINEAR).save(f, "JPEG", quality=90)
            f.write(trailer())
    out = root / "check"
    subprocess.run([binary, "x5", "prepare", source, out, "--size", str(SIDE), "--every", "1"],
                   check=True, stdout=subprocess.DEVNULL)
    config = json.loads((out / "rig.json").read_bytes())
    images = source if config["layout"] == "insp" else out / "frames"
    subprocess.run([binary, "rig", out / "rig.json", images, out / "result", "--window", "3"], check=True)
    report = json.loads((out / "result/run.json").read_bytes())
    views = report["views"]
    assert len(views) == 4 and all(min(v["observations_per_sensor"]) > 0 for v in views)
    rotations = np.array([v["r"] for v in views]).reshape(-1, 3, 3)
    centers = np.array([-r.T @ v["t"] for r, v in zip(rotations, views)])
    relative = (centers - centers[0]) @ rotations[0].T
    truth = np.arange(4)[:, None]*STEP
    scale = np.sum(truth * relative) / np.sum(relative**2)
    error = np.linalg.norm(scale*relative-truth, axis=1).max()
    angles = [np.arccos(np.clip((np.trace(r @ rotations[0].T @ rotation(i).T)-1)/2, -1, 1))
              for i, r in enumerate(rotations)]
    print(f"{side} px per lens, scale correction {scale:.2f}, worst center {error:.4f} m, "
          f"worst rotation {np.degrees(max(angles)):.3f}°")
    assert scale > 0 and error < .02 and max(angles) < np.deg2rad(1)
    wall_errors(report, centers[0], rotations[0], scale)
    if compare_raw:
        config["raw_tracks"] = True
        manifest = root / "raw.json"
        manifest.write_text(json.dumps(config))
        subprocess.run([binary, "rig", manifest, images, root / "raw", "--window", "3"], check=True)
        raw = json.loads((root / "raw/run.json").read_bytes())
        # Both outputs must share the pose solution for a controlled comparison.
        assert all((a["r"], a["t"]) == (b["r"], b["t"])
                   for a, b in zip(views, raw["views"], strict=True))
        print("Raw tracks at the same poses")
        wall_errors(raw, centers[0], rotations[0], scale)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("bin/bsfm"))
    parser.add_argument("--compare-raw", action="store_true", help="Score unfiltered landmarks on the same walls")
    options = parser.parse_args()
    for resolution in (2976, 5952):
        with tempfile.TemporaryDirectory() as tmp:
            check(Path(tmp).resolve(), resolution, options.compare_raw, options.binary)
