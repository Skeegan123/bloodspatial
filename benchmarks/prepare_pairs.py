#!/usr/bin/env python3
"""Build an independent bearing archive for one calibrated walk before tuning."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import time

import numpy as np
import pycolmap

from engines import Fixture, commands, digest, write_json
from lenses import bearings
from rig import deadline_expired, environment, interrupted, probe, stage


def schedule(n):
    """Flatten lens s of frame i to slot 2*i+s, preserving frame order."""
    for a in range(n):
        for gap in (7, 12):
            if a+gap < n:
                for s in (0, 1):
                    yield 2*a+s, 2*(a+gap)+s
        if a % 8 == 0:
            for b in range(a+24, n, 8):
                for s in (0, 1):
                    for t in (0, 1):
                        yield 2*a+s, 2*b+t


def extract(db, fixture):
    images = {fixture.slots[im.name]: im for im in db.read_all_images()}
    if len(images) != 2*fixture.n:
        raise ValueError("COLMAP did not extract both lenses at every time")
    rays = {}
    for slot, im in images.items():
        camera = db.read_camera(im.camera_id)
        if camera.model_name != "THIN_PRISM_FISHEYE":
            raise ValueError("Missing calibrated thin-prism lens")
        uv = db.read_keypoints(im.image_id)[:, :2].astype(float)
        # The original 1024-wide X5 check used a 450-pixel central radius.
        central = np.linalg.norm(uv-camera.params[2:4], axis=1) < min(camera.width, camera.height)*(450/1024)
        rays[slot] = np.full((len(uv), 3), np.nan)
        if np.any(central):
            rays[slot][central] = bearings(dict(model=camera.model_name, params=camera.params), uv[central])
    pairs, left, right, offsets = [], [], [], [0]
    for a, b in schedule(fixture.n):
        fit = db.read_two_view_geometry(images[a].image_id, images[b].image_id)
        if fit is None or len(fit.inlier_matches) < 40:
            continue
        i, j = fit.inlier_matches.T
        x, y = rays[a][i], rays[b][j]
        valid = (x[:, 2] > .05) & (y[:, 2] > .05)
        if valid.sum() < 40:
            continue
        pairs.append((a,b))
        left.append(x[valid])
        right.append(y[valid])
        offsets.append(offsets[-1]+len(left[-1]))
    if not pairs:
        raise ValueError("No lens pairs had 40 central, forward matches. Use more overlapping frames.")
    return dict(pairs=np.array(pairs), left=np.concatenate(left), right=np.concatenate(right),
                offsets=np.array(offsets), images=np.array([f["images"] for f in fixture.all_frames]),
                image_sha256=fixture.image_hashes(), calibration_sha256=fixture.calibration_hash())


def run(args):
    binary = shutil.which(args.colmap)
    if not binary:
        raise ValueError("Supply --colmap with the path to the COLMAP executable")
    args.start, args.count, args.window, args.protocol, args.engines = 0, None, 5, "matched", ["colmap"]
    fixture = Fixture(args, pair_schedule=schedule)
    if fixture.n < 8:
        raise ValueError("The shortest gap is seven frames. Provide at least eight frames.")
    binary = Path(binary).resolve()
    version = probe([binary, "-h"]).splitlines()[0]
    build = dict(binary=binary, engine="colmap", rig="fixed", backend=None)
    # Use a private database with disjoint outputs. No reconstruction or
    # solver feature cache is used. Never run the mapper for this archive.
    deadline = time.monotonic()+args.timeout
    for name, command in commands(build, fixture, args, args.output):
        if name == "mapper":
            break
        print(name, flush=True)
        stage(name, command, args.output, os.environ, deadline)
    db = pycolmap.Database.open(args.output / "database.db")
    try:
        data = extract(db, fixture)
    finally:
        db.close()
    fixture.verify()
    gaps = np.diff(data["pairs"]//2, axis=1)
    summary = dict(environment=environment(True), colmap=version, binary_sha256=digest(binary),
                   fixture_sha256=fixture.fingerprint, sensor_fit=fixture.fits,
                   attempted=sum(1 for _ in schedule(fixture.n)), short=int((gaps < 24).sum()),
                   long=int((gaps >= 24).sum()), correspondences=len(data["left"]))
    write_json(args.output/"pairs.json", summary)
    pending = args.output/"bearings.partial"
    with pending.open("xb") as out:
        np.savez_compressed(out, **data)
    pending.rename(args.output/"bearings.npz")
    print(f"{summary['short']} short and {summary['long']} long lens pairs, {summary['correspondences']} matches")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("spec", type=Path)
    p.add_argument("images", type=Path)
    p.add_argument("output", type=Path, help="New private directory for inputs, logs, database and bearings.npz")
    p.add_argument("--colmap", default="colmap")
    p.add_argument("--threads", type=int, default=8)
    p.add_argument("--timeout", type=int, default=1800, help="Seconds for all COLMAP stages")
    args = p.parse_args()
    if not (1 <= args.threads <= 256 and 0 < args.timeout <= 86400):
        p.error("Invalid thread count or timeout")
    os.umask(0o077)
    signal.signal(signal.SIGALRM, deadline_expired)
    signal.signal(signal.SIGTERM, interrupted)
    try:
        args.output = args.output.resolve()
        args.output.mkdir(parents=True)
        run(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
