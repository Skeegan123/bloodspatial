"""Check two reconstructions against the same raw image observations from a third walk."""
import numpy as np
from PIL import Image
from scipy.sparse import csr_matrix
from scipy.spatial.transform import Rotation

from geometry import pair_error, sensor_poses
from lenses import bearings, mask_pixels
from match_compare import image_index, model_files, source_rate, unpack
from project_reader import Project, require


def external(path, common, masks=None):
    """Load per-lens poses or the reference pixel tracks, never the reference 3D coordinates."""
    cameras, result = {}, {}

    def visit(key, camera, pose, data):
        if key[0] not in common:
            return
        size, lens = cameras[camera]
        if masks is None:
            r = Rotation.from_quat(np.roll(pose[:4], -1)).as_matrix()
            result[key] = (r, -r.T @ pose[4:], lens, size)
            return
        rows = np.frombuffer(data, dtype=[("uv", "<f8", (2,)), ("id", "<u8")])
        uv = rows["uv"]/size
        central = (rows["id"] != np.iinfo(np.uint64).max) & (np.linalg.norm(uv-.5, axis=1) < .42)
        # Several nearby detections can share a point ID. Never choose
        # between them using the poses being scored.
        ids, indices, counts = np.unique(rows["id"][central], return_index=True, return_counts=True)
        coords = uv[central][indices[counts == 1]]
        with Image.open(masks[key]) as im:
            x, y = (coords*im.size).astype(int).T
            allowed = mask_pixels(im, x, y) >= 128
        result[key] = ids[counts == 1][allowed], coords[allowed]

    with model_files(path) as member:
        with member("sparse/0/cameras.bin") as f:
            require(unpack(f, "<Q")[0] == 2, "Expected two X5 camera records")
            for _ in range(2):
                cid, model, w, h = unpack(f, "<IiQQ")
                require(model == 10 and w == h and w > 0, "Expected square thin-prism fisheye images")
                cameras[cid] = (w, dict(model="THIN_PRISM_FISHEYE", params=unpack(f, "<12d")))
        with member("sparse/0/images.bin") as f:
            image_index(f, None, visit=visit)
    require(len(result) == 2*len(common), "Missing exposure in reference pixel comparison")
    return result


def _return_triples(keys, tracks, ids, counts, fps):
    """Pick one local pair and one distant test pixel per reference landmark, before scoring."""
    slots = np.repeat(np.arange(len(keys)), counts)
    # The later pair is evaluated in reverse chronological order.
    time = np.asarray([k[0] for k in keys], dtype=np.int64)[slots]
    # Lens mates at one instant are one position. Prefer the more central
    # reference pixel, breaking ties by the fixed (time, sensor) order.
    radius = np.linalg.norm(np.concatenate([tracks[k][1] for k in keys])-.5, axis=1)
    order = np.lexsort((radius, time, ids))
    new_id = np.diff(ids[order]) != 0
    pos = order[np.r_[True, new_id | (np.diff(time[order]) != 0)]]
    start = np.r_[0, np.flatnonzero(np.diff(ids[pos]))+1]
    end = np.r_[start[1:], len(pos)]-1
    use = end-start >= 2
    a, b = start[use], end[use]
    left = np.column_stack((pos[a], pos[a+1], pos[b]))
    right = np.column_stack((pos[b], pos[b-1], pos[a]))

    def span(rows):
        local, away = np.abs(np.diff(time[rows], axis=1)).T / float(fps)
        return np.where((local < 10) & (away >= 10), local, 0.)

    x, y = span(left), span(right)
    chosen = np.where((x >= y)[:, None], left, right)[np.maximum(x, y) > 0]
    gap = abs(time[chosen[:, 2]]-time[chosen[:, 1]]) / float(fps)
    return chosen, slots[chosen], gap


def _predict(rays, centers):
    """Intersect two measured rays by closest approach. The third ray only scores."""
    (u, v, w), (a, b, c) = (x.transpose(1, 0, 2) for x in (rays, centers))
    def dot(x, y):
        return np.einsum("ij,ij->i", x, y)

    k = dot(u, v)
    denom = 1.-k*k
    bu, bv = dot(b-a, u), dot(b-a, v)
    s = (bu-k*bv)/np.maximum(denom, 1e-12)
    t = (k*bu-bv)/np.maximum(denom, 1e-12)
    pred = .5*((a-c)+s[:, None]*u+(b-c)+t[:, None]*v)
    valid = (denom > 1e-12) & (s > 0) & (t > 0) & (dot(pred, pred) > 0)
    error = np.degrees(np.arctan2(np.linalg.norm(np.cross(pred, w), axis=1), dot(pred, w)))
    valid &= np.isfinite(error)
    return np.where(valid, error, 180.), valid


def _predictions(keys, tracks, ids, counts, fps, models, rays):
    rows, slots, gap = _return_triples(keys, tracks, ids, counts, fps)
    bands = (("10_to_60s", gap < 60), ("at_least_60s", gap >= 60))
    summary = {}
    for band, keep in bands:
        summary[band] = dict(landmarks=int(keep.sum()),
                             test_positions=len({keys[i][0] for i in slots[keep, 2]}))
    if not len(rows):
        return summary
    for name, model in models.items():
        origins = np.asarray([model[k][1] for k in keys])
        directions = np.concatenate([r for r in rays[name] if r is not None])
        errors, valid = _predict(directions[rows], origins[slots])
        for band, keep in bands:
            if keep.any():
                med, p90 = np.percentile(errors[keep], [50, 90]).tolist()
                summary[band][name] = dict(median_deg=med, p90_deg=p90,
                                           within_one_deg=int((errors[keep] <= 1.).sum()),
                                           failed=int((~valid[keep]).sum()))
    return summary


def score(models, tracks, fps):
    keys = sorted(tracks)
    ids = [tracks[k][0] for k in keys]
    counts = list(map(len, ids))
    _, cols = np.unique(np.concatenate(ids), return_inverse=True)
    require(len(cols), "No common unmasked reference observations")
    matrix = csr_matrix((np.ones(len(cols), np.int32), cols, np.r_[0, np.cumsum(counts)]))
    rays = {}
    for name, model in models.items():
        rays[name] = []
        for k in keys:
            r, _, lens, size = model[k]
            uv = tracks[k][1]
            rays[name].append(bearings(lens, uv*size) @ r if len(uv) else None)

    groups = {"under_10s": [], "10_to_60s": [], "at_least_60s": []}
    degenerate = 0
    for start in range(0, len(keys), 512):
        block = (matrix[start:start+512] @ matrix.T).tocoo()
        for i in np.flatnonzero((block.data >= 20) & (block.row+start < block.col)):
            a, b = block.row[i]+start, block.col[i]
            gap = (keys[b][0]-keys[a][0])/float(fps)
            if gap == 0:
                continue
            baselines = {k: m[keys[b]][1]-m[keys[a]][1] for k, m in models.items()}
            if any(np.linalg.norm(v) < 1e-10 for v in baselines.values()):
                degenerate += 1
                continue
            _, u, v = np.intersect1d(ids[a], ids[b], assume_unique=True, return_indices=True)
            errors = {k: pair_error(r[a][u], r[b][v], baselines[k]) for k, r in rays.items()}
            band = "under_10s" if gap < 10 else "10_to_60s" if gap < 60 else "at_least_60s"
            groups[band].append((keys[a], keys[b], len(u), errors))
    result = dict(observations=len(cols), degenerate_pairs=degenerate)
    for band, rows in groups.items():
        summary = dict(lens_pairs=len(rows), matches=sum(r[2] for r in rows),
                       distinct_positions=len({k[0] for r in rows for k in r[:2]}))
        if rows:
            for k in models:
                values = [r[3][k] for r in rows]
                median, p90 = np.percentile(values, [50, 90]).tolist()
                a, b, n, errors = rows[np.argmax(values)]
                summary[k] = dict(median_deg=median, p90_deg=p90,
                                  worst=dict(left=a, right=b, matches=n, degrees=errors[k]))
        result[band] = summary
    result["prediction"] = _predictions(keys, tracks, cols, counts, fps, models, rays)
    return result


def _project_views(w, common):
    h = w.archive(w.latest).header
    rev = w.revision(w.latest)
    spec, samples = w.spec(rev), w.capture(rev)["lenses"]
    require(spec["width"] == spec["height"], "Raw square lenses required")
    r, c = sensor_poses(h)
    poses, masks = {}, {}
    for j, (frame, pair) in enumerate(zip(spec["frames"], samples, strict=True)):
        t = pair[0]["frame"]
        if t in common:
            require(len(frame.get("masks", [])) == 2, "Reference checks require both project masks")
            for i, mask in enumerate(frame["masks"]):
                poses[t, i] = r[2*j+i], c[2*j+i], h["sensors"][i], spec["width"]
                masks[t, i] = w.masks/mask
    require(len(poses) == 2*len(common), "Missing shared Blood exposure")
    return poses, masks, source_rate(samples)


def compare(project, reference, other, common, *, baseline=None):
    """Score all models against one set of tracks after the caller checks shared_inputs."""
    with Project(project) as w:
        poses, masks, fps = _project_views(w, common)
        tracks = external(reference, common, masks)
    models = {"blood": poses}
    if baseline is not None:
        with Project(baseline) as w:
            old, previous, rate = _project_views(w, common)
            require(rate == fps and all(previous[k].name == masks[k].name for k in masks),
                    "Baseline masks or clock rate differ")
            models["baseline"] = old
    if other:
        models["spirula"] = external(other, common)
    return score(models, tracks, fps)
