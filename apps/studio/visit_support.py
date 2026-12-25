"""Corroborate an inconclusive camera split with two separately solved section clouds."""
from collections import Counter, defaultdict

import numpy as np

from buffers import regular, _header, _points
from inertial_bundle import measured_rays, _mv, _length
from loop_verify import containing_section, _spread
from project import require
from section_graph import _cameras, _Edge


def _links(visit, arms, needed):
    """Associate by the original frame-wide detector indices, never by 3D proximity."""
    slots = visit["slots"]
    half = len(slots)//2
    with regular(visit["path"]) as stream:
        _header(stream)
        for point in _points(stream):
            obs = point["obs"]
            if obs[0]["i"] < half <= obs[-1]["i"]:
                link = (set(), set())
                for o in obs:
                    side = int(o["i"] >= half)
                    key = slots[o["i"]], o["feature"]
                    needed[arms[side]].add(key)
                    link[side].add(key)
                yield link


def _owners(part, needed):
    # Scan each participating section once. Keep only the local landmarks
    # identified by the small cross-visit models.
    owners = {}
    with regular(part["path"]) as stream:
        _header(stream)
        for index, point in enumerate(_points(stream)):
            if any(o["error_deg"] > .2 for o in point["obs"]):
                continue
            for o in point["obs"]:
                key = part["start"]+o["i"], o["feature"]
                if key in needed:
                    require(key not in owners, "Duplicate local detector owner")
                    owners[key] = index, point
    return owners


def _pairs(links, arms, owners, sections):
    claims = Counter()
    candidates = []
    for link in links:
        pair = []
        for side, keys in zip(arms, link):
            tracks = dict(owners[side][key] for key in keys if key in owners[side])
            if len(tracks) != 1:
                break
            index, point = tracks.popitem()
            pair.append(((side, index), point, keys))
        if len(pair) < 2:
            continue
        last = sections[arms[0]][0]+pair[0][1]["obs"][-1]["i"]
        first = sections[arms[1]][0]+pair[1][1]["obs"][0]["i"]
        if last < first:
            claims.update(key for key, _, _ in pair)
            candidates.append(pair)
    return [p for p in candidates if all(claims[key] == 1 for key, _, _ in p)]


def _measure(visit, arms, pairs, sections, spec, evidence):
    """Project A's local XYZ into B's actual measured rays and vice versa.

    Neither XYZ comes from the proposed loop. The shared solve only defines
    a similarity between the local gauges. Physical lens offsets stay in
    the target rig after transforming the scene point.
    """
    evidence.update(pairs=len(pairs), accepted=False)
    if len(pairs) < 20:
        return
    slots, views = visit["slots"], visit["views"]
    half = len(slots)//2
    xyz, transforms, centers = [], [], []
    for j, arm in enumerate(arms):
        start, rows = sections[arm]
        cut = slice(j*half, (j+1)*half)
        cameras = _cameras([rows[k-start] for k in slots[cut]])
        transforms.append(_Edge.make(0, 1, cameras, _cameras(views[cut])).fit())
        centers.append(cameras[0])
        xyz.append(np.array([pair[j][1]["xyz"] for pair in pairs]))

    worst = np.zeros(len(pairs))
    extra = np.zeros(len(pairs), bool)
    outside = np.zeros(len(pairs), bool)
    for j, arm in enumerate(arms):
        start, rows = sections[arm]
        c, r = _cameras(rows)
        samples = []
        for i, pair in enumerate(pairs):
            _, point, keys = pair[j]
            for o in point["obs"]:
                frame = start+o["i"]
                if (frame, o["feature"]) not in keys:
                    extra[i] = True
                if frame not in slots:
                    outside[i] = True
                samples.append((i, o["i"], o["sensor"], o["x"], o["y"]))
        data = np.array(samples)
        track, frame = data[:, :2].T.astype(int)
        ray, origin = measured_rays(spec["sensors"], spec["width"], data[:, 2:])
        predicted = transforms[j].compose(transforms[1-j].inverse()).apply(xyz[1-j])
        delta = _mv(r[frame], predicted[track]-c[frame])-origin
        depth = (delta*ray).sum(axis=1)
        angle = np.arctan2(_length(np.cross(delta, ray)), depth)
        np.maximum.at(worst, track, np.where(depth > 0, np.rad2deg(angle), np.inf))

    # Each local fit is allowed .25 degrees. This cross-prediction uses
    # both fits. The final fusion of a single point still requires .25.
    good = (worst <= .5) & extra
    support, held = int(good.sum()), int((good & outside).sum())
    evidence.update(support=support, outside=held)
    if support >= 20 and held >= 10:
        spread = [_spread(points[good], c) for points, c in zip(xyz, centers)]
        evidence.update(bearing_spread=spread, accepted=min(spread) >= .10)


def corroborated(visits, trials, sections, files, spec):
    """Try only fully verified models whose camera checks lacked evidence.

    The caller excludes contradictory checks. A section cannot corroborate
    itself. Extra support only proposes a pose constraint for a new joint fit.
    """
    needed = defaultdict(set)
    pending = []
    for visit in visits:
        slots = visit["slots"]
        half = len(slots)//2
        arms = [containing_section(side, sections) for side in (slots[:half], slots[half:])]
        if arms[0] != arms[1]:
            pending.append((visit, arms, list(_links(visit, arms, needed))))
    owners = {i: _owners(files[i], keys) for i, keys in needed.items()}
    for visit, arms, links in pending:
        evidence = dict(sections=arms)
        trials[visit["trial"]]["section_support"] = evidence
        pairs = _pairs(links, arms, owners, sections)
        try:
            _measure(visit, arms, pairs, sections, spec, evidence)
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
            evidence.update(accepted=False, reason=str(exc))
        if evidence["accepted"]:
            yield visit


def conflicting(retained, extra, fit):
    """Choose exclusions for at most one retry after a loop residual regresses.

    Protect every previously accepted visit. If one got worse, remove the
    tightest new constraint enclosing that portion of the path and recheck
    the complete system. This is a trial exclusion, not a diagnosis.
    """
    if "returns_after" not in fit:
        return set()
    rejected = set()
    for i, (old, new) in enumerate(zip(fit["returns_before"], fit["returns_after"], strict=True)):
        if new["loss"] < old["loss"]:
            continue
        if i >= len(retained):
            rejected.add(extra[i-len(retained)]["trial"])
            continue
        slots = retained[i]["slots"]
        choices = [(v["slots"][-1]-v["slots"][0], v["trial"]) for v in extra
                   if v["slots"][0] <= slots[0] and slots[-1] <= v["slots"][-1]]
        if choices:
            rejected.add(min(choices)[1])
    return rejected
