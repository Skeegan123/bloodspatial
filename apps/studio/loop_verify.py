"""Verify a two-visit rig solve before offering it to the section graph."""
from itertools import combinations
import numpy as np
from scipy.spatial.transform import Rotation

from arrays import _UNKNOWN, _validated
from buffers import _header, _points, lens_centers, regular, strict_track
from project import require
from section_graph import _cameras, _Edge, _Similarity, _span, check_overlap


def _spread(xyz, centers):
    # Use one viewpoint per visit so motion alone cannot broaden a patch.
    # Bearings to a straight edge lie in a plane through the viewpoint.
    # Require at least a quarter to leave the best plane by ~6 degrees.
    rays = xyz - np.median(centers, axis=0)
    lengths = np.linalg.norm(rays, axis=1)
    require(np.all(lengths > 0), "Undefined loop bearing")
    rays /= lengths[:, None]
    _, _, axes = np.linalg.svd(rays, full_matrices=False)
    return float(np.percentile(np.abs(rays @ axes[-1]), 75))


def _support(report, points, split, centers, info, confirmation, tracks):
    lenses = lens_centers(report)
    counts = np.zeros(len(centers), dtype=int)
    xyz = []
    crossing = 0
    for point in _validated(report, points):
        obs = point["obs"]  # Validated in strictly increasing position order.
        if obs[0]["i"] < split <= obs[-1]["i"]:
            crossing += 1
            # At least two independent measurements on *each* visit. The
            # strict benchmark requires <= .15 deg and >= 2 deg parallax.
            if (obs[1]["i"] < split <= obs[-2]["i"]
                    and all(o.get("feature", _UNKNOWN) != _UNKNOWN for o in obs)
                    and strict_track(point, lenses, len(obs))):
                xyz.append(point["xyz"])
                if tracks is not None:
                    tracks.append([o["i"] for o in obs])
                for o in obs:
                    counts[o["i"]] += 1

    sides = slice(None, split), slice(split, None)
    supported = [counts[s] >= 5 for s in sides]
    info.update(crossing=crossing, strict_crossing=len(xyz), support=counts.tolist(),
                supported_views=[int(mask.sum()) for mask in supported])
    # A confirmation must independently recover the same minimum of 20
    # strict 2+2 tracks. Only the larger primary solve enters the graph.
    require(len(xyz) >= 20 and min(info["supported_views"]) >= (2 if confirmation else 3),
            "Insufficient independent cross-visit tracks")
    for side, mask in zip(sides, supported):
        require(_span(centers[side][mask]) >= .2*_span(centers[side]),
                "Cross-visit tracks cover too little motion")
    xyz = np.asarray(xyz)
    info["bearing_spread"] = [_spread(xyz, centers[s]) for s in sides]
    require(min(info["bearing_spread"]) >= .10, "Concentrated cross-visit bearings")


def containing_section(slots, sections):
    # Dense visits fit within the overlap width. Prefer a section interior
    # over a boundary if two sections contain the entire visit.
    lo, hi = min(slots), max(slots)
    choices = [(min(lo-start, start+len(rows)-1-hi), i)
               for i, (start, rows) in enumerate(sections) if start <= lo and hi < start+len(rows)]
    require(choices, "Loop visit not contained in a section")
    return max(choices)[1]


def _fit(views, slots, sections, base_poses):
    start, rows = sections[containing_section(slots, sections)]
    check_overlap(views, [rows[k-start] for k in slots])
    base = [dict(v, r=base_poses[k]["r"], t=base_poses[k]["t"]) for k, v in zip(slots, views, strict=True)]
    return _Edge.make(0, 1, _cameras(base), _cameras(views)).fit()


def _cycle(views, split, indices, sections, base_poses, centers, info):
    # Each similarity takes the *same* independent solve into the no-loop
    # world. Compare their predictions at actual cameras, never assume that
    # two different exposures should coincide or share a heading.
    a, b = [_fit(views[s], indices[s], sections, base_poses)
            for s in (slice(None, split), slice(split, None))]
    lo, hi = min(indices), max(indices)
    # Bound the pairwise span computation, even on a multi-hour walk.
    route = [base_poses[k] for k in np.linspace(lo, hi, min(256, hi-lo+1), dtype=int)]
    r = np.array([p["r"] for p in route]).reshape(-1, 3, 3)
    x = -np.einsum("nji,nj->ni", r, [p["t"] for p in route])
    shift = np.linalg.norm(a.apply(centers)-b.apply(centers), axis=1).max() / _span(x)
    angle = np.rad2deg(Rotation.from_matrix(a.q @ b.q.T).magnitude())
    ratio = max(a.scale/b.scale, b.scale/a.scale)
    require(np.isfinite([shift, angle, ratio]).all(), "Invalid loop cycle")
    info.update(cycle_shift_over_span=float(shift), cycle_angle_deg=float(angle), scale_ratio=float(ratio))
    require(shift <= .10 and angle <= 10 and ratio <= 1.35, "Loop contradicts the no-loop trajectory")
    # Both independent solves express a correction from visit B to A in
    # the uncorrected route gauge. The loop solve itself has arbitrary scale.
    info.update(correction=a.compose(b.inverse()).record())


def verify_loop(report_path, split, indices, sections, base_poses, *, confirmation=False, tracks=None):
    """Check a native solve in local slot order. All poses are world-to-rig."""
    info = dict(accepted=False)
    try:
        with regular(report_path) as file:
            report = _header(file)
            views = report["views"]
            n = len(views)
            size_ok = 2 <= split <= 4 and n == 2*split if confirmation else 4 <= split <= n-4 and n <= 256
            require(size_ok and len(indices) == len(set(indices)) == n
                    and min(indices) >= 0 and max(indices) < len(base_poses),
                    "Invalid loop exposures")
            require(report["registered"] == n and not report["suspect_scale"] and not report.get("raw_tracks"),
                    "Incomplete or unreliable loop solve")
            centers, _ = _cameras(views)
            _support(report, _points(file), split, centers, info, confirmation, tracks)
        _cycle(views, split, indices, sections, base_poses, centers, info)
        info.update(accepted=True, reason="Verified cross-visit geometry")
    except OSError as exc:
        info.update(reason=f"Unreadable loop report ({exc.strerror})")
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, np.linalg.LinAlgError) as exc:
        info.update(reason=str(exc))
    return info


def confirmation_groups(slots, support, size=2):
    """Divide the best supported cameras per visit across independent fits."""
    split = len(slots)//2
    top = []
    for start in (0, split):
        order = sorted(range(start, start+split), key=lambda i: -support[i])
        require(support[order[3]] >= 5, "Insufficient supported cameras for independent fits")
        top.extend(sorted(slots[k] for k in order[:2*size]))
    return top[::2], top[1::2]


def balanced_groups(slots, tracks):
    """Find two disjoint groups each predicted to see 20 strict 2+2 tracks.

    Used only for the eight-camera arms. Adjacent images often see a patch
    that alternating images miss. Selection uses visibility alone. Each
    group still has to reconstruct and verify its own geometry from scratch.
    """
    require(len(slots) == 16, "Expected two eight-position visits")
    masks = np.zeros((len(tracks), 16), np.float32)
    for i, indices in enumerate(tracks):
        masks[i, indices] = 1.
    # In lexicographic order the complement of partition i is partition -1-i.
    parts = np.asarray(list(combinations(range(8), 4)))
    def votes(offset):
        return (masks[:, parts+offset].sum(axis=2) >= 2).astype(np.float32)
    scores = votes(0).T @ votes(8)
    other = scores[::-1, ::-1]
    worst = np.minimum(scores, other)
    if worst.max() < 20:
        return None
    best = np.where(worst == worst.max(), scores+other, -1)
    i, j = np.unravel_index(best.argmax(), best.shape)
    def group(a, b):
        return [slots[k] for k in np.r_[parts[a], 8+parts[b]]]
    return group(i, j), group(-1-i, -1-j)


def corroborate(trial, base_poses):
    """Require two independent estimates of the same B-to-A correction.

    Center agreement is relative to the local motion, not total walk length.
    Exact aliases covering both visits may still pass.
    """
    first, second = trial["confirmations"]
    require(set(first["slots"]).isdisjoint(second["slots"]), "Loop tests reused exposures")
    transforms = []
    for fit in (first, second, trial):
        require(fit["geometry"]["accepted"], "Unverified loop solve")
        record = fit["geometry"]["correction"]
        transforms.append(_Similarity(np.reshape(record["r"], (3, 3)), np.array(record["t"]), record["scale"]))
    slots = [k for t in (first, second) for k in t["slots"][len(t["slots"])//2:]]
    centers = [-np.reshape(base_poses[k]["r"], (3, 3)).T @ base_poses[k]["t"] for k in slots]
    error = angle = 0.
    ratio = 1.
    for i, a in enumerate(transforms):
        x = a.apply(np.array(centers))
        for b in transforms[i+1:]:
            y = b.apply(np.array(centers))
            error = max(error, np.linalg.norm(x-y, axis=1).max() / min(_span(x), _span(y)))
            angle = max(angle, np.rad2deg(Rotation.from_matrix(a.q @ b.q.T).magnitude()))
            ratio = max(ratio, a.scale/b.scale, b.scale/a.scale)
    require(error <= .10 and angle <= 1.5 and ratio <= 1.1, "Independent loop corrections disagree")
    return dict(shift_over_visit_span=float(error), angle_deg=float(angle), scale_ratio=float(ratio))
