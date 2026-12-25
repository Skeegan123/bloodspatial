"""Estimate and apply a rigid, Z-up ground frame without editing a reconstruction."""
try:
    import numpy as np
except ModuleNotFoundError as exc:
    if exc.name != "numpy":
        raise
    np = None


def _vertical(walk, rotations):
    # The accelerometer measures upward specific force in each local section.
    votes = {}
    try:
        if walk and walk["inertial"]["bundle"]["accepted"]:
            transforms = walk["transforms"]
            for row in walk["inertial"]["observations"]:
                i = row["section"]
                if 0 <= i < len(transforms):
                    vote = np.reshape(transforms[i]["r"], (3, 3)) @ np.reshape(row["gravity"], 3)
                    if .98 < np.linalg.norm(vote) < 1.02:
                        votes[i] = vote
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        # Old reports can have only partial section diagnostics.
        votes.clear()
    if len(votes) >= 2:
        up = np.mean(list(votes.values()), axis=0)
        length = np.linalg.norm(up)
        if .98 < length < 1.02:
            return up / length, "gravity"
    # Each world-to-rig rotation has the camera's down direction in row 1.
    up = -rotations[:, 1].mean(axis=0)
    length = np.linalg.norm(up)
    return (up / length, "cameras") if length > .55 else (None, None)


def _plane(x, cameras, up, limit):
    """Propose from low points, but score against the whole scene, including points below."""
    z = x @ up
    low = x[(z <= np.quantile(z, .30)) & (z > -1.5)]
    if len(low) < 32:
        return None
    a, b, c = low[np.random.default_rng(0).integers(len(low), size=(3, 640))]
    normals = np.cross(a-b, c-b)
    lengths = np.linalg.norm(normals, axis=1)
    use = np.abs(normals @ up) > limit * lengths
    normals = normals[use] / lengths[use, None]
    normals *= np.sign(normals @ up)[:, None]
    offsets = -np.sum(a[use]*normals, axis=1)
    valid = (offsets > .25) & (offsets < 2)
    normals = np.vstack([up, normals[valid]])
    offsets = np.r_[1., offsets[valid]]
    probe = x[::max(1, (len(x)+2047)//2048)]
    distance = probe @ normals.T + offsets
    support = np.sum(abs(distance) < .035*offsets, axis=0)
    below = np.sum(distance < -.08*offsets, axis=0)
    best = np.argmax(support-1.5*below)
    normal, height = normals[best], offsets[best]

    for width in (.05, .035, .025):
        rows = x[abs(x @ normal + height) < width*height]
        if len(rows) < 32:
            return None
        center = rows.mean(axis=0)
        centered = rows-center
        values, vectors = np.linalg.eigh(centered.T @ centered / len(rows))
        normal = vectors[:, 0] * np.sign(vectors[:, 0] @ up)
        height = -center @ normal
        if height <= .25 or normal @ up < limit:
            return None
    # Reject a line, a shelf, a diffuse lower tail or a plane through the walk.
    z = (x @ normal + height) / height
    close = abs(z) < .025
    flank = (abs(z) > .045) & (abs(z) < .095)
    if (values[1] < (.22*height)**2 or close.sum() < max(32, .015*len(x)) or
            np.mean(z < -.08) > .05 or close.sum() < 2*flank.sum() or
            np.quantile(cameras @ normal, .05) < -.85*height):
        return None
    return normal, height, int(close.sum()), float(np.median(abs(z[close])))


def _heading(x):
    """Seek orthogonal vertical walls by counting pairs in nearby projected bins."""
    side = x[(x[:, 2] > .12) & (x[:, 2] < 2.5), :2]
    if len(side) < 128:
        return None
    side = side - np.median(side, axis=0)
    radius = np.linalg.norm(side, axis=1)
    # Bound histogram storage even for a distant erroneous triangulation.
    side = side[radius <= min(128, np.quantile(radius, .98))]
    if len(side) < 128:
        return None
    side = side[::(len(side)+8191)//8192] / .018

    def score(angle):
        c, s = np.cos(angle), np.sin(angle)
        result = 0
        for axis in ((c, s), (-s, c)):
            bins = np.rint(side @ axis).astype(np.int64)
            counts = np.bincount(bins-bins.min())
            result += counts @ counts + 2*(counts[1:] @ counts[:-1]) - len(side)
        return result

    coarse = np.deg2rad(np.arange(-44, 46, 2))
    scores = [score(a) for a in coarse]
    fine = coarse[np.argmax(scores)] + np.deg2rad(np.arange(-16, 17) / 8)
    best = max(fine, key=score)
    if score(best) > 1.15*np.median(scores):
        return best
    return None


def estimate(report, points):
    """Return world-to-floor axes and origin in original scene units, or no reliable fit."""
    views = [v for v in report["views"] if v["registered"]]
    if np is None or len(views) < 3 or len(points) < 96 or report.get("suspect_scale"):
        return None
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            return _fit(report, views, np.asarray(points, dtype=float))
    except (FloatingPointError, np.linalg.LinAlgError):
        return None


def _fit(report, views, points):
    r = np.array([v["r"] for v in views], dtype=float).reshape(-1, 3, 3)
    cameras = -np.einsum("nji,nj->ni", r, [v["t"] for v in views])
    up, source = _vertical(report.get("walk", {}), r)
    if up is None:
        return None
    origin = np.median(cameras, axis=0)
    origin += np.median((cameras-origin) @ up)*up
    x = points-origin
    scale = -np.quantile(x @ up, .035)
    if not np.isfinite(scale) or scale <= 0:
        return None
    x /= scale
    limit = np.cos(np.deg2rad(8 if source == "gravity" else 45))
    plane = _plane(x, (cameras-origin)/scale, up, limit)
    if plane is None:
        return None
    normal, height, support, error = plane
    right = r[len(r)//2, 0]
    if abs(right @ normal) > .95:
        right = np.eye(3)[np.argmin(abs(normal))]
    right = right - (right @ normal)*normal
    right /= np.linalg.norm(right)
    axes = np.stack([right, np.cross(normal, right), normal])
    x = x @ axes.T / height
    x[:, 2] += 1
    angle = _heading(x)
    if angle is not None:
        c, s = np.cos(angle), np.sin(angle)
        axes[:2] = np.array([[c, s], [-s, c]]) @ axes[:2]
    xy = (points-origin) @ axes[:2].T
    center = np.quantile(xy, (.02, .98), axis=0).mean(axis=0)
    origin += center @ axes[:2] - (height*scale)*normal
    return dict(r=axes.ravel().tolist(), origin=origin.tolist(), reference=source,
                walls=angle is not None, support=support, sampled=len(points),
                tilt_deg=float(np.degrees(np.arccos(np.clip(normal @ up, -1, 1)))),
                median_error=float(error*height*scale), camera_height=float(height*scale))


def aligned(report, points, frame):
    """X' = A (X - origin). For world-to-rig extrinsics, R' = R Aᵀ and t' = t + R origin."""
    a, origin = frame["r"], frame["origin"]

    def apply(r, p):
        x, y, z = p
        return [r[i]*x + r[i+1]*y + r[i+2]*z for i in (0, 3, 6)]

    def position(p):
        return apply(a, (p[i]-origin[i] for i in range(3)))

    def times_transpose(r, s):
        return [v for i in (0, 3, 6) for v in apply(s, r[i:i+3])]

    def camera(v):
        if not v["registered"]:
            return v
        delta = apply(v["r"], origin)
        return dict(v, r=times_transpose(v["r"], a), t=[v["t"][i]+delta[i] for i in range(3)])

    def section(s):
        # For X = scale Q X_local + d, Q' = A Q and d' = A (d - origin).
        qt = [s["r"][i] for i in (0, 3, 6, 1, 4, 7, 2, 5, 8)]
        return dict(s, r=times_transpose(a, qt), t=position(s["t"]))

    header = dict(report, views=[camera(v) for v in report["views"]], source_to_ground=frame)
    if header.get("walk"):
        walk = dict(header["walk"], gauge="ground")
        if "transforms" in walk:
            walk["transforms"] = [section(s) for s in walk["transforms"]]
        header["walk"] = walk
    return header, (dict(p, xyz=position(p["xyz"])) for p in points)
