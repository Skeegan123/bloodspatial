"""Camera poses, similarity alignment and epipolar errors for the benchmark scorers.

Poses map world to rig, or rig to sensor, as R X + t with row-major R. Row-vector
centers map between reconstructions by s C Q + t, and world-to-camera rotations
in the same gauge by R Q. All angles are in degrees.
"""
import numpy as np


def sensor_poses(run):
    """Return world-to-sensor rotations and sensor centers, in time then lens order."""
    rotations, centers = [], []
    for view in run["views"]:
        for sensor in run["sensors"]:
            if not view["registered"]:
                rotations.append(None)
                centers.append(None)
                continue
            r = np.reshape(sensor["r"], (3, 3))
            rotation = r @ np.reshape(view["r"], (3, 3))
            center = -rotation.T @ (r @ view["t"] + sensor["t"])
            if not np.isfinite(center).all() or not np.isfinite(rotation).all():
                raise ValueError("Nonfinite registered pose")
            rotations.append(rotation)
            centers.append(center)
    return rotations, centers


def rig_poses(views):
    """Return world-to-rig rotations and rig centers for registered views."""
    r = np.array([v["r"] for v in views], dtype=float).reshape(-1, 3, 3)
    t = np.array([v["t"] for v in views], dtype=float)
    if t.shape != (len(r), 3) or not np.isfinite(t).all() or not np.isfinite(r).all():
        raise ValueError("Invalid rig pose")
    # Remove text rounding before comparing small rotations, as in the public pose scorer.
    u, s, vt = np.linalg.svd(r)
    if np.any(np.linalg.det(r) <= 0) or np.any(abs(s-1) > 1e-4):
        raise ValueError("Expected proper rig rotations")
    r = u @ vt
    return r, (-r.transpose(0, 2, 1) @ t[..., None])[..., 0]


def span(x):
    return max(np.linalg.norm(x-p, axis=1).max() for p in x)


def angles(a, b):
    # Frobenius distance of proper rotations = 2 sqrt(2) sin(theta/2).
    return np.degrees(2*np.arcsin(np.clip(np.linalg.norm(a-b, axis=(1, 2))/np.sqrt(8), 0, 1)))


def alignment(source, target, full_span):
    """Fit one proper similarity to the centers, scored as fractions of full_span."""
    r, x = rig_poses(source)
    expected, y = rig_poses(target)
    if len(x) < 2 or not (span(x) > 0 and span(y) > 0 and full_span > 0):
        raise ValueError("Need distinct camera centers for alignment")
    a, b = x-x.mean(0), y-y.mean(0)
    u, s, vt = np.linalg.svd(a.T @ b)
    # Collinear centers cannot constrain roll about the line.
    if s[1] <= 1e-10*s[0]:
        u, _, vt = np.linalg.svd(np.einsum("nij,nik->jk", r, expected))
    u[:, -1] *= np.sign(np.linalg.det(u @ vt))
    q = u @ vt
    scale = ((a @ q)*b).sum()/(a*a).sum()
    if not scale > 0:
        raise ValueError("Invalid similarity scale")
    delta = (scale*(a @ q)-b)/full_span
    distances, rotation = np.linalg.norm(delta, axis=1), angles(r @ q, expected)
    metrics = dict(frames=len(x), scale=float(scale), center_rmse_over_span=float(np.sqrt(np.mean(distances**2))),
                   center_max_over_span=float(distances.max()), rotation_median_deg=float(np.median(rotation)),
                   rotation_p95_deg=float(np.percentile(rotation, 95)), rotation_max_deg=float(rotation.max()))
    return metrics, delta, rotation


def pair_error(x, y, baseline):
    """Median first-order angular Sampson error on matched world rays."""
    t = baseline/np.linalg.norm(baseline)
    u, v = np.cross(t, x), np.cross(t, y)
    residual = (u*y).sum(axis=1)
    # Project each derivative into the tangent plane of its measured ray.
    norm2 = (u*u + v*v).sum(axis=1) - 2*residual**2
    return float(np.degrees(np.median(np.abs(residual)/np.sqrt(np.maximum(1e-14, norm2)))))


def check_bearings(images, pairs, offsets, left, right):
    """Validate the fixed archive written by prepare_pairs.py before indexing with it."""
    if (images.ndim != 2 or pairs.shape != (len(pairs), 2) or pairs.dtype.kind not in "iu"
            or np.any(pairs < 0) or np.any(pairs >= images.size)):
        raise ValueError("Expected pairs of valid lens images")
    if len(np.unique(np.sort(pairs, axis=1), axis=0)) != len(pairs):
        raise ValueError("Duplicate bearing pairs")
    if (offsets.shape != (len(pairs)+1,) or offsets.dtype.kind not in "iu" or offsets[0] != 0
            or offsets[-1] != len(left) or np.any(offsets[1:] <= offsets[:-1])):
        raise ValueError("Invalid offsets in bearing archive")
    for rays in (left, right):
        if rays.shape != (len(left), 3) or not np.allclose(np.linalg.norm(rays, axis=1), 1, atol=1e-6, rtol=0):
            raise ValueError("Expected finite, paired unit sensor bearings")


def score_bearings(run, data, exclusions=()):
    """Score all archived pairs whose frames were never offered to a compared solver."""
    images, pairs, offsets, left, right = (data[k] for k in ("images", "pairs", "offsets", "left", "right"))
    check_bearings(images, pairs, offsets, left, right)
    used = {(min(p["a"], p["b"]), max(p["a"], p["b"])) for r in (run, *exclusions) for p in r["pairs"]}
    rotations, centers = sensor_poses(run)
    count = images.shape[1]
    if len(centers) != images.size:
        raise ValueError("The solution and bearing archive use different lens images")
    registered = sum(v["registered"] for v in run["views"])
    result = dict(frames=len(run["views"]), registered=registered, dropped=len(run["views"])-registered,
                  suspect_scale=run.get("suspect_scale"))
    slots = pairs.astype(int)//count
    gaps = np.abs(slots[:, 1]-slots[:, 0])
    for key, mask in (("short", (7 <= gaps) & (gaps <= 12)), ("long", gaps >= 24),
                      ("gap_24_127", (24 <= gaps) & (gaps < 128)), ("gap_128_plus", gaps >= 128)):
        values = []
        excluded = missing = degenerate = matches = 0
        for i in np.flatnonzero(mask):
            a, b = pairs[i]
            if tuple(sorted(slots[i].tolist())) in used:
                excluded += 1
            elif centers[a] is None or centers[b] is None:
                missing += 1
            elif np.linalg.norm(baseline := centers[b]-centers[a]) < 1e-10:
                degenerate += 1
            else:
                rows = slice(offsets[i], offsets[i+1])
                values.append(pair_error(left[rows] @ rotations[a], right[rows] @ rotations[b], baseline))
                matches += int(rows.stop-rows.start)
        median, p90 = np.percentile(values, [50, 90]).tolist() if values else (None, None)
        result[key] = dict(available=int(mask.sum()), excluded=excluded, missing=missing, degenerate=degenerate,
                           evaluated=len(values), matches=matches, median_deg=median, p90_deg=p90)
    return result
