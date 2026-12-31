"""Score a Blood SfM run against withheld EPFL camera poses."""

import argparse
from itertools import combinations
import json
from pathlib import Path

import numpy as np


DATASETS = Path(__file__).resolve().parents[2] / "datasets"
DEFAULT = "fountain-p11"
SCENES = (DEFAULT, "fountain-11", "herzjesu-8")


def manifest(dataset):
    return json.loads((DATASETS / f"{dataset}.json").read_text())


def local(dataset):
    root = DATASETS / "local"
    return root if dataset == DEFAULT else root / dataset


def rotation(matrix):
    """Remove EPFL's text rounding before computing small angular errors."""
    u, s, vt = np.linalg.svd(matrix)
    if np.linalg.det(matrix) <= 0 or max(abs(s - 1)) > 1e-4:
        raise ValueError("Expected a proper rotation")
    return u @ vt


def references(dataset=DEFAULT):
    reference = {}
    root = local(dataset) / "reference"
    source = manifest(dataset)
    calibration = source["calibration"]
    # Probe off-axis rays at different depths in each camera's own frame.
    # Transform to world coordinates and check EPFL's independent projection.
    probes = np.array([[0, 0, 5], [3, -1, 8], [-2, 1, 11], [-1, -3, 13]]).T
    for name in source["images"]:
        data = np.fromstring((root / (name + ".camera")).read_text(), sep=" ")
        k = data[:9].reshape(3, 3)
        if not np.array_equal(data[[0, 4, 2, 5, 24, 25]],
                              [calibration[f] for f in ("fx", "fy", "cx", "cy", "width", "height")]):
            raise ValueError(f"Unexpected reference calibration for {name}")
        r = rotation(data[12:21].reshape(3, 3).T)
        center = data[21:24]
        world = r.T @ probes + center[:, None]
        p = np.loadtxt(root / (name + ".P"))
        expected = p[:, :3] @ world + p[:, 3:]
        actual = k @ probes
        # Published matrices are rounded independently. A transposition or an
        # incorrect interpretation of C as t misses by much more than 0.05 px.
        if not np.allclose(actual[:2] / actual[2], expected[:2] / expected[2],
                           atol=0.05, rtol=0):
            raise ValueError(f"Reference projection mismatch for {name}")
        reference[name] = (r, center)
    return reference


def aligned_center_error(estimated, reference):
    """One proper similarity fit across every registered camera center."""
    x = estimated - estimated.mean(axis=0)
    y = reference - reference.mean(axis=0)
    u, _, vt = np.linalg.svd(x.T @ y)
    u[:, -1] *= np.sign(np.linalg.det(u @ vt))
    rotated = x @ u @ vt
    if np.sum(x * x) == 0:
        raise ValueError("Coincident camera centers")
    scale = np.sum(rotated * y) / np.sum(x * x)
    rmse = np.sqrt(np.sum((scale * rotated - y) ** 2) / len(y))
    span = max(np.linalg.norm(a - b) for a, b in combinations(y, 2))
    return float(rmse / span)


def pose(record):
    r = rotation(np.asarray(record["r"], dtype=float).reshape(3, 3))
    t = np.asarray(record["t"], dtype=float)
    if t.shape != (3,) or not np.all(np.isfinite(t)):
        raise ValueError("Expected three finite translation coordinates")
    return r, t


def relative(a, b):
    ra, ca = a
    rb, cb = b
    return rb @ ra.T, rb @ (ca - cb)


def degrees(cosine):
    return float(np.degrees(np.arccos(np.clip(cosine, -1, 1))))


def errors(actual, expected):
    r, t = actual
    ref_r, ref_t = expected
    denominator = np.linalg.norm(t) * np.linalg.norm(ref_t)
    if denominator == 0:
        raise ValueError("Cannot score translation direction for coincident cameras")
    return dict(rotation_deg=degrees((np.trace(r @ ref_r.T) - 1) / 2),
                direction_deg=degrees((t @ ref_t) / denominator))


def view_count(point):
    # COLMAP can attach multiple detections from a single image to one point.
    # Every detection contributes a residual, but the image only counts once.
    return len({o["i"] for o in point["obs"]})


def reprojection(run, cameras, dataset=DEFAULT):
    """Recompute pixel errors from 3D points and observations, ignoring reported projections."""
    source = manifest(dataset)
    intrinsics = source["calibration"]
    scale = source["working_scale"]
    for field in ("width", "height", "fx", "fy", "cx", "cy"):
        if not np.isclose(run[field], scale * intrinsics[field], rtol=0, atol=1e-8):
            raise ValueError(f"Unexpected working calibration for {field}")
    pixels = [[] for _ in run["views"]]
    tracks3 = tracks4 = tracks5 = 0
    for point in run["points"]:
        obs = point["obs"]
        if len(point["xyz"]) != 3:
            raise ValueError("Expected three world coordinates")
        views = view_count(point)
        if views < 2:
            raise ValueError("Each track requires two or more distinct views")
        tracks3 += views >= 3
        tracks4 += views >= 4
        tracks5 += views >= 5
        for o in obs:
            if not 0 <= o["i"] < len(pixels):
                raise ValueError("Observation outside the view list")
            if not (0 <= o["x"] < run["width"] and 0 <= o["y"] < run["height"]):
                raise ValueError("Observation outside the image")
            pixels[o["i"]].append([*point["xyz"], o["x"], o["y"], views])
    errors_px = []
    supported_px = []
    for view, rows in zip(run["views"], pixels):
        if not view["registered"] and not rows:
            continue
        if not view["registered"] or not rows:
            raise ValueError(f"Inconsistent registration for {view['name']}")
        r, center = cameras[view["name"]]
        rows = np.asarray(rows)
        q = (rows[:, :3] - center) @ r.T
        if not np.all(np.isfinite(rows)) or np.any(q[:, 2] <= 0):
            raise ValueError("Non-finite observation or non-positive depth")
        projected = q[:, :2] / q[:, 2:] * [run["fx"], run["fy"]] + [run["cx"], run["cy"]]
        residuals = np.linalg.norm(projected - rows[:, 3:5], axis=1)
        errors_px.extend(residuals)
        supported_px.extend(residuals[rows[:, 5] >= 3])
    median = float(np.median(errors_px)) if errors_px else None
    p95 = float(np.percentile(errors_px, 95)) if errors_px else None
    # Two-view points are easier to fit. Keep the more constrained
    # observations visible when comparing models with different track lengths.
    supported = float(np.median(supported_px)) if supported_px else None
    return dict(tracks3=tracks3, tracks4=tracks4, tracks5=tracks5,
                median_px=median, p95_px=p95, median_3plus_px=supported)


def coverage(run, expected_views):
    """Occupied 64 px cells from tracks spanning ≥3 views, including missing views in the denominator."""
    cells = {(o["i"], int(o["x"] // 64), int(o["y"] // 64))
             for point in run["points"] if view_count(point) >= 3 for o in point["obs"]}
    per_image = ((run["width"] + 63) // 64) * ((run["height"] + 63) // 64)
    return 100 * len(cells) / (expected_views * per_image)


def measure(run, ref, dataset):
    """Compute metrics from observations and poses, independent of solver summaries."""
    names = [v["name"] for v in run["views"]]
    if len(set(names)) != len(names) or not set(names) <= ref.keys():
        raise ValueError(f"Duplicate or unknown {dataset} image ID")
    registered = {}
    for view in run["views"]:
        if view["registered"]:
            r, t = pose(view)
            registered[view["name"]] = (r, -r.T @ t)

    # Evaluate initial pair transforms separately from the final optimized poses.
    pairs = []
    for pair in run["pairs"]:
        if pair["valid"]:
            i, j = pair["a"], pair["b"]
            if i == j or any(type(k) is not int or not 0 <= k < len(names) for k in (i, j)):
                raise ValueError(f"Invalid initial pair indices {i}, {j} for {len(names)} views")
            a, b = names[i], names[j]
            pairs.append(dict(a=a, b=b, **errors(pose(pair), relative(ref[a], ref[b]))))
    final = [dict(a=a, b=b, **errors(relative(registered[a], registered[b]),
                                    relative(ref[a], ref[b])))
             for a, b in combinations(registered, 2)]
    angle = float(np.median([p["rotation_deg"] for p in final])) if final else None
    center = None
    if len(registered) >= 3:
        center = aligned_center_error(
            np.array([registered[name][1] for name in registered]),
            np.array([ref[name][1] for name in registered]))
    metrics = reprojection(run, registered, dataset)
    median = metrics["median_px"]
    passed = (len(registered) == len(ref) and angle < 2 and center < 0.05
              and metrics["tracks3"] >= 50 and median is not None and median < 2)
    return dict(passed=passed, registered=len(registered), missing=sorted(ref.keys() - registered.keys()),
                points=len(run["points"]), observations=sum(len(p["obs"]) for p in run["points"]),
                cells_pct=coverage(run, len(ref)),
                median_relative_rotation_deg=angle, center_rmse_over_span=center,
                initial_pairs=pairs, final_pairs=final, **metrics)


def score(run, ref, dataset=DEFAULT):
    """Score a Blood run and cross-check its exported summary."""
    if any(view_count(p) != len(p["obs"]) for p in run["points"]):
        raise ValueError("Blood tracks must have one detection per image")
    result = measure(run, ref, dataset)
    if result["registered"] != run["registered"] or result["tracks3"] != run["tracks3"]:
        raise ValueError("Reported registration or track count disagrees with the observed geometry")
    for field in ("median_px", "p95_px"):
        if result[field] is not None and not np.isclose(result[field], run[field], rtol=0, atol=1e-6):
            raise ValueError(f"Reported {field} disagrees with the observed geometry")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Path to run.json")
    parser.add_argument("--dataset", choices=SCENES, default=DEFAULT, help="EPFL reference set")
    parser.add_argument("-o", "--output", type=Path, help="Save scores separately")
    args = parser.parse_args()
    try:
        result = score(json.loads(args.run.read_text()), references(args.dataset), args.dataset)
        report = json.dumps(result, indent=2, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x") as f:
                f.write(report)
        print(report, end="")
    except (OSError, ValueError, KeyError, TypeError, IndexError, np.linalg.LinAlgError) as exc:
        parser.error(str(exc))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
