"""Bounded visual proposals for a separate geometric revisit check.

Scout upright, masked lens images. Never constrain a solve from a scout score.
"""
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image
from scipy import ndimage

from buffers import regular
from project import basename, require


SIDE = 320


def _slots(n):
    # Spread scouts along the entire walk. Also sample the two ends more
    # densely in case the camera returns to its starting point only briefly.
    interior = 44
    edge = np.geomspace(2, 2*n/interior, 13)
    indices = np.r_[np.linspace(0, n-1, interior+2), edge, n-1-edge]
    return np.unique(np.rint(indices).astype(int)).tolist()


def _thumbnail(root, name, size, *, mask=False):
    with regular(Path(root) / basename(name)) as file, Image.open(file) as image:
        require(image.size == size, "Scout image dimensions differ from rig")
        if mask and image.mode == "RGB":
            image = image.convert("L", (77/256, 150/256, 29/256, 0))
        else:
            image = image.convert("L")
        if mask:
            image = image.point(lambda v: 255 if v >= 128 else 0)
        return np.asarray(image.resize((SIDE, SIDE), Image.Resampling.BOX))


def _features(image, mask):
    # Shi-Tomasi corners. Reject entire patches touching the mask, including
    # the blur and gradient footprint, so the mask outline cannot match.
    dy, dx = np.gradient(ndimage.gaussian_filter(image.astype("f"), .8))
    xx, xy, yy = (ndimage.uniform_filter(v, 5) for v in (dx*dx, dx*dy, dy*dy))
    score = .5*(xx+yy-np.hypot(xx-yy, 2*xy))
    valid = ndimage.minimum_filter(mask, 25, mode="constant") == 255
    y, x = np.nonzero(valid & (score > 6) & (score == ndimage.maximum_filter(score, 11)))
    keep = np.argsort(-score[y, x], kind="stable")[:96]
    xy = np.column_stack((x[keep], y[keep]))

    # Each 16x16 patch votes along eight compass directions in 4x4 cells.
    # Normalize off brightness and gain changes between visits.
    offsets = np.arange(-8, 8)
    rows = y[keep, None, None] + offsets[None, :, None]
    cols = x[keep, None, None] + offsets[None, None, :]
    gx, gy = dx[rows, cols], dy[rows, cols]
    u, v = (gx+gy)*.70710678, (gy-gx)*.70710678
    votes = [np.maximum(g, 0).reshape(len(keep), 4, 4, 4, 4).sum((2, 4))
             for g in (gx, u, gy, v, -gx, -u, -gy, -v)]
    d = np.stack(votes, axis=-1).reshape(len(keep), 128)**.65
    return d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-6), xy


def _match(a, b):
    """Count mutually distinctive patches with roughly consistent image motion."""
    da, xa = a
    db, xb = b
    if min(len(da), len(db)) < 3:
        return 0, 0
    sim = np.minimum(da @ db.T, 1)
    best = sim.argmax(axis=1)
    i, = np.nonzero(sim.argmax(axis=0)[best] == np.arange(len(da)))
    j = best[i]
    # For unit descriptors 1 - dot is half the squared Euclidean distance.
    first = sim[i, j]
    sim[i, j] = -1
    second = np.maximum(sim.max(axis=0)[j], sim.max(axis=1)[i])
    good = 1-first < .7*(1-second)
    if good.sum() < 3:
        return 0, 0
    x, y = xa[i[good]], xb[j[good]]
    delta = y-x
    near = np.linalg.norm(delta[:, None] - delta[None, :], axis=2) < SIDE/10
    group = near[near.sum(axis=1).argmax()]
    # Require spatial spread in both images. Repeated windows or one small
    # moving object can otherwise outvote a more informative pair.
    cells = min(len(np.unique(p[group]//(SIDE//5), axis=0)) for p in (x, y))
    return int(group.sum()), cells


def candidates(spec, images, masks, sections, *, limit=3, evidence=None):
    """Return nonlocal zero-based slot pairs from at most 72 dual-lens scouts.

    Sections give the local window length only. Image evidence is independent
    of pose, and either lens can face forward on a return visit.
    """
    frames = spec["frames"]
    n = len(frames)
    gap = max(32, (n+7)//8, max((len(views) for _, views in sections), default=0))
    if evidence is None:
        evidence = {}
    evidence.update(slots=[], scout_reads=0, mask_reads=0, min_gap=gap, pairs=0, supported=0)
    if (n <= gap or limit <= 0 or len(spec["sensors"]) != 2
            or spec.get("layout", "separate") != "separate"):
        return []

    size = spec["width"], spec["height"]
    scouts = {}
    for i in _slots(n):
        frame = frames[i]
        lenses = []
        for k in range(2):
            image = _thumbnail(images, frame["images"][k], size)
            evidence["scout_reads"] += 1
            if frame.get("masks"):
                mask = _thumbnail(masks, frame["masks"][k], size, mask=True)
                evidence["mask_reads"] += 1
            else:
                mask = np.full_like(image, 255)
            lenses.append(_features(image, mask))
        scouts[i] = lenses
    evidence["slots"] = list(scouts)

    proposals = []
    background = {i: [] for i in scouts}
    for a, left in scouts.items():
        for b, right in scouts.items():
            if b-a < gap:
                continue
            evidence["pairs"] += 1
            strongest = 0
            for swapped in (False, True):
                matches, cells = zip(*(_match(left[k], right[k ^ swapped]) for k in range(2)))
                score = sum(matches)
                strongest = max(strongest, score)
                if score >= 12 and min(matches) >= 3 and min(cells) >= 2:
                    proposals.append(dict(a=a, b=b, score=score, swapped=swapped,
                                          matches=list(matches), cells=list(cells)))
            background[a].append(strongest)
            background[b].append(strongest)

    # A stationary camera or repeated scenery can make every pair strong.
    # Require each side to distinguish this visit from its other alternatives.
    floor = {i: 2*median(scores) for i, scores in background.items() if len(scores) >= 3}
    supported = [p for p in proposals if p["score"] > max(floor.get(p["a"], 0), floor.get(p["b"], 0))]
    supported.sort(key=lambda p: (-p["score"], p["a"]-p["b"]))
    evidence["supported"] = len(supported)
    result = []
    for p in supported:
        a, b = p["a"], p["b"]
        if any(abs(a-q["a"]) < 16 and abs(b-q["b"]) < 16 for q in result):
            continue
        neighbor = next((q for q in supported if q["swapped"] == p["swapped"]
                         and 0 < abs(a-q["a"]) < 16 and 0 < abs(b-q["b"]) < 16), None)
        result.append(dict(p, neighbor=neighbor, scout_reads=evidence["scout_reads"]))
        if len(result) == limit:
            break
    return result
