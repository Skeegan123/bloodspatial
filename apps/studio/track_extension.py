"""Predict real unused corner measurements in a local or verified neighboring frame."""
from array import array
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import numpy as np
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

from buffers import read
from graph_storage import scratch_matrix
from inertial_bundle import measured_rays
from project import require
from track_graph import Landmarks, Tracks, axes, cameras, neighbors
from track_rotation import similarity, tangent


_DETECTION = np.dtype([("xy", "<f8", 2), ("descriptor", "u1", 128)])
_LINK = np.dtype([("anchor", "<u4"), ("owner", "<u4"), ("frame", "<u4"),
                  ("feature", "<u4"), ("x", "<f8"), ("y", "<f8")])
_RADIUS = 2*np.sin(np.deg2rad(.39)/2)
_ROLL_RADIUS = 2*np.sin(np.deg2rad(.24)/2)
_UPRIGHT_LIMIT = .17
_LOCAL = 12


def _index(slots, n):
    order = np.argsort(slots, kind="stable")
    return np.split(order, np.bincount(slots, minlength=n).cumsum()[:-1])


def _cosine(descriptors, source, raw, norm, features):
    # Bound the two descriptor gathers to 6.5 MiB per worker, whether
    # screening the nearest detector or scoring the full neighborhood.
    size = 13*1024//(1+features.shape[1])
    cosine = np.empty(features.shape, np.float32)
    for i in range(0, len(source), size):
        rows = slice(i, i+size)
        j = features[rows]
        cosine[rows] = np.einsum("ijk,ik->ij", raw[j], descriptors[source[rows]])/norm[j]
    return cosine


def _lens(cam, rig, ids, descriptors, rays, lens, raw, norm, template, world, allow_roll):
    """Predict using the physical sensor origin, including points beyond 90 degrees."""
    if len(lens) < 2 or not len(ids):
        return None
    r = np.reshape(cam["r"], (3, 3))
    v = rig+np.asarray(cam["t"]) @ r
    depth = np.sqrt(np.einsum("ij,ij->i", v, v))
    limit = np.cos(np.deg2rad(cam["max_angle_deg"]))
    visible = np.flatnonzero((depth > .05) & (v @ r[2] >= limit*depth))
    u = v[visible]/depth[visible, None]
    tree = cKDTree(rays[lens])
    distance, index = tree.query(u, k=2, distance_upper_bound=_RADIUS)
    close = np.flatnonzero(distance[:, 0] < _RADIUS)
    if not len(close):
        return None

    # Skip the wide query only when a unique nearest detector fails
    # the upright test and cannot rotate. A wider query can reorder ties.
    source = ids[visible[close]]
    first = _cosine(descriptors, source, raw, norm, lens[index[close, :1]])[:, 0]
    keep = (1-first < _UPRIGHT_LIMIT) | (distance[close, 0] == distance[close, 1])
    if template is not None:
        roll = allow_roll[visible[close]] & (distance[close, 0] < _ROLL_RADIUS)
        keep |= roll
    close, source = close[keep], source[keep]
    if not len(close):
        return None

    # Require the nearest measured direction to win on appearance as well.
    # Include claimed corners as competitors. A neighboring detector cannot
    # inherit their descriptor score, even if it is the only free corner.
    _, neighbors = tree.query(u[close], k=min(12, len(lens)))
    features = lens[neighbors]
    cosine = _cosine(descriptors, source, raw, norm, features)
    best = np.maximum(0, 1-cosine[:, 0])
    next_best = 1-cosine[:, 1:].max(axis=1)
    use = (best < _UPRIGHT_LIMIT) & (best < .8*next_best)
    upright = use.copy()
    if template is not None:
        # Never resolve an upright tie by retrying a different orientation.
        rows = np.flatnonzero(roll[keep] & (best >= _UPRIGHT_LIMIT) & (next_best >= _UPRIGHT_LIMIT))
        p, axis, appearance, ref = template
        if ref is not None:
            rows = rows[ref[source[rows]] >= 0]
        if len(rows):
            target = features[rows]
            q = rays[target[:, 0]] @ world.T
            t = tangent(q, world @ r.T)
            k = source[rows] if ref is None else ref[source[rows]]
            rotated = similarity(p[k], axis[k], q, t, appearance[k], raw/norm[:, None], target)
            # Interpolation smooths the descriptors. Tighten both the
            # absolute similarity and the margin against all competitors.
            best[rows] = np.maximum(0, 1-rotated[:, 0])
            next_best[rows] = 1-rotated[:, 1:].max(axis=1)
            use[rows] = (best[rows] < .11) & (best[rows] < .70*next_best[rows])
    quality = (next_best[use]-best[use])/next_best[use]
    quality *= 1-.4*(distance[close[use], 0]/_RADIUS)**2
    return source[use], features[use, 0], quality, upright[use]


def _unique(key, quality):
    """Require a distinct winner for each detector and each projected landmark."""
    order = np.lexsort((-quality, key))
    label = key[order]
    first = np.flatnonzero(np.r_[True, np.diff(label) != 0])
    second = np.minimum(first+1, len(order)-1)
    decisive = ((second == first) | (label[first] != label[second]) |
                (quality[order[second]] < .8*quality[order[first]]))
    keep = np.zeros(len(key), bool)
    keep[order[first[decisive]]] = True
    return keep


def extend(batches, spec, poses, tracks, points, descriptors, peers, evidence, threads=1, *, revisit=False):
    """Suggest held-out observations, leaving all ownership and final ray checks to fusion.

    Poses map world to rig. A source is identified by its median exposure and
    frame-wide detector index. The output uses combined-image pixel centers.
    """
    return _extend(batches, spec, poses, tracks, points, descriptors, peers, evidence, threads,
                   revisit, tracks, descriptors, None)


def _extend(batches, spec, poses, tracks, points, descriptors, peers, evidence, threads,
            revisit, local, appearance, ref, *, refined=False, guidance=None):
    started = perf_counter()
    n, width = len(poses), spec["width"]
    sensors = spec["sensors"]
    require(n and len(peers) == n and len(sensors) == 2, "Invalid extension input")
    template = None
    if local.lens is not None:
        template = (*axes(local, spec, poses), appearance, ref)
    centers, rotations = cameras(poses)
    mid = tracks.mid
    frame = tracks.slot[mid]
    usable = (points.error < np.deg2rad(.20)) & (points.spread > .005)
    if revisit:
        # A two-view seed needs about three degrees of parallax here.
        usable &= (tracks.count >= 3) | (points.spread > .026)
    source = [ids[usable[ids]] for ids in _index(frame, n)]
    observations = _index(tracks.slot, n)
    owners = np.repeat(np.arange(len(mid)), tracks.count)
    # Allow busy frames to spend more of the total budget without retaining
    # every candidate until the final sort.
    quota = max(1, min(1024, 2_000_000//n))

    def match(i):
        windows = set(peers[i])
        # Local measurements are worth querying again only after a new
        # camera fit has changed their predicted detector positions.
        if revisit and not refined:
            windows = {j for j in windows if abs(j-i) > 10}
        else:
            windows.update(range(max(0, i-_LOCAL), min(i+_LOCAL+1, n)))
        if not windows:
            return np.empty(0, _LINK), np.empty(0, np.float32), 0, 0, np.empty((0, 2), int)
        ids = np.concatenate([source[j] for j in sorted(windows)])
        observed = observations[i]
        ids = ids[~np.isin(ids, owners[observed], kind="table")]
        rig = (points.xyz[ids]-centers[i]) @ rotations[i]
        data = read(folder/f"detections-{i}.bin", 65536*_DETECTION.itemsize)
        detectors = np.frombuffer(data, _DETECTION)
        taken = np.full(len(detectors), -1, dtype=int)
        claimed = tracks.feature[observed]
        require(np.all(claimed < len(taken)), "Missing detector for a local observation")
        taken[claimed] = owners[observed]
        xy = detectors["xy"]
        other = xy[:, 0] >= width
        rays, _ = measured_rays(sensors, width, np.column_stack((other, xy)))
        if guidance is not None:
            guidance.search(i, sensors, xy, rays, other, taken)
        raw = detectors["descriptor"].astype(np.float32)
        norm = np.maximum(1, np.sqrt(np.einsum("ij,ij->i", raw, raw)))
        # Use nominated remote windows, plus local two-view seeds with
        # enough parallax to predict a third measurement independently.
        allow_roll = np.abs(frame[ids]-i) > _LOCAL
        if not revisit:
            allow_roll |= (tracks.count[ids] == 2) & (points.spread[ids] > .026)
        matches = []
        for k, cam in enumerate(sensors):
            result = _lens(cam, rig, ids, descriptors, rays, np.flatnonzero(other == k), raw, norm,
                           template, rotations[i], allow_roll)
            if result is not None and len(result[0]):
                matches.append(result)
        if not matches:
            return np.empty(0, _LINK), np.empty(0, np.float32), len(ids), 0, np.empty((0, 2), int)
        a, b, q, upright = (np.concatenate(items) for items in zip(*matches))
        # Keep every upright contender in the ownership test. A retry on
        # either lens must not displace one or break a tie between them.
        if not upright.all():
            keep = upright | (~np.isin(a, a[upright]) & ~np.isin(b, b[upright]))
            a, b, q = a[keep], b[keep], q[keep]
        distinct = _unique(a, q) & _unique(b, q)
        # Claimed targets are evidence for an entire owner pair. Never
        # reassign that detector as a new observation on the other track.
        votes = None
        if not revisit:
            occupied = distinct & (taken[b] >= 0)
            votes = np.column_stack((a[occupied], taken[b[occupied]]))
        keep = np.flatnonzero(distinct & (taken[b] < 0))
        score = q*(1+.2*(tracks.count[a] == 2)+.1*(np.abs(frame[a]-i) > _LOCAL))
        if len(keep) > quota:
            keep = keep[np.argsort(-score[keep], kind="stable")[:quota]]
        links = np.empty(len(keep), _LINK)
        links["anchor"] = frame[a[keep]]
        links["owner"] = tracks.feature[mid[a[keep]]]
        links["frame"], links["feature"] = i, b[keep]
        links["x"], links["y"] = xy[b[keep]].T
        return links, score[keep], len(ids), len(q), votes

    results = []
    with ThreadPoolExecutor(max_workers=min(threads, 8)) as pool:
        for folder, frames in batches:
            # Consume the entire batch before its scratch directory closes.
            results.extend(pool.map(match, frames))
    require(len(results) == n, "Incomplete detection stream")
    rows, scores, predicted, matches, votes = zip(*results)
    del results, template, owners, observations, source
    links, scores = np.concatenate(rows), np.concatenate(scores)
    del rows
    order = np.argsort(-scores, kind="stable")[:1_000_000]
    links = links[order]
    remote = np.abs(links["anchor"].astype(int)-links["frame"]) > _LOCAL
    evidence.update(predictions=sum(predicted), matched=sum(matches), proposed=len(links),
                    remote=int(remote.sum()), seconds=round(perf_counter()-started, 4))
    if revisit:
        return links, None
    # Require reverse confirmation or distinct supporting target frames.
    # Within a frame at most one detector can vote for a given source.
    x, y = np.concatenate(votes).T
    a, b = np.where(frame[x] < frame[y], [x, y], [y, x])
    separate = (frame[b]-frame[a] >= 5) & (tracks.slot[tracks.last[a]] < tracks.slot[tracks.start[b]])
    # Dense owner IDs give a scalar key in the same lexicographic order.
    shape = (len(mid), len(mid))
    keys = np.ravel_multi_index((a[separate], b[separate]), shape)
    pairs, count = np.unique(keys, return_counts=True)
    order = np.argsort(-count, kind="stable")
    repeated = np.column_stack(np.unravel_index(pairs[order[count[order] >= 2]], shape))
    evidence.update(occupied=len(x), repeated=len(repeated))
    return links, repeated


def _fused(rows, centers):
    """Retain the native fit and measured IDs, including every occupied corner."""
    size, slot, feature = array("i"), array("i"), array("i")
    xyz, worst = array("d"), array("d")
    for p in rows:
        size.append(len(p["obs"]))
        xyz.extend(p["xyz"])
        worst.append(max(o["error_deg"] for o in p["obs"]))
        for o in p["obs"]:
            slot.append(o["i"])
            feature.append(o["feature"])
    count = np.asarray(size)
    tracks = Tracks(count.cumsum()-count, count, np.asarray(slot), np.asarray(feature), None, None)
    xyz = np.asarray(xyz).reshape(-1, 3)

    def bearing(index):
        d = xyz-centers[tracks.slot[index]]
        return d/np.maximum(1.e-9, np.linalg.norm(d, axis=1))[:, None]

    spread = .5*np.linalg.norm(bearing(tracks.start)-bearing(tracks.last), axis=1)
    return tracks, Landmarks(xyz, None, None, spread, np.deg2rad(worst))


def _contributors(local, fused):
    """Return fused and local IDs in observation order, releasing the lookup tables."""
    def keys(tracks):
        return (tracks.slot.astype(np.int64) << 32) | tracks.feature

    key = keys(local)
    order = np.argsort(key)
    key = key[order]
    source = np.repeat(np.arange(len(local.count)), local.count)[order]
    target = keys(fused)
    pos = np.minimum(np.searchsorted(key, target), len(key)-1)
    # Newly added observations have no local descriptor. They cannot vote
    # for themselves in the appearance of the merged track.
    rows = np.flatnonzero(key[pos] == target)
    ids = np.repeat(np.arange(len(fused.count)), fused.count)[rows]
    return ids, source[pos[rows]]


def _appearance(local, descriptors, fused):
    """Pool the original measured descriptors in proportion to retained support."""
    ids, source = _contributors(local, fused)
    result = scratch_matrix((len(fused.count), 128))
    for i in range(0, len(ids), 100000):
        batch = slice(i, i+100000)
        start = np.r_[0, np.flatnonzero(np.diff(ids[batch]))+1]
        values = descriptors[source[batch]]
        result[ids[batch][start]] += np.add.reduceat(values, start, axis=0)
        del values
    # Keep the row reduction order without a full second descriptor matrix.
    for i in range(0, len(result), 8192):
        block = result[i:i+8192]
        block /= np.maximum(1, np.linalg.norm(block, axis=1))[:, None]
    # Use the local descriptor nearest the median contributor for rotation.
    # Its measured ray and orientation belong to the same local fragment.
    count = np.bincount(ids, minlength=len(fused.count))
    ref = np.full(len(count), -1, int)
    median = count.cumsum()-(count+1)//2
    ref[count > 0] = source[median[count > 0]]
    return result, ref


class _Guidance:
    """Use co-visible tracks to nominate real corners for native image checks.

    A fused track can have contributors from several visits. Its middle view
    alone need not see the same part of the scene as its other contributors.
    """

    def __init__(self, tracks, points, poses, times):
        self.tracks = tracks
        self.xyz = points.xyz
        self.centers, self.rotations = cameras(poses)
        self.times = np.asarray(times)
        n = len(poses)
        require(len(self.times) == n and np.all(np.diff(self.times) > 0), "Invalid revisit times")
        self.mid = tracks.mid
        self.eligible = ((tracks.count >= 3) & ((points.spread > .016) | (tracks.count >= 5))
                         & (points.error < np.deg2rad(.20)))
        self.eligible |= (tracks.count == 2) & (points.spread > .026) & (points.error < np.deg2rad(.10))
        self.results = [None]*n
        self.quota = max(1, min(384, 2_000_000//n))
        incidence = csr_matrix((np.ones(len(tracks.slot), np.int32), tracks.slot,
                                np.r_[tracks.start, len(tracks.slot)]), shape=(len(tracks.start), n))
        self.views = incidence.T.tocsr()
        self.windows = []
        # Avoid materializing the whole camera graph on a long walk.
        for start in range(0, n, 256):
            block = self.views[start:start+256] @ incidence
            for row in range(block.shape[0]):
                i = start+row
                cells = slice(block.indptr[row], block.indptr[row+1])
                j, support = block.indices[cells], block.data[cells]
                valid = np.flatnonzero((support >= 12) & (np.abs(j-i) > _LOCAL)
                                       & (np.abs(self.times[j]-self.times[i]) >= 10.))
                rank = np.lexsort((j[valid], -support[valid]))[:48]
                self.windows.append(j[valid[rank]])

    def _view_cost(self, i, ids):
        # Cheap rig-center approximation for ranking only. Exact lens offsets,
        # image scale, parallax and local warp are checked in native fusion.
        size = self.tracks.count[ids]
        rows = np.repeat(np.arange(len(ids)), size)
        starts = size.cumsum()-size
        slots = self.tracks.slot[self.tracks.start[ids[rows]]+np.arange(len(rows))-starts[rows]]
        target = self.xyz[ids]-self.centers[i]
        other = self.xyz[ids[rows]]-self.centers[slots]
        norm2 = np.maximum(np.einsum("ij,ij->i", target, target), 1e-12)[rows]
        ratio2 = np.einsum("ij,ij->i", other, other)/norm2
        cosine = np.einsum("ij,ij->i", target[rows], other)/np.maximum(np.sqrt(ratio2)*norm2, 1e-12)
        close = (cosine > .92) & (ratio2 > .51) & (ratio2 < 1.9)
        far = (np.abs(self.times[slots]-self.times[i]) >= 10.) & (np.abs(slots-i) > _LOCAL)
        cost = np.where(close & far, 1-cosine+.06*np.abs(1-ratio2), np.inf)
        return np.where(np.add.reduceat(close, starts) >= 2, np.minimum.reduceat(cost, starts), np.inf)

    def search(self, i, sensors, xy, rays, other, taken):
        def visible(j):
            return self.views.indices[self.views.indptr[j]:self.views.indptr[j+1]]

        if not len(self.windows[i]):
            return
        ids, votes = np.unique(np.concatenate([visible(j) for j in self.windows[i]]), return_counts=True)
        keep = self.eligible[ids] & ~np.isin(ids, visible(i), kind="table")
        ids, votes = ids[keep], votes[keep]
        if not len(ids):
            return
        rig = (self.xyz[ids]-self.centers[i]) @ self.rotations[i]
        hits = []
        radius = np.deg2rad(.32)
        for k, cam in enumerate(sensors):
            lens = np.flatnonzero(other == k)
            if len(lens) < 2:
                continue
            r = np.reshape(cam["r"], (3, 3))
            v = rig+np.asarray(cam["t"]) @ r
            depth = np.sqrt(np.einsum("ij,ij->i", v, v))
            front = np.flatnonzero((depth > .05) & (v @ r[2] > depth*.04))
            u = v[front]/depth[front, None]
            # A claimed or nearly tied corner still competes with free ones.
            d, idx = cKDTree(rays[lens]).query(u, k=2, distance_upper_bound=1.5*radius)
            near = np.flatnonzero((d[:, 0] < radius) & (d[:, 0] < .70*d[:, 1]))
            target = lens[idx[near, 0]]
            free = taken[target] < 0
            hits.append((front[near][free], target[free], d[near, 0][free]))
        if not hits:
            return
        row, detector, distance = map(np.concatenate, zip(*hits))
        if not len(row):
            return
        quality = 1/(.001+distance)
        keep = _unique(ids[row], quality) & _unique(detector, quality)
        row, detector = row[keep], detector[keep]
        if not len(row):
            return
        source = ids[row]
        cost = self._view_cost(i, source)
        score = (1+.1*np.minimum(votes[row], 8))*(1+.04*np.minimum(self.tracks.count[source], 12))
        score /= (.003+distance[keep])*(.024+cost)
        valid = np.flatnonzero(np.isfinite(cost))
        win = valid[np.argsort(-score[valid], kind="stable")[:self.quota]]
        mid, target = self.mid[source[win]], detector[win]
        links = np.empty(len(win), _LINK)
        links["anchor"], links["owner"] = self.tracks.slot[mid], self.tracks.feature[mid]
        links["frame"], links["feature"] = i, target
        links["x"], links["y"] = xy[target].T
        self.results[i] = links, score[win]

    def write(self, path, previous):
        def keys(rows):
            return (rows["frame"].astype(np.int64) << 32) | rows["feature"]

        # Finish in exposure order regardless of worker completion order.
        rows = [row for row in self.results if row is not None]
        if not rows:
            return 0
        links, scores = map(np.concatenate, zip(*rows))
        tried = np.fromfile(previous, dtype=_LINK)
        fresh = np.flatnonzero(~np.isin(keys(links), keys(tried)))
        selected = fresh[np.argsort(-scores[fresh], kind="stable")[:524288]]
        links[selected].tofile(path)
        return len(selected)


def revisit_extensions(rows, batches, spec, poses, local, descriptors, peers, evidence, threads, path, room,
                       *, refined=False, times=None, guided=None):
    """One bounded second pass. Camera poses and earlier merges stay fixed."""
    started = perf_counter()
    tracks, points = _fused(rows, cameras(poses)[0])
    features, ref = _appearance(local, descriptors, tracks)
    slot = tracks.slot
    across = (slot[tracks.last]-slot[tracks.start] > _LOCAL) & (tracks.count >= 3)
    pairs = neighbors((tracks.start[across], tracks.last[across]), slot, len(poses))
    windows = [sorted(set(x).union(y)) for x, y in zip(peers, pairs, strict=True)]
    guidance = _Guidance(tracks, points, poses, times) if guided is not None else None
    extra, _ = _extend(batches, spec, poses, tracks, points, features, windows,
                       evidence, threads, True, local, descriptors, ref, refined=refined, guidance=guidance)
    with open(path, "ab") as stream:
        extra[:room].tofile(stream)
    if guidance is not None and 0 < len(extra) < room:
        evidence["guided"] = guidance.write(guided, path)
    evidence.update(appended=min(room, len(extra)), total_seconds=round(perf_counter()-started, 4))
