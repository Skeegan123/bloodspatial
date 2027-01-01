"""Compare unfiltered held-out lens PNGs from a matched pair of adaptive fits."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from check_splat import digest


def unsupported_dots(color, photo, valid=None):
    """Count bright and dark islands without a nearby same-sign reference peak.

    The RGB render and grayscale or RGB reference are aligned in [0, 1].
    Also score opacity, edges and color on the full view.
    """
    if color.ndim != 3 or color.shape[-1] != 3 or photo.shape not in (color.shape, color.shape[:2]):
        raise ValueError('Expected an RGB view and a matching reference')
    if valid is None:
        valid = np.ones(color.shape[:2], bool)
    if valid.shape != color.shape[:2]:
        raise ValueError('Mask and view dimensions differ')
    # Leave room for a two-pixel ring, three pixels of registration
    # tolerance and a one-pixel margin around the peak.
    support = ndimage.minimum_filter(valid != 0, 13, mode='constant')
    # Exclude the complete 3x3 core so a peak centered between pixels
    # (a 2x2 plateau) does not suppress itself on the diagonal.
    y, x = np.mgrid[-2:3, -2:3]
    ring = np.isin(x*x + y*y, (4, 5))

    def peaks(y, threshold):
        return ((y == ndimage.maximum_filter(y, 3)) &
                (y - ndimage.maximum_filter(y, footprint=ring) > threshold))

    luma = np.array([.2126, .7152, .0722])
    image = np.rint(255 * (np.clip(color, 0, 1) @ luma)) / 255
    reference = np.clip(photo, 0, 1)
    source = np.rint(255 * (reference @ luma if photo.ndim == 3 else reference)) / 255
    centers = []
    for sign in (-1, 1):
        matches = ndimage.maximum_filter(peaks(sign * source, .017), 7)
        extra = peaks(sign * image, .042) & ~matches & support
        # A bright dot touching a dark one is still a separate peak.
        labels, count = ndimage.label(extra, np.ones((3, 3), bool))
        if count:
            centers.extend(ndimage.center_of_mass(extra, labels, np.arange(1, count + 1)))
    if not centers:
        return int(support.sum()), 0, 0
    coords = tuple(np.rint(centers).astype(int).T)
    marks = np.zeros(support.shape, float)
    np.add.at(marks, coords, 1)
    neighbors = ndimage.uniform_filter(marks, 41, mode='constant') * 41**2
    # A clustered island has at least two other islands within 20 pixels
    # on each axis. Count islands, not overlapping neighborhoods.
    return int(support.sum()), len(centers), int((neighbors[coords] > 2.5).sum())


def broad_dots(color, photo, valid):
    """Detect soft isolated highlights or shadows wider than the native ring.

    Use the same detector on non-overlapping 3x3 area averages of both
    images. The returned area is measured in original pixels. Keep the
    two rates separate because one island can be visible at both scales.
    """
    h, w = valid.shape
    if color.shape != photo.shape or color.shape != (h, w, 3):
        raise ValueError('Expected matching RGB views and a validity mask')
    if min(h, w) < 39:
        return 0, 0, 0

    def blocks(a):
        return a[:h//3*3, :w//3*3].reshape(h//3, 3, w//3, 3, *a.shape[2:])

    support = blocks(valid).all(axis=(1, 3))
    images = (blocks(a).mean(axis=(1, 3)) for a in (color, photo))
    area, dots, groups = unsupported_dots(*images, support)
    return 9*area, dots, groups


def matched(classic, current):
    """Fail before ranking models trained on different data or exposure orders."""
    a, b = [json.loads((d/'run.json').read_bytes()) for d in (classic, current)]
    if a.get('regularized') or not b.get('regularized') or not a['detail'] or not b['detail']:
        raise ValueError('Expected classic and regularized adaptive detail runs in that order')
    for key in ('backend', 'revision_sha256', 'solution_sha256', 'capture_sha256', 'seed', 'steps', 'loss',
                'width', 'height', 'size', 'initial_active', 'limit', 'max_splats', 'photographs',
                'holdout', 'holdout_width', 'offset'):
        if a[key] != b[key]:
            raise ValueError(f'Different {key}')
    for key in ('geometry', 'surface', 'clearance', 'max_major_to_middle', 'balance_exposure', 'min_child_px',
                'sh_degree', 'sh_activation_steps', 'training_images_sha256', 'valid_scheduled_pixels',
                'sky_masks_sha256', 'constraints_sha256'):
        if a.get(key) != b.get(key):
            raise ValueError(f'Different {key}')
    # Only checkpointed runs record stages. Extending a budget changes the
    # learning rate and split windows even if the view order is identical.
    def stages(r):
        return r.get('training_stages', [dict(completed=0, horizon=r['steps'], capacity=r['max_splats'],
                                             loss=r['loss'])])

    if stages(a) != stages(b):
        raise ValueError('Different training stages')
    initial = digest(classic/'initial.ply')
    if initial != digest(current/'initial.ply') or any(r['initial']['model_sha256'] != initial for r in (a, b)):
        raise ValueError('Different initial models')
    for root, report in ((classic, a), (current, b)):
        # SH exports can exceed the memory needed for all the image metrics.
        h = hashlib.sha256()
        with (root/'model.ply').open('rb') as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        if h.hexdigest() != report['final']['model_sha256']:
            raise ValueError(f'Model does not match report in {root}')
    first, second = [[(s['slot'], s['lens']) for s in r['training']] for r in (a, b)]
    if first != second or len(first) != a['steps']:
        raise ValueError('Different training order')
    held = {p['slot'] for p in a['photographs'] if p['held_out']}
    if any(slot in held for slot, _ in first):
        raise ValueError('Held-out view in training')
    return a, b


def edge_agreement(source, render, valid):
    """Gradient-weighted agreement in both directions within one pixel."""
    def gradients(rgb):
        y, x = np.gradient(rgb @ np.array([.2126, .7152, .0722]))
        return x, y, np.hypot(x, y)

    def hit(a, b):
        # The dot product rewards the same edge polarity and orientation.
        # Dividing by the stronger gradient caps credit at the weaker one.
        y, x = np.nonzero(interior & (a[2] > .05))
        gx, gy, strength = (v[y, x] for v in a)
        best = np.zeros_like(strength)
        for dy, dx in np.ndindex(3, 3):
            u, v, w = (t[y + dy - 1, x + dx - 1] for t in b)
            best = np.maximum(best, (gx*u + gy*v) / np.maximum(strength, w))
        return best.sum(), strength.sum()

    interior = ndimage.minimum_filter(valid != 0, 5, mode='constant')
    ref, img = gradients(source), gradients(render)
    return hit(ref, img) + hit(img, ref)


def edge_variation(render, valid):
    """Fine contrast along and across locally straight rendered edges.

    A jagged contour can agree with the photo to within a pixel. Estimate
    its normal at the coarser scale, then measure the fine gradient along
    the tangent. Also report normal contrast and edge agreement so a
    blurred or missing edge cannot be mistaken for an improvement.
    """
    y = render @ np.array([.2126, .7152, .0722])

    def gradients(sigma):
        smoothed = ndimage.gaussian_filter(y, sigma, truncate=3)
        return (ndimage.sobel(smoothed, axis=i) / 8 for i in (1, 0))

    u, v = gradients(2.6)
    length = np.hypot(u, v)
    # The eigenvalue gap of the local structure tensor, divided by its
    # trace, is near one on a straight edge and small at a corner.
    xx, xy, yy = (ndimage.gaussian_filter(t, 3.3, truncate=3) for t in (u*u, u*v, v*v))
    straight = (xx-yy)**2 + 4*xy**2 > .8*(xx+yy)**2
    use = ndimage.minimum_filter(valid != 0, 39, mode='constant') & straight & (length > .02)
    gx, gy = gradients(.5)
    along = np.abs(gx*v - gy*u)[use] / length[use]
    across = np.abs(gx*u + gy*v)[use] / length[use]
    return along.size, along.sum(), across.sum()


def excess_strokes(source, render, valid):
    """Count pixels on unexpected lines over locally smooth reference surfaces.

    Measure both directions of diagonal and all orientations together. This
    is a visual diagnostic, since moving objects and inaccurate camera poses
    can produce the same signal as misplaced, elongated splats.
    """
    if source.shape != render.shape or source.shape != (*valid.shape, 3) or valid.ndim != 2:
        raise ValueError('Expected matching RGB views and a validity mask')
    # In units of 8-bit luma. Compare fine gradient energy within two
    # pixels of the target. A uniform brightness change alone has no cost.
    luma = 255 * np.array([.2126, .7152, .0722])
    ref = (source @ luma).astype(np.float32)
    variance = ndimage.uniform_filter(ref*ref, 11) - ndimage.uniform_filter(ref, 11)**2
    # The widest dependency has radius 9 + 1 + 10 + 2 pixels.
    smooth = ndimage.minimum_filter(valid != 0, 45, mode='constant')
    smooth &= (variance < 4.5**2) & (ref > 18) & (ref < 237)
    if not smooth.any():
        return 0, 0, 0

    def gradients(y):
        band = ndimage.gaussian_filter(y, .62) - ndimage.gaussian_filter(y, 2.3)
        scharr = np.outer([3, 10, 3], [-1, 0, 1]) / 32
        return ndimage.correlate(band, scharr), ndimage.correlate(band, scharr.T)

    def window(a):
        return ndimage.gaussian_filter(a, 2.4)

    x, y = gradients(ref)
    nearby = ndimage.maximum_filter(window(x*x + y*y), 5)
    x, y = gradients((render @ luma).astype(np.float32))
    energy = window(x*x + y*y)
    cross = window(2*x*y)
    gap = np.hypot(window(x*x - y*y), cross)
    # The tensor's eigenvalue gap divided by its trace measures line
    # coherence. The off-diagonal term gives the sine of twice the angle.
    extra = smooth & (energy > 1.5) & (energy > 3*nearby) & (gap > .42*energy)
    diagonal = extra & (np.abs(cross) > np.cos(np.deg2rad(20))*gap)
    return int(smooth.sum()), int(extra.sum()), int(diagonal.sum())


def compare(prepared, classic, current):
    reports = matched(classic, current)
    rig = json.loads((prepared/'rig.json').read_bytes())
    photos = (prepared/'frames').resolve()
    totals = np.zeros((2, 16))
    views = []
    for p in reports[0]['photographs']:
        if not p['held_out'] or not p['valid']:
            continue
        i, lens = p['slot'], p['lens']
        path = (photos/rig['frames'][i]['images'][lens]).resolve()
        expected = p.get('training_image_sha256', p['image_sha256'])
        if not path.is_relative_to(photos) or digest(path) != expected:
            raise ValueError(f'Wrong reference for {i}-{lens}')
        source = np.asarray(Image.open(path).convert('RGB')) / 255.
        name = f'{i}-{lens}.png'
        a, b = [np.asarray(Image.open(d/'masks'/name)) != 0 for d in (classic, current)]
        if not np.array_equal(a, b) or a.sum() != p['valid']:
            raise ValueError(f'Invalid evaluation masks for {name}')
        if source.shape[:2] != a.shape:
            raise ValueError('Use full-resolution training and the corresponding input photos')
        view = dict(slot=i, lens=lens)
        for row, (arm, root) in enumerate((('classic', classic), ('regularized', current))):
            image = np.asarray(Image.open(root/'final'/name).convert('RGB')) / 255.
            values = unsupported_dots(image, source, a)
            broad = broad_dots(image, source, a)
            smooth, strokes, diagonal = excess_strokes(source, image, a)
            totals[row] += (*values, *broad, *edge_agreement(source, image, a), *edge_variation(image, a),
                            smooth, strokes, diagonal)
            view[arm + '_clustered'] = values[2]
            view[arm + '_broad_clustered'] = broad[2] if broad[0] else None
            view['smooth_pixels'] = smooth
            view[arm + '_stroke_pixels'] = strokes
            view[arm + '_diagonal_pixels'] = diagonal
        views.append(view)
    result = dict(views=views)
    for arm, stats, report in zip(('classic', 'regularized'), totals, reports):
        n, dots, groups, area, broad, nearby, r, gt, p, out, samples, along, across, smooth, strokes, diag = stats
        if not n:
            raise ValueError('No valid interior pixels')
        recall, precision = r/max(gt, 1e-12), p/max(out, 1e-12)
        result[arm] = dict(interior_pixels=int(n), dots_per_mp=dots*1e6/n, clustered_per_mp=groups*1e6/n,
                           broad_interior_pixels=int(area), broad_dots_per_mp=broad*1e6/area if area else None,
                           broad_clustered_per_mp=nearby*1e6/area if area else None,
                           smooth_pixels=int(smooth), stroke_fraction=strokes/smooth if smooth else None,
                           diagonal_fraction=diag/smooth if smooth else None,
                           edge_samples=int(samples), along_edge=along/samples if samples else None,
                           across_edge=across/samples if samples else None,
                           edge_recall=recall, edge_precision=precision, psnr_db=report['final']['psnr_db'],
                           edge_f1=2*recall*precision/max(1e-12, recall+precision))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('prepared', 'classic', 'regularized'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.prepared, args.classic, args.regularized), indent=2))
