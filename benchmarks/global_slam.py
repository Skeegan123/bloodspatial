"""Offline experiment on prepared X5 images and a tracked route, before mapping.

No fitted map is read. Camera rotations map world to rig. Lens extrinsics
are in metres. All image coordinates use half-integer pixel centers.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import time

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation
from scipy.sparse import coo_matrix, kron, vstack

if __package__:
    from .geometry import rig_poses
    from .lenses import bearings, distort
    from .source_clock import read_clocks, seal
else:
    from geometry import rig_poses
    from lenses import bearings, distort
    from source_clock import read_clocks, seal


def unit(x):
    return x / np.maximum(1e-12, np.linalg.norm(x, axis=-1, keepdims=True))


def features(filename, camera, resolution, count):
    import cv2

    image = cv2.imread(str(filename), cv2.IMREAD_GRAYSCALE)
    if image is None or image.shape != resolution:
        raise ValueError(f"Invalid image {filename}")
    h, w = resolution
    scale = min(1., 640 / w)
    image = cv2.resize(image, (round(w*scale), round(h*scale)), interpolation=cv2.INTER_AREA)
    keys, desc = cv2.SIFT_create(nfeatures=count).detectAndCompute(image, None)
    if not keys:
        return np.empty((0, 3)), np.empty((0, 128), np.float32)
    uv = (np.array([k.pt for k in keys]) + .5) * [w/image.shape[1], h/image.shape[0]]
    # Exclude the edge of the calibrated field even when the PNG includes black borders.
    theta = np.deg2rad(camera['max_angle_deg'])
    rad = np.sin(theta) / (np.cos(theta) + camera['xi'])
    phi = np.linspace(0, 2*np.pi, 360)
    x, y = distort(rad*np.cos(phi), rad*np.sin(phi), camera['d'])
    inside = np.linalg.norm((uv-[camera['cx'], camera['cy']]) /
                            [camera['fx'], camera['fy']], axis=1) < np.min(np.hypot(x, y))
    directions = bearings(camera, uv[inside]) if inside.any() else np.empty((0, 3))
    return directions @ np.reshape(camera['r'], (3, 3)), unit(np.sqrt(desc[inside]))


def extract(prepared, rig, jobs, count):
    import cv2

    cv2.setNumThreads(1)
    paths = [(prepared/'frames'/name, lens) for row in rig['frames']
             for name, lens in zip(row['images'], rig['sensors'], strict=True)]

    def detect(item):
        return features(*item, (rig['height'], rig['width']), count)
    with ThreadPoolExecutor(jobs) as pool:
        rows = list(pool.map(detect, paths))
    return rows


def ranking(descriptors, samples):
    """Residual signature per lens. Search both lens orders without a pose prior."""
    rng = np.random.default_rng(0)
    bank = np.vstack([descriptors[i][::12] for i in samples])
    if len(bank) == 0:
        return np.zeros((len(samples), 1))
    words = bank[rng.choice(len(bank), min(48, len(bank)), replace=False)]
    result = []
    for i in samples:
        d = descriptors[i]
        label = (d @ words.T).argmax(1)
        residual = np.zeros_like(words)
        np.add.at(residual, label, d-words[label])
        result.append(unit(residual).ravel())
    return unit(np.array(result)-np.mean(result, axis=0))


def correspondences(a, b, ratio=.8):
    if min(len(a), len(b)) < 2:
        return np.empty(0, int), np.empty(0, int)
    similarity = a @ b.T
    reverse = similarity.argmax(0)
    first = similarity.argmax(1)
    row = np.arange(len(a))
    best = similarity[row, first]
    similarity[row, first] = -1
    good = (reverse[first] == row) & (1-best < ratio**2*(1-similarity.max(1)))
    return row[good], first[good]


def triangulate(c, d, u, v):
    """Intersect two sets of world rays. Reject poorly conditioned depths."""
    b = d-c
    z = (u*v).sum(1)
    det = np.maximum(1-z*z, 1e-12)
    a = (u@b-z*(v@b))/det
    t = (z*(u@b)-v@b)/det
    p, q = c+a[:, None]*u, d+t[:, None]*v
    gap = np.linalg.norm(p-q, axis=1)
    ok = (a > 0) & (t > 0) & (det > np.sin(np.deg2rad(3))**2) & (gap < .012*np.minimum(a, t))
    return (p+q)/2, np.where(ok, det, 0.)


def observations(rig, rows, R, C, spans, args):
    """Estimate local depths and rank global lens pairs by appearance and detour."""
    rays, descriptors = zip(*rows)
    desc = list(descriptors)
    lens = np.array([-np.reshape(s['r'], (3, 3)).T @ s['t'] for s in rig['sensors']])
    origins = (C[:, None]+lens@R).reshape(-1, 3)
    valid = [i for i, span in enumerate(spans)
             if span >= 0 and int(rig["frames"][i]["name"][6:]) not in args.exclude and
             (not args.hold_every or (i+1) % args.hold_every)]

    def local(i):
        direction = rays[i] @ R[i//2]
        depth = np.zeros(len(direction))
        cloud = np.zeros_like(direction)
        for step in (-1, 1):
            j = i+2*step
            if j < 0 or j >= len(desc) or spans[i//2] != spans[j//2]:
                continue
            a, b = correspondences(desc[i], desc[j])
            xyz, quality = triangulate(origins[i], origins[j], direction[a], rays[j][b]@R[j//2])
            better = quality > depth[a]
            cloud[a[better]] = xyz[better]
            depth[a[better]] = quality[better]
        return cloud, depth > 0

    # Neighbors are drawn from the fit set only. Test views never supply rays.
    for i in set(range(len(spans)))-set(valid):
        desc[2*i] = desc[2*i+1] = np.empty((0, 128), np.float32)
    samples = np.array([2*i+k for i in valid[::args.stride] for k in (0, 1)], int)
    if not len(samples):
        return [], 0
    signatures = ranking(desc, samples)
    pairs = set()
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(C, axis=0), axis=1))]
    for index, i in enumerate(samples):
        score = signatures @ signatures[index]
        # The budget limits image comparisons per lens, regardless of walk length.
        # Exclude only overlapping depth neighborhoods. Keep the top appearance
        # match, then favor detours so straight-ahead views do not dominate.
        j = samples//2
        other = spans[j] != spans[i//2]
        order = np.flatnonzero((np.abs(j-i//2) > 2) | other)
        if not len(order):
            continue
        nearest = order[np.argmax(score[order])]
        walked = np.abs(arc[j]-arc[i//2])
        chord = np.linalg.norm(C[j]-C[i//2], axis=1)
        detour = np.where(other, 1., 1.-np.minimum(chord/np.maximum(walked, 1e-9), 1.))
        priority = score*(.3+.7*detour)
        priority[nearest] = np.inf
        for j in samples[order[np.argsort(-priority[order])[:args.partners]]]:
            pairs.add((int(min(i, j)), int(max(i, j))))
    with ThreadPoolExecutor(args.jobs) as pool:
        cloud = dict(zip(samples, pool.map(local, samples)))

        def pair(ij):
            i, j = ij
            a, b = correspondences(desc[i], desc[j], .77)
            p, q = cloud[i], cloud[j]
            keep = p[1][a] & q[1][b]
            if keep.sum() < 8:
                return None
            return i//2, j//2, p[0][a[keep]], q[0][b[keep]]
        links = [x for x in pool.map(pair, sorted(pairs)) if x is not None]
    return links, len(pairs)


def similarity(x, y):
    """Map row vectors x to y as s*x@q + t. Disallow reflection and line fits."""
    a = x-x.mean(0)
    b = y-y.mean(0)
    u, singular, v = np.linalg.svd(a.T@b)
    if singular[1] <= max(1e-10, singular[0]*1e-4):
        return None
    u[:, -1] *= np.sign(np.linalg.det(u@v))
    q = u@v
    s = ((a@q)*b).sum()/(a*a).sum()
    if .5 < s < 2:
        return s, q, y.mean(0)-s*x.mean(0)@q


def transform(x, fit):
    s, q, t = fit
    return s*x@q+t


def consensus(x, y, tol, rng):
    best = np.zeros(len(x), bool)
    for _ in range(48):
        ids = rng.choice(len(x), 3, replace=False)
        f = similarity(x[ids], y[ids])
        if f is None:
            continue
        ok = np.linalg.norm(transform(x, f)-y, axis=1) < tol
        if ok.sum() > best.sum():
            best = ok
    if best.sum() < max(6, .45*len(x)):
        return None
    f = similarity(x[best], y[best])
    if f is None:
        return None
    return f, best


def verify(links, centers):
    rng = np.random.default_rng(9)
    for i, j, a, b in links:
        # Triangulation uncertainty increases with distance to a feature.
        distance = np.minimum(np.linalg.norm(a-centers[i], axis=1),
                              np.linalg.norm(b-centers[j], axis=1))
        tol = np.clip(.055*distance, .06, .45)
        result = consensus(b, a, tol, rng)
        if result is not None:
            f, keep = result
            yield i, j, a[keep], b[keep], tol[keep], f


def supports_bridge(edge, fit):
    # The fitted transform maps the second span into the first span's units.
    _, _, a, b, tol, _ = edge
    return np.median(np.linalg.norm(transform(b, fit)-a, axis=1)/tol) < 1.5


def bridge(edges):
    """Estimate a new origin, requiring agreement across disjoint camera pairs."""
    def support(f):
        return [k for k, edge in enumerate(edges) if supports_bridge(edge, f)]

    def distributed(ids):
        return all(len({edges[k][d] for k in ids}) >= 3 for d in (0, 1))

    if not distributed(range(len(edges))):
        return None
    best = max((support(e[-1]) for e in edges), key=len)
    if not distributed(best) or 2*len(best) <= len(edges):
        return None
    # Leave an entire pair of cameras out, including any reused endpoint.
    for k in best:
        i, j = edges[k][:2]
        train = [n for n in best if edges[n][0] != i and edges[n][1] != j]
        if len(train) < 2:
            continue
        f = similarity(*(np.vstack([edges[n][d] for n in train]) for d in (3, 2)))
        retained = support(f) if f is not None else []
        if k in retained and distributed(retained):
            return i, j, f
    return None


def align_spans(edges, spans):
    """Build a forest. Never assign an origin across an unsupported break."""
    pairs = {}
    for e in edges:
        i, j = e[:2]
        if spans[i] != spans[j]:
            pairs.setdefault((spans[i], spans[j]), []).append(e)
    for pool in sorted(pairs.values(), key=len, reverse=True):
        connection = bridge(pool)
        if connection is not None:
            yield connection


def register(edges, spans, R, C):
    groups = spans.copy()
    identity = (1., np.eye(3), np.zeros(3))
    offsets = {s: identity for s in np.unique(spans)}

    def compose(f, g):
        s, q, t = f
        k, u, b = g
        return s*k, q@u, k*t@u+b

    def inverse(f):
        s, q, t = f
        return 1/s, q.T, -t@q.T/s

    accepted, relative = [], {}
    for i, j, fit in align_spans(edges, spans):
        if groups[i] == groups[j]:
            continue
        # Retain the exact local fit tested on the held-out pair. A later
        # component merge can change both scale and origin of these spans.
        relative[spans[i], spans[j]] = fit
        # Bring the fit into the current component coordinates, keeping the
        # earliest component fixed even for an indirect connection.
        transfer = compose(compose(inverse(offsets[spans[j]]), fit), offsets[spans[i]])
        if groups[i] > groups[j]:
            i, j, transfer = j, i, inverse(transfer)
        take = groups == groups[j]
        for s in np.unique(spans[take]):
            offsets[s] = compose(offsets[s], transfer)
        groups[take] = groups[i]
        accepted.append([int(i), int(j), float(transfer[0])])
    poses, centers = R.copy(), C.copy()
    for s, f in offsets.items():
        rows = spans == s
        poses[rows] = R[rows] @ f[1]
        centers[rows] = transform(C[rows], f)
    links = []
    for edge in edges:
        i, j, a, b, tol, _ = edge
        if groups[i] != groups[j]:
            continue
        left, right = offsets[spans[i]], offsets[spans[j]]
        if spans[i] != spans[j]:
            key = spans[i], spans[j]
            if key not in relative:
                relative[key] = compose(right, inverse(left))
            if not supports_bridge(edge, relative[key]):
                continue
        links.append((i, j, transform(a, left), transform(b, right), tol*left[0]))
    return groups, poses, centers, links, accepted


def optimize(rotations, centers, spans, groups, links, spacing):
    """Piecewise similarity corrections. Anchor one pose per connected component.

    Neighbors pay for disagreement at a common midpoint, relative turns and
    changes in log scale. No smoothness term is allowed across tracking loss.
    """
    if not links:
        return rotations.copy(), centers.copy()
    n = len(centers)
    lo = np.zeros(n, int)
    hi = lo.copy()
    weights = np.zeros(n)
    knots, neighbors = [], []
    for span in np.unique(spans[spans >= 0]):
        ids = np.flatnonzero(spans == span)
        intervals = int(np.ceil((len(ids)-1)/spacing))
        k = len(knots)
        knots.extend(ids[np.rint(np.linspace(0, len(ids)-1, intervals+1)).astype(int)])
        neighbors.extend(range(k, k+intervals))
        t = np.linspace(0, intervals, len(ids))
        lo[ids] = k + np.floor(t).astype(int)
        hi[ids] = k + np.ceil(t).astype(int)
        weights[ids] = t-np.floor(t)
    knot_centers = centers[knots]
    fixed = np.unique(groups[knots], return_index=True)[1]
    active = np.setdiff1d(np.arange(len(knots)), fixed)
    if not len(active):
        return rotations.copy(), centers.copy()
    a = np.array(neighbors, int)
    b = a+1
    mid = (knot_centers[a]+knot_centers[b])/2

    def stack(f):
        return np.concatenate([np.broadcast_to(f(e), (len(e[2]),)) for e in links])

    i, j = stack(lambda e: e[0]), stack(lambda e: e[1])
    x, y = (np.vstack([e[d] for e in links]) for d in (2, 3))
    width = stack(lambda e: e[4]*np.sqrt(len(e[2])/10))[:, None]

    # Most depth uncertainty is along the viewing ray. Whiten the tie using
    # both local rays, so depth noise cannot dominate the angular evidence.
    u, v = unit(x-centers[i]), unit(y-centers[j])
    cov = (.12*np.eye(3) + u[:, :, None]*u[:, None, :] + v[:, :, None]*v[:, None, :])
    whiten = np.linalg.inv(np.linalg.cholesky(cov))

    def unpack(params):
        z = np.zeros((len(knots), 7))
        z[active] = params.reshape(-1, 7)
        return z, Rotation.from_rotvec(z[:, 3:6]).as_matrix()*np.exp(z[:, 6, None, None])

    def warp(p, k, z, matrices):
        d = p-knot_centers[k]
        return knot_centers[k]+z[k, :3]+np.einsum('nij,nj->ni', matrices[k], d)

    def blend(p, k, z, matrices):
        w = weights[k, None]
        return (1-w)*warp(p, lo[k], z, matrices)+w*warp(p, hi[k], z, matrices)

    def residual(params):
        z, matrices = unpack(params)
        dx = (blend(x, i, z, matrices)-blend(y, j, z, matrices))/width
        dx = np.einsum("nij,nj->ni", whiten, dx)
        # Smooth robust loss for distant landmarks only.
        obs = dx/np.sqrt(1+np.linalg.norm(dx, axis=1, keepdims=True)/3)
        gap = warp(mid, a, z, matrices)-warp(mid, b, z, matrices)
        return np.concatenate([obs.ravel(), gap.ravel()/.012,
                               ((z[a, 3:]-z[b, 3:])/[.002, .002, .002, .006]).ravel(),
                               z[:, 6]/.012])

    # Each point sees at most four knots. Group finite differences on disjoint rows.
    def pattern(columns, size):
        matrix = coo_matrix((np.ones(columns.size), (np.repeat(np.arange(len(columns)),
                            columns.shape[1]), columns.ravel())), shape=(len(columns), len(knots)))
        return kron(matrix.tocsr()[:, active], np.ones((size, 7)))
    pair = np.c_[a, b]
    mask = vstack([pattern(np.c_[lo[i], hi[i], lo[j], hi[j]], 3), pattern(pair, 3),
                   pattern(pair, 4), pattern(np.arange(len(knots))[:, None], 1)])
    result = least_squares(residual, np.zeros(len(active)*7), jac_sparsity=mask,
                           x_scale='jac', ftol=1e-5, max_nfev=35)
    if not result.success or not np.isfinite(result.x).all():
        raise RuntimeError("Joint adjustment failed, no route written")
    z, matrices = unpack(result.x)
    ids = np.flatnonzero(spans >= 0)
    moved = centers.copy()
    moved[ids] = blend(centers[ids], ids, z, matrices)
    rot = rotations.copy()
    w = weights[ids, None]
    delta = (1-w)*z[lo[ids], 3:6]+w*z[hi[ids], 3:6]
    rot[ids] = rotations[ids] @ Rotation.from_rotvec(-delta).as_matrix()
    return rot, moved


def tracking(track, rig):
    ids = [int(v['name'].removeprefix('frame-')) for v in rig['frames']]
    if not ids or ids != sorted(set(ids)) or len(rig['sensors']) != 2:
        raise ValueError("Expected distinct ordered frame IDs and two cameras")
    if rig['layout'] != 'separate' or any(s['model'] != 'mei' for s in rig['sensors']):
        raise ValueError("Expected two separate Mei fisheyes")
    if ids != track['selected']:
        raise ValueError("Prepared frames must exactly match the tracking selection")
    inputs = {v['frame']: v for v in track['views']}
    if len(inputs) != len(track['views']) or not set(ids).issubset(inputs):
        raise ValueError("Repeated or missing tracking exposure ID")
    measured = {m['anchor'] for m in track['submaps']
                if m['scale_source'] == 'visual-inertial' and m['calibration_units_per_unit'] == 1.}
    local = {}
    for m in track['submaps']:
        if m['scale_source'] != 'span-local':
            continue
        for interval in m['metric_spans']:
            if len(interval['poses']) != interval['last']-interval['first']+1:
                raise ValueError("Incomplete metric interval")
            for n, pose in enumerate(interval['poses'], interval['first']):
                if n in local or inputs[n]['submap'] != m['anchor']:
                    raise ValueError("Ambiguous local origin")
                local[n] = interval['first'], pose
    rows = []
    for k in ids:
        v = inputs[k]
        if v.get('submap') in measured and v.get('span') is not None:
            rows.append((v['span'], v))
        else:
            rows.append(local.get(k, (-1, dict(r=np.eye(3).ravel(), t=np.zeros(3)))))
    R, C = rig_poses([v for _, v in rows])
    return ids, np.array([s for s, _ in rows]), R, C


def input_id(rig, track):
    """Bind exports to calibration, selection and the exact prior being adjusted."""
    digest = hashlib.sha256()
    for record in (rig, track):
        digest.update(json.dumps(record, sort_keys=True, allow_nan=False).encode())
    return digest.hexdigest()


def source_times(sidecar, rig, track):
    source = track.get('source')
    clocks = read_clocks(sidecar, source)
    views = {v['frame']: v for v in track['views']}
    times = []
    for k, frame in zip(track['selected'], rig['frames'], strict=True):
        pair = clocks.get(frame['name'])
        lenses = views[k].get('lenses', [])
        if not isinstance(pair, list) or len(pair) != 2 or not isinstance(lenses, list) or len(lenses) != 2:
            raise ValueError("Expected two source clocks per exposure")
        for sensor, (sample, clock) in enumerate(zip(lenses, pair)):
            if not isinstance(clock, list) or len(clock) != 3:
                raise ValueError("Invalid source clock")
            stream, pts, base = clock
            if (type(stream) is not int or stream < 0 or type(pts) is not int
                    or not isinstance(base, list) or len(base) != 2
                    or any(type(v) is not int or v <= 0 for v in base)):
                raise ValueError("Invalid source clock")
            expected = dict(id=seal(["insv/v1", source, k, stream, sensor]), source=source, frame=k,
                            image=frame['images'][sensor], sensor=sensor, stream=stream, pts=pts, time_base=base)
            if sample != expected:
                raise ValueError("Prepared exposure or clock differs from tracking")
            time_s = pts*Fraction(*base)
            if sensor == 0:
                if times and time_s <= times[-1]:
                    raise ValueError("Expected increasing source times")
                times.append(time_s)
            elif time_s != times[-1]:
                raise ValueError("Unsynchronized lens clocks")
    return times


def run(args):
    if args.output.exists():
        raise FileExistsError(args.output)
    start = time.perf_counter()
    rig = json.loads((args.prepared/'rig.json').read_text())
    track = json.loads(args.keyframes.read_text())
    ids, spans, R, C = tracking(track, rig)
    if args.min_interval_s:
        times = source_times(args.prepared/'source-frames.json', rig, track)
    rows = extract(args.prepared, rig, args.jobs, args.features_per_lens)
    acquired = time.perf_counter()
    links, count = observations(rig, rows, R, C, spans, args)
    edges = list(verify(links, C))
    verified = len(edges)
    if args.min_interval_s:
        # Diagnostic control only. Do not refill rejected matches or change
        # which features participate in the original retrieval.
        edges = [e for e in edges if float(times[e[1]]-times[e[0]]) >= args.min_interval_s]
    groups, r, c, ties, bridges = register(edges, spans, R, C)
    matched = time.perf_counter()
    rot, xyz = optimize(r, c, spans, groups, ties, args.spacing)
    result = dict(hold_every=args.hold_every, excluded=args.exclude,
                  spacing=args.spacing, partners=args.partners, stride=args.stride,
                  features_per_lens=args.features_per_lens, pair_tests=count, proposed=len(links),
                  min_interval_s=args.min_interval_s, filtered=verified-len(edges), verified=verified,
                  used_pairs=[[ids[i], ids[j], len(x)] for i, j, x, _, _ in ties],
                  bridges=[[ids[i], ids[j], s] for i, j, s in bridges],
                  extraction_s=acquired-start, match_s=matched-acquired,
                  adjust_s=time.perf_counter()-matched, unposed=int(sum(spans < 0)))
    print(json.dumps({k: v for k, v in result.items() if k != 'used_pairs'}))
    result['input_id'] = input_id(rig, track)
    result['poses'] = [dict(frame=ids[k], origin=int(groups[k]), r=rot[k].ravel().tolist(),
                            t=(-rot[k]@xyz[k]).tolist()) for k in np.flatnonzero(spans >= 0)]
    with args.output.open('x') as stream:
        json.dump(result, stream, allow_nan=False)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('prepared', 'keyframes', 'output'):
        p.add_argument(arg, type=Path)
    for opt, default in [('jobs', 6), ('features-per-lens', 650),
                         ('stride', 2), ('partners', 4), ('spacing', 24), ('hold-every', 0)]:
        p.add_argument('--'+opt, type=int, default=default)
    p.add_argument('--exclude', nargs='*', type=int, default=[], help='Source IDs to omit from matching')
    p.add_argument('--min-interval-s', type=float, default=0.,
                   help='Diagnostic only. Drop verified pairs closer in time than this interval')
    args = p.parse_args()
    if not np.isfinite(args.min_interval_s) or args.min_interval_s < 0:
        p.error('Expected a finite, nonnegative interval')
    if min(args.jobs, args.features_per_lens, args.stride, args.partners, args.spacing) <= 0:
        p.error('Budgets and spacing must be positive')
    if args.hold_every < 0 or args.hold_every == 1:
        p.error('Hold out every Nth selected image, N >= 2 or 0 for none')
    run(args)
