"""Summarize a Blood SfM rig run as JSON using only the Python standard library.

Support counts distinct rig frames. The median, p95 and grid3 use tracks in
three or more frames. Grid counts use 32 × 32 pixel cells per lens image.
Strict scores also require 2–178° of first-to-last parallax and every reported
angular error within the limit. These measure internal consistency.
"""

import argparse
import json
import math
from pathlib import Path
import statistics


def inverse_pose(pose, point):
    """Apply Rᵀ (point − t) for a row-major world-to-local pose."""
    r = pose["r"]
    x, y, z = (a - b for a, b in zip(point, pose["t"], strict=True))
    return tuple(r[i] * x + r[i + 3] * y + r[i + 6] * z for i in range(3))


def parallax(xyz, first, last):
    """Angle in degrees between rays from the two sensor centers to xyz."""
    x, y, z = (a - b for a, b in zip(xyz, first, strict=True))
    u, v, w = (a - b for a, b in zip(xyz, last, strict=True))
    cross = math.hypot(y * w - z * v, z * u - x * w, x * v - y * u)
    return math.degrees(math.atan2(cross, x * u + y * v + z * w))


def score(run):
    if not isinstance(run, dict) or run.get("model") != "rig":
        raise ValueError("Expected a rig run.json")
    sensors = run["sensors"]
    if not sensors:
        raise ValueError("Expected at least one sensor")
    width, remainder = divmod(run["width"], len(sensors))
    if remainder or width <= 0 or run["height"] <= 0:
        raise ValueError("Expected equal-sized lens images")

    # Sensor origins in the rig frame, then in the world frame at each time.
    origins = [inverse_pose(s, (0, 0, 0)) for s in sensors]
    views = run["views"]
    centers = {(i, j): inverse_pose(view, origin)
               for i, view in enumerate(views) if view["registered"]
               for j, origin in enumerate(origins)}
    if not all(math.isfinite(x) for c in centers.values() for x in c):
        raise ValueError("Non-finite sensor center")

    images = set()
    cells = set()
    errors = []
    counts = {0.15: 0, 0.30: 0}
    kept = {limit: set() for limit in counts}
    two = three = five = observations = 0
    for point in run["points"]:
        obs = point["obs"]
        observations += len(obs)
        keys = [(o["i"], o["sensor"]) for o in obs]
        if not all(k in centers for k in keys):
            raise ValueError("Observation references an unknown or unregistered lens image")
        images.update(keys)
        support = len({i for i, _ in keys})
        if support < 2:
            raise ValueError("A rig track must span at least two frames")
        if support == 2:
            two += 1
            continue
        three += 1
        five += support >= 5
        tiles = []
        worst = 0.0
        for o in obs:
            # The report stores x in the joined preview, even for separate lenses.
            x, y = o["x"] - o["sensor"] * width, o["y"]
            if not (0 <= x < width and 0 <= y < run["height"]):
                raise ValueError("Observation falls outside its lens image")
            tiles.append((o["i"], o["sensor"], int(x) // 32, int(y) // 32))
            e = o["error_deg"]
            if not 0 <= e <= 180:
                raise ValueError("Invalid angular residual")
            errors.append(e)
            worst = max(worst, e)
        cells.update(tiles)
        angle = parallax(point["xyz"], centers[min(keys)], centers[max(keys)])
        if 2 <= angle <= 178:
            for limit in counts:
                if worst <= limit:
                    counts[limit] += 1
                    kept[limit].update(tiles)

    strict = {f"{limit:.2f}": dict(points=count, cells=len(kept[limit]))
              for limit, count in counts.items()}
    # Inclusive quantiles linearly interpolate between ordered observations.
    pct = statistics.quantiles(errors, n=100, method="inclusive") if errors else None
    return dict(frames=len(views), registered=sum(v["registered"] for v in views),
                observed_lenses=len(images), suspect_scale=run.get("suspect_scale"),
                points=len(run["points"]), obs=observations, two=two, tracks3=three,
                tracks5=five, grid3=len(cells), median3_deg=pct[49] if pct else None,
                p95_3_deg=pct[94] if pct else None, strict=strict,
                peak_bytes=run.get("peak_bytes") or None,
                **{k: v for k, v in run.items() if k.endswith("_ms")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Path to the saved rig run.json")
    args = parser.parse_args()
    try:
        with args.run.open(encoding="utf-8") as f:
            result = score(json.load(f))
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
