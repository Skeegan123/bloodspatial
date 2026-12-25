"""Optional sparse visual-inertial bundle adjustment before landmark fusion.

Rig-to-world Q and rig center C are the internal state. On disk each pose is
world-to-rig R=Q.T, t=-R C. Scale is metres per world unit. The IMU lever arm
is in rig metres, time in seconds and specific force in m/s². Raw observations
are in side-by-side sensor pixels with the original camera calibration.
"""
from dataclasses import dataclass, replace
import os
from time import perf_counter
import warnings

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import MatrixRankWarning, splu, spsolve
from scipy.spatial.transform import Rotation

from buffers import _header, _points, regular
from project import require


def _mv(a, b):
    return np.einsum("...ij,...j->...i", a, b)


def _length(v):
    return np.linalg.norm(v, axis=-1)


def _skew(v):
    x, y, z = np.moveaxis(v, -1, 0)
    zero = np.zeros_like(x)
    return np.stack([zero, -z, y, z, zero, -x, -y, x, zero], axis=-1).reshape(*v.shape, 3)


def _rotation(rows, n):
    r = np.asarray(rows, float)
    require(r.shape in ((n, 9), (n, 3, 3)), "Invalid rotation dimensions")
    r = r.reshape(n, 3, 3)
    require(np.isfinite(r).all() and np.allclose(r @ r.transpose(0, 2, 1), np.eye(3), atol=2e-6)
            and (np.linalg.det(r) > 0).all(), "Invalid rotation")
    return r


def _rays(cam, uv):
    """Batched near-branch inversion of the V6 Mei model, per rig_mei.blood."""
    require(cam["model"] == "mei" and len(cam["d"]) == 13, "Expected calibrated X5 lenses")
    d, xi = cam["d"], cam["xi"]
    u, v = ((uv - [cam["cx"], cam["cy"]]) / [cam["fx"], cam["fy"]]).T
    theta = np.deg2rad(cam["max_angle_deg"])
    limit = np.sin(theta)/(np.cos(theta)+xi)
    gain = limit/np.maximum(limit, np.hypot(u, v))
    x, y = u*gain, v*gain
    for _ in range(12):
        s = x*x+y*y
        a, b, c = s+2*x*x, s+2*y*y, 2*x*y
        px, py = d[5]+s*d[7], d[6]+s*d[8]
        radial = 1+s*(d[0]+s*(d[1]+s*(d[2]+s*(d[3]+s*d[4]))))
        ex = x*radial+a*px+c*py+s*(d[9]+s*d[11])-u
        ey = y*radial+b*py+c*px+s*(d[10]+s*d[12])-v
        if np.all(ex*ex+ey*ey < 1e-22):
            break
        dr = d[0]+s*(2*d[1]+s*(3*d[2]+s*(4*d[3]+s*5*d[4])))
        dx = 2*(x*dr+a*d[7]+c*d[8]+d[9]+2*s*d[11])
        dy = 2*(y*dr+b*d[8]+c*d[7]+d[10]+2*s*d[12])
        cross = 2*(y*px+x*py)
        xx, xy = radial+6*x*px+2*y*py+x*dx, cross+y*dx
        yy, yx = radial+6*y*py+2*x*px+y*dy, cross+x*dy
        det = xx*yy-xy*yx
        require(np.all((xx > 0) & (yy > 0) & (det > 1e-12)), "Folded Mei mapping")
        x -= (yy*ex-xy*ey)/det
        y -= (xx*ey-yx*ex)/det
    else:
        raise ValueError("Mei inversion failed")
    require(np.all(s <= limit**2 + 1e-10), "Observation outside calibration")
    k = (xi+np.sqrt(1+(1-xi*xi)*s))/(1+s)
    return np.column_stack([k*x, k*y, k-xi])


@dataclass
class _Tracks:
    slots: np.ndarray
    ray: np.ndarray
    origin: np.ndarray

    def subset(self, mask):
        return _Tracks(self.slots[mask], self.ray[mask], self.origin[mask])


def _measurements(files, spec, evidence, cache=None):
    # At most one track per starting exposure, sensor and quadrant. The
    # frame-wide feature identity disambiguates observations in overlaps.
    buckets = {}
    width, height = spec["width"], spec["height"]
    sensors = spec["sensors"]
    require(len(sensors) == 2, "Expected a dual lens rig")
    # A single solve may re-run the adjustment after verifying a loop. Only
    # share raw camera-space rays, never triangulations or optimized poses.
    if cache is not None:
        sources = []
        for part in files:
            with regular(part["path"]) as stream:
                s = os.fstat(stream.fileno())
            sources.append((part["start"], s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
        token = (width, height, repr(sensors), tuple(v["name"] for v in spec["frames"]), tuple(sources))
        if token == cache.get("token"):
            evidence.update(cache["counts"], reused_rays=True)
            return cache["tracks"]
    total = 0
    for part in files:
        start = part["start"]
        with regular(part["path"]) as stream:
            header = _header(stream)
            frames = spec["frames"][start:start+len(header["views"])]
            require([v["name"] for v in header["views"]] == [v["name"] for v in frames],
                    "Section exposures differ")
            for point in _points(stream):
                total += 1
                obs = point["obs"]
                if len(obs) < 3:
                    continue
                first, mid, last = obs[0], obs[len(obs)//2], obs[-1]
                if max(first["error_deg"], mid["error_deg"], last["error_deg"]) > .2:
                    continue
                sensor = first["sensor"]
                key = (first["i"]+start, sensor, first["x"] >= width*(sensor+.5), first["y"] >= height*.5)
                # Prefer well supported tracks without letting a single very
                # long track determine the entire sample for a region.
                if key not in buckets or len(obs) > buckets[key][0]:
                    buckets[key] = len(obs), start, (first, mid, last)
    # A shared native track can start earlier in one window. Do not let
    # even one sampled detection participate on both sides of the split.
    used = set()
    samples = []
    for _, start, obs in buckets.values():
        keys = [(o["i"]+start, o["feature"]) for o in obs]
        if used.isdisjoint(keys):
            used.update(keys)
            samples.append([(o["i"]+start, o["sensor"], o["x"], o["y"]) for o in obs])
    counts = dict(section_points=total, sampled_tracks=len(samples), duplicate_tracks=len(buckets)-len(samples))
    evidence.update(counts, reused_rays=False)
    require(len(samples) > 0, "No three-view tracks")
    samples = np.array(samples)
    slots = samples[:, :, 0].astype(int)
    require(np.all(np.diff(slots) > 0) and slots.min() >= 0 and slots.max() < len(spec["frames"]),
            "Invalid sampled exposure")
    ray, origin = measured_rays(sensors, width, samples[:, :, 1:].reshape(-1, 3))
    shape = (*slots.shape, 3)
    tracks = _Tracks(slots, ray.reshape(shape), origin.reshape(shape))
    if cache is not None:
        cache.update(token=token, counts=counts, tracks=tracks)
    return tracks


def measured_rays(sensors, width, samples):
    """Return rig-space directions and sensor origins for (lens, combined x, y)."""
    lens = samples[:, 0].astype(int)
    require(np.all((lens == 0) | (lens == 1)), "Invalid lens")
    rotation = _rotation([s["r"] for s in sensors], 2)
    origin = -_mv(rotation.transpose(0, 2, 1), [s["t"] for s in sensors])
    ray = np.empty((*lens.shape, 3))
    for s, sensor in enumerate(sensors):
        mask = lens == s
        uv = samples[mask, 1:] - [s*width, 0.]
        ray[mask] = _rays(sensor, uv) @ rotation[s]
    return ray, origin[lens]


@dataclass
class _State:
    c: np.ndarray
    q: np.ndarray
    gain: np.ndarray
    gravity: np.ndarray
    scale: float
    xyz: np.ndarray = None

    def step(self, delta, points):
        camera = delta[:-4].reshape(-1, 7)
        return _State(self.c+camera[:, :3], Rotation.from_rotvec(camera[:, 3:6]).as_matrix() @ self.q,
                      self.gain+camera[:, 6], self.gravity+delta[-4:-1], self.scale+delta[-1],
                      self.xyz+points)


def _triangulate(state, tracks):
    """Fit each landmark from its measured rays, preserving physical lens baselines."""
    q = state.q[tracks.slots]
    rays = _mv(q, tracks.ray)
    origin = state.c[tracks.slots]+_mv(q, tracks.origin)
    projection = np.eye(3)-rays[..., None]*rays[..., None, :]
    normal = projection.sum(axis=1)
    # Degenerate rays are rejected below. Damping only keeps the batch solvable.
    xyz = np.linalg.solve(normal+1e-10*np.eye(3), _mv(projection, origin).sum(axis=1)[..., None])[..., 0]
    relative = xyz[:, None]-origin
    depth = _length(relative)
    angle = np.rad2deg(2*np.arcsin(np.minimum(1, .5*_length(relative/depth[..., None]-rays))))
    return xyz, angle, (np.linalg.eigvalsh(normal)[:, 0] > .0006) & (depth.min(axis=1) > .05)


@dataclass
class _Factors:
    keys: np.ndarray
    coefficients: np.ndarray
    force: np.ndarray
    lever: np.ndarray
    gyro: np.ndarray
    initial: _State
    returns: tuple = ()


def _returns(ref, visits):
    """Relative motion from a corroborated two-visit reconstruction in its
    own gauge. Each visit estimates the scale separately, using only motion
    inside that visit. The endpoint separation is never assumed to be zero.
    """
    from section_graph import _Edge, _span

    for visit in visits:
        slots = np.asarray(visit["slots"])
        views = visit["views"]
        width = len(views)//2
        require(4 <= width <= 128 and slots.dtype.kind == "i" and slots.shape == (len(views),)
                and len(views) == 2*width
                and np.all(np.diff(slots) > 0) and 0 <= slots[0] < slots[-1] < len(ref.c)
                and all(v.get("registered", True) for v in views), "Invalid loop cameras")
        r = _rotation([v["r"] for v in views], len(slots))
        x = -_mv(r.transpose(0, 2, 1), [v["t"] for v in views])
        scales = []
        for i in (slice(None, width), slice(width, None)):
            base = ref.c[slots[i]], ref.q[slots[i]].transpose(0, 2, 1)
            scales.append(_Edge.make(0, 1, base, (x[i], r[i])).fit().scale)
        require(max(scales)/min(scales) <= 1.35, "Disagreeing loop scales")
        scale = np.sqrt(scales[0]*scales[1])
        pairs = slots.reshape(2, width).T
        shift = scale*_mv(r[:width], x[width:]-x[:width])
        relative = r[width:] @ r[:width].transpose(0, 2, 1)
        path = ref.c[np.linspace(slots[0], slots[-1], min(256, slots[-1]-slots[0]+1), dtype=int)]
        span = _span(path)
        sigma = .01*scale*min(_span(x[:width]), _span(x[width:]))
        yield pairs, shift, relative, sigma, span


def _loop(state, visit):
    pairs, shift, relative, sigma, span = visit
    a, b = pairs.T
    v = _mv(state.q[a], shift)
    residual = state.c[b]-state.c[a]-v
    angle = Rotation.from_matrix(state.q[b] @ relative @ state.q[a].transpose(0, 2, 1)).as_rotvec()
    center_loss, wc = _robust(residual, sigma)
    angle_loss, wa = _robust(angle, np.deg2rad(.25))
    blocks = np.zeros((len(pairs), 2, 6, 7))
    signs = np.array([-1., 1.])[:, None, None]*np.eye(3)
    blocks[:, :, :3, :3] = signs
    blocks[:, 0, :3, 3:6] = _skew(v)
    blocks[:, :, :3] *= wc[:, None, None, None]
    blocks[:, :, 3:, 3:6] = signs*wa[:, None, None, None]
    values = np.column_stack([residual*wc[:, None], angle*wa[:, None]])
    stats = dict(center_over_span=float(np.max(_length(residual))/span),
                 angle_deg=float(np.rad2deg(np.max(_length(angle)))), loss=float(center_loss+angle_loss))
    return stats, blocks, values


def _turn(q, measurement):
    cycle = q[1:] @ measurement @ q[:-1].transpose(0, 2, 1)
    return Rotation.from_matrix(cycle).as_rotvec()


def _prepare(poses, motion, evidence):
    n = len(poses)
    q = _rotation([p["r"] for p in poses], n).transpose(0, 2, 1)
    c = -_mv(q, [p["t"] for p in poses])
    r = _rotation(motion["rotations"], n)
    t = np.asarray(motion["times"], float)
    key = np.asarray(motion["keyframes"])
    require(t.shape == (n,) and np.all(np.diff(t) > 0) and np.isfinite(t).all()
            and key.ndim == 1 and key.dtype.kind == "i" and len(key) >= 12
            and np.all(np.diff(key) > 0) and 0 <= key[0] < key[-1] < n,
            "Invalid or insufficient keyframe timing")
    force = np.asarray(motion["key_forces"], float)
    lever = np.asarray(motion["lever"], float)
    require(force.shape == (len(key)-2, 3) and np.isfinite(force).all()
            and lever.shape == (3,) and _length(lever) < .3, "Invalid force or lever arm")
    gyro = r[1:] @ r[:-1].transpose(0, 2, 1)
    discrepancy = np.rad2deg(_length(_turn(q, gyro)))
    evidence.update(gyro_p95_deg=float(np.percentile(discrepancy, 95)), keyframes=len(key))
    require(evidence["gyro_p95_deg"] < 1 and np.max(discrepancy) < 8, "Gyro and visual increments disagree")

    # Difference of consecutive mean velocities, divided by the mean
    # interval. The force integral uses the same triangular temporal kernel.
    dt = np.diff(t[key])
    require(np.all((dt > .1) & (dt < 2)), "Unsupported inertial cadence")
    u, v = 1/dt[:-1], 1/dt[1:]
    diff = 2*np.column_stack([u, -u-v, v])/(dt[:-1]+dt[1:])[:, None]
    keys = np.lib.stride_tricks.sliding_window_view(key, 3)
    a = np.einsum("ij,ijk->ik", diff, c[keys])
    measured = _mv(q[key[1:-1]], force)-np.einsum("ij,ijk->ik", diff, _mv(q, lever)[keys])
    weight = np.ones(len(a))
    for _ in range(5):
        center = np.average(a, axis=0, weights=weight)
        excitation = np.average(_length(a-center)**2, weights=weight)
        require(excitation > 1e-6, "Scale unobservable at constant velocity")
        scale = np.average(np.sum((a-center)*measured, axis=1), weights=weight) / excitation
        gravity = np.average(measured-a*scale, axis=0, weights=weight)
        err = _length(a*scale+gravity-measured)
        weight = 1/(1+(err/.22)**2)
    activity = np.sqrt(excitation)*scale
    evidence.update(excitation=float(activity), initial_scale=float(scale), gravity_norm=float(_length(gravity)),
                    initial_force_median=float(np.median(err)))
    require(.25 < scale < 4 and 9.2 < _length(gravity) < 10.4 and activity > .18
            and np.median(err) < min(.55, .8*activity), "Weak excitation or inconsistent sensor scale")
    ref = _State(c, q, np.ones(n), gravity, scale)
    returns = tuple(_returns(ref, motion.get("returns", ())))
    if returns:
        evidence["returns_before"] = [_loop(ref, visit)[0] for visit in returns]
        require(all(v["center_over_span"] <= .10 and v["angle_deg"] <= 10 for v in evidence["returns_before"]),
                "Loop disagrees with input trajectory")
    return _Factors(keys, diff, force, lever, gyro, ref, returns)


def _blocks(data, indices, n):
    """One sparse row of blocks per residual group."""
    rows, width, height, depth = data.shape
    return sparse.bsr_matrix((data.reshape(-1, height, depth), indices.ravel(),
                              np.arange(rows+1)*width), shape=(rows*height, n*depth))


def _robust(vector, sigma):
    # Soft L1 per vector. Full trial costs and the IRLS step use the same
    # normalized residuals. The norm is rotation-invariant.
    strength = np.sqrt(1+np.sum(vector*vector, axis=-1)/(2*sigma)**2)
    return 8*(strength-1).sum(), 1/(sigma*np.sqrt(strength))


def _motion(state, f, jac):
    q, c, gain = state.q, state.c, state.gain
    n = len(c)
    ref = f.initial
    # Translation of the measured step expressed in the current world.
    # Give each step a scale with a smoothness prior instead of anchoring
    # absolute positions, so a slow scale correction can accumulate.
    basis = q @ ref.q.transpose(0, 2, 1)
    velocity = _mv(basis[:-1], np.diff(ref.c, axis=0))
    shift = velocity*gain[:-1, None]
    location = np.diff(c, axis=0)-shift
    angle = Rotation.from_matrix(basis[1:] @ basis[:-1].transpose(0, 2, 1)).as_rotvec()
    gyro = _turn(q, f.gyro)
    gyro_loss, gyro_weight = _robust(gyro, np.deg2rad(.13))
    # Visual odometry variances limit how far a noisy landmark sample can
    # move unsampled features. Scale smoothness is dimensionless per step.
    odometry_sigma = np.array([.0015/ref.scale]*3 + [np.deg2rad(.035)]*3 + [.006, .25])
    odometry = np.column_stack([location, angle, np.diff(gain), gain[:-1]-1])/odometry_sigma

    lever = _mv(q, f.lever)
    effect = _mv(q[f.keys[:, 1]], f.force)
    a = np.einsum("ij,ijk->ik", f.coefficients, c[f.keys])
    force = state.scale*a+np.einsum("ij,ijk->ik", f.coefficients, lever[f.keys])+state.gravity-effect
    # Adjacent triangular kernels share one interval. Inflate the noise
    # for this correlation. Do not also add the all-frame force estimates.
    acc_loss, w = _robust(force, .09)
    loss = np.sum(odometry*odometry)+gyro_loss+acc_loss
    loops = [_loop(state, visit) for visit in f.returns]
    loss += sum(stats["loss"] for stats, _, _ in loops)
    if not jac:
        return loss, _length(force), _length(gyro)

    edges = np.zeros((n-1, 2, 11, 7))
    signs = np.array([-1., 1.])[:, None, None]*np.eye(3)
    edges[:, :, :3, :3] = signs
    edges[:, 0, :3, 3:6] = _skew(shift)
    edges[:, 0, :3, 6] = -velocity
    # First-order SO(3) log differential near identity.
    edges[:, :, 3:6, 3:6] = signs
    edges[:, :, 6, 6] = [-1, 1]
    edges[:, 0, 7, 6] = 1
    edges[:, :, :8] /= odometry_sigma[None, None, :, None]
    edges[:, :, 8:, 3:6] = signs*gyro_weight[:, None, None, None]
    edge_matrix = _blocks(edges, np.lib.stride_tricks.sliding_window_view(np.arange(n), 2), n)
    edge_residual = np.column_stack([odometry, gyro*gyro_weight[:, None]])
    for visit, (_, blocks, values) in zip(f.returns, loops):
        edge_matrix = sparse.vstack([edge_matrix, _blocks(blocks, visit[0], n)])
        edge_residual = np.r_[edge_residual.ravel(), values.ravel()]
    triplets = np.zeros((len(a), 3, 3, 7))
    triplets[:, :, :, :3] = state.scale*np.eye(3)
    triplets[:, :, :, 3:6] = -_skew(lever[f.keys])
    triplets *= f.coefficients[..., None, None]
    triplets[:, 1, :, 3:6] += _skew(effect)
    matrix = _blocks(triplets*w[:, None, None, None], f.keys, n)
    aux = np.concatenate([np.broadcast_to(np.eye(3), (len(a), 3, 3)), a[..., None]], axis=-1)
    jacobian = sparse.bmat([[edge_matrix, None], [matrix, sparse.csr_matrix((aux*w[:, None, None]).reshape(-1, 4))]],
                           format="csr")
    return loss, jacobian, np.r_[edge_residual.ravel(), (force*w[:, None]).ravel()]


def _visual(state, tracks, jac):
    slots = tracks.slots
    q = state.q[slots]
    v = state.xyz[:, None]-state.c[slots]
    delta = v-_mv(q, tracks.origin)
    distance = _length(delta)
    unit = delta/distance[..., None]
    error = unit-_mv(q, tracks.ray)
    loss, weight = _robust(error, np.deg2rad(.09))
    if not jac:
        return loss

    # Express the body-frame residual in current world axes. For left
    # perturbations of Q, d(Qᵀ(P-C))/dθ = Qᵀ[P-C]×. A lens offset is
    # constant in body coordinates and does not enter this derivative.
    point = (np.eye(3)-unit[..., None]*unit[..., None, :])*(weight/distance)[..., None, None]
    camera = np.zeros((*slots.shape, 3, 7))
    camera[..., :3] = -point
    camera[..., 3:6] = point @ _skew(v)
    n = len(state.c)
    jc = _blocks(camera.reshape(-1, 1, 3, 7), slots, n)
    residual = error*weight[..., None]
    # Schur complement. Every landmark contributes a 3×3 diagonal block
    # and at most three camera blocks, independently of route length.
    h = np.sum(point @ point, axis=1)
    inv = np.linalg.inv(h+1e-8*np.eye(3))
    jp_r = _mv(point, residual).sum(axis=1)
    cross = point @ camera
    b = _blocks(cross, slots, n)
    inv_b = _blocks(inv[:, None] @ cross, slots, n)
    inv_r = _mv(inv, jp_r).ravel()
    normal = jc.T @ jc - b.T @ inv_b
    rhs = jc.T @ residual.ravel()-b.T @ inv_r
    return loss, normal, rhs, inv_b, inv_r


def _normal_step(matrix, rhs, evidence):
    # Only for the gauge-fixed, damped symmetric system. The gravity
    # and scale columns touch the whole walk. Eliminating them early
    # creates a dense camera block, especially after closing a loop.
    tolerance = 1e-8*max(np.linalg.norm(rhs), 1e-12)

    def accurate(step):
        return np.isfinite(step).all() and np.linalg.norm(matrix @ step-rhs) <= tolerance

    try:
        step = splu(matrix, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.,
                    options={"SymmetricMode": True}).solve(rhs)
        if accurate(step):
            return step
    except (RuntimeError, ArithmeticError, ValueError):
        pass
    evidence["pivot_fallbacks"] += 1
    step = spsolve(matrix, rhs)
    require(accurate(step), "Inaccurate visual-inertial linear solve")
    return step


def _optimize(state, tracks, f, evidence):
    evidence.update(pivot_fallbacks=0)
    steps = []
    for _ in range(5):
        visual, normal, rhs, inv_b, inv_r = _visual(state, tracks, True)
        sensor, j, r = _motion(state, f, True)
        if not steps:
            evidence.update(initial_cost=float(visual+sensor))
        a = (j.T @ j+sparse.block_diag([normal, sparse.csr_matrix((4, 4))])).tocsc()
        gradient = j.T @ r+np.r_[rhs, np.zeros(4)]
        # The first measured rig fixes origin and attitude. Retain a weak
        # diagonal floor for shallow tracks and backtrack on the joint cost.
        damped = a[6:, 6:]+sparse.eye(a.shape[0]-6, format="csc")*1e-6
        update = np.r_[np.zeros(6), _normal_step(damped, -gradient[6:], evidence)]
        points = -(inv_r+inv_b @ update[:-4]).reshape(-1, 3)
        for alpha in (1., .5, .25, .125):
            candidate = state.step(alpha*update, alpha*points)
            cost = _visual(candidate, tracks, False)+_motion(candidate, f, False)[0]
            if cost < visual+sensor:
                state = candidate
                steps.append(float(cost))
                break
        else:
            break
        if visual+sensor-cost < 1e-5*(visual+sensor):
            break
    evidence.update(steps=steps)
    require(steps, "No decreasing visual-inertial update")
    return state


def _fit(poses, files, spec, motion, evidence, cache):
    require(len(poses) == len(spec["frames"]), "Camera count differs from input")
    factors = _prepare(poses, motion, evidence)
    ref = factors.initial
    tracks = _measurements(files, spec, evidence, cache)
    xyz, error, good = _triangulate(ref, tracks)
    good &= (error.max(axis=1) < .6)
    coverage = np.bincount(tracks.slots[good].ravel(), minlength=len(poses))
    evidence.update(triangulated=int(good.sum()), covered=int(np.sum(coverage >= 3)))
    require(good.sum() >= 3*len(poses) and good.mean() >= .60 and evidence["covered"] >= .90*len(poses),
            "Inadequate visual support")
    # Hold back entire observations of sampled tracks for an internal
    # consistency check. These still participated in the section solves.
    hold = good & (np.arange(len(good)) % 7 == 0)
    fit = good & ~hold
    require(hold.sum() >= 10 and fit.sum() > 0, "Too little validation support")
    evidence.update(landmarks=int(fit.sum()), observations=int(fit.sum()*3), held_out=int(hold.sum()))
    state = _optimize(replace(ref, xyz=xyz[fit]), tracks.subset(fit), factors, evidence)
    _, after, valid = _triangulate(state, tracks.subset(hold))
    _, force, gyro = _motion(state, factors, False)
    dq = state.q @ ref.q.transpose(0, 2, 1)
    relative = _mv(dq[:-1], np.diff(ref.c, axis=0))
    shift = _length(np.diff(state.c, axis=0)-relative*state.gain[:-1, None])*state.scale
    turn = np.rad2deg(Rotation.from_matrix(dq[1:] @ dq[:-1].transpose(0, 2, 1)).magnitude())
    before_p95 = float(np.percentile(error[hold], 95))
    after_p95 = float(np.percentile(after, 95))
    evidence.update(validation_before_deg=before_p95, validation_after_deg=after_p95,
                    validation_rejected=int((~valid).sum()), scale=float(state.scale),
                    scale_range=[float(state.gain.min()), float(state.gain.max())],
                    max_step_m=float(shift.max()), max_turn_deg=float(turn.max()),
                    final_force_median=float(np.median(force)),
                    final_gyro_p95_deg=float(np.percentile(np.rad2deg(gyro), 95)))
    require(valid.mean() >= .98 and after_p95 <= min(.36, 1.08*before_p95+.007),
            "Visual holdout degraded")
    require(.6 < state.gain.min() and state.gain.max() < 1.6 and .75 < state.scale/ref.scale < 1.25
            and 9.2 < _length(state.gravity) < 10.4 and shift.max() < .025 and turn.max() < .35,
            "Excessive local change")
    require(evidence["final_force_median"] <= 1.05*evidence["initial_force_median"]+.005
            and evidence["final_gyro_p95_deg"] <= 1.1*evidence["gyro_p95_deg"]+.02,
            "Inertial consistency degraded")
    if factors.returns:
        evidence["returns_after"] = [_loop(state, visit)[0] for visit in factors.returns]
        for initial, final in zip(evidence["returns_before"], evidence["returns_after"]):
            require(final["loss"] < initial["loss"] and final["center_over_span"] < .10
                    and final["angle_deg"] < 10 and after_p95 <= before_p95+.005,
                    "Loop did not improve consistent geometry")
    r = state.q.transpose(0, 2, 1)
    return [dict(p, r=rotation.ravel().tolist(), t=t.tolist()) for p, rotation, t in
            zip(poses, r, -_mv(r, state.c), strict=True)]


def adjust(poses, files, spec, motion, evidence, cache=None):
    """Return updated world-to-rig poses or the unchanged visual solution.

    Landmark coordinates are nuisance variables here. The native fusion stage
    re-triangulates and validates the full observation set at the returned poses.
    Optional cache is a fresh dict scoped to this solve and its loop retries.
    """
    started = perf_counter()
    evidence.update(accepted=False)
    try:
        with warnings.catch_warnings(), np.errstate(invalid="raise", divide="raise", over="raise"):
            warnings.simplefilter("error", MatrixRankWarning)
            result = _fit(poses, files, spec, motion, evidence, cache)
    except (ValueError, TypeError, IndexError, KeyError, OSError, ArithmeticError,
            np.linalg.LinAlgError, MatrixRankWarning) as exc:
        evidence.update(reason=str(exc))
        return poses
    finally:
        evidence.update(seconds=round(perf_counter()-started, 4))
    evidence.update(accepted=True)
    return result
