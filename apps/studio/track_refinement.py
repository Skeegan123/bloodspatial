"""Refine a connected walk with real measurements from the first native fusion."""
from array import array
from time import perf_counter

import numpy as np

from graph_bundle import refine
from inertial_bundle import measured_rays
from project import require
from track_graph import cameras


def _measurements(rows):
    # Keep only measured, combined-image pixel centers. The fitted XYZ is
    # used to rank baselines, never as a target in the adjustment.
    count, slots = array("i"), array("i")
    xy, xyz = array("d"), array("d")
    for point in rows:
        if len(point["obs"]) < 3:
            continue
        count.append(len(point["obs"]))
        xyz.extend(point["xyz"])
        for obs in point["obs"]:
            slots.append(obs["i"])
            xy.extend((obs["x"], obs["y"]))
    return (np.asarray(count), np.asarray(slots), np.asarray(xy).reshape(-1, 2),
            np.asarray(xyz).reshape(-1, 3))


def _balanced(rows, region, priority, cap, per_region=None):
    """Limit each local sector or distribute the remote budget across visits."""
    if not len(rows):
        return rows
    order = np.lexsort((-priority[rows], region))
    first = np.r_[0, np.flatnonzero(np.diff(region[order]))+1]
    rank = np.arange(len(order))-np.repeat(first, np.diff(first, append=len(order)))
    if per_region is None:
        return rows[order[np.lexsort((-priority[rows[order]], rank))[:cap]]]
    result = rows[order[rank < per_region]]
    if len(result) > cap:
        result = result[np.linspace(0, len(result)-1, cap, dtype=int)]
    return result


def _sample_range(start, end, limit):
    # Both extreme observations survive, even on tracks with many visits.
    count = np.minimum(limit, end-start)
    ids = np.repeat(np.arange(len(start)), count)
    offset = np.arange(len(ids))-(count.cumsum()-count)[ids]
    return ids, start[ids]+offset*(end[ids]-start[ids]-1)//(count[ids]-1)


def _select(data, times, centers, width, height, evidence):
    count, slot, xy, xyz = data
    n = len(centers)
    require(len(count) and len(times) == n and np.all(np.diff(times) > 0),
            "Missing fused tracks or exposure times")
    end = count.cumsum()
    start = end-count
    mid = start+count//2
    t = np.asarray(times)[slot]
    gaps = np.diff(t, prepend=0.)
    gaps[start] = 0.
    largest = np.maximum.reduceat(gaps, start)
    cut = np.minimum.reduceat(np.where(gaps == np.repeat(largest, count),
                                     np.arange(len(slot)), len(slot)), start)
    # Require two independent sightings on each side of a real time gap.
    # A continuous track of the same duration is weaker evidence of a return.
    remote = (largest >= 4.) & (cut-start >= 2) & (end-cut >= 2)
    local = (t[end-1]-t[start] <= 4.) & ~remote

    def bearing(index):
        v = xyz-centers[slot[index]]
        return v/np.maximum(np.linalg.norm(v, axis=1), 1e-8)[:, None]

    def sector(index):
        x, y = xy[index].T
        return 2*(x//(width/2)).astype(int)+(y >= height/2)

    a, b, c = bearing(start), bearing(mid), bearing(end-1)
    spread = np.maximum.reduce([np.linalg.norm(u-v, axis=1) for u, v in ((a, b), (a, c), (b, c))])
    priority = np.sqrt(np.minimum(count, 16))*np.minimum(.3, spread)
    near = np.flatnonzero(local)
    region = slot[mid[near]]*8+sector(mid[near])
    near = _balanced(near, region, priority, 100_000, per_region=5)
    far = np.flatnonzero(remote)
    left = (start[far]+cut[far]-1)//2
    right = (cut[far]+end[far]-1)//2
    region = ((slot[left].astype(np.int64)//8)*n+slot[right]//8)*8+sector(left)
    far = _balanced(far, region, priority, min(n*24, 65_000))
    evidence.update(eligible_local=int(local.sum()), eligible_remote=int(remote.sum()))
    require(len(near) >= n and len(far) >= 20, "Insufficient fused track support")
    i, x = _sample_range(start[near], end[near], 5)
    j, y = _sample_range(start[far], cut[far], 4)
    k, z = _sample_range(cut[far], end[far], 4)
    ids = np.r_[i, len(near)+j, len(near)+k]
    order = np.argsort(ids, kind="stable")
    obs = np.r_[x, y, z][order]
    return slot[obs], ids[order], xy[obs], np.arange(len(near)+len(far)) >= len(near)


def adjust(rows, times, spec, poses, measured, evidence):
    """Start at the verified graph, retaining pre-graph motion as the prior."""
    start = perf_counter()
    evidence.update(accepted=False)
    data = _measurements(rows)
    try:
        width = spec["width"]
        slot, ids, xy, remote = _select(data, times, cameras(poses)[0], width, spec["height"], evidence)
        del data
        rays, origins = measured_rays(spec["sensors"], width, np.column_stack((xy[:, 0] >= width, xy)))
        return refine(poses, slot, ids, rays, origins, remote, evidence, measured=measured)
    except (ValueError, ArithmeticError) as exc:
        evidence.update(reason=str(exc))
        return poses
    finally:
        evidence.update(adjustment_seconds=round(perf_counter()-start, 4))


def supported(before, after):
    """Check native fusion on identical proposals before generating any new ones."""
    def visits(summary):
        return sum(v["accepted"] for v in summary["visits"])

    return (len(before["joins"]) == len(after["joins"])
            and all(row["support"] >= 20 for row in after["joins"])
            and len(before["visits"]) == len(after["visits"]) and visits(after) >= visits(before)
            and after["observations"] >= .99*before["observations"]
            and after["tracks3"] >= .99*before["tracks3"])
