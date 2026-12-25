"""Compare a locally repaired rig to a clean reconstruction of the same walk.

Left and right must be the ordered prefix and suffix. Restored frames may
be a subset of the gap. Aligned and boundary distances use fractions of
the entire clean trajectory span. Component drift uses the corresponding
component span in the repair, with raw changes in native units. A clean
run measures agreement, not absolute camera accuracy.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from pose_pairs import pair_error, sensor_poses
from rig import score as rig_score
from score import pose


def read(path):
    run = json.loads(path.read_bytes())
    views = run["views"]
    if run["model"] != "rig" or not views or len({v["name"] for v in views}) != len(views):
        raise ValueError(f"Expected a rig with unique frame names in {path}")
    count = sum(v["registered"] for v in views)
    if count != len(views) or run.get("suspect_scale"):
        raise ValueError(f"Require reliable registered poses in {path} ({count}/{len(views)})")
    return run


def cameras(views):
    rotations, centers = [], []
    for view in views:
        r, t = pose(view)
        rotations.append(r)
        centers.append(-r.T @ t)
    return np.stack(rotations), np.stack(centers)


def span(x):
    return np.linalg.norm(x[:, None] - x, axis=2).max()


def angles(a, b):
    # Frobenius distance of proper rotations = 2 sqrt(2) sin(theta/2).
    return np.degrees(2*np.arcsin(np.clip(np.linalg.norm(a-b, axis=(1, 2))/np.sqrt(8), 0, 1)))


def alignment(source, target, full_span):
    """One proper, positive similarity. Row-vector centers map by s C Q + t,
    so world-to-rig rotations in the same gauge map by R Q.
    """
    r, x = cameras(source)
    expected, y = cameras(target)
    a, b = x - x.mean(0), y - y.mean(0)
    if len(x) < 2 or not (span(x) > 0 and span(y) > 0 and full_span > 0):
        raise ValueError("Need distinct camera centers for alignment")
    u, s, vt = np.linalg.svd(a.T @ b)
    # Collinear centers cannot constrain roll about the line.
    if s[1] <= 1e-10*s[0]:
        u, _, vt = np.linalg.svd(np.einsum("nij,nik->jk", r, expected))
    u[:, -1] *= np.sign(np.linalg.det(u @ vt))
    q = u @ vt
    scale = ((a @ q)*b).sum() / (a*a).sum()
    if not scale > 0:
        raise ValueError("Invalid similarity scale")
    delta = (scale*(a @ q) - b)/full_span
    distances = np.linalg.norm(delta, axis=1)
    rotation = angles(r @ q, expected)
    metrics = dict(frames=len(x), scale=scale, center_rmse_over_span=np.sqrt(np.mean(distances**2)),
                   center_max_over_span=distances.max(), rotation_median_deg=np.median(rotation),
                   rotation_p95_deg=np.percentile(rotation, 95), rotation_max_deg=rotation.max())
    return metrics, delta, rotation


def drift(before, after):
    r, x = cameras(before)
    s, y = cameras(after)
    result, _, _ = alignment(before, after, span(y))
    result["unchanged"] = sum(a["r"] == b["r"] and a["t"] == b["t"] for a, b in zip(before, after))
    result["raw_max_center_change"] = np.linalg.norm(y-x, axis=1).max()
    result["raw_max_rotation_deg"] = angles(r, s).max()
    return result


def coverage(run, left, right, common):
    stats = rig_score(run)
    width = run["width"] // len(run["sensors"])
    start, end = left, len(run["views"])-right
    # Counts on either seam use distinct rig times. A track spanning both
    # seams counts once for each connection.
    into = out = common_tracks = 0
    common_cells = set()
    for p in run["points"]:
        times = {o["i"] for o in p["obs"]}
        if len(times) >= 3:
            into += min(times) < start <= max(times)
            out += min(times) < end <= max(times)
            if len(times & common) >= 3:
                common_tracks += 1
                for o in p["obs"]:
                    if o["i"] in common:
                        x = o["x"] - o["sensor"]*width
                        common_cells.add((o["i"], o["sensor"], int(x)//32, int(o["y"])//32))
    return {k: stats[k] for k in ("frames", "registered", "points", "tracks3", "grid3")} | dict(
        left_seam3=into, right_seam3=out, common_tracks3=common_tracks, common_grid3=len(common_cells))


def heldout(data, runs, start, end):
    """Compare exactly the same eligible lens pairs, even for a partial gap."""
    repaired, clean, *_ = runs
    images, pairs, offsets = data["images"], data["pairs"], data["offsets"]
    left, right = data["left"], data["right"]
    if (images.ndim != 2 or images.shape[1] != len(clean["sensors"]) or
            pairs.shape != (len(pairs), 2) or pairs.dtype.kind not in "iu" or
            np.any(pairs < 0) or np.any(pairs >= images.size) or
            offsets.shape != (len(pairs)+1,) or offsets.dtype.kind not in "iu" or
            offsets[0] != 0 or offsets[-1] != len(left) or np.any(offsets[1:] <= offsets[:-1])):
        raise ValueError("Malformed bearing archive")
    for rays in (left, right):
        if rays.shape != (len(left), 3) or not np.allclose(np.linalg.norm(rays, axis=1), 1, atol=1e-6, rtol=0):
            raise ValueError("Expected matched unit bearings")
    index = {tuple(row): i for i, row in enumerate(images)}
    ids = [index[tuple(v["images"])] for v in clean["views"]]
    if len(index) != len(images) or ids != sorted(set(ids)):
        raise ValueError("Lens images must be unique and in archive order")
    order = {v["name"]: i for i, v in enumerate(clean["views"])}
    used = set()
    for run in runs:
        names = [order[v["name"]] for v in run["views"]]
        for p in run["pairs"]:
            if not (0 <= p["a"] < len(names) and 0 <= p["b"] < len(names)):
                raise ValueError("Unknown training frame")
            used.add(tuple(sorted((names[p["a"]], names[p["b"]]))))
    count = images.shape[1]
    lookup = {f: i for i, f in enumerate(ids)}
    restored = {order[v["name"]]: i for i, v in enumerate(repaired["views"])}
    solutions = [sensor_poses(run) for run in (repaired, clean)]
    available = excluded = missing = degenerate = matches = 0
    errors = []
    for k, (a, b) in enumerate(pairs.tolist()):
        i, j = lookup.get(a//count), lookup.get(b//count)
        if i is None or j is None or max(i, j) < start or min(i, j) >= end:
            continue
        available += 1
        if tuple(sorted((i, j))) in used:
            excluded += 1
            continue
        if i not in restored or j not in restored:
            missing += 1
            continue
        rows = slice(offsets[k], offsets[k+1])
        values = []
        for (r, c), (u, v) in zip(solutions, [(restored[i], restored[j]), (i, j)]):
            m, n = u*count+a%count, v*count+b%count
            baseline = c[n] - c[m]
            if np.linalg.norm(baseline) < 1e-10:
                break
            values.append(pair_error(left[rows] @ r[m], right[rows] @ r[n], baseline))
        if len(values) != 2:
            degenerate += 1
            continue
        errors.append(values)
        matches += int(rows.stop-rows.start)
    result = dict(available=available, excluded=excluded, missing=missing,
                  degenerate=degenerate, evaluated=len(errors), matches=matches)
    for col, name in enumerate(("repaired", "clean")):
        med, p90 = np.percentile(np.asarray(errors)[:, col], [50, 90]) if errors else (None, None)
        result[name] = dict(median_deg=med, p90_deg=p90)
    return result


def compare(repaired, clean, left, right, archive):
    views, reference = repaired["views"], clean["views"]
    n, m = len(left["views"]), len(right["views"])
    order = {v["name"]: i for i, v in enumerate(reference)}
    for run in (repaired, left, right):
        if any(run[k] != clean[k] for k in ("width", "height", "sensors")):
            raise ValueError("Rig calibration or dimensions differ")
        for view in run["views"]:
            if view["name"] not in order:
                raise ValueError("Frame missing from clean reconstruction")
            ref = reference[order[view["name"]]]
            if any(view.get(k, []) != ref.get(k, []) for k in ("images", "masks")):
                raise ValueError("Mismatched lens images or masks")
    indices = [order[v["name"]] for v in views]
    components = left["views"] + right["views"]
    if (n+m >= len(reference) or n+m > len(views) or indices != sorted(indices) or
            [order[v["name"]] for v in components] != list(range(n))+list(range(len(reference)-m, len(reference))) or
            [v["name"] for v in views[:n]+views[-m:]] != [v["name"] for v in components]):
        raise ValueError("Expected both complete components bracketing one ordered gap")
    metrics, delta, rotation = alignment(views, [reference[i] for i in indices], span(cameras(reference)[1]))
    boundary = {}
    for name, k in (("left", n), ("right", len(views)-m)):
        boundary[name] = dict(center_step_error_over_span=np.linalg.norm(delta[k]-delta[k-1]),
                              max_center_error_over_span=np.linalg.norm(delta[k-1:k+1], axis=1).max(),
                              max_rotation_deg=rotation[k-1:k+1].max())
    result = dict(restored=len(views)-n-m, omitted=len(reference)-len(views),
                  repaired=coverage(repaired, n, m, set(range(len(views)))),
                  clean=coverage(clean, n, m, set(indices)),
                  aligned=metrics, boundary=boundary, left=drift(left["views"], views[:n]),
                  right=drift(right["views"], views[-m:]))
    if archive:
        with np.load(archive, allow_pickle=False) as data:
            result["heldout"] = heldout(data, [repaired, clean, left, right], n, len(reference)-m)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repaired", type=Path)
    parser.add_argument("clean", type=Path)
    parser.add_argument("--left", type=Path, required=True)
    parser.add_argument("--right", type=Path, required=True)
    parser.add_argument("--archive", type=Path, help="Independent matched bearings in pose_pairs.py format")
    args = parser.parse_args()
    try:
        result = compare(read(args.repaired), read(args.clean), read(args.left), read(args.right), args.archive)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, TypeError, ValueError, KeyError, IndexError, np.linalg.LinAlgError) as exc:
        parser.error(str(exc))
