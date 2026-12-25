"""Connect independently measured section tracks before the final native fit.

All frame indices refer to the measured rig, not the original video. Each
detector belongs to at most one track even where two sections overlap.
"""
from dataclasses import dataclass
from time import perf_counter

import numpy as np
from scipy.spatial.transform import Rotation

from buffers import regular
from graph_storage import scratch_matrix
from inertial_bundle import measured_rays, _length, _mv, _skew
from project import require


@dataclass
class Tracks:
    start: np.ndarray
    count: np.ndarray
    slot: np.ndarray
    feature: np.ndarray
    ray: np.ndarray
    origin: np.ndarray
    lens: np.ndarray = None

    @property
    def mid(self):
        return self.start + self.count//2

    @property
    def last(self):
        return self.start + self.count-1


_RECORD = np.dtype([("point", "<u4"), ("slot", "<u2"), ("feature", "<u2"),
                    ("xy", "<f8", 2), ("desc", "u1", 128)])


def _section(path, first, n, spec):
    with regular(path) as stream:
        rows = np.fromfile(stream, dtype=_RECORD)
        require(not stream.read(1), "Short descriptor record")
    require(len(rows) and rows["point"][0] == 0 and np.all(rows["slot"] < n), "Invalid section index")
    delta = np.diff(rows["point"])
    require(np.all(delta <= 1) and np.all((delta == 1) | (rows["slot"][1:] > rows["slot"][:-1])),
            "Invalid observation order")
    start = np.r_[0, np.flatnonzero(delta)+1]
    count = np.diff(start, append=len(rows))
    require(count.min() >= 2, "Untriangulated local track")
    descriptor = np.add.reduceat(rows["desc"], start, axis=0, dtype=np.float32)
    descriptor /= np.maximum(1, _length(descriptor))[:, None]
    xy = rows["xy"]
    width = spec["width"]
    samples = np.column_stack((xy[:, 0] >= width, xy))
    ray, origin = measured_rays(spec["sensors"], width, samples)
    return (count, rows["slot"].astype(np.int32)+first, rows["feature"].copy(),
            ray, origin, descriptor, xy[:, 0] >= width)


def load(folder, sections, spec, evidence):
    # The last row contains the last dense local ID. Size the global
    # arrays without holding a second copy of every section in memory.
    files = [folder/f"index-{i}.bin" for i in range(len(sections))]
    sizes = []
    for path in files:
        with regular(path) as stream:
            end = stream.seek(0, 2)
            require(0 < end <= 512 << 20 and end % _RECORD.itemsize == 0, "Invalid index length")
            stream.seek(-_RECORD.itemsize, 2)
            n = int.from_bytes(stream.read(4), "little")+1
            m = end//_RECORD.itemsize
            require(n*2 <= m, "Invalid track count")
            sizes.append((n, m))
    n, m = np.sum(sizes, axis=0)
    count = np.empty(n, np.int64)
    descriptor = scratch_matrix((n, 128))
    slot, feature = np.empty(m, np.int32), np.empty(m, np.uint16)
    ray, origin = np.empty((m, 3)), np.empty((m, 3))
    lens = np.empty(m, bool)
    p = o = 0
    for path, (first, rows), (n, m) in zip(files, sections, sizes, strict=True):
        ids, obs = slice(p, p+n), slice(o, o+m)
        section = _section(path, first, len(rows), spec)
        require(len(section[0]) == n and len(section[1]) == m, "Inconsistent index size")
        count[ids], slot[obs], feature[obs], ray[obs], origin[obs], descriptor[ids], lens[obs] = section
        del section
        p, o = p+n, o+m
    # Prefer longer owners of each shared detector, breaking ties by section
    # order. A split proposal cannot count its overlapping measurements twice.
    point = np.repeat(np.arange(len(count)), count)
    key = (slot.astype(np.int64) << 16) | feature
    order = np.lexsort((-count[point], key))
    repeated = order[1:][np.diff(key[order]) == 0]
    keep = np.ones(len(count), bool)
    keep[point[repeated]] = False
    evidence.update(local_tracks=len(count), duplicate_owners=int((~keep).sum()))
    chosen = keep[point]
    sizes = count[keep]
    del point, key, order, repeated
    compact = scratch_matrix((len(sizes), 128))
    np.take(descriptor, np.flatnonzero(keep), axis=0, out=compact, mode="clip")
    del descriptor
    return Tracks(sizes.cumsum()-sizes, sizes, slot[chosen], feature[chosen],
                  ray[chosen], origin[chosen], lens[chosen]), compact


def cameras(poses):
    q = np.asarray([p["r"] for p in poses]).reshape(-1,3,3).transpose(0,2,1)
    return -_mv(q, [p["t"] for p in poses]), q


def axes(tracks, spec, poses):
    """World ray and image x tangent at each local track's median observation."""
    from track_rotation import tangent
    _, q = cameras(poses)
    rig_from_lens = np.array([s["r"] for s in spec["sensors"]]).reshape(-1, 3, 3).transpose(0, 2, 1)
    world_from_lens = q[:, None] @ rig_from_lens
    mid = tracks.mid
    frame = tracks.slot[mid]
    rays = _mv(q[frame], tracks.ray[mid])
    u = tangent(rays, world_from_lens[frame, tracks.lens[mid].astype(int)])
    return rays, u


def _oriented(tracks, spec, poses, descriptors, inverse):
    """Rotate each patch into the same tangent convention for retrieval.

    The mean image-down direction supplies a common pole, independent of
    the world gauge. Near the pole a reliable heading is unavailable. The
    original descriptor search still covers these bearings and rapid turns.
    """
    from track_rotation import angle, roll
    rays, x = axes(tracks, spec, poses)
    _, q = cameras(poses)
    pole = q[:, :, 1].mean(axis=0)
    if np.linalg.norm(pole) < 1e-6:
        pole = q[0, :, 1].copy()
    pole /= np.linalg.norm(pole)
    horizontal = np.cross(pole, rays)
    horizontal /= np.maximum(1.e-8, _length(horizontal))[:, None]
    degrees = angle(rays, x, rays, horizontal)
    del rays, x, horizontal
    return roll(descriptors, degrees, inverse=inverse)


def _union(first, second):
    """Give the same measured pair only its best score across searches."""
    a, b, score = (np.concatenate(parts) for parts in zip(first, second, strict=True))
    if not len(a):
        return a, b, score
    order = np.lexsort((-score, b, a))
    x, y = a[order], b[order]
    keep = np.sort(order[np.r_[True, (x[1:] != x[:-1]) | (y[1:] != y[:-1])]])
    return a[keep], b[keep], score[keep]


@dataclass
class Landmarks:
    xyz: np.ndarray
    direction: np.ndarray
    distance: np.ndarray
    spread: np.ndarray
    error: np.ndarray


def triangulate(tracks, poses):
    """Intersect local rays, retaining the weakly observed depth direction."""
    c, q = cameras(poses)
    results = []
    for i in range(0, len(tracks.start), 24000):
        ids = slice(i, i+24000)
        count = tracks.count[ids]
        start = tracks.start[ids]
        rows = slice(start[0], start[-1]+count[-1])
        k = tracks.slot[rows]
        u = _mv(q[k], tracks.ray[rows])
        o = c[k]+_mv(q[k], tracks.origin[rows])
        def average(v):
            return np.add.reduceat(v, start-start[0], axis=0)/count[:, None]
        # Centering here keeps distant, nearly parallel landmarks stable.
        center = average(o)
        projection = np.eye(3)-u[:, :, None]*u[:, None, :]
        normal = average(projection.reshape(-1, 9)).reshape(-1, 3, 3)
        rhs = average(_mv(projection, o-np.repeat(center, count, axis=0)))
        p = np.linalg.solve(normal+1e-10*np.eye(3), rhs[..., None])[..., 0]
        xyz = center+p
        distance = np.maximum(_length(p), 1.e-8)
        direction = p/distance[:, None]
        spread = np.sqrt(np.maximum(1.e-9, (_mv(normal, direction)*direction).sum(axis=1)))
        d = np.repeat(xyz, count, axis=0)-o
        error = _length(d/np.maximum(_length(d), 1.e-8)[:, None]-u)
        results.append((xyz, direction, distance, spread, np.maximum.reduceat(error, start-start[0])))
    return Landmarks(*(np.concatenate(items) for items in zip(*results)))


def _sum(rows, start):
    return np.add.reduceat(rows, start, axis=0)


def _information(points, a, b, rotation):
    """Precision of a track difference in approximate angular units.

    Range uncertainty grows as the inverse of angular baseline. Comparing
    Euclidean positions alone would reject distant walls or let unreliable
    depth drive the fit. The two ray bundles constrain different directions.
    """
    def covariance(index, u):
        scale = np.maximum(points.spread[index], .006)
        return points.distance[index, None, None]**2 * (
            np.eye(3) + u[:, :, None]*u[:, None, :]/scale[:, None, None]**2)
    return np.linalg.inv(covariance(a, points.direction[a]) +
                         covariance(b, _mv(rotation, points.direction[b])))


def _difference(points, a, b, center, params, group):
    r = Rotation.from_rotvec(params[:, 3:6]).as_matrix()[group]
    vec = _mv(r, points.xyz[b]-center)*(1+params[group, 6:])
    delta = vec+center+params[group, :3]-points.xyz[a]
    precision = _information(points, a, b, r)
    error = np.sqrt(np.maximum(0., np.sum(delta*_mv(precision, delta), axis=1)))
    return vec, delta, precision, error


def _alignment(points, a, b, weight, centers, start, group, half, span):
    """Fit opposite halves separately and score each match out of sample."""
    # A similarity is a local consistency test, never an instruction to
    # teleport either camera to the other visit's position.
    params = np.zeros((2*len(start), 7))
    center = centers[group]
    side = 2*group+half
    prior = np.diag(1/np.square([span*.025]*3+[.035]*3+[.06]))
    for radius in (.035, .015, .007, .004, .003):
        vec, delta, precision, error = _difference(points, a, b, center, params, side)
        jac = np.concatenate([np.broadcast_to(np.eye(3), precision.shape),
                              -_skew(vec), vec[:, :, None]], axis=2)
        influence = weight/(1+(error/radius)**2)**1.5
        left = jac.transpose(0, 2, 1) @ (precision*influence[:, None, None])
        def total(values):
            return _sum(np.where(half[:, None, None] == [0, 1], values[:, :, None], 0), start)
        normal = total((left @ jac).reshape(-1,49)).transpose(0,2,1).reshape(-1,7,7)
        rhs = total(_mv(left, delta)).transpose(0,2,1).reshape(-1,7)
        damping = prior*radius**2
        params -= np.linalg.solve(normal+damping, (rhs+params@damping)[..., None])[..., 0]
    error = _difference(points, a, b, center, params, side ^ 1)[3]
    valid = ((_length(params[:, :3]) < span*.055) & (_length(params[:, 3:6]) < .09)
             & (np.abs(params[:, 6]) < .14))
    return error, valid.reshape(-1, 2).all(axis=1)


def _well_spread(points, ids, center, use, group, start, count):
    rays = points.xyz[ids]-center[group]
    rays /= np.maximum(_length(rays), 1.e-9)[:, None]
    scatter = _sum(rays[:, :, None]*rays[:, None, :]*use[:, None, None], start)
    return np.linalg.eigvalsh(scatter)[:, 0] > .0064*count


def _verify_block(points, a, b, quality, slots, centers, region, span):
    start = np.r_[0, np.flatnonzero(np.diff(region))+1]
    size = np.diff(start, append=len(region))
    group = np.repeat(np.arange(len(size)), size)
    half = (np.arange(len(group))-start[group]) % 2
    def mean_center(ids):
        return _sum(centers[slots[ids]], start)/size[:, None]
    c1, c2 = mean_center(a), mean_center(b)
    # Pair order is by decreasing descriptor confidence within each group.
    # The interleaved sets share neither a landmark nor an observation.
    errors, valid = _alignment(points, a, b, quality**2, c2, start, group, half, span)
    good = errors < np.deg2rad(.25)
    count = _sum(good, start)
    first = _sum(good & (half == 0), start)
    valid &= (count >= 20) & (np.minimum(first, count-first) >= 8)
    for ids, center in ((a, c1), (b, c2)):
        valid &= _well_spread(points, ids, center, good, group, start, count)
        valid &= np.maximum.reduceat(np.where(good, slots[ids], -1), start) > (
            np.minimum.reduceat(np.where(good, slots[ids], len(centers)), start))
    return good & valid[group], errors, int(valid.sum())


def _independent(a, b, region):
    # Input is ranked. Within a single neighborhood the middle owner of
    # A→B→C can appear on either side. Give it only its strongest vote.
    labels = np.column_stack((a, b)).ravel()
    region = np.repeat(region, 2)
    order = np.lexsort((labels, region))
    first = (np.diff(labels[order]) != 0) | (np.diff(region[order]) != 0)
    keep = np.zeros(len(labels), bool)
    keep[order[np.r_[True, first]]] = True
    return keep.reshape(-1, 2).all(axis=1)


def _nearby(points, a, b, span):
    # Work in batches before the global ranking. A long walk can yield
    # millions of matches, each needing two directions and a 3D difference.
    near = np.empty(len(a), bool)
    for i in range(0, len(a), 65536):
        rows = slice(i, i+65536)
        x, y = a[rows], b[rows]
        delta = points.xyz[x]-points.xyz[y]
        def transverse(ids):
            ray = points.direction[ids]
            return _length(delta-ray*np.sum(delta*ray, axis=1)[:, None])
        limit = .06*span+.10*(points.distance[x]+points.distance[y])
        near[rows] = np.minimum(transverse(x), transverse(y)) < limit
    return near


def verify(tracks, points, centers, matches, evidence):
    """Demand common 3D structure across both visits before moving cameras."""
    a, b, quality = matches
    slots = tracks.slot[tracks.mid]
    start, end = tracks.slot[tracks.start], tracks.slot[tracks.last]
    usable = (points.distance > .08) & (points.error < np.deg2rad(.38))
    span = _length(np.ptp(centers, axis=0))
    if not np.isfinite(span) or span <= 0:
        return a[:0], b[:0], quality[:0]
    # Limit the initial positional discrepancy relative to scene extent
    # and to range uncertainty along the two measured viewing directions.
    keep = (end[a] < start[b]) & usable[a] & usable[b]
    j = np.flatnonzero(keep)
    j = j[_nearby(points, a[j], b[j], span)]
    evidence.update(disjoint=int(keep.sum()), nearby=len(j))
    region = (slots[a[j]].astype(np.int64)//12)*len(centers)+(slots[b[j]]//12)
    order = np.lexsort((-quality[j], region))
    j, region = j[order], region[order]
    accepted, scores = [], []
    supported = tested = 0
    if len(j):
        unique = _independent(a[j], b[j], region)
        j, region = j[unique], region[unique]
        evidence["independent"] = len(j)
        edges = np.r_[0, np.flatnonzero(np.diff(region))+1, len(j)]
        group_size = np.diff(edges)
        dense = np.repeat(group_size >= 20, group_size)
        tested = int(np.sum(group_size >= 20))
        j, region = j[dense], region[dense]
        # Keep the working set for the 7x7 normal blocks independent of
        # walk duration. Never split a neighborhood across batches.
        i = 0
        while i < len(j):
            k = int(region.searchsorted(region[min(len(j)-1, i+32000)], side="right"))
            block = j[i:k]
            mask, residual, count = _verify_block(points, a[block], b[block], quality[block],
                                                   slots, centers, region[i:k], span)
            supported += count
            accepted.append(block[mask])
            scores.append(residual[mask])
            i = k
    evidence.update(tested=tested, supported=supported)
    if not accepted:
        return a[:0], b[:0], quality[:0]
    indices = np.concatenate(accepted)
    quality = quality[indices]/(1+np.square(np.concatenate(scores)/np.deg2rad(.15)))
    ranked = np.argsort(-quality, kind="stable")
    evidence["links"] = len(ranked)
    return a[indices[ranked]], b[indices[ranked]], quality[ranked]


def _sample(tracks, points, links, n):
    """Reserve distinct local and remote measurements for the bundle.

    A track can connect many neighboring block pairs, so balance by visit,
    then allow each local track to be used exactly once across both splits.
    """
    a, b, confidence = links
    slots = tracks.slot[tracks.mid]
    region = (slots[a].astype(np.int64)//12)*n+slots[b]//12
    priority = np.lexsort((-confidence, region))
    starts = np.r_[0, np.flatnonzero(np.diff(region[priority]))+1]
    rank = np.arange(len(priority))-np.repeat(starts, np.diff(starts, append=len(priority)))
    used = np.zeros(len(slots), bool)
    remote = []
    for j in priority[np.lexsort((-confidence[priority], rank))]:
        if used[a[j]] or used[b[j]]:
            continue
        used[a[j]] = used[b[j]] = True
        remote.append(j)
        if len(remote) >= min(65000, 24*n):
            break
    chosen = np.asarray(remote, int)
    # Keep strong local baselines in different bearings around each rig.
    ray = tracks.ray[tracks.mid]
    octant = (ray > 0) @ np.array([1, 2, 4])
    eligible = ~used & (tracks.count >= 3) & (points.error < np.deg2rad(.2))
    quality = np.sqrt(tracks.count)*np.minimum(.2, points.spread)/(.002+points.error)
    rows = np.flatnonzero(eligible)
    rows = rows[np.argsort(-quality[rows], kind="stable")]
    key = 8*slots[rows]+octant[rows]
    order = np.argsort(key, kind="stable")
    begin = np.r_[0, np.flatnonzero(np.diff(key[order]))+1]
    rank = np.arange(len(rows))-np.repeat(begin, np.diff(begin, append=len(rows)))
    # Keep the per-camera distribution when capping a very long walk.
    local = rows[order[rank < 3]]
    if len(local) > 100_000:
        local = local[np.linspace(0, len(local)-1, 100_000, dtype=int)]
    # Preserve both endpoints for depth, plus interior measurements.
    def sample(ids, limit):
        count = np.minimum(limit, tracks.count[ids])
        index = np.repeat(np.arange(len(ids)), count)
        offset = np.arange(len(index))-(count.cumsum()-count)[index]
        return index, tracks.start[ids[index]]+offset*(tracks.count[ids[index]]-1)//(count[index]-1)
    i, x = sample(local, 5)
    j, y = sample(a[chosen], 4)
    k, z = sample(b[chosen], 4)
    ids = np.concatenate([i, len(local)+j, len(local)+k])
    obs = np.concatenate([x, y, z])
    order = np.argsort(ids, kind="stable")
    obs = obs[order]
    repeated = np.arange(len(local)+len(chosen)) >= len(local)
    return tracks.slot[obs], ids[order], tracks.ray[obs], tracks.origin[obs], repeated


def neighbors(links, slots, n):
    """Expand around confirmed track pairs while preserving distinct visits."""
    from collections import Counter
    rows = [Counter() for _ in range((n+3)//4)]
    a, b = links[:2]
    for i, j in zip(slots[a]//4, slots[b]//4):
        for x in range(max(0, i-1), min(len(rows), i+2)):
            for y in range(max(0, j-1), min(len(rows), j+2)):
                vote = 1 << (2-abs(i-x)-abs(j-y))
                rows[x][y] += vote
                rows[y][x] += vote
    peers = []
    for i, row in enumerate(rows):
        selected = [j for j, count in row.most_common() if abs(i-j) > 1 and count >= 12][:48]
        indices = [k for j in selected for k in range(4*j, min(n, 4*j+4))]
        peers.extend([indices]*min(4, n-4*i))
    return peers


def _grow(tracks, points, descriptors, threads):
    """Return additional links consistent with the jointly fitted cameras.

    Use compact 3D neighborhoods to propose, then test appearance and
    triangulation uncertainty. These edges never inform their own poses.
    """
    from scipy.spatial import cKDTree
    tree = cKDTree(points.xyz)
    start, end = tracks.slot[tracks.start], tracks.slot[tracks.last]
    middle = tracks.slot[tracks.mid]
    use = points.error < .006
    rows = []
    for i in range(0, len(start), 12000):
        batch = slice(i, i+12000)
        distance, nearest = tree.query(points.xyz[batch], k=32, workers=min(threads, 8),
                                       distance_upper_bound=.65)
        j, col = np.nonzero(distance < points.distance[batch, None]*.16)
        a, b = i+j, nearest[j, col]
        keep = (end[a] < start[b]) & (middle[b]-middle[a] >= 5) & use[a] & use[b]
        a, b = a[keep], b[keep]
        # A dense neighborhood can yield 32 pairs per query. Gather at
        # most 4 MiB of descriptor rows at a time across the two sides.
        cosine = np.empty(len(a), descriptors.dtype)
        for first in range(0, len(a), 4096):
            part = slice(first, first+4096)
            np.einsum("ij,ij->i", descriptors[a[part]], descriptors[b[part]], out=cosine[part])
        mask = cosine > .875
        a, b = a[mask], b[mask]
        delta = points.xyz[a]-points.xyz[b]
        precision = _information(points, a, b, np.eye(3))
        error = np.rad2deg(np.sqrt(np.maximum(0., (delta*_mv(precision, delta)).sum(axis=1))))
        keep = error < .22
        rows.append((a[keep], b[keep], error[keep], cosine[mask][keep]))
    a, b, error, cosine = (np.concatenate(items) for items in zip(*rows))
    order = np.argsort(error-.8*cosine, kind="stable")
    return a[order], b[order], error[order], cosine[order]


def _first_pairs(pairs, count):
    """Keep the earliest proposal for each ordered pair of dense owner IDs."""
    keys = np.ravel_multi_index(pairs.T, (count, count))
    return np.sort(np.unique(keys, return_index=True)[1])


def _manifest(attempted, slots, matches, consensus, links):
    """Counts of track links by median rig exposure, not direct camera matches."""
    rows = {pair: [0, 0, 0] for pair in attempted}
    for i, (a, b, *_) in enumerate((matches, consensus, links)):
        # Frame slots are nonnegative int32. One integer per block pair
        # avoids constructing and sorting a structured two-column array.
        block = (slots[a].astype(np.int64)//4 << 32) | (slots[b]//4)
        pairs, count = np.unique(block, return_counts=True)
        for key, num in zip(pairs.tolist(), count.tolist()):
            rows.setdefault(((key >> 32)*4, (key & 0xffffffff)*4), [0, 0, 0])[i] = num
    return [[a, b, *counts] for (a,b), counts in sorted(rows.items())]


def connect(folder, batches, tracks, descriptors, spec, poses, times, threads, evidence):
    """Use distributed measured returns after initial registration, before fusion."""
    from graph_bundle import refine
    from track_extension import extend
    from track_search import Blocks
    started = perf_counter()
    points = triangulate(tracks, poses)
    slots = tracks.slot[tracks.mid]
    centers, _ = cameras(poses)
    attempted = set()
    search, geometry, bundle = {}, {}, {}
    evidence.update(search=search, geometry=geometry, bundle=bundle, accepted=False)
    search.update(upright={}, oriented={})
    blocks = Blocks(slots, times, centers)
    first = blocks.candidates(descriptors, search["upright"], threads, attempted=attempted)
    second = blocks.candidates(descriptors, search["oriented"], threads, attempted=attempted,
                               orient=lambda inverse: _oriented(tracks, spec, poses, descriptors, inverse))
    matches = _union(first, second)
    del first, second, blocks
    search_end = perf_counter()
    search.update(tracks=len(slots), block_pairs=len(attempted), links=len(matches[0]),
                  seconds=round(search_end-started, 4))
    consensus = verify(tracks, points, centers, matches, geometry)
    geometry["seconds"] = round(perf_counter()-search_end, 4)
    updated = poses
    if len(consensus[0]) >= 20:
        sample = _sample(tracks, points, consensus, len(poses))
        updated = refine(poses, *sample, bundle)
        del sample
    if not bundle.get("accepted"):
        evidence.update(reason=bundle.get("reason", "No corroborated return"),
                        blocks=_manifest(attempted, slots, matches, consensus, (slots[:0], slots[:0])))
        return poses, {}, []
    fit_end = perf_counter()
    del points
    points = triangulate(tracks, updated)
    links = _grow(tracks, points, descriptors, threads)
    a, b, error, cosine = links
    strong = (cosine > .92) & (error < .20)
    x, y = consensus[:2]
    votes = np.column_stack((np.r_[a[strong], x], np.r_[b[strong], y]))
    peers = neighbors(votes[_first_pairs(votes, len(slots))].T, slots, len(poses))
    del votes, links, strong, cosine, error
    evidence.update(growth_seconds=round(perf_counter()-fit_end, 4), extension={})
    extra, repeated = extend(batches, spec, updated, tracks, points, descriptors, peers,
                             evidence["extension"], threads)
    # Merge the most corroborated owner pairs first. Keep each edge only
    # once even when both the spatial and projected searches found it.
    proposed = np.concatenate((repeated, np.column_stack((x, y)), np.column_stack((a, b))))
    first = _first_pairs(proposed, len(slots))
    keep = first[:1_000_000]
    spatial = int(np.sum(keep >= len(repeated)+len(x)))
    a, b = proposed[keep].T
    evidence.update(blocks=_manifest(attempted, slots, matches, consensus, (a,b)),
                    proposed=len(a), spatial_links=spatial, truncated=max(0, len(first)-len(a)))
    mid = tracks.mid
    cells = np.column_stack((slots[a], tracks.feature[mid[a]], slots[b], tracks.feature[mid[b]]))
    cells.astype("<u4").tofile(folder/"links.bin")
    extra.tofile(folder/"extensions.bin")
    evidence.update(accepted=True, seconds=round(perf_counter()-started, 4))
    return updated, dict(links=str(folder/"links.bin"), spatial_links=spatial,
                         extensions=str(folder/"extensions.bin")), peers
