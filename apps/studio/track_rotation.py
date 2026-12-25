"""Align upright 4 × 4 × 8 descriptors across calibrated fisheye views."""
import numpy as np

from graph_storage import scratch_matrix


def _dot(a, b):
    return np.einsum("...i,...i->...", a, b)


def _transport(p, u, q):
    # Shortest rotation taking p to q, applied to an axis u perpendicular
    # to p. Antipodal directions have no unique shortest path.
    d = 1 + _dot(p, q)
    valid = d > 1e-6
    t = _dot(u, q) / np.where(valid, d, 1.)
    return np.where(valid[..., None], u - t[..., None]*(p+q), 0.)


def tangent(rays, rotations):
    """Approximate image +x at measured unit world rays, given sensor-to-world rotations.

    For a radial lens the two principal stretches are radial and tangential.
    Removing them leaves the rotation from the optical axis to the ray.
    """
    return _transport(rotations[..., 2], rotations[..., 0], rays)


def _turn(p, u, q, r):
    x = _transport(p, u, q)
    a, b = _dot(x, r), _dot(x, np.cross(q, r))
    valid = a*a+b*b > .5
    return np.where(valid, np.degrees(np.arctan2(b, a)), 0.), valid


def angle(p, u, q, r):
    """Clockwise degrees to rotate a patch on ray p into the pixel axes of ray q.

    u and r are the corresponding unit +x tangent vectors in world coordinates.
    Undefined frames give zero correction.
    """
    return _turn(p, u, q, r)[0]


def _matrix(degrees):
    # Same cell and gradient convention as spatial.vision.match_roll.
    a = np.deg2rad(degrees)
    c, s = np.cos(a), np.sin(a)
    xy = np.indices((4, 4))[::-1].reshape(2, 16).T - 1.5
    delta = (xy @ [[c, s], [-s, c]])[:, None] - xy
    cells = np.maximum(1 - np.abs(delta), 0).prod(axis=2)
    bins = np.arange(8)
    shift = (bins[:, None]-bins + degrees/45 + 4) % 8 - 4
    return np.kron(cells, np.maximum(1 - np.abs(shift), 0)).astype(np.float32)


_STEP = 5
_ROTATE = np.stack([_matrix(i) for i in range(0, 360, _STEP)])


def _groups(turn):
    order = np.argsort(turn, kind="stable")
    for ids in np.split(order, np.flatnonzero(np.diff(turn[order]))+1):
        if len(ids):
            yield turn[ids[0]], ids


def _unit(rows):
    rows /= np.maximum(1e-8, np.sqrt(_dot(rows, rows)))[:, None]
    return rows


def roll(features, degrees, *, inverse=None):
    """Rotate clockwise to the nearest five degrees and normalize.

    An optional inverse permutation maps each input row to its output row.
    Scatter after rotating so the matrix products keep their original batches.
    """
    degrees = np.broadcast_to(degrees, (len(features),))
    turn = np.rint(degrees/_STEP).astype(int) % len(_ROTATE)
    out = scratch_matrix(features.shape)
    for k, ids in _groups(turn):
        for first in range(0, len(ids), 8192):
            rows = ids[first:first+8192]
            dest = rows if inverse is None else inverse[rows]
            out[dest] = _unit(features[rows] @ _ROTATE[k])
    return out


def similarity(p, u, q, r, source, raw, neighbors):
    """Compare unit descriptors using one predicted turn per row of detector indices.

    Rotate each patch halfway so both incur the same interpolation blur. All
    candidates, including the runner-up, must use the same predicted rotation.
    A degenerate tangent frame supplies no evidence.
    """
    degrees, valid = _turn(p, u, q, r)
    if degrees.shape != (len(neighbors),) or len(source) != len(neighbors):
        raise ValueError("Expected one descriptor and one tangent pair per neighborhood")
    half = np.rint(degrees/(2*_STEP)).astype(int)
    scores = np.empty(neighbors.shape, np.float32)
    # Keep each turn's original matrix products, then normalize and score
    # several small groups together in one bounded buffer.
    size = min(512, len(half))
    order = np.empty(size, int)
    a = np.empty((size, 128), np.result_type(source, _ROTATE))
    b = np.empty((size, neighbors.shape[1], 128), np.result_type(raw, _ROTATE))

    def compare(n):
        x = _unit(a[:n])
        y = _unit(b[:n].reshape(-1, 128)).reshape(b[:n].shape)
        scores[order[:n]] = np.einsum("ij,ikj->ik", x, y)

    n = 0
    for k, ids in _groups(half):
        for first in range(0, len(ids), size):
            rows = ids[first:first+size]
            if not k:
                scores[rows] = np.einsum("ij,ikj->ik", source[rows], raw[neighbors[rows]])
                continue
            if n+len(rows) > size:
                compare(n)
                n = 0
            block = slice(n, n+len(rows))
            order[block] = rows
            np.matmul(source[rows], _ROTATE[k], out=a[block])
            np.matmul(raw[neighbors[rows]].reshape(-1, 128), _ROTATE[-k],
                      out=b[block].reshape(-1, 128))
            n += len(rows)
    if n:
        compare(n)
    scores[~valid] = 0.
    return scores
