"""Rewrite a saved project as a Spirula model, for exercising the comparison readers.

This is a fixture, not a reconstruction. Poses and tracks come from the project
itself. Agreement with the source measures only the format and unit conversions.
"""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import struct

import numpy as np

from geometry import sensor_poses
from project_reader import Project, require


def thin_prism(sensor):
    """Fit equidistant radial terms to an undistorted Mei lens. Return 12 COLMAP parameters."""
    require(sensor["model"] == "mei" and not any(sensor["d"]) and sensor["fx"] == sensor["fy"],
            "Expected a rendered, undistorted Mei lens")
    theta = np.linspace(.01, np.radians(sensor["max_angle_deg"]), 500)
    radius = sensor["fx"]*np.sin(theta)/(np.cos(theta)+sensor["xi"])
    basis = theta[:, None]**np.arange(1, 10, 2)
    k = np.linalg.lstsq(basis, radius, rcond=None)[0]
    require(np.abs(basis @ k - radius).max() < .05, "Poor radial fit")
    f, k1, k2, k3, k4 = k[0], *(k[1:]/k[0])
    return [f, f, sensor["cx"], sensor["cy"], k1, k2, 0, 0, k3, k4, 0, 0]


def quaternion(r):
    """Rotation matrix to unit w, x, y, z, using the numerically largest component."""
    k = np.array([[r[0, 0]-r[1, 1]-r[2, 2], 0, 0, 0],
                  [r[0, 1]+r[1, 0], r[1, 1]-r[0, 0]-r[2, 2], 0, 0],
                  [r[0, 2]+r[2, 0], r[1, 2]+r[2, 1], r[2, 2]-r[0, 0]-r[1, 1], 0],
                  [r[2, 1]-r[1, 2], r[0, 2]-r[2, 0], r[1, 0]-r[0, 1], np.trace(r)]])
    x, y, z, w = np.linalg.eigh(k)[1][:, -1]
    return w, x, y, z


def write(project, out):
    """Write sparse/0 and matches.bin. Image names hold original source frame numbers."""
    with Project(project) as w:
        archive = w.archive(w.latest)
        samples = w.capture(w.revision(w.latest))["lenses"]
        points = list(archive.points())
    h = archive.header
    require(len(h["sensors"]) == 2 and h["registered"] == len(h["views"]), "Expected a registered dual-lens walk")
    width = h["width"]//2
    rotations, centers = sensor_poses(h)
    names = [f"cam{s['sensor']}/{s['frame']:08d}.png".encode() for row in samples for s in row]
    rows, pairs, tracks = defaultdict(list), Counter(), []
    for pid, point in enumerate(points, 1):
        track = []
        for o in point["obs"]:
            slot = 2*o["i"]+o["sensor"]
            track.append((slot+1, len(rows[slot])))
            rows[slot].append((o["x"]-o["sensor"]*width, o["y"], pid))
        tracks.append(track)
        pairs.update((a[0]-1, b[0]-1) for a, b in zip(track, track[1:]))
    sparse = out/"sparse/0"
    sparse.mkdir(parents=True)
    with (sparse/"cameras.bin").open("xb") as f:
        f.write(struct.pack("<Q", 2))
        for i, sensor in enumerate(h["sensors"], 1):
            f.write(struct.pack("<IiQQ12d", i, 10, width, h["height"], *thin_prism(sensor)))
    with (sparse/"images.bin").open("xb") as f:
        f.write(struct.pack("<Q", len(names)))
        for slot, name in enumerate(names):
            t = -rotations[slot] @ centers[slot]
            f.write(struct.pack("<I7dI", slot+1, *quaternion(rotations[slot]), *t, slot%2+1)+name+b"\0")
            f.write(struct.pack("<Q", len(rows[slot])))
            f.write(b"".join(struct.pack("<ddQ", *row) for row in rows[slot]))
    with (sparse/"points3D.bin").open("xb") as f:
        f.write(struct.pack("<Q", len(points)))
        for pid, (point, track) in enumerate(zip(points, tracks), 1):
            f.write(struct.pack("<Q3d3BdQ", pid, *point["xyz"], *point["rgb"], 0., len(track)))
            f.write(b"".join(struct.pack("<II", *row) for row in track))
    with (out/"matches.bin").open("xb") as f:
        f.write(struct.pack("<4sII", b"VKMT", 5, len(names)))
        for slot, name in enumerate(names):
            f.write(struct.pack("<I", len(name))+name+struct.pack("<I", len(rows[slot])))
        f.write(struct.pack("<I", len(pairs)))
        for (a, b), n in sorted(pairs.items()):
            f.write(struct.pack("<IIiI", a, b, 2, n)+bytes(8*n))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path, help="Solved project of a room rendered with --clock")
    cli.add_argument("output", type=Path, help="New dataset directory")
    args = cli.parse_args()
    write(args.project, args.output)
