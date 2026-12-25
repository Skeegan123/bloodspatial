"""Audit two fixed-camera X5 solutions using only source features and measured pixels.

Run bsfm spatial verify on both projects first. Test one quartet per point,
on the widest return with two closely spaced measurements on each side.
For purely additive changes, also predict each original pixel in turn.
The cameras and selected tracks depend on the data being checked.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from geometry import sensor_poses
from match_compare import source_rate
from project_reader import Project, require
from return_fit import quartets, rays
from walk_pixels import _predict


def load(project):
    with Project(project) as w:
        revision = w.revision(w.latest)
        capture = w.capture(revision)
        arc = w.archive(w.latest)
    h, samples = arc.header, capture["lenses"]
    require(len(h["sensors"]) == 2 and h["registered"] == len(samples) == len(h["views"])
            and all(len(row) == 2 for row in samples), "Expected a registered dual-lens walk")
    frames = np.array([row[0]["frame"] for row in samples])
    require(np.all(np.diff(frames) > 0), "Source frames must be in capture order")
    # Image locations can change on a repeat. The measured data and the
    # original identities of the frame-wide detector indices must match.
    identity = (samples, capture["hashes"], revision["constraints"], h["sensors"],
                h["width"], h["height"], [(v["feature_key"], v["features_per_sensor"],
                                           v["r"], v["t"]) for v in h["views"]])
    return arc, frames, source_rate(samples), identity


def measurements(arc):
    """A feature belongs to one exposure and has at most one landmark owner."""
    count = arc.observations
    obs = np.empty((count, 4))
    keys = np.empty(count, np.uint64)
    width = arc.header["width"] // 2
    row = 0
    for point, track in enumerate(arc.points()):
        for o in track["obs"]:
            i, sensor, feature = o["i"], o["sensor"], o.get("feature", -1)
            require(0 <= feature < 2**32, "Need stable detector IDs for every observation")
            keys[row] = (i << 32) | feature
            obs[row] = point, 2*i+sensor, o["x"]-sensor*width, o["y"]
            row += 1
    require(row == count, "Incomplete observation table")
    return keys, obs


def multiple_owners(samples, other):
    """Count tracks whose surviving features belong to multiple points in the other solution."""
    rows = np.flatnonzero(other >= 0)
    ids = samples[rows, 0]
    jumps = (np.diff(ids) == 0) & (np.diff(other[rows]) != 0)
    return len(np.unique(ids[1:][jumps]))


def ownership(old, new):
    """Map every observation to its other owner, without assuming stable point order."""
    a, x = old
    b, y = new
    left, right = a.argsort(), b.argsort()
    for keys, order in ((a, left), (b, right)):
        require(np.all(np.diff(keys[order]) != 0), "A detection is assigned twice")
    order = np.searchsorted(a[left], b)
    j = np.flatnonzero(order < len(left))
    j = j[a[left[order[j]]] == b[j]]
    i = left[order[j]]
    before, after = np.full(len(b), -1), np.full(len(a), -1)
    before[j] = x[i, 0]
    after[i] = y[j, 0]
    stats = dict(original=len(a), current=len(b), added=len(b)-len(j), missing=len(a)-len(i),
                 split_tracks=multiple_owners(x, after), merged_tracks=multiple_owners(y, before), moved=0)
    for start in range(0, len(i), 65536):
        u, v = i[start:start+65536], j[start:start+65536]
        changed = np.any(x[u, 1:] != y[v, 1:], axis=1)
        stats["moved"] += int(changed.sum())
        after[u[changed]] = before[v[changed]] = -1
    return stats, after, before


def predict(d, c):
    """Fit on each visit separately, scoring both rays of the opposite visit."""
    worst = np.zeros(len(d))
    spread, valid = np.ones(len(d), bool), np.ones(len(d), bool)
    for a, b, i, j in ((0, 1, 2, 3), (2, 3, 0, 1)):
        spread &= np.abs((d[:, a]*d[:, b]).sum(axis=1)) <= np.cos(np.radians(2))
        for target in (i, j):
            slots = [a, b, target]
            error, ok = _predict(d[:, slots], c[:, slots])
            worst = np.maximum(worst, error)
            valid &= ok
    return worst, spread, valid


def withhold(point, direction, center, test):
    """Triangulate on all other rays of a point. Inputs are grouped by point."""
    start = np.r_[0, np.flatnonzero(np.diff(point)) + 1]
    group = np.repeat(np.arange(len(start)), np.diff(np.r_[start, len(point)]))[test]

    def others(values):
        return np.add.reduceat(values, start)[group] - values[test]

    # I - d dᵀ projects onto the plane perpendicular to the unit bearing.
    projection = np.eye(3) - direction[:, :, None]*direction[:, None, :]
    a = others(projection)
    b = others(np.einsum("nij,nj->ni", projection, center))
    # Use the same conditioning cutoff as the original remeasurement experiment.
    valid = np.linalg.eigvalsh(a)[:, 0] > .0005
    rows = np.flatnonzero(test)[valid]
    delta = np.linalg.solve(a[valid], b[valid, :, None])[:, :, 0] - center[rows]
    d = direction[rows]
    angle = np.degrees(np.arctan2(np.linalg.norm(np.cross(d, delta), axis=1),
                                  np.einsum("ni,ni->n", d, delta)))
    errors = np.full(len(valid), 180.)
    errors[valid] = np.where(np.linalg.norm(delta, axis=1) > 0, angle, 180.)
    return errors, valid


def extensions(obs, previous, header):
    """Score only old pixels on tracks with new observations and unchanged ownership."""
    point = obs[:, 0].astype(np.int64)
    old = previous >= 0
    total = np.bincount(point)
    counts = np.bincount(point[old], minlength=len(total))
    extended = (counts > 0) & (counts < total)
    result = dict(tracks=int(extended.sum()))
    if not extended.any():
        return result
    keep = extended[point]
    point, old = point[keep], old[keep]
    samples = obs[keep]
    slots = samples[:, 1].astype(int)
    r, c = map(np.asarray, sensor_poses(header))
    d = rays(header["sensors"], r, slots[:, None], samples[:, None, 2:])[:, 0]
    centers = c[slots]
    a, usable = withhold(point[old], d[old], centers[old], np.ones(old.sum(), bool))
    b, updated = withhold(point, d, centers, old)
    result.update(original=len(a), usable=int(usable.sum()), newly_usable=int((~usable & updated).sum()),
                  lost=int((usable & ~updated).sum()))
    if usable.any():
        for label, values in (("previous", a[usable]), ("current", b[usable])):
            median, p90 = np.percentile(values, [50, 90]).tolist()
            result[label] = dict(median_deg=median, p90_deg=p90, within_015_deg=int((values <= .15).sum()),
                                 over_one_deg=int((values > 1).sum()))
    return result


def score(obs, other, header, frames, fps):
    rows, gap = quartets(obs, frames, fps)
    test = obs[rows]
    slots = test[:, :, 1].astype(int)
    r, c = map(np.asarray, sensor_poses(header))
    d = rays(header["sensors"], r, slots, test[:, :, 2:])
    worst, spread, valid = predict(d, c[slots])
    # "Changed" means the four measured pixels did not already belong to
    # one point in the other solution. The visit itself may be old.
    owners = other[rows]
    same = (owners[:, 0] >= 0) & (owners == owners[:, :1]).all(axis=1)

    def report(keep):
        eligible = keep & spread
        result = dict(tracks=int(keep.sum()), low_parallax=int((keep & ~spread).sum()),
                      failed=int((eligible & ~valid).sum()),
                      passed=int((eligible & valid & (worst <= .15)).sum()),
                      within_one_deg=int((eligible & valid & (worst <= 1.)).sum()))
        if eligible.any():
            result["median_deg"], result["p90_deg"] = np.percentile(worst[eligible], [50, 90]).tolist()
        return result

    return {name: dict(all=report(band), changed=report(band & ~same),
                       opposite_lens=report(band & (slots[:, 1] % 2 != slots[:, 2] % 2)))
            for name, band in (("10_to_60s", gap < 60), ("at_least_60s", gap >= 60))}


def compare(previous, current):
    a, frames, fps, source = load(previous)
    b, _, _, target = load(current)
    require(source == target, "Expected identical exposures, images, masks, calibration, features and poses")
    old, new = measurements(a), measurements(b)
    stats, after, before = ownership(old, new)
    additive = not any(stats[k] for k in ("missing", "moved", "split_tracks", "merged_tracks"))
    return dict(measurements=stats, extensions=extensions(new[1], before, b.header) if additive else None,
                previous=score(old[1], after, a.header, frames, fps),
                current=score(new[1], before, b.header, frames, fps))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("previous", type=Path)
    cli.add_argument("current", type=Path)
    args = cli.parse_args()
    print(json.dumps(compare(args.previous, args.current), indent=2, allow_nan=False))
