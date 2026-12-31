"""Check which measurements across two visits can fit a fixed camera trajectory."""
from pathlib import Path

import numpy as np
from PIL import Image

from lenses import bearings, mask_pixels
from project_reader import digest, require


def quartets(obs, frames, fps):
    """Select the widest gap per landmark before inspecting either solution's errors."""
    ids, lens = obs[:, :2].astype(np.int64).T
    if len(ids) < 4:
        return np.empty((0, 4), dtype=int), np.empty(0)
    order = np.lexsort((lens, ids))
    slots = lens[order] // 2
    # Simultaneous lens mates count once. Break ties by lens, then observation order.
    order = order[np.r_[True, (np.diff(ids[order]) != 0) | (np.diff(slots) != 0)]]
    ids = ids[order]
    gaps = np.diff(frames[lens[order] // 2]) / float(fps)
    choices = np.flatnonzero((ids[:-3] == ids[3:]) & (gaps[:-2] <= 5) &
                             (gaps[1:-1] >= 10) & (gaps[2:] <= 5))
    ranks = choices[np.lexsort((-gaps[choices+1], ids[choices]))]
    starts = ranks[np.unique(ids[ranks], return_index=True)[1]]
    return order[starts[:, None] + np.arange(4)], gaps[starts+1]


def incompatible(d, c, limit):
    """A sufficient reason why no point can meet the angular limit for all four rays."""
    eps = 2*np.sin(np.radians(limit)/2)
    bad = np.zeros(len(d), bool)
    for i in range(3):
        for j in range(i+1, 4):
            # For a common point t·(a×b) must vanish. Perturbing the two unit
            # rays by at most eps changes it by at most the two linear terms
            # plus |t| eps². Keep a numerical margin on the conservative side.
            t = c[:, j] - c[:, i]
            x, y = np.cross(t, d[:, i]), np.cross(t, d[:, j])
            bound = eps * (np.linalg.norm(x, axis=1) + np.linalg.norm(y, axis=1))
            bound += np.linalg.norm(t, axis=1) * (eps**2 + 1e-8)
            bad |= np.abs((x*d[:, j]).sum(axis=1)) > bound
    return bad


def fits(d, c, limit):
    """Find a positive-depth witness. Failure of this search alone proves nothing."""
    spread = np.abs((d[:, 0]*d[:, -1]).sum(axis=1)) <= np.cos(np.radians(2))
    passed = np.zeros(len(d), bool)
    for start in range(0, len(d), 8192):
        rows = np.flatnonzero(spread[start:start+8192]) + start
        if not len(rows):
            continue
        u, a = d[rows], c[rows]-c[rows, :1]
        # Least squares to the four lines, then inverse squared range
        # weighting and a few steps emphasizing the largest angular error.
        p = np.eye(3) - u[..., None]*u[..., None, :]
        b = np.einsum("...ij,...j->...i", p, a)
        w = np.ones(a.shape[:2])
        for i in range(7):
            lhs = (p*w[..., None, None]).sum(axis=1)
            rhs = (b*w[..., None]).sum(axis=1)
            x = np.linalg.solve(lhs, rhs[..., None])[..., 0]
            v = x[:, None] - a
            depth = (u*v).sum(axis=2)
            err = np.arctan2(np.linalg.norm(np.cross(v, u), axis=2), depth)
            passed[rows] |= ((depth > 0) & (err <= np.radians(limit))).all(axis=1)
            w = 1/np.maximum((v*v).sum(axis=2), 1e-20)
            if i >= 2:
                w *= np.maximum(.1, err/np.maximum(err.max(axis=1)[:, None], 1e-12))
            w = np.maximum(w/w.max(axis=1)[:, None], 1e-9)
    return passed


def rays(cameras, rotations, slots, pixels):
    d = np.empty((*slots.shape, 3))
    for i, cam in enumerate(cameras):
        keep = slots % 2 == i
        if keep.any():
            d[keep] = bearings(cam, pixels[keep])
    d = np.einsum("...i,...ij->...j", d, rotations[slots])
    return d / np.linalg.norm(d, axis=2, keepdims=True)


def transfer(obs, frames, targets, fps, size):
    """Retain a single quartet per point, using exact times and the original lens."""
    rows, gap = quartets(obs, frames, fps)
    chosen = obs[rows]
    slots, xy = chosen[:, :, 1].astype(int), chosen[:, :, 2:]
    actual = 2*targets[slots//2] + slots%2
    valid = (actual >= 0).all(axis=1) & (np.linalg.norm(xy/size-.5, axis=2) < .42).all(axis=1)
    return len(rows), slots[valid], actual[valid], xy[valid], gap[valid]


def unmasked(spec, capture, inputs, manifest, slots, target, pixels):
    """Read and verify each used lens image and mask once across both directions."""
    order = np.argsort(slots.ravel())
    keys, rows = np.unique(slots.ravel()[order], return_index=True)
    masked = np.zeros(slots.size, bool)
    for k, idx in zip(keys, np.split(order, rows[1:])):
        slot, sensor = divmod(k, 2)
        source, supplied = spec["frames"][target[slot]], manifest["frames"][slot]
        mask = inputs/"masks"/supplied["masks"][sensor]
        require(len(source.get("masks", [])) == 2 and
                digest(mask) == Path(source["masks"][sensor]).stem and
                digest(inputs/"images"/supplied["images"][sensor]) == capture["hashes"][source["images"][sensor]],
                "Return fit requires byte-identical images and masks")
        with Image.open(mask) as im:
            x, y = pixels.reshape(-1, 2)[idx].astype(int).T
            masked[idx] = mask_pixels(im, x, y) <= 128
    return ~masked.reshape(-1, 4).any(axis=1)


def evaluate(first, second, batch, valid):
    """Refit using only the four measured pixels. Neither cloud supplies any XYZ."""
    available, slots, actual, xy, gap = batch
    actual, slots, xy, gap = actual[valid], slots[valid], xy[valid], gap[valid]
    limit = .25
    a = rays(first.cameras, first.rotations, slots, xy)
    b = rays(second.cameras, second.rotations, actual, xy)
    source = fits(a, first.centers[slots], limit)
    target = fits(b, second.centers[actual], limit)
    bad = incompatible(b, second.centers[actual], limit)
    require(not (target & bad).any(), "Contradictory angular bounds")

    def counts(keep):
        return dict(source_fit=int(keep.sum()), both_fit=int((keep & target).sum()),
                    incompatible=int((keep & bad).sum()),
                    unresolved=int((keep & ~bad & ~target).sum()))

    # Only the two measurements immediately across the gap define its lens change.
    opposite = slots[:, 1] % 2 != slots[:, 2] % 2
    result = dict(available=available, evaluated=len(gap), limit_deg=limit)
    for label, band in (("10_to_60s", gap < 60), ("at_least_60s", gap >= 60)):
        keep = band & source
        result[label] = dict(counts(keep), same_lens=counts(keep & ~opposite),
                             opposite_lens=counts(keep & opposite))
    return result


def check(model, spec, capture, frames, cloud, inputs, manifest, fps):
    """Test both sets of detections against both sets of fixed cameras."""
    size = spec["width"]
    require(size == spec["height"] == manifest["width"] == manifest["height"] and len(spec["sensors"]) == 2,
            "Return fit needs the same square dual-lens images")
    other = np.array([row[0]["frame"] for row in capture["lenses"]])
    require(len(other) == len(spec["frames"]) and np.all(np.diff(other) > 0) and np.all(np.diff(frames) > 0),
            "Expected distinct, ordered source frames")
    _, i, j = np.intersect1d(frames, other, return_indices=True)
    target, reverse = np.full(len(frames), -1), np.full(len(other), -1)
    target[i], reverse[j] = j, i
    a = transfer(cloud.observations, frames, target, fps, size)
    b = transfer(model.observations, other, reverse, fps, size)
    valid = unmasked(spec, capture, inputs, manifest, np.concatenate((a[1], b[2])), target,
                     np.concatenate((a[3], b[3])))
    cut = len(a[1])
    return evaluate(cloud, model, a, valid[:cut]), evaluate(model, cloud, b, valid[cut:])
