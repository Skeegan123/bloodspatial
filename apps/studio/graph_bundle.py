"""Joint adjustment of local and verified return tracks in a calibrated rig.

Input and output take world to rig. Internally Q takes rig to world, C is the
rig center, and the physical lens offsets stay fixed in the original rig axes.
Only the correction to the measured trajectory is interpolated.
"""
from dataclasses import dataclass
from time import perf_counter
import warnings

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import MatrixRankWarning, spsolve
from scipy.spatial.transform import Rotation

from graph_storage import scratch_matrix
from inertial_bundle import _blocks, _length, _mv, _normal_step, _rotation, _skew
from project import require


@dataclass
class _Rig:
    c: np.ndarray
    q: np.ndarray
    gain: np.ndarray

    def step(self, change):
        return _Rig(self.c+change[:, :3], Rotation.from_rotvec(change[:, 3:6]).as_matrix() @ self.q,
                    self.gain+change[:, 6])


@dataclass
class _Tracks:
    slots: np.ndarray
    ids: np.ndarray
    rays: np.ndarray
    origins: np.ndarray
    remote: np.ndarray

    def __post_init__(self):
        self.ptr = np.r_[0, np.bincount(self.ids).cumsum()]

    def subset(self, keep):
        mask = keep[self.ids]
        return _Tracks(self.slots[mask], (keep.cumsum()-1)[self.ids[mask]], self.rays[mask],
                       self.origins[mask], self.remote[keep])

    def sum(self, rows):
        return np.add.reduceat(rows, self.ptr[:-1])

    def measure(self, rig):
        q = rig.q[self.slots]
        return _mv(q, self.rays), _mv(q, self.origins)


def _bounded(step, inverse, inverse_depth):
    # If a landmark would move behind the anchor, keep it at infinity
    # and condition the two bearing coordinates on that depth instead.
    over = step[:, 2] < -inverse_depth
    excess = step[over, 2]+inverse_depth[over]
    step[over] -= (inverse[over, :, 2]/inverse[over, 2, 2, None])*excess[:, None]
    step[over, 2] = -inverse_depth[over]
    return step


class _Landmarks:
    def __init__(self, rig, tracks):
        # X = anchor + (axis + tangent @ xy) / inverse_depth.
        # Axes stay fixed in world space. The anchor translates with the
        # first rig center so only relative motion changes a point's depth.
        self.tracks = tracks
        observed, lever = tracks.measure(rig)
        origin = rig.c[tracks.slots]+lever
        first = tracks.ptr[:-1]
        self.anchor = origin[first]
        self.axis = observed[first]
        x = np.cross(self.axis, np.eye(3)[np.argmin(abs(self.axis), axis=1)])
        x /= _length(x)[:, None]
        self.tangent = np.stack([x, np.cross(self.axis, x)], axis=2)
        # Linear ray intersection in the same coordinates. Solve directly
        # for inverse depth even when the rays are nearly parallel.
        jac = self._basis(origin)
        jac -= observed[:, :, None]*_mv(jac.transpose(0, 2, 1), observed)[:, None, :]
        inverse = self._inverse(jac)
        rhs = tracks.sum(_mv(jac.transpose(0, 2, 1), self.axis[tracks.ids]))
        self.initial = _bounded(-_mv(inverse, rhs), inverse, np.zeros(len(first)))

    def _basis(self, origin):
        ids = self.tracks.ids
        return np.concatenate([self.tangent[ids], (self.anchor[ids]-origin)[:, :, None]], axis=2)

    def relative_step(self, points, delta, step):
        """Convert the Schur step to translating coordinates before bounding depth.

        For X = A + (axis + T @ xy)/rho and anchor displacement h,
        subtract rho Tᵀh from dxy and add rho (axis·h) times (xy, rho)
        to the three increments. This is the differential at the current
        estimate. A uniform translation cancels even when h exceeds range.
        """
        shift = step[self.tracks.slots[self.tracks.ptr[:-1]], :3]
        offset = points[:, 2, None]*shift
        delta += points*np.sum(offset*self.axis, axis=1)[:, None]
        delta[:, :2] -= _mv(self.tangent.transpose(0, 2, 1), offset)
        return shift, delta

    def _inverse(self, jac):
        h = self.tracks.sum(jac.transpose(0, 2, 1) @ jac)
        return np.linalg.inv(h+1e-9*np.eye(3))

    def project(self, rig, points):
        t = self.tracks
        measured, lever = t.measure(rig)
        axis = self.axis+_mv(self.tangent, points[:, :2])
        inverse_depth = points[t.ids, 2, None]
        v = axis[t.ids]+inverse_depth*(self.anchor[t.ids]-rig.c[t.slots])
        w = v-inverse_depth*lever
        distance = _length(w)
        unit = w/distance[:, None]
        return unit-measured, unit, distance, v, lever

    def errors(self, rig):
        error = self.project(rig, self.initial)[0]
        return np.rad2deg(2*np.arcsin(np.minimum(1., _length(error)*.5)))

    def visual(self, rig, points, cutoff, linearize):
        t = self.tracks
        error, unit, distance, v, lever = self.project(rig, points)
        # Cauchy loss with a wider initial basin for drift across visits.
        sigma = np.deg2rad(.10)
        width = np.deg2rad(np.where(t.remote[t.ids], cutoff, .18))
        ratio = np.sum(error**2, axis=1)/width**2
        loss = np.sum(width**2*np.log1p(ratio))/sigma**2
        if not linearize:
            return loss
        weight = 1/(sigma*np.sqrt(1+ratio))
        residual = error*weight[:, None]
        g = (np.eye(3)-unit[:, :, None]*unit[:, None, :])*(weight/distance)[:, None, None]
        del width, ratio, error, unit, weight, distance
        jp = g @ self._basis(rig.c[t.slots]+lever)
        del lever
        # Body-frame angular residual in current world axes. Only the
        # rig-center vector rotates in the body. The lever is fixed there.
        jc = scratch_matrix((len(t.ids), 3, 7), np.float64)
        jc[:, :, :3] = -points[t.ids, 2, None, None]*g
        jc[:, :, 3:6] = g @ _skew(v)
        del g, v
        camera = _blocks(jc[:, None], t.slots, len(rig.c))
        ct = camera.T
        normal = ct @ camera
        gradient = ct @ residual.ravel()
        del ct, camera
        inverse = self._inverse(jp)
        transpose = jp.transpose(0, 2, 1)
        cross = transpose @ jc
        del jc
        shape = (3*len(inverse), 7*len(rig.c))
        bt = sparse.bsr_matrix((cross, t.slots, t.ptr), shape=shape).T
        ir = _mv(inverse, t.sum(_mv(transpose, residual)))
        del jp, transpose, residual
        # The BSR transpose generally owns its blocks. Reuse the original
        # storage only when the sparse implementation made that copy.
        if np.shares_memory(bt.data, cross):
            cross = cross.copy()
        for start in range(0, len(cross), 8192):
            part = slice(start, start+8192)
            cross[part] = inverse[t.ids[part]] @ cross[part]
        ib = sparse.bsr_matrix((cross, t.slots, t.ptr), shape=shape)
        # Schur complement of the independent three-parameter landmarks.
        return loss, normal - bt @ ib, gradient - bt @ ir.ravel(), inverse, ib, ir


def _prior(rig, ref, linearize):
    # Preserve the measured increments up to a slowly varying local scale.
    basis = rig.q @ ref.q.transpose(0, 2, 1)
    velocity = _mv(basis[:-1], np.diff(ref.c, axis=0))
    shift = velocity*rig.gain[:-1, None]
    difference = np.diff(rig.c, axis=0)-shift
    turn = Rotation.from_matrix(basis[1:] @ basis[:-1].transpose(0, 2, 1)).as_rotvec()
    sigma = np.array([.00075]*3+[np.deg2rad(.0175)]*3+[.003, .06])
    residual = np.column_stack([difference, turn, np.diff(rig.gain), rig.gain[:-1]-1])/sigma
    cost = np.sum(residual**2)
    if not linearize:
        return cost
    n = len(rig.c)
    edges = np.zeros((n-1, 2, 8, 7))
    edges[:, :, :7, :] = np.array([-1., 1.])[:, None, None]*np.eye(7)
    edges[:, 0, :3, 3:6] = _skew(shift)
    edges[:, 0, :3, 6] = -velocity
    edges[:, 0, 7, 6] = 1
    keys = np.lib.stride_tricks.sliding_window_view(np.arange(n), 2)
    return cost, _blocks(edges/sigma[None, None, :, None], keys, n), residual.ravel()


def _interpolation(centers, spacing):
    # An infinitesimal similarity about each knot's current center. A
    # common rigid change of two knots moves all intervening cameras
    # rigidly even on a sharp turn or a pause.
    n = len(centers)
    knots = np.r_[np.arange(0, n-1, spacing), n-1]
    position = np.arange(n)
    right = np.maximum(1, np.searchsorted(knots, position))
    keys = np.column_stack([right-1, right])
    distance = (position-knots[right-1])/(knots[right]-knots[right-1])
    weight = np.column_stack([1-distance, distance])
    offset = centers[:, None]-centers[knots[keys]]
    blocks = np.broadcast_to(np.eye(7), (n, 2, 7, 7)).copy()
    blocks[:, :, :3, 3:6] = -_skew(offset)
    blocks[:, :, :3, 6] = offset
    return _blocks(blocks*weight[:, :, None, None], keys, len(knots))


def _restore_scale(rig, measured):
    # Pose records contain no local scale. At fixed poses the motion
    # residual is affine in these gains and its normal matrix tridiagonal.
    # Resetting them to one can overwhelm the visual term on a long walk.
    _, jac, residual = _prior(rig, measured, True)
    scale = jac.tocsc()[:, 6::7]
    gain = rig.gain + spsolve(scale.T @ scale, -scale.T @ residual)
    require(np.isfinite(gain).all(), "Invalid initial motion scale")
    return _Rig(rig.c, rig.q, gain)


def _optimize(rig, ref, tracks, evidence, *, warm):
    if warm:
        rig = _restore_scale(rig, ref)
    model = _Landmarks(rig, tracks)
    points = model.initial
    steps = []
    evidence.update(steps=steps, pivot_fallbacks=0)
    widths = (.12,)*3 if warm else (.45, .35, .25, .18, .15, .13, .12, .12, .12, .12)
    for iteration, width in enumerate(widths):
        loss, normal, gradient, inverse, ib, ir = model.visual(rig, points, width, True)
        prior, jac, residual = _prior(rig, ref, True)
        # Bound factorization fill, and anchor the first center and orientation.
        # Once the visits agree, allow small corrections between the
        # original knots. Still cap the number of independent corrections.
        spacing = ((len(rig.c)+3071)//3072 if warm else
                   max((len(rig.c)+1023)//1024, 8 if iteration < 3 else 2))
        curve = _interpolation(rig.c, spacing)
        matrix = (curve.T @ (normal+jac.T @ jac) @ curve).tocsc()[6:, 6:]
        rhs = curve.T @ (gradient+jac.T @ residual)
        matrix += 1e-6*sparse.eye(len(rhs)-6, format="csc")
        change = curve @ np.r_[np.zeros(6), _normal_step(matrix, -rhs[6:], evidence)]
        shift, delta = model.relative_step(points, -ir-(ib @ change).reshape(-1, 3), change.reshape(-1, 7))
        delta = _bounded(delta, inverse, points[:, 2])
        del inverse, ib, normal, matrix
        for alpha in (1., .5, .25, .125):
            step = alpha*change.reshape(-1, 7)
            candidate = rig.step(step)
            previous = model.anchor
            model.anchor = previous+alpha*shift
            updated = points+alpha*delta
            value = model.visual(candidate, updated, width, False)+_prior(candidate, ref, False)
            if value < loss+prior:
                rig, points = candidate, updated
                steps.append(dict(cutoff_deg=width, before=float(loss+prior), after=float(value)))
                break
            model.anchor = previous
        else:
            break
        if width == .12 and loss+prior-value < 1e-5*(loss+prior):
            break
    require(steps and steps[-1]["cutoff_deg"] == .12, "Graph stalled before final robust fit")
    return rig


def _check(rig, hold):
    # Triangulate the reserved points anew, using only the pose being scored.
    model = _Landmarks(rig, hold)
    angle = model.errors(rig)
    result = {}
    for name, mask in (("local", ~hold.remote), ("remote", hold.remote)):
        selected = angle[mask[hold.ids]]
        result[name] = dict(median=float(np.median(selected)), p95=float(np.percentile(selected, 95)),
                            loss=float(np.log1p((selected/.18)**2).mean()),
                            infinite=int((model.initial[mask, 2] == 0).sum()))
    return result


def _rig(poses):
    n = len(poses)
    q = _rotation([p["r"] for p in poses], n).transpose(0, 2, 1)
    c = -_mv(q, [p["t"] for p in poses])
    require(np.isfinite(c).all(), "Invalid camera centers")
    return _Rig(c, q, np.ones(n))


def _fit(poses, slots, ids, rays, origins, remote, evidence, measured):
    n = len(poses)
    initial = _rig(poses)
    ref = initial if measured is None else _rig(measured)
    require(len(ref.c) == n, "Mismatched motion reference")
    span = _length(ref.c-np.median(ref.c, axis=0)).max()
    require(span > 1e-6, "Unobservable translation")
    slots, ids, rays, origins, remote = map(np.asarray, (slots, ids, rays, origins, remote))
    require(slots.dtype.kind in "iu" and ids.dtype.kind in "iu" and slots.shape == ids.shape
            and slots.ndim == 1 and len(slots) and slots.min() >= 0 and slots.max() < n
            and ids[0] == 0 and remote.dtype.kind == "b" and remote.shape == (int(ids[-1])+1,)
            and np.all(ids[1:] >= ids[:-1]) and np.all(ids[1:] <= ids[:-1]+1),
            "Invalid graph indexing")
    require(rays.shape == origins.shape == (len(slots), 3) and np.isfinite(origins).all()
            and np.allclose(_length(rays), 1., atol=1e-6), "Invalid calibrated rays")
    tracks = _Tracks(slots.astype(int, copy=False), ids.astype(int, copy=False), rays, origins, remote)
    lengths = np.diff(tracks.ptr)
    require(lengths.min() >= 2 and lengths.max() <= 32, "Invalid graph track size")
    model = _Landmarks(initial, tracks)
    error = np.maximum.reduceat(model.errors(initial), tracks.ptr[:-1])
    good = error <= np.where(remote, 8., 1.)
    good &= remote | (model.initial[:, 2] > 0)
    del model
    evidence.update(tracks=int(len(good)), rejected=int((~good).sum()),
                    remote=int((good & remote).sum()), local=int((good & ~remote).sum()))
    require(evidence["remote"] >= 20 and evidence["local"] >= n, "Insufficient graph support")
    # Hold out complete landmarks from each population, including all lenses.
    hold = np.zeros(len(remote), bool)
    for category in (remote, ~remote):
        hold[np.flatnonzero(good & category)[::7]] = True
    fit = tracks.subset(good & ~hold)
    check = tracks.subset(hold)
    evidence.update(held_out=int(hold.sum()), observations=int(len(fit.ids)))
    before = _check(initial, check)
    evidence.update(before_deg=before)
    rig = _optimize(initial, ref, fit, evidence, warm=measured is not None)
    after = _check(rig, check)

    basis = rig.q @ ref.q.transpose(0, 2, 1)
    step = np.diff(rig.c, axis=0)-_mv(basis[:-1], np.diff(ref.c, axis=0))*rig.gain[:-1, None]
    turn = Rotation.from_matrix(basis[1:] @ basis[:-1].transpose(0, 2, 1)).magnitude()
    evidence.update(after_deg=after, max_shift=float(_length(step).max()),
                    max_turn_deg=float(np.rad2deg(turn.max())),
                    max_change=float(_length(rig.c-ref.c).max()/span),
                    rotation_deg=float(np.rad2deg(Rotation.from_matrix(basis).magnitude().max())),
                    scale_range=[float(rig.gain.min()), float(rig.gain.max())])
    require(after["remote"]["loss"] < before["remote"]["loss"]
            and after["remote"]["median"] <= .25
            and after["local"]["p95"] <= 1.06*before["local"]["p95"]+.003,
            "Graph holdout did not improve consistently")
    require(evidence["max_change"] < .2 and evidence["rotation_deg"] < 10
            and evidence["max_shift"] < .025 and evidence["max_turn_deg"] < .35
            and .6 < rig.gain.min() and rig.gain.max() < 1.6, "Excessive graph correction")
    if measured is not None:
        update = Rotation.from_matrix(rig.q @ initial.q.transpose(0, 2, 1)).magnitude()
        evidence.update(update_deg=float(np.rad2deg(update.max())),
                        update_fraction=float(_length(rig.c-initial.c).max()/span))
        require(after["local"]["loss"] <= before["local"]["loss"]
                and evidence["update_deg"] < 1. and evidence["update_fraction"] < .02,
                "Inconsistent refinement of fused tracks")
    r = rig.q.transpose(0, 2, 1)
    return [dict(p, r=rotation.ravel().tolist(), t=t.tolist()) for p, rotation, t in
            zip(poses, r, -_mv(r, rig.c), strict=True)]


def refine(poses, slots, ids, rays, origins, remote, evidence, *, measured=None):
    """Refit poses on verified measurements, retaining the input on failure.

    Rows of unit rig rays, rig origins and camera slots are grouped by dense
    landmark ID. Each landmark has a boolean flag identifying a return.
    For a second fit, pass the original motion as measured. This preserves
    the same incremental constraints and limits across both adjustments.
    """
    started = perf_counter()
    evidence.update(accepted=False)
    try:
        with warnings.catch_warnings(), np.errstate(invalid="raise", divide="raise", over="raise"):
            warnings.simplefilter("error", MatrixRankWarning)
            result = _fit(poses, slots, ids, rays, origins, remote, evidence, measured)
    except (ValueError, TypeError, IndexError, KeyError, ArithmeticError,
            np.linalg.LinAlgError, MatrixRankWarning) as exc:
        evidence.update(reason=str(exc))
        return poses
    finally:
        evidence.update(seconds=round(perf_counter()-started, 4))
    evidence.update(accepted=True)
    return result
