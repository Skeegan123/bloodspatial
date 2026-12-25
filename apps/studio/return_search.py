"""Distributed two-visit proposals. The scores are never pose constraints."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import ceil, sqrt
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from loop_search import SIDE, _features, _match, _thumbnail
from project import basename, require


def _spread(rows, times, budget, separation, region, centers=None, exclude=()):
    """Prefer new regions on each pass, with independent time bins on both axes."""
    ordered = sorted(rows, key=lambda p: (-p["score"], p["a"], p["b"]))
    counts = Counter()
    cells = {}
    for p in exclude:
        a, b = times[p["a"]], times[p["b"]]
        cells.setdefault((int(a/separation), int(b/separation)), []).append((a, b))
    output = []
    crowded = set()
    if centers is not None and ordered:
        sites = np.array([.5*(centers[p["a"]]+centers[p["b"]]) for p in ordered])
        places = cKDTree(sites)
    for cap in (1, 2, 4):
        for index, pair in enumerate(ordered):
            if cap == 1 and index in crowded:
                continue
            a, b = times[pair["a"]], times[pair["b"]]
            first, last = int(a/region), int(b/region)
            if max(counts[first], counts[last]) >= cap:
                continue
            x, y = int(a/separation), int(b/separation)
            if any(abs(a-u) < separation and abs(b-v) < separation
                   for i in range(x-1, x+2) for j in range(y-1, y+2)
                   for u, v in cells.get((i, j), ())):
                continue
            cells.setdefault((x, y), []).append((a, b))
            counts[first] += 1
            counts[last] += 1
            output.append(pair)
            if len(output) == budget:
                return output
            # On the first pass prefer different locations even if the
            # camera visited the same junction at many different times.
            if cap == 1 and centers is not None:
                crowded.update(places.query_ball_point(sites[index], 3.))
    return output


def _sites(sections, t):
    # Select centers with six contiguous images belonging to a measured
    # section. Keep one scout per second, preferring well-tracked positions.
    support = np.full(len(t), -1.)
    if not sections:
        support[3:-2] = 0.
    for start, views in sections:
        for i in range(3, len(views)-2):
            count = sum(views[i].get("observations_per_sensor", ()))
            support[start+i] = max(support[start+i], count)
    reps = {}
    for i in np.flatnonzero(support >= 0):
        key = int(t[i])
        if key not in reps or support[i] > support[reps[key]]:
            reps[key] = int(i)
    return np.array(list(reps.values()), dtype=int)


def _nearby(spec, slots, poses, t, evidence):
    """Find places that are close in 3D but separated along the measured path."""
    # World-to-rig rotations and translations. Express camera distances
    # relative to a typical one-second stride so the world gauge cancels.
    r = np.array([p["r"] for p in poses]).reshape(len(poses), 3, 3)
    c = -np.einsum("nji,nj->ni", r, [p["t"] for p in poses])
    travel = np.r_[0., np.cumsum(np.linalg.norm(np.diff(c, axis=0), axis=1))]
    stride = np.linalg.norm(np.diff(c[slots], axis=0), axis=1)/np.diff(t[slots])
    scale = np.percentile(stride, 65)
    if not scale > 1e-9:
        return [], None
    # Bound the neighborhood of each site, without capping total proposals
    # or constructing a dense camera distance matrix. A nearly straight
    # walk past repeated windows is not a return.
    d, j = cKDTree(c[slots]).query(c[slots], k=min(64, len(slots)))
    a, b = np.broadcast_arrays(slots[:, None], slots[j])
    valid = ((b-a >= 20) & (t[b]-t[a] >= 10.) & (d <= 6*scale) &
             (travel[b]-travel[a] >= np.maximum(3*scale, 1.6*d)))
    a, b, distance = a[valid], b[valid], d[valid]/scale
    evidence["neighbors"] = len(a)

    # A rig turned around may see the same view on the opposite lens.
    # Prefer little relative roll and yaw between the actual optical frames.
    lenses = [np.array(sensor.get("r", np.eye(3))).reshape(3, 3) for sensor in spec["sensors"]]
    left = lenses[0] @ r[a]
    cosine = np.maximum.reduce([.5*(np.einsum("nij,nij->n", left, lens @ r[b])-1) for lens in lenses])
    weights = (.1+np.clip(cosine, 0., 1.)**2)/(1+distance)
    return [dict(a=int(i), b=int(j), score=float(w), strides=float(d))
            for i, j, w, d in zip(a, b, weights, distance)], c/scale


def _identity(root, name):
    path = Path(root)/basename(name)
    st = path.stat(follow_symlinks=False)
    return path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _descriptors(slots, spec, images, masks, cache, evidence):
    size = spec["width"], spec["height"]
    keys = {}
    missing = {}
    for i in sorted(slots):
        frame = spec["frames"][i]
        for k, name in enumerate(frame["images"]):
            mask = frame["masks"][k] if frame.get("masks") else None
            key = size, _identity(images, name), _identity(masks, mask) if mask else None
            keys[i, k] = key
            if key not in cache:
                missing[key] = (name, mask)

    def read(row):
        name, mask = row
        image = _thumbnail(images, name, size)
        allowed = (_thumbnail(masks, mask, size, mask=True) if mask else
                   np.full((SIDE, SIDE), 255, dtype=np.uint8))
        return _features(image, allowed)

    if missing:
        with ThreadPoolExecutor(max_workers=4) as pool:
            cache.update(zip(missing, pool.map(read, missing.values()), strict=True))
    evidence["image_reads"] += len(missing)
    evidence["mask_reads"] += sum(bool(m) for _, m in missing.values())
    evidence["reused"] += len(keys)-len(missing)
    return {i: [cache[keys[i, k]] for k in (0, 1)] for i in slots}


def _patches(scouts, a, b, swapped):
    stats = [_match(scouts[a][k], scouts[b][k ^ swapped]) for k in (0, 1)]
    matches, cells = zip(*stats)
    if sum(matches) < 7 or sum(cells) < 4 or max(cells) < 3:
        return None
    return dict(a=a, b=b, swapped=swapped, matches=list(matches), cells=list(cells),
                score=sum(matches))


def _appearance(slots, scouts, times):
    """Find candidate visits by image content alone, in both lens orders."""
    n = len(slots)
    # Pool masked patch directions on a 4x4 grid. Center each occupied cell
    # across time so a static rig or an empty mask can't vote for a return.
    grid = np.zeros((n, 2, 16, 8), dtype=np.float32)
    for i, slot in enumerate(slots):
        for lens, (d, xy) in enumerate(scouts[slot]):
            direction = d.reshape(-1, 16, 8).sum(axis=1)
            direction -= direction.mean(axis=1, keepdims=True)
            x, y = (xy*4//SIDE).T
            np.add.at(grid[i, lens], 4*y+x, direction)
    occupied = np.any(grid, axis=-1, keepdims=True)
    mean = grid.sum(axis=0, dtype=float)/np.maximum(1, occupied.sum(axis=0))
    grid -= occupied*mean
    views = grid.reshape(n, 2, -1)
    views /= np.maximum(np.linalg.norm(views, axis=2, keepdims=True), 1e-6)
    signatures = np.concatenate([views, views[:, ::-1]]).reshape(2*n, -1)

    # Similar views share prefixes of these random hyperplane hashes.
    # Probe only a fixed neighborhood in each sorted table, even when a
    # whole walk collides. Retain the best cross-time neighbor per query.
    rng = np.random.default_rng(41)
    planes = rng.standard_normal((signatures.shape[1], 8*16), dtype=np.float32)
    hashes = np.packbits(signatures @ planes > 0, axis=1).view(">u2")
    best = np.zeros(2*n, dtype=np.float32)
    other = np.zeros(2*n, dtype=int)
    index = np.tile(slots, 2)
    for table in hashes.T:
        order = np.argsort(table, kind="stable")
        for offset in range(1, 9):
            i, j = order[:-offset], order[offset:]
            a, b = index[i], index[j]
            keep = (np.abs(a-b) >= 20) & (np.abs(times[a]-times[b]) >= 10.)
            i, j = i[keep], j[keep]
            score = .5*np.einsum("ij,ij->i", signatures[i], signatures[j])
            for src, dst in ((i, j), (j, i)):
                better = score > best[src]
                best[src[better]] = score[better]
                other[src[better]] = dst[better]
    rows = []
    for i in np.flatnonzero(best > 0):
        a, b = sorted((int(index[i]), int(index[other[i]])))
        rows.append(dict(a=a, b=b, score=float(best[i])))
    return rows


def candidates(spec, images, masks, sections, poses, times, evidence, cache):
    """Propose diverse local visits from this solve's poses and masked imagery.

    `times` contains exposure times in seconds. Cache per invocation, across
    insertions and changes of index. Scores only prioritize full verification.
    """
    n = len(poses)
    t = np.asarray(times, dtype=float)
    require(len(spec["frames"]) == n and t.shape == (n,) and np.all(np.isfinite(t))
            and np.all(np.diff(t) > 0), "Invalid revisit exposure sequence")
    evidence.update(sites=0, neighbors=0, pairs=0, image_reads=0, mask_reads=0,
                    reused=0, supported=0, corroborated=0)
    if n < 26 or len(spec["sensors"]) != 2 or spec.get("layout", "separate") != "separate":
        return []
    t = t-t[0]
    budget, extra = ceil(t[-1]/25), ceil(t[-1]/45)
    slots = _sites(sections, t)
    evidence["sites"] = len(slots)
    if len(slots) < 3 or t[-1] < 10.:
        return []
    nearby, centers = _nearby(spec, slots, poses, t, evidence)
    pairs = _spread(nearby, t, 9*budget, separation=2., region=5.)
    evidence.update(pairs=len(pairs), budget=budget)
    scouts = _descriptors(slots, spec, images, masks, cache, evidence)
    visual = _spread(_appearance(slots, scouts, t), t, 12*extra, separation=2., region=5.)
    tried = {(p["a"], p["b"]) for p in pairs}
    visual = [p for p in visual if (p["a"], p["b"]) not in tried]
    appearance = dict(pairs=len(visual), budget=extra)
    evidence["appearance"] = appearance
    supported = []
    for p in pairs+visual:
        for swapped in (False, True):
            hit = _patches(scouts, p["a"], p["b"], swapped)
            if hit:
                if "strides" in p:
                    hit.update(origin="proximity", strides=p["strides"])
                else:
                    hit.update(origin="appearance", similarity=p["score"])
                supported.append(hit)
    appearance["supported"] = sum(p["origin"] == "appearance" for p in supported)
    evidence["supported"] = len(supported)-appearance["supported"]

    # Look for an independent image match two positions away on both
    # visits. Check both directions so a reversed pass is still eligible.
    second = {p[key]+d for p in supported for key in ("a", "b") for d in (-2, 2)}
    scouts.update(_descriptors(second-scouts.keys(), spec, images, masks, cache, evidence))
    confirmed = {"proximity": [], "appearance": []}
    for p in supported:
        neighbors = [_patches(scouts, p["a"]+i, p["b"]+j, p["swapped"])
                     for i in (-2, 2) for j in (-2, 2)]
        neighbor = max(filter(None, neighbors), key=lambda q: q["score"], default=None)
        if neighbor:
            score = sqrt(p["score"]*neighbor["score"])
            confirmed[p["origin"]].append(dict(p, score=score, neighbor=neighbor))
    evidence["corroborated"] = len(confirmed["proximity"])
    appearance["corroborated"] = len(confirmed["appearance"])
    base = _spread(confirmed["proximity"], t, budget, separation=6., region=20., centers=centers)
    more = _spread(confirmed["appearance"], t, extra, separation=6., region=20., exclude=base)
    appearance["selected"] = len(more)
    return base+more
