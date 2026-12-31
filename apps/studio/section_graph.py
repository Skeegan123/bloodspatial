"""Sparse Sim(3) alignment of registered sections of a single rig walk.

Input and output poses map world to rig. A node maps local scene points into
the global gauge by X' = s Q X + d. This maps the rig center the same way
and the rotation to R Q^T. Physical sensor offsets never enter a similarity.
"""
from dataclasses import dataclass, replace

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import gaussian_filter1d, median_filter
from scipy.optimize import least_squares
from scipy.sparse import coo_matrix, kron, bmat
from scipy.spatial.distance import pdist
from scipy.spatial.transform import Rotation


def _cameras(views):
    if not all(v["registered"] is True and v["name"] and v["feature_key"] for v in views):
        raise ValueError("Every section pose must be measured and have an exposure identity")
    r = np.array([v["r"] for v in views], dtype=float).reshape(len(views), 3, 3)
    t = np.array([v["t"] for v in views], dtype=float).reshape(len(views), 3)
    if (not np.isfinite(t).all() or not np.isfinite(r).all() or
            not np.allclose(r @ r.transpose(0, 2, 1), np.eye(3), atol=2e-6, rtol=0)
            or (np.linalg.det(r) < 0).any()):
        raise ValueError("Invalid world-to-rig pose")
    return -np.einsum("nji,nj->ni", r, t), r


@dataclass
class _Similarity:
    q: np.ndarray
    d: np.ndarray
    scale: float

    def apply(self, x):
        return self.scale * (x @ self.q.T) + self.d

    def compose(self, other):
        return _Similarity(self.q @ other.q, self.apply(other.d), self.scale * other.scale)

    def inverse(self):
        return _Similarity(self.q.T, -self.q.T @ self.d / self.scale, 1 / self.scale)

    def record(self):
        return dict(r=self.q.ravel().tolist(), t=self.d.tolist(), scale=float(self.scale))


_IDENTITY = _Similarity(np.eye(3), np.zeros(3), 1.)


def _span(x):
    # Limit the influence of a single rogue center on the acceptance denominator.
    radius = np.linalg.norm(x - np.median(x, axis=0), axis=1)
    diameter = min(pdist(x).max(), 2 * np.quantile(radius, .9))
    if not diameter > 1e-8:
        raise ValueError("No translation to constrain scale")
    return diameter


@dataclass
class _Edge:
    left: int
    right: int
    x: np.ndarray
    y: np.ndarray
    relative: np.ndarray
    sx: float
    sy: float

    @classmethod
    def make(cls, left, right, first, second):
        x, rx = first
        y, ry = second
        return cls(left, right, x, y, rx.transpose(0, 2, 1) @ ry, _span(x), _span(y))

    def errors(self, a, b):
        length = min(self.sx*a.scale, self.sy*b.scale)
        centers = np.linalg.norm(a.apply(self.x)-b.apply(self.y), axis=1) / length
        angles = Rotation.from_matrix(a.q @ self.relative @ b.q.T).magnitude()
        return centers, np.rad2deg(angles)

    def check(self, a, b):
        centers, angles = self.errors(a, b)
        good = (centers < .03) & (angles < 1.5)
        median, p95 = np.percentile(centers, [50, 95])
        rotation = np.percentile(angles, 95)
        # A single corrupted pose can pass a percentile check. Blending it
        # would introduce a jump even if all other poses agree exactly.
        if not (median < .03 and p95 < .10 and rotation < 1.5 and good.mean() >= .75
                and centers.max() < .20 and angles.max() < 3):
            raise ValueError(f"Inconsistent overlap ({good.sum()}/{len(good)} inliers, "
                             f"median center {median:.2%}, p95 {p95:.2%}/{rotation:.3f} deg, "
                             f"max {centers.max():.2%}/{angles.max():.3f} deg)")
        for points in (self.x[good], self.y[good]):
            _span(points)
            if len(np.unique(points, axis=0)) < .75*len(good):
                raise ValueError("Insufficient distinct inlier centers")
        return dict(shared=len(good), inliers=int(good.sum()), median_center_over_span=float(median),
                    p95_center_over_span=float(p95), p95_angle_deg=float(rotation),
                    max_center_over_span=float(centers.max()), max_angle_deg=float(angles.max()))

    def fit(self):
        # Fit right -> left. Measured relative orientations constrain roll
        # even when a straight corridor leaves center-only fitting singular.
        rotations = Rotation.from_matrix(self.relative)
        q = rotations.mean().as_matrix()
        dx, dy = pdist(self.x), pdist(self.y)
        valid = (dx > .1*self.sx) & (dy > .1*self.sy)
        if not valid.any():
            raise ValueError("No shared baseline")
        scale = np.median(dx[valid] / dy[valid])
        fit = _Similarity(q, np.median(self.x - scale*(self.y @ q.T), axis=0), scale)
        for _ in range(5):
            centers, angles = self.errors(_IDENTITY, fit)
            w = 1 / (1 + (centers/.01)**2 + (angles/.25)**2)
            q = rotations.mean(weights=w).as_matrix()
            x = np.average(self.x, axis=0, weights=w)
            y = np.average(self.y, axis=0, weights=w)
            rotated = (self.y - y) @ q.T
            denominator = np.sum(w[:, None]*rotated**2)
            numerator = np.sum(w[:, None]*rotated*(self.x-x))
            if not (numerator > 0 and denominator > 0):
                raise ValueError("Unobservable or reversed overlap scale")
            scale = numerator / denominator
            fit = _Similarity(q, x-scale*(q @ y), scale)
        self.check(_IDENTITY, fit)
        return fit


def _solve(initial, edges, fixed, observations=()):
    """Optimize all common centers and rotations, with seven variables per free node."""
    free = np.delete(np.arange(len(initial)), fixed)
    if not len(free):
        return initial, True
    left, right = (np.repeat([getattr(e, key) for e in edges], [len(e.x) for e in edges])
                   for key in ("left", "right"))
    x, y, relative = (np.concatenate([getattr(e, key) for e in edges]) for key in ("x", "y", "relative"))
    spans = np.repeat([np.sqrt(e.sx*e.sy) for e in edges], [len(e.x) for e in edges])
    scale = np.array([a.scale for a in initial])
    q = np.stack([a.q for a in initial])
    d = np.stack([a.d for a in initial])
    if observations:
        from section_motion import Priors
        priors = Priors(observations, initial)

    # Perturb each similarity around its own section, avoiding large lever
    # arms from an arbitrary origin in a long walk.
    pivot = np.stack([np.mean(x[left == i] if i in left else y[right == i], axis=0)
                      for i in range(len(initial))])
    origin = scale[:, None] * np.einsum("nij,nj->ni", q, pivot) + d
    x = x - pivot[left]
    y = y - pivot[right]

    def unpack(params):
        delta = np.zeros((len(initial), 7))
        delta[free] = params[:len(free)*7].reshape(-1, 7)
        return (Rotation.from_rotvec(delta[:, :3]).as_matrix() @ q,
                origin + delta[:, 3:6], scale * np.exp(delta[:, 6]))

    def residual(params):
        rotation, translation, s = unpack(params)
        linear = rotation * s[:, None, None]
        a = np.einsum("nij,nj->ni", linear[left], x) + translation[left]
        b = np.einsum("nij,nj->ni", linear[right], y) + translation[right]
        length = spans * np.sqrt(s[left]*s[right])
        error = rotation[left] @ relative @ rotation[right].transpose(0, 2, 1)
        angle = Rotation.from_matrix(error).as_rotvec()
        visual = np.column_stack(((a-b)/(.01*length[:, None]), angle/np.deg2rad(.25))).ravel()
        if observations:
            return np.r_[visual, priors.residual(params[-4:],rotation,s)]
        return visual

    # Each observation depends only on its two nodes. Finite differencing
    # uses disjoint column groups, keeping the solve sparse even on cycles.
    nodes = np.column_stack((left, right))
    rows = np.arange(len(left))[:, None].repeat(2, axis=1)
    mask = nodes != fixed
    columns = np.searchsorted(free, nodes[mask])
    pattern = coo_matrix((np.ones(len(columns)), (rows[mask], columns)), shape=(len(left), len(free)))
    # Without a fixed backbone, incremental scale and heading can be very
    # weakly constrained along a long chain. Resolve the sparse linear step
    # more accurately instead of accepting an unfinished nonlinear fit.
    linear = {} if fixed else dict(atol=1e-9, btol=1e-9, maxiter=28*len(free))
    jac = kron(pattern, np.ones((6, 7)), format="csr")
    if observations:
        membership = coo_matrix(priors.index[:, None] == free)
        jac = bmat([[jac, None], [kron(membership, np.ones((4,7))),
                                 coo_matrix(np.ones((4*len(observations),4)))]], format="csr")
    result = least_squares(residual, np.zeros(jac.shape[1]), loss="soft_l1", x_scale="jac",
                           jac_sparsity=jac,
                           tr_options=linear, max_nfev=80)
    rotation, translation, s = unpack(result.x)
    nodes = [_Similarity(r, t-k*(r @ p), k) for r, t, k, p in zip(rotation, translation, s, pivot)]
    if observations:
        gain = np.exp(priors.origin+result.x[-4])
        nodes = [_Similarity(a.q, gain*a.d, gain*a.scale) for a in nodes]
    return nodes, result.success


def _optimize(chain, adjacent, controls, observations=()):
    # A sparse solve can fit each section on its own yet contradict the
    # others around a cycle. Discard failed optional links and refit without
    # their influence. Every retry removes at least one edge.
    while True:
        initial, edges, fixed = chain.copy(), adjacent.copy(), 0
        active = []
        for status, links in controls:
            sections = [e.right for e, _ in links]
            status.update(accepted=len(links) >= 2, sections=sections)
            if not status["accepted"]:
                continue
            node = len(initial)
            edge, fit = max(links, key=lambda item: len(item[0].x))
            if status["name"] == "backbone":
                gauge = fit.compose(initial[edge.right].inverse())
                initial = [gauge.compose(transform) for transform in initial]
                initial.append(_IDENTITY)
                fixed = node
            else:
                initial.append(initial[edge.right].compose(fit.inverse()))
            edges.extend(replace(e, left=node) for e, _ in links)
            active.append((node, status, links))
        solution, converged = _solve(initial, edges, fixed, observations)
        retry = False
        for node, status, links in active:
            for k in reversed(range(len(links))):
                edge, _ = links[k]
                try:
                    edge.check(solution[node], solution[edge.right])
                except ValueError as exc:
                    status["rejected"].append(dict(section=edge.right, reason=f"Global fit failed: {exc}"))
                    links.pop(k)
                    retry = True
        if not retry:
            if not converged:
                raise ValueError("Section graph did not converge")
            # A bridge may satisfy its own broad-baseline checks but bend
            # a short, mandatory overlap beyond tolerance. Drop optional
            # cycles crossing that cut and refit from the original chain.
            for edge in adjacent:
                try:
                    edge.check(solution[edge.left], solution[edge.right])
                except ValueError as exc:
                    for _, status, links in active:
                        if links and links[0][0].right <= edge.left < links[-1][0].right:
                            status["rejected"].append(dict(join=edge.left, reason=str(exc)))
                            links.clear()
                            retry = True
            if retry:
                continue
            return solution[:len(chain)], solution[fixed] if fixed else None


def _drift(slots, residual, count, max_change, max_shift):
    """Estimate slow changes of gauge, ignoring unsupported or erratic residuals."""
    # A real drift should be predictable without the sample itself. Require
    # at least a factor of two in RMS over leaving the residual uncorrected.
    for lag in (1, 2):
        observed = residual[lag:-lag]
        miss = observed - .5*(residual[2*lag:] + residual[:-2*lag])
        if np.linalg.norm(miss) >= .5*np.linalg.norm(observed):
            return None
    # Reject isolated spikes and smooth over two coarse sample intervals.
    # Interpolate only the correction, never the camera path. Hold the
    # endpoint correction constant outside the measured control interval.
    filtered = median_filter(residual, (3, 1), mode="mirror")
    smooth = gaussian_filter1d(filtered, 2, axis=0, mode="nearest")
    change = PchipInterpolator(slots, smooth)(np.arange(count).clip(slots[0], slots[-1]))
    if (np.linalg.norm(change, axis=1).max() > max_shift or
            (np.linalg.norm(np.diff(change, axis=0), axis=1) > max_change).any()):
        return None
    return change


def _correct(centers, rotations, anchors, status, transform):
    """Correct measured poses only with a fully supported regular backbone."""
    slots = np.array(sorted(anchors))
    count = len(centers)
    if len(slots) < 16 or not all(v["registered"] for v in anchors.values()):
        return
    stride = slots[1]-slots[0]
    if (not np.all(np.diff(slots) == stride) or slots[0] >= stride or
            count-1-slots[-1] >= stride):
        return
    x, r = _cameras([anchors[k] for k in slots])
    # The metric fit also rescales the fixed backbone node.
    x, r = transform.apply(x), r @ transform.q.T
    # Bound center shifts by a quarter of one typical coarse step and
    # changes to each measured displacement by five percent of its length.
    steps = np.linalg.norm(np.diff(centers, axis=0), axis=1)
    spacing = np.median(np.linalg.norm(np.diff(x, axis=0), axis=1))
    shift = _drift(slots, x-centers[slots], count, .05*steps, .25*spacing)
    # With world-to-rig rotations, the correction in world axes is Rb^T R.
    residual = Rotation.from_matrix(r.transpose(0, 2, 1) @ rotations[slots]).as_rotvec(degrees=True)
    turn = _drift(slots, residual, count, .01, .25)
    status.update(center_drift=shift is not None, rotation_drift=turn is not None)
    if shift is not None:
        centers += shift
    if turn is not None:
        rotations[:] = rotations @ Rotation.from_rotvec(turn, degrees=True).inv().as_matrix()


def _blend(sections, cameras, transforms, anchors, constraints, backbone):
    count = sections[-1][0] + len(sections[-1][1])
    centers, rotations = np.zeros((count, 3)), np.zeros((count, 3, 3))
    weights = np.zeros(count)
    for i, ((start, views), (x, r), transform) in enumerate(zip(sections, cameras, transforms)):
        end = start + len(views)
        w = np.ones(len(views))
        if i:
            prev, rows = sections[i-1]
            n = prev + len(rows) - start
            w[:n] *= np.linspace(0, 1, n)
        if i+1 < len(sections):
            n = end - sections[i+1][0]
            w[-n:] *= np.linspace(1, 0, n)
        w = w*w*(3-2*w)
        weights[start:end] += w
        centers[start:end] += w[:, None]*transform.apply(x)
        rotations[start:end] += w[:, None, None]*(r @ transform.q.T)
    # Project the weighted rotation sum onto SO(3). Only simultaneous
    # observations can contribute to a pose. No gaps are interpolated.
    centers /= weights[:, None]
    u, _, vt = np.linalg.svd(rotations)
    rotations = u @ vt
    if (np.linalg.det(rotations) < 0).any():
        raise ValueError("Ambiguous orientation in overlap")
    if backbone is not None:
        status, links = constraints[0]
        if len(links) == len(sections) and all(len(e.x) >= 8 for e, _ in links):
            _correct(centers, rotations, anchors, status, backbone)
    return [dict(r=r.ravel().tolist(), t=(-r @ x).tolist()) for x, r in zip(centers, rotations)]


def check_overlap(left, right):
    """Check two local measurements of the same ordered exposures before global alignment."""
    if [(v["name"], v["feature_key"]) for v in left] != [(v["name"], v["feature_key"]) for v in right]:
        raise ValueError("Mismatched overlap exposures")
    _Edge.make(0, 1, _cameras(left), _cameras(right)).fit()


def align(sections, anchors=None, bridges=None, *, loop=None, observations=()):
    """Align ordered (zero-based start, views) windows of up to 256 poses.

    Anchors, bridges and any verified loop are independent solves keyed by the same
    global frame slots. Each gets its own similarity. A supported backbone
    supplies the gauge, otherwise the first section does. Join ranges are
    half-open and cut is the first slot owned by the right section.
    """
    if not sections or sections[0][0] != 0:
        raise ValueError("A walk must begin at frame index zero")
    exposures, names = {}, set()
    cameras, edges, initial = [], [], [_IDENTITY]
    joins = []
    for i, (start, views) in enumerate(sections):
        if type(start) is not int or not 2 <= len(views) <= 256:
            raise ValueError("Invalid local section")
        for k, view in enumerate(views, start):
            identity = view["name"], view["feature_key"]
            if ((k in exposures and exposures[k] != identity)
                    or (k not in exposures and view["name"] in names)):
                raise ValueError(f"Incompatible exposure at index {k}")
            exposures[k] = identity
            names.add(view["name"])
        cameras.append(_cameras(views))
        if i:
            prev, rows = sections[i-1]
            end = prev + len(rows)
            n = end-start
            if not (prev < start and 8 <= n < len(views)):
                raise ValueError(f"Join {i-1}/{i} needs ordered sections with at least eight shared positions")
            try:
                edge = _Edge.make(i-1, i, tuple(a[-n:] for a in cameras[i-1]), tuple(a[:n] for a in cameras[i]))
                initial.append(initial[-1].compose(edge.fit()))
            except ValueError as exc:
                raise ValueError(f"Rejected join {i-1}/{i} at [{start}, {end}): {exc}") from exc
            edges.append(edge)
            joins.append(dict(left=i-1, right=i, start=start, end=end, cut=start+n//2))

    constraints = []
    controls = ([("backbone", anchors)] if anchors else []) + [
        (f"bridge-{i}", bridge) for i, bridge in enumerate(bridges or [])]
    if loop:
        controls.append(("loop", loop))
    for label, control in controls:
        if len(control) > 256:
            raise ValueError("A sparse control must be a bounded local solve")
        for k, view in control.items():
            if exposures.get(k) != (view["name"], view["feature_key"]):
                raise ValueError(f"Mismatched {label} exposure at index {k}")
        links, failures = [], []
        for i, (start, views) in enumerate(sections):
            common = sorted(k for k, v in control.items() if start <= k < start+len(views) and v["registered"])
            if len(common) < 4:
                continue
            try:
                edge = _Edge.make(-1, i, _cameras([control[k] for k in common]),
                                  tuple(a[np.subtract(common, start)] for a in cameras[i]))
                links.append((edge, edge.fit()))
            except ValueError as exc:
                failures.append(dict(section=i, reason=str(exc)))
        constraints.append((dict(name=label, rejected=failures), links))

    solution, backbone = _optimize(initial, edges, constraints, observations)
    gauge = "backbone" if backbone is not None else "first-section"
    if observations:
        gauge += "+imu-scale"
    for join, edge in zip(joins, edges):
        try:
            join.update(edge.check(solution[edge.left], solution[edge.right]))
        except ValueError as exc:
            raise ValueError(f"Rejected global join {edge.left}/{edge.right}: {exc}") from exc
    poses = _blend(sections, cameras, solution, anchors, constraints, backbone)
    return dict(transforms=[a.record() for a in solution], poses=poses,
                joins=joins, constraints=[status for status, _ in constraints], gauge=gauge)
