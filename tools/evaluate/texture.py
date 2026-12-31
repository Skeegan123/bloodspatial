"""Measure image coverage by texture on prepared, separate rig lenses.

Each full 32×32 cell counts once per sensor and time, including unregistered
frames in the denominator. Use only cells entirely inside the calibrated lens
and person mask's allowed region. Low, middle and high texture are thirds of
the pooled mean absolute horizontal and vertical luma differences at two
pixels, with ties assigned to the lower group. Compare on identical inputs.

Requires NumPy and Pillow. The optional cache holds only image measurements.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

from rig import inverse_pose, parallax


CELL = 32


def aperture(sensor, width, height):
    """Require all four extreme pixel centers inside a conservative lens disk."""
    cols, rows = width // CELL, height // CELL
    if sensor["model"] == "equirectangular":
        return np.ones((rows, cols), dtype=bool)
    angle = math.radians(sensor["max_angle_deg"])
    if sensor["model"] == "equidistant":
        radius = sensor["f"] * angle
    elif sensor["model"] == "mei":
        # Project the calibrated boundary. Bound the V6 tangential offset
        # by ||(s I + 2 x xᵀ) p|| <= 3s ||p|| and subtract the prism offset.
        d = sensor["d"]
        r = math.sin(angle) / (math.cos(angle) + sensor["xi"])
        s = r*r
        radial = r * (1 + sum(d[i] * s**(i+1) for i in range(5)))
        tangent = 3*s * math.hypot(d[5]+s*d[7], d[6]+s*d[8])
        prism = s * math.hypot(d[9]+s*d[11], d[10]+s*d[12])
        radius = min(sensor["fx"], sensor["fy"]) * (radial - tangent - prism)
    else:
        raise ValueError("Unknown lens model")
    if not (math.isfinite(radius) and radius > 0):
        raise ValueError("Invalid lens radius")
    x = np.abs((np.arange(cols)+0.5)*CELL - sensor["cx"]) + (CELL-1)/2
    y = np.abs((np.arange(rows)+0.5)*CELL - sensor["cy"]) + (CELL-1)/2
    return np.hypot(y[:, None], x) <= radius


def tiles(path, width, height, *, mask=False):
    with Image.open(path) as im:
        if im.size != (width, height):
            raise ValueError(f"Wrong dimensions for {path}")
        # Match the detector's RGB rounding at the mask cutoff. Keep photo luma unchanged.
        weights = (77/256, 150/256, 29/256, 0) if mask and im.mode == "RGB" else None
        image = np.asarray(im.convert("L", weights), dtype=np.int16)
    rows, cols = height // CELL, width // CELL
    return image[:rows*CELL, :cols*CELL].reshape(rows, CELL, cols, CELL)


def texture(run, root, width, height, cache):
    sensors = run["sensors"]
    disks = [aperture(s, width, height) for s in sensors]
    paths = []
    for view in run["views"]:
        images, masks = view["images"], view["masks"]
        if len(images) != len(sensors) or (masks and len(masks) != len(images)):
            raise ValueError("Expected one image and optional mask per sensor")
        for name in images + masks:
            if not name or Path(name).name != name:
                raise ValueError("Expected a lens image basename")
        for j, image in enumerate(images):
            paths.append((root / image, root / "masks" / masks[j] if masks else None))

    shape = len(run["views"]), len(sensors), height // CELL, width // CELL
    if cache:
        # Do not silently reuse classifications after a mask or frame edit.
        key = hashlib.sha256(json.dumps([2, CELL, width, height, sensors],
                                        sort_keys=True).encode())
        for pair in paths:
            for path in pair:
                key.update(hashlib.sha256(path.read_bytes() if path else b"").digest())
        if cache.exists():
            with np.load(cache, allow_pickle=False) as saved:
                grid = saved["grid"]
                if saved["key"] != key.hexdigest() or grid.shape != shape:
                    raise ValueError("Texture cache does not match these inputs")
                return grid

    grid = np.empty(shape, dtype=np.float32)
    for k, (image, mask) in enumerate(paths):
        i, j = divmod(k, len(sensors))
        valid = disks[j].copy()
        if mask:
            valid &= tiles(mask, width, height, mask=True).min(axis=(1, 3)) >= 128
        gray = tiles(image, width, height)
        dx = np.abs(gray[:, :, :, 2:] - gray[:, :, :, :-2]).mean(axis=(1, 3))
        dy = np.abs(gray[:, 2:] - gray[:, :-2]).mean(axis=(1, 3))
        grid[i, j] = np.where(valid, (dx + dy)/2, np.nan)
    if cache:
        with cache.open("xb") as f:
            np.savez_compressed(f, grid=grid, key=key.hexdigest())
    return grid


def score(run, root, cache):
    if run.get("model") != "rig" or run.get("layout") != "separate" or not run["sensors"]:
        raise ValueError("Expected a rig run with separate lens images")
    width, remainder = divmod(run["width"], len(run["sensors"]))
    height = run["height"]
    if remainder or min(width, height) < CELL:
        raise ValueError("Invalid lens dimensions")
    grid = texture(run, root, width, height, cache)
    valid = np.isfinite(grid)
    if not valid.any():
        raise ValueError("No complete unmasked cells inside the lens")
    low, high = np.quantile(grid[valid], [1/3, 2/3])

    origins = [inverse_pose(sensor, (0, 0, 0)) for sensor in run["sensors"]]
    centers = {(i, j): inverse_pose(view, origin)
               for i, view in enumerate(run["views"]) if view["registered"]
               for j, origin in enumerate(origins)}
    occupied = np.zeros_like(valid)
    strict = np.zeros_like(valid)
    for point in run["points"]:
        obs = point["obs"]
        keys = [(o["i"], o["sensor"]) for o in obs]
        if len({i for i, _ in keys}) < 3:
            continue
        angle = parallax(point["xyz"], centers[min(keys)], centers[max(keys)])
        passed = 2 <= angle <= 178 and all(0 <= o["error_deg"] <= 0.15 for o in obs)
        for (i, j), o in zip(keys, obs):
            x, y = o["x"] - j*width, o["y"]
            if (i, j) not in centers or not (0 <= x < width and 0 <= y < height):
                raise ValueError("Observation outside registered lens image")
            row, col = int(y)//CELL, int(x)//CELL
            if row < grid.shape[2] and col < grid.shape[3]:
                occupied[i, j, row, col] = True
                if passed:
                    strict[i, j, row, col] = True

    def counts(group):
        return dict(eligible=int(group.sum()), occupied3=int(occupied[group].sum()),
                    strict_015=int(strict[group].sum()))

    return dict(frames=len(run["views"]), registered=sum(v["registered"] for v in run["views"]),
                cutoffs=[float(low), float(high)], overall=counts(valid),
                low=counts(grid <= low), middle=counts((low < grid) & (grid <= high)),
                high=counts(grid > high))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("frames", type=Path)
    parser.add_argument("--cache", type=Path, help="Create or read an input-checked texture map")
    args = parser.parse_args()
    try:
        result = score(json.loads(args.run.read_bytes()), args.frames, args.cache)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
        parser.error(str(exc))
