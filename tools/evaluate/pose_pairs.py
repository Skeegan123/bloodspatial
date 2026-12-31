"""Evaluate rig poses against fixed, independently matched lens bearings.

The NPZ contains images[frame, sensor] in manifest order, pairs[n, 2] indexing
images.ravel(), offsets[n+1] delimiting each pair's rows and left/right[m, 3]
unit bearings in the respective sensor coordinates. Match *before* comparing
runs. Use --exclude-run on both sides of a comparison if their mapping pairs
differ. Report degrees at gaps of 7–12 and 24+ rig frames, splitting the latter
at 128 intervals (half the largest supported sequence) to expose changes in
the longest revisits. These measure consistency on additional pairs only.
"""
import argparse
import json
from pathlib import Path

import numpy as np


def read_run(path, images):
    # The compact rig report puts the often very large point array last.
    # Read just the pose and pair metadata, falling back to ordinary JSON
    # for reordered or pretty-printed reports.
    with path.open('rb') as f:
        prefix = f.read(4 * 1024 * 1024).partition(b',"points":[')[0]
        if b',"pairs":[' in prefix and len(prefix) < f.tell():
            run = json.loads(prefix + b'}')
        else:
            f.seek(0)
            run = json.load(f)
            run.pop('points', None)
    if run['model'] != 'rig' or len(run['sensors']) != images.shape[1]:
        raise ValueError('Expected a rig with one image per sensor')
    if not np.array_equal(images, [v['images'] for v in run['views']]):
        raise ValueError('The report and bearing archive use different images or lens order')
    return run


def sensor_poses(run):
    """Return world-to-sensor rotations and sensor centers in world units."""
    rotations, centers = [], []
    for view in run['views']:
        for sensor in run['sensors']:
            if not view['registered']:
                rotations.append(None)
                centers.append(None)
                continue
            r = np.reshape(sensor['r'], (3, 3))
            rotation = r @ np.reshape(view['r'], (3, 3))
            center = -rotation.T @ (r @ view['t'] + sensor['t'])
            if not np.isfinite(center).all() or not np.isfinite(rotation).all():
                raise ValueError('Nonfinite registered pose')
            rotations.append(rotation)
            centers.append(center)
    return rotations, centers


def pair_error(x, y, baseline):
    """Median first-order angular Sampson error, in degrees, on world rays."""
    t = baseline / np.linalg.norm(baseline)
    u, v = np.cross(t, x), np.cross(t, y)
    residual = (u * y).sum(axis=1)
    # Project each derivative into the tangent plane of its measured ray.
    norm2 = (u*u + v*v).sum(axis=1) - 2*residual**2
    errors = np.abs(residual) / np.sqrt(np.maximum(1e-14, norm2))
    return float(np.degrees(np.median(errors)))


def check_bearings(images, pairs, offsets, left, right):
    if (images.ndim != 2 or pairs.shape != (len(pairs), 2) or pairs.dtype.kind not in 'iu' or
            np.any(pairs < 0) or np.any(pairs >= images.size)):
        raise ValueError('Expected pairs of valid image indices')
    if len(np.unique(np.sort(pairs, axis=1), axis=0)) != len(pairs):
        raise ValueError('Duplicate bearing pairs')
    if (offsets.shape != (len(pairs)+1,) or offsets.dtype.kind not in 'iu' or
            offsets[0] != 0 or offsets[-1] != len(left) or np.any(offsets[1:] <= offsets[:-1])):
        raise ValueError('Invalid bearing offsets')
    for rays in (left, right):
        if (rays.shape != (len(left), 3) or
                not np.allclose(np.linalg.norm(rays, axis=1), 1, atol=1e-6, rtol=0)):
            raise ValueError('Expected matched unit bearings')


def score(run, data, exclusions=()):
    images, pairs, offsets = data['images'], data['pairs'], data['offsets']
    left, right = data['left'], data['right']
    check_bearings(images, pairs, offsets, left, right)
    # The mapper reports frame pairs, so conservatively exclude every lens
    # combination for a frame pair that was offered to any compared solver.
    used = {tuple(sorted((p['a'], p['b']))) for r in (run, *exclusions) for p in r['pairs']}
    rotations, centers = sensor_poses(run)
    count = images.shape[1]
    registered = sum(v['registered'] for v in run['views'])
    result = dict(frames=len(run['views']), registered=registered,
                  dropped=len(run['views']) - registered, suspect_scale=run.get('suspect_scale'))
    gaps = np.abs(pairs[:, 1].astype(int)//count - pairs[:, 0].astype(int)//count)
    for key, mask in [('short', (7 <= gaps) & (gaps <= 12)), ('long', gaps >= 24),
                      ('gap_24_127', (24 <= gaps) & (gaps < 128)), ('gap_128_plus', gaps >= 128)]:
        values = []
        excluded = missing = degenerate = matches = 0
        for i in np.flatnonzero(mask):
            a, b = pairs[i]
            if tuple(sorted((a//count, b//count))) in used:
                excluded += 1
                continue
            if centers[a] is None or centers[b] is None:
                missing += 1
                continue
            baseline = centers[b] - centers[a]
            if np.linalg.norm(baseline) < 1e-10:
                degenerate += 1
                continue
            rows = slice(offsets[i], offsets[i+1])
            values.append(pair_error(left[rows] @ rotations[a], right[rows] @ rotations[b], baseline))
            matches += rows.stop - rows.start
        median, p90 = np.percentile(values, [50, 90]).tolist() if values else (None, None)
        result[key] = dict(available=int(mask.sum()), excluded=excluded, missing=missing,
                           degenerate=degenerate, evaluated=len(values), matches=int(matches),
                           median_deg=median, p90_deg=p90)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--exclude-run', type=Path, action='append', default=[],
                        help='Also exclude all frame pairs offered to this run (repeatable)')
    args = parser.parse_args()
    try:
        with np.load(args.archive, allow_pickle=False) as data:
            images = data['images']
            run = read_run(args.run, images)
            exclusions = [read_run(path, images) for path in args.exclude_run]
            print(json.dumps(score(run, data, exclusions), indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
