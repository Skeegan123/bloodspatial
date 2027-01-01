"""Score translated pinhole views of the generated room independently of BloodSplat."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import shutil

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import map_coordinates
from scipy.spatial.transform import Rotation

import room
from check_splat import backends, digest, model, run, masked_project, snapshot
from compare_splat_detail import matched, unsupported_dots


def alignment(report):
    """One similarity fitted only to the solved camera centers, shared by all models."""
    views = report['views']
    assert len(views) == 24 and all(v['registered'] for v in views)
    poses = np.array([-np.reshape(v['r'], (3, 3)).T @ v['t'] for v in views])
    target = room.path()[0][:len(poses)]
    a, b = poses - poses.mean(0), target - target.mean(0)
    u, s, vt = np.linalg.svd(a.T @ b)
    signs = np.array([1, 1, np.linalg.det(u @ vt)])
    rotation = (u * signs) @ vt
    scale = (s @ signs) / (a*a).sum()
    assert np.linalg.norm(scale * a @ rotation - b, axis=1).max() < .01
    return scale, rotation, target.mean(0) - scale * poses.mean(0) @ rotation


def splats(ply, transform):
    scale, rotation, shift = transform
    body = ply.read_bytes().split(b'end_header\n', 1)[1]
    g = np.frombuffer(body, '<f4').reshape(-1, 17).astype(float)
    centers = scale * g[:, :3] @ rotation + shift
    axes = rotation.T @ Rotation.from_quat(g[:, [14, 15, 16, 13]]).as_matrix()
    axes *= scale * np.exp(g[:, None, 10:13])
    return centers, axes, 1 / (1 + np.exp(-g[:, 9])), .5 + .28209479177387814 * g[:, 6:9]


def reference(walls, eye, basis, side, focal):
    """Trace 3x3 uniform subpixels to the actual six textures, with no splats."""
    y, x = (np.indices((3*side, 3*side)) + .5) / 3 - side/2
    rays = np.stack([x/focal, y/focal, np.ones_like(x)], axis=-1) @ basis
    distances = (np.sign(rays)*3 - eye) / rays
    wall = np.argmin(distances, axis=2)
    points = (rays*np.min(distances, axis=2, keepdims=True) + eye + 3)*132
    colors = np.empty_like(x)
    for axis in range(3):
        for direction in (-1, 1):
            mask = (wall == axis) & (np.sign(rays[:, :, axis]) == direction)
            uv = np.delete(points[mask], axis, axis=1)
            colors[mask] = map_coordinates(walls[2*axis+(direction > 0)], uv.T, order=1)
    return colors.reshape(side, 3, side, 3).mean((1, 3)).ravel()/255


@dataclass
class View:
    metrics: tuple
    color: np.ndarray
    photo: np.ndarray
    layers: np.ndarray  # Visible mass too early, missing, too late.


def render_view(scene, eye, forward, walls, side=96):
    """Alpha composite each layer's depth error, including residual transmittance."""
    centers, axes, opacity, rgb = scene
    up = np.array([0., 1., 0.]) if not forward[1] else np.array([0., 0., 1.])
    right = np.cross(up, forward)
    basis = np.array([right, np.cross(forward, right), forward])
    focal = .8*side
    y, x = np.indices((side, side)) + .5 - side/2
    rays = np.stack([x/focal, y/focal, np.ones_like(x)], axis=-1) @ basis
    truth = np.min((np.sign(rays)*3 - eye) / rays, axis=-1).ravel()
    photo = reference(walls, eye, basis, side, focal)
    xyz = (centers - eye) @ basis.T
    keep = (xyz[:, 2] > 0) & (np.abs(xyz[:, :2]).max(1)*focal < xyz[:, 2]*side/2)
    p = xyz[keep]
    z = p[:, 2]
    uv = p[:, :2] / z[:, None]
    jac = np.tile(np.eye(2, 3), (len(p), 1, 1))
    jac[:, :, 2] = -uv
    d = (jac * (focal/z)[:, None, None]) @ basis @ axes[keep]
    cov = d @ d.transpose(0, 2, 1) + .3*np.eye(2)
    uv = uv*focal + side/2
    span = 3*np.sqrt(cov.diagonal(axis1=1, axis2=2))
    lo = np.maximum(0, np.floor(uv-span).astype(int))
    hi = np.minimum(side, np.ceil(uv+span).astype(int))
    inv = np.linalg.inv(cov)
    opacity, rgb = opacity[keep], rgb[keep]
    color = np.empty((3, side**2))
    layers = np.empty((3, side**2))
    early, uncovered, late = layers
    cost = early_mass = 0.
    # Limit temporary pixel/splat pairs at 4x. Each ray belongs to just one strip.
    rows = side if side <= 96 else 24
    for top in range(0, side, rows):
        bottom = min(top+rows, side)
        pixel, ids, weights = contributions(lo, hi, uv, inv, z, opacity, side, top, bottom)
        error = z[ids] - truth[pixel]
        cost += weights @ np.minimum(np.abs(error), 1)
        front = error < -.15
        # Preserve the original summation order in the single-strip 96 px score.
        early_mass += weights[front].sum()
        region = slice(top*side, bottom*side)
        pixels = pixel - region.start

        def accumulate(values):
            return np.bincount(pixels, values, minlength=region.stop-region.start)

        uncovered[region] = np.clip(1 - accumulate(weights), 0, 1)
        early[region] = accumulate(weights * front)
        late[region] = accumulate(weights * (error > .15))
        for channel, c in zip(color, rgb.T):
            channel[region] = accumulate(weights*c[ids])
    # Charge empty space a full metre. A missing surface cannot improve the score.
    metrics = ((cost + uncovered.sum())/side**2, early_mass/side**2, uncovered.mean(),
               np.mean(uncovered > .2), ((color-photo)**2).mean())
    return View(metrics, color.T.reshape(side, side, 3), photo.reshape(side, side),
                layers.T.reshape(side, side, 3))


def contributions(lo, hi, uv, inv, z, opacity, side, top, bottom):
    w = hi[:, 0] - lo[:, 0]
    y = np.clip(lo[:, 1], top, bottom)
    h = np.clip(hi[:, 1], top, bottom) - y
    count = w*h
    ids = np.repeat(np.arange(len(z)), count)
    offset = np.arange(len(ids)) - (count.cumsum()-count)[ids]
    px = lo[ids, 0] + offset % w[ids]
    py = y[ids] + offset // w[ids]
    delta = np.column_stack([px, py]) + .5 - uv[ids]
    r2 = np.einsum('ij,ijk,ik->i', delta, inv[ids], delta)
    take = r2 <= 9
    pixel = (py*side + px)[take]
    ids = ids[take]
    if not len(ids):
        return pixel, ids, r2[take]
    order = np.lexsort((z[ids], pixel))
    pixel, ids = pixel[order], ids[order]
    alpha = opacity[ids] * np.exp(-.5*r2[take][order])
    # A fully opaque sample must not make later pixels subtract two infinities.
    log_t = np.r_[0, np.cumsum(np.log1p(-np.minimum(alpha, np.nextafter(1., 0.))))]
    first = np.r_[0, 1 + np.flatnonzero(np.diff(pixel))]
    start = np.repeat(log_t[first], np.diff(np.r_[first, len(ids)]))
    weights = alpha*np.exp(log_t[:-1] - start)
    return pixel, ids, weights


def translated(scene, eye, forward, walls, side=96):
    return render_view(scene, eye, forward, walls, side).metrics


def check_reference():
    """One centered splat covers all four pixels equally in this two-by-two view."""
    walls = np.zeros((6, 800, 800), dtype=np.uint8)
    eye, forward = np.zeros(3), np.array([0., 0., 1.])
    for z in (3., 2., -1.):
        scene = np.array([z*forward]), np.eye(3)[None]*.1, np.array([.5]), np.ones((1, 3))
        cost, early, uncovered, holes, mse = translated(scene, eye, forward, walls, side=2)
        alpha = .5*np.exp(-.25/(.3 + (.1*1.6/z)**2)) if z > 0 else 0.
        np.testing.assert_allclose([cost, early, uncovered, holes, mse],
                                   [1-alpha if z == 3 else 1, alpha if z == 2 else 0,
                                    1-alpha, 1., alpha**2], atol=1e-12)


def excess_contrast(color, photo):
    """Largest positive excess jump to any four-neighbor, including image edges."""
    excess = np.zeros_like(photo)
    for axis in (0, 1):
        jump = np.abs(np.diff(color, axis=axis)).max(axis=2) - np.abs(np.diff(photo, axis=axis))
        # Count either endpoint of a spike once, even at a corner.
        target = excess.swapaxes(0, axis)
        jump = jump.swapaxes(0, axis)
        np.maximum(target[:-1], jump, out=target[:-1])
        np.maximum(target[1:], jump, out=target[1:])
    return excess


def comparison_row(sheet, i, coarse, fine, excess):
    side = len(fine.photo)
    draw = ImageDraw.Draw(sheet)
    y = 32 + i*(side+4)
    draw.text((5, y+side//2), ('+X', '+Y', '+Z', '-X', '-Y', '-Z')[i], font_size=16)
    labels = (f'{len(coarse.photo)} px (nearest)', f'{side} px', 'Ray-traced wall', 'Excess contrast x10',
              'Early (red)   Missing (green)   Late (blue)')
    for j, pixels in enumerate((coarse.color, fine.color, fine.photo, 10*excess, fine.layers)):
        x = 32 + j*(side+4)
        if i == 0:
            draw.text((x, 6), labels[j], font_size=16)
        image = Image.fromarray(np.rint(255*np.clip(pixels, 0, 1)).astype(np.uint8))
        if j == 0:
            image = image.resize((side, side), Image.Resampling.NEAREST)
        sheet.paste(image, (x, y))


def score(ply, transform, fine_png=None):
    scene = splats(ply, transform)
    # All six eyes are translated away from the route. Score every pixel,
    # including regions seen very little during training.
    metrics = []
    if fine_png is not None:
        fine_metrics = []
        dots = []
        side = 4*96
        sheet = Image.new('RGB', (32 + 5*(side+4), 32 + 6*(side+4)), '#202020')
    walls, _ = room._texture('loop')
    for i, forward in enumerate(np.vstack([np.eye(3), -np.eye(3)])):
        eye = np.array([-.45, .65, .2]) * (1 if i % 2 else -1)
        coarse = render_view(scene, eye, forward, walls)
        metrics.append(coarse.metrics)
        if fine_png is not None:
            fine = render_view(scene, eye, forward, walls, side)
            dots.append(unsupported_dots(fine.color, fine.photo))
            excess = excess_contrast(fine.color, fine.photo)
            base = excess_contrast(coarse.color, coarse.photo)
            fine_metrics.append((*fine.metrics, fine.layers[:, :, 2].mean(),
                                 (base > .1).mean(), (excess > .1).mean()))
            comparison_row(sheet, i, coarse, fine, excess)
    dist = abs(np.abs(scene[0]).max(1) - 3)
    values = np.mean(metrics, axis=0)
    print(ply.parent.name, len(dist), 'wall MAE, translated error, early opacity, uncovered, holes, PSNR',
          *np.round([dist.mean(), *values[:4], -10*np.log10(values[4])], 6))
    if fine_png is not None:
        detail = np.mean(fine_metrics, axis=0)
        valid, extra, clustered = np.sum(dots, axis=0)
        print(ply.parent.name, 'unsupported dots and clustered dots per MP, interior pixels',
              round(extra*1e6/valid, 3), round(clustered*1e6/valid, 3), valid)
        print(ply.parent.name, side, 'px translated error, early opacity, uncovered, holes, PSNR,',
              'late opacity, excess contrast > 0.1 (96 px, 384 px)',
              *np.round([*detail[:4], -10*np.log10(detail[4]), *detail[5:]], 6))
        with fine_png.open('xb') as output:
            sheet.save(output, format='PNG')
    return values


def variant(args, name, exclusions=()):
    """Reimport a frozen solution, changing only scene units, withheld records or training masks."""
    root = args.output
    frames = root/'frames'
    if name == 'changed':
        other = root/f'{name}-frames'
        shutil.copytree(frames, other)
    else:
        other = frames
    rig = json.loads((frames/'masked.json').read_bytes())
    report = json.loads((root/'room.json').read_bytes())
    for i, view in enumerate(report['views']):
        # Export names masks by content hash. Import expects prepared names.
        view['masks'] = rig['frames'][i]['masks']
        if name == 'changed' and 8 <= i < 14:
            for lens, filename in enumerate(view['images']):
                shutil.copyfile(frames/rig['frames'][0]['images'][lens], other/filename)
    if exclusions:
        for slot, lens in exclusions:
            report['views'][slot]['masks'][lens] = 'empty.png'
    elif name == 'changed':
        for point in report['points']:
            for obs in point['obs']:
                if 8 <= obs['i'] < 14:
                    obs['x'] = (obs['sensor']+.5)*room.SIDE
                    obs['y'] = room.SIDE/2
    else:
        assert name == 'scaled'
        for pose in rig['sensors'] + report['sensors'] + report['views']:
            pose['t'] = [x/16 for x in pose['t']]
        for point in report['points']:
            point['xyz'] = [x/16 for x in point['xyz']]
    archive = root/f'{name}-report'
    archive.mkdir()
    (archive/'run.json').write_text(json.dumps(report, separators=(',', ':')))
    (archive/'rig.json').write_text(json.dumps(rig))
    project = root/f'{name}-project'
    run(args.bsfm, 'spatial', 'init', project, archive/'rig.json', other, '--run', archive)
    return project


def geometry_options(args):
    if args.clearance:
        return ['--geometry', '--surface', '--clearance']
    return ['--geometry', '--surface'] if args.surface else ['--geometry']


def check_policy(report, flags):
    surface = '--surface' in flags
    clearance = '--clearance' in flags
    assert report['geometry'] and report['surface'] == surface
    expected = 'clearance_v1' if clearance else 'surface_v1' if surface else 'nearest_v1'
    assert report['geometry_policy'] == expected
    assert report['range_filter'] == ('connected_rgb' if surface else 'nearest_square')
    assert report.get('clearance', False) == clearance
    if clearance:
        np.testing.assert_allclose([report['uncovered_weight'], report['measured_uncovered_weight'],
                                    report['layer_violation_weight'], report['max_layer_spread_weight']],
                                   [.36, .48, .35, .40])
    else:
        assert 'layer_violation_weight' not in report and 'max_layer_spread_weight' not in report
        assert report['uncovered_weight'] == (.24 if surface else .12)
        assert report['measured_uncovered_weight'] == (.36 if surface else .12)
    scheduled = {(row['slot'], row['lens']) for row in report['training']}
    valid = sum(photo['valid'] for photo in report['photographs']
                if (photo['slot'], photo['lens']) in scheduled)
    assert valid == report['valid_scheduled_pixels']
    assert 0 <= report['supported_scheduled_pixels'] <= min(valid, report['range_samples_before_overlap'])
    assert (report['supported_scheduled_pixels'] > 0) == (report['accepted_scheduled_rays'] > 0)
    assert report['supported_scheduled_pixels'] + report['unsupported_scheduled_pixels'] == valid


def check_units(args, project):
    """Depth order may use squared range. Visibility must compare two lengths."""
    scaled = variant(args, 'scaled')
    for backend in backends(args.backend if args.backend != 'cpu' else None):
        logits = []
        for source in (project, scaled):
            dest = args.output/f'units-{backend}-{source.name}'
            run(args.bsplat, 'train', source, dest, *geometry_options(args), '--detail', '--size', '80',
                '--limit', '1536', '--steps', '8', '--backend', backend)
            check_policy(json.loads((dest/'run.json').read_bytes()), geometry_options(args))
            logits.append(model(dest, 'final')[:, 9])
        error = np.abs(logits[0] - logits[1]).mean()
        print(backend, 'mean opacity logit change after rescaling', error)
        assert error < .0001


def check_native_cache(args, project):
    """Check that packing and spill reproduce an uncompressed run across an epoch boundary."""
    for backend in backends(args.backend if args.backend != 'cpu' else None):
        expanded = args.output/f'native-{backend}'
        compact = args.output/f'compact-{backend}'
        options = [*geometry_options(args), '--detail', '--size', str(room.SIDE), '--limit', '1536',
                   '--holdout', '24', '--steps', '48', '--backend', backend]
        run(args.bsplat, 'train', project, expanded, *options, '--cache-mib', '64')
        run(args.bsplat, 'train', project, compact, *options, '--cache-mib', '1', '--compact-cache')
        original = json.loads((expanded/'run.json').read_bytes())
        packed = json.loads((compact/'run.json').read_bytes())
        assert 'compressed_targets' not in original and original['temporary_target_bytes'] == 0
        assert 0 < packed['cache_bytes'] <= 1024**2 < original['cache_bytes']
        assert packed['compressed_targets'] > 0 and packed['temporary_target_bytes'] > 0
        assert packed['train_views'] < len(packed['training'])
        for key in ('photographs', 'training', 'initial', 'final'):
            assert original[key] == packed[key]
        for folder in ('masks', 'initial', 'final'):
            assert snapshot(expanded/folder) == snapshot(compact/folder)
        replay = args.output/f'compact-replay-{backend}'
        run(args.bsplat, 'render', project, replay, '--model', compact/'model.ply', '--holdout', '24',
            '--size', str(room.SIDE), '--backend', backend, '--compact-cache')
        restored = json.loads((replay/'run.json').read_bytes())
        assert restored['compressed_targets'] == packed['eval_views']
        for folder in ('masks', 'final'):
            assert snapshot(compact/folder) == snapshot(replay/folder)


def check_empty_lenses(args):
    """One excluded training lens must not move its partner or the holdout."""
    root = args.output
    base = json.loads((root/'units-cpu-project'/'run.json').read_bytes())
    visits = [(row['slot'], row['lens']) for row in base['training']]
    slot, lens = visits[0]
    # This lens decodes normally but all remaining mask pixels fall
    # outside its calibrated field, as can happen with automated masks.
    mask = np.zeros((room.SIDE, room.SIDE), np.uint8)
    mask[:4, :4] = 255
    Image.fromarray(mask).save(root/'frames'/'masks'/'empty.png')
    project = variant(args, 'masked', {(slot, lens)})
    index = json.loads((project/'project.json').read_bytes())
    revision = json.loads((project/'records'/f"{index['history'][-1]}.json").read_bytes())
    capture = json.loads((project/'records'/f"{revision['capture']}.json").read_bytes())
    flags = geometry_options(args)
    options = [*flags, '--detail', '--size', '80', '--limit', '1536']
    bad = root/'empty-rejected'
    run(args.bsplat, 'train', project, bad, *options, '--offset', str(slot % 8),
        reject='No valid pixels')
    excluded = {(i, j) for i in range(24) if i % 8 != 4 for j in range(2)}
    all_empty = variant(args, 'no-training', excluded)
    run(args.bsplat, 'train', all_empty, bad, *options, reject='No valid training photographs')
    assert not bad.exists()
    for backend in backends(args.backend if args.backend != 'cpu' else None):
        control = root/f'units-{backend}-project'
        first = None
        for steps in (1, 82):
            dest = root/f'masked-{steps}-{backend}'
            run(args.bsplat, 'train', project, dest, *options, '--backend', backend, '--steps', str(steps),
                '--compact-cache', '--cache-mib', '0' if steps < 41 else '64')
            report = json.loads((dest/'run.json').read_bytes())
            assert report['compressed_targets'] == 0  # Downsampled targets retain their precision.
            check_policy(report, flags)
            original = json.loads((control/'run.json').read_bytes())
            assert original['initial']['images'] == report['initial']['images']
            assert snapshot(control/'masks') == snapshot(dest/'masks')
            assert (report['train_views'], report['eval_views'], report['empty_training_views'],
                    report['unregistered_views']) == (41, 6, 1, 0)
            keys = ('slot', 'lens', 'image_sha256', 'measured_rays', 'held_out')
            for old, new in zip(base['photographs'], report['photographs'], strict=True):
                assert all(old[k] == new[k] for k in keys)
                assert new['id'] == capture['lenses'][old['slot']][old['lens']]['id']
                empty = (old['slot'], old['lens']) == (slot, lens)
                assert (new['mask_sha256'] != old['mask_sha256']) == empty
                assert new['valid'] == (0 if empty else old['valid'])
            actual = [(row['slot'], row['lens']) for row in report['training']]
            if steps == 82:
                # The short run had to re-read this target beyond its prefix.
                # The first loss before any update must use identical pixels.
                assert report['training'][0]['mse'] == first
                assert actual[:len(visits)-1] == visits[1:]
                expected = excluded - {(slot, lens)}
                assert set(actual[:41]) == set(actual[41:]) == expected
            else:
                assert actual == [visits[1]]
                first = report['training'][0]['mse']
                assert report['cache_bytes'] == 0 and report['temporary_target_bytes'] > 0
                replay = root/f'masked-replay-{backend}'
                run(args.bsplat, 'render', project, replay, '--size', '80', '--model', dest/'model.ply',
                    '--backend', backend)
                for folder in ('masks', 'final'):
                    assert snapshot(dest/folder) == snapshot(replay/folder)


def check_block(args, project):
    """Hold back a single contiguous segment, including both lenses."""
    bad = args.output/'refused'
    pair = [args.bsplat, 'train', project, *geometry_options(args), '--detail', '--size', '80']
    run(args.bsplat, 'train', project, bad, '--surface', reject='--surface requires train with --geometry')
    run(args.bsplat, 'train', project, bad, '--geometry', '--clearance', reject='--clearance requires --surface')
    run(args.bsplat, 'train', project, bad, '--min-child-px', '0.8', reject='train --geometry')
    run(*pair, bad, '--min-child-px', '-1', reject='positive radius')
    run(*pair, bad, '--min-child-px', '0.8', '--steps', '665', '--max-splats', '26000',
        reject='needs room to grow')
    run(args.bsplat, 'render', project, bad, '--model', bad/'model.ply', '--geometry', '--surface', '--clearance',
        reject='--surface requires train with --geometry')
    run(args.bsplat, 'render', project, bad, '--model', bad/'model.ply', '--geometry', '--surface',
        reject='--surface requires train with --geometry')
    for width in ('0', '17', '24'):
        run(*pair, bad, '--holdout', '24', '--offset', '8', '--holdout-width', width,
            reject='Invalid --holdout-width')
    run(*pair, bad, '--limit', '2', reject='triangulated training landmarks')
    run(args.bsplat, 'render', project, bad, '--model', bad/'model.ply', '--geometry',
        reject='Use train')
    assert not bad.exists()
    split = ['--holdout', '24', '--offset', '8', '--holdout-width', '6']
    changed = variant(args, 'changed')
    results, bounded = [], []
    coverage = set()
    for backend in backends(args.backend if args.backend != 'cpu' else None):
        dest = args.output/f'block-{backend}'
        run(*pair, dest, '--limit', '1536', '--max-splats', '1600', '--steps', '700',
            '--backend', backend, '--cache-mib', '0', *split)
        report = json.loads((dest/'run.json').read_bytes())
        assert report['backend'] == backend
        assert report['holdout_width'] == 6 and report['eval_views'] == 12
        check_policy(report, geometry_options(args))
        assert report['temporary_target_bytes'] > 0
        coverage.add((report['supported_scheduled_pixels'], report['unsupported_scheduled_pixels']))
        assert report['measured_rays'] > 0
        assert report['supported_seeds'] > 0 and report['planar_seeds'] > 0
        assert all(row['slot'] not in range(8, 14) for row in report['training'])
        for photo in report['photographs']:
            assert photo['held_out'] == (8 <= photo['slot'] < 14)
            assert not photo['held_out'] or photo['measured_rays'] == 0
        assert sum(p['measured_rays'] for p in report['photographs']) == report['measured_rays']
        assert len(model(dest, 'final')) == 1600
        if backend == args.backend:
            alt = args.output/'changed-holdout'
            run(args.bsplat, 'train', changed, alt, *geometry_options(args), '--detail', '--size', '80',
                '--limit', '1536', '--max-splats', '1600', '--steps', '700',
                '--backend', backend, '--cache-mib', '0', *split)
            disturbed = json.loads((alt/'run.json').read_bytes())
            assert report['final']['mse'] != disturbed['final']['mse']
            check_policy(disturbed, geometry_options(args))
            for key in ('measured_rays', 'accepted_scheduled_rays', 'range_samples_before_overlap',
                        'supported_seeds', 'planar_seeds', 'valid_scheduled_pixels',
                        'supported_scheduled_pixels', 'unsupported_scheduled_pixels'):
                assert report[key] == disturbed[key], key
            assert report['training'] == disturbed['training']
            assert report['density'] == disturbed['density']
            np.testing.assert_array_equal(model(dest, 'final'), model(alt, 'final'))
        replay = args.output/f'replay-{backend}'
        run(args.bsplat, 'render', project, replay, '--model', dest/'model.ply',
            '--size', '80', '--max-splats', '1600', '--backend', backend, *split)
        for folder in ('masks', 'final'):
            assert snapshot(dest/folder) == snapshot(replay/folder)
        results.append(report['final']['psnr_db'])
        print(backend, 'six-position withheld block dB', round(results[-1], 4))
        limited = args.output/f'stretch-{backend}'
        run(*pair, limited, '--limit', '1536', '--max-splats', '1600', '--steps', '700',
            '--backend', backend, '--cache-mib', '0', '--limit-stretch', *split)
        trial = json.loads((limited/'run.json').read_bytes())
        assert trial['max_major_to_middle'] == 4 and 'max_major_to_middle' not in report
        assert trial['initial']['model_sha256'] == report['initial']['model_sha256']
        assert trial['final']['valid'] == report['final']['valid']
        for folder, limited_axes in ((dest, False), (limited, True)):
            logs = np.sort(model(folder, 'final')[:, 10:13], axis=1)
            peak = np.exp(logs[:, 2] - logs[:, 1]).max()
            assert (peak <= 4.0001) == limited_axes, (backend, folder, peak)
        bounded.append(trial['final']['psnr_db'])
        assert bounded[-1] >= results[-1] - .25
    # Compare synchronous CPU counts to the device's prefetched targets.
    assert len(coverage) == 1
    assert max(results) - min(results) < .25
    assert max(bounded) - min(bounded) < .25
    check_split_budget(args, pair, split)


def check_split_budget(args, pair, split):
    """Only eligibility changes at the first split, including on a GPU."""
    observed = []
    for backend in backends(args.backend if args.backend != 'cpu' else None):
        control = json.loads((args.output/f'stretch-{backend}'/'run.json').read_bytes())
        assert 'min_child_px' not in control and 'sampling_blocked_per_window' not in control
        for size in ('0.8', '1000'):
            dest = args.output/f'sampling-{backend}-{size}'
            run(*pair, dest, '--limit', '1536', '--max-splats', '1600', '--steps', '700',
                '--backend', backend, '--cache-mib', '0', '--limit-stretch', '--min-child-px', size, *split)
            t = json.loads((dest/'run.json').read_bytes())
            assert t['min_child_px'] == float(size) and t['backend'] == backend
            assert t['initial']['model_sha256'] == control['initial']['model_sha256']
            assert t['final']['valid'] == control['final']['valid']
            assert t['training'][:500] == control['training'][:500]
            first, = t['density']
            original, = control['density']
            assert t['sampling_blocked_per_window'] == [original['eligible'] - first['eligible']]
            if size == '1000':
                assert first['eligible'] == first['split'] == 0 and t['active'] == 1536
                assert t['sampling_blocked_seeds'] == t['initial_active']
            else:
                assert 0 < first['eligible'] < original['eligible']
                assert 0 < first['split'] < original['split']
                assert 0 < t['sampling_blocked_seeds'] < t['initial_active']
                assert 1536 < t['active'] < 1600
                assert t['final']['psnr_db'] >= control['final']['psnr_db'] - .25
                observed.append((t['sampling_blocked_seeds'], first['eligible'], first['split']))
    assert len(set(observed)) == 1, observed


def check_viewer(args, project, transform):
    """Use the known cube floor and an independent quaternion implementation."""
    root = args.output
    src, dest = root/'geometry', root/'viewer'
    source = src/'model.ply'
    before = digest(source)
    cmd = [args.bsplat, 'export', project, dest, '--model', source]
    run(*cmd)
    output = dest/'viewer.ply'
    record = json.loads((dest/'viewer.json').read_bytes())
    assert record['source_sha256'] == before and record['viewer_sha256'] == digest(output)
    frame = np.array(record['viewer_from_world']).reshape(3, 4)
    r, t = frame[:, :3], frame[:, 3]
    np.testing.assert_allclose(r @ r.T, np.eye(3), atol=1e-8)
    assert np.linalg.det(r) > .999999
    scale, rotation, shift = transform
    np.testing.assert_allclose(r[1] @ rotation, [0., 1., 0.], atol=.01)
    origin = -scale * (r.T @ t) @ rotation + shift
    assert abs(origin[1] - 3.) < .03
    original = model(src, 'final')
    body = output.read_bytes().split(b'end_header\n', 1)[1]
    viewer = np.frombuffer(body, '<f4').reshape(-1, 17)
    assert len(viewer) == len(original) == record['count']
    np.testing.assert_array_equal(viewer[:, 3:13], original[:, 3:13])
    np.testing.assert_allclose(viewer[:, :3], original[:, :3] @ r.T + t, atol=1e-6)

    def axes(rows):
        return Rotation.from_quat(rows[:, [14, 15, 16, 13]]).as_matrix()

    np.testing.assert_allclose(axes(viewer), r @ axes(original), atol=1e-6)
    assert record['filter'] is None
    check_filtered_viewer(args, project, original, viewer)
    run(*cmd, reject='already exists')
    bad = root/'rotated-replay'
    run(args.bsplat, 'render', project, bad, '--model', output, '--max-splats', '26000',
        '--size', '80', '--backend', 'cpu', reject='Corrupt Gaussian PLY or wrong project revision')
    assert not bad.exists() and digest(source) == before and digest(output) == record['viewer_sha256']


def check_filtered_viewer(args, project, original, viewer):
    """The two fixture lenses have different focal lengths and offset centers."""
    root, sigma = args.output, .45
    src = root/'geometry'
    path = src/'run.json'
    report = json.loads(path.read_bytes())
    room_data = json.loads((root/'room.json').read_bytes())
    lenses = room_data['sensors']
    selected = {(s['slot'], s['lens']) for s in report['training']}
    centers = []
    for slot, lens in sorted(selected):
        view, sensor = room_data['views'][slot], lenses[lens]
        offset = -np.reshape(sensor['r'], (3, 3)).T @ sensor['t']
        centers.append(np.reshape(view['r'], (3, 3)).T @ (offset - view['t']))
    focal = max(c['fx'] / (1 + c['xi']) for c in lenses) * report['height'] / room_data['height']
    dest = root/'filtered'
    run(args.bsplat, 'export', project, dest, '--model', src/'model.ply', '--filter-px', str(sigma))
    meta = json.loads((dest/'viewer.json').read_bytes())
    check = meta['filter']
    assert check['run_sha256'] == digest(path) and check['cameras'] == len(centers)
    assert check['sigma_px'] == sigma and abs(check['focal_px'] - focal) < 1e-8
    prefix, data = (dest/'viewer.ply').read_bytes().split(b'end_header\n', 1)
    assert b'comment training_filter_sigma_px 0.45\n' in prefix
    actual = np.frombuffer(data, '<f4').reshape(-1, 17)
    np.testing.assert_array_equal(actual[:, :9], viewer[:, :9])
    np.testing.assert_array_equal(actual[:, 13:], viewer[:, 13:])
    d = np.linalg.norm(original[:, None, :3] - np.array(centers), axis=-1).min(axis=1)
    widths = np.exp(original[:, 10:13].astype(float))
    expected = np.hypot(widths, d[:, None] * sigma / focal)
    np.testing.assert_allclose(actual[:, 10:13], np.log(expected), atol=1e-6)
    ratio = np.sort(widths, axis=1)[:, 1:] / np.sort(expected, axis=1)[:, 1:]
    alpha = ratio.prod(axis=1) / (1 + np.exp(-original[:, 9]))
    np.testing.assert_allclose(1 / (1 + np.exp(-actual[:, 9])), alpha, atol=1e-6)
    bad = root/'wrong-report'
    run(args.bsplat, 'export', project, bad, '--model', src/'initial.ply',
        '--filter-px', str(sigma), reject='matching BloodSplat training run.json')
    staged = root/'edited-schedule'
    staged.mkdir()
    local = staged/'model.ply'
    shutil.copyfile(src/'model.ply', local)
    command = [args.bsplat, 'export', project, bad, '--model', local, '--filter-px', str(sigma)]
    run(*command, reject='Could not access')
    for slot, message in [(len(room_data['views']), 'Invalid scheduled camera'),
                          (report['offset'], 'Scheduled camera is held out')]:
        report['training'][0]['slot'] = slot
        (staged/'run.json').write_text(json.dumps(report), encoding='utf-8')
        run(*command, reject=message)
    assert not bad.exists()


def compare_classic(args, project, current, report, flags):
    """A/B the training policy without re-solving or changing the seed, masks or cameras."""
    dest = current.with_name('classic-' + current.name)
    run(args.bsplat, 'train', project, dest, '--detail', '--classic-detail',
        '--steps', str(report['steps']), '--size', str(report['size']),
        '--max-splats', str(report['max_splats']), '--seed', str(report['seed']),
        '--backend', args.backend, *flags)
    previous, _ = matched(dest, current)
    if flags:
        check_policy(previous, flags)
    print(dest.name, 'held-out capture dB', round(previous['final']['psnr_db'], 4))
    return dest


def check(args):
    check_reference()
    root = args.output
    root.mkdir()
    project, _, _ = masked_project(args.bsfm, root)
    run(args.bsfm, 'spatial', 'export', project, root/'room.json')
    transform = alignment(json.loads((root/'room.json').read_bytes()))
    before = snapshot(project)
    check_units(args, project)
    check_native_cache(args, project)
    check_empty_lenses(args)
    check_block(args, project)
    scores = []
    schedules = []
    arms = [('baseline', [])]
    if args.clearance:
        arms.extend([('nearest', ['--geometry']), ('surface', ['--geometry', '--surface'])])
    arms.append(('geometry', geometry_options(args)))
    for name, flags in arms:
        dest = root/name
        run(args.bsplat, 'train', project, dest, '--detail', '--steps', '3500', '--size', '200',
            '--max-splats', '26000', '--backend', args.backend, *flags)
        report = json.loads((dest/'run.json').read_bytes())
        assert report['backend'] == args.backend
        if flags:
            check_policy(report, flags)
        else:
            assert not report.get('geometry') and not report.get('surface')
        schedules.append([(s['slot'], s['lens']) for s in report['training']])
        assert report['active'] > report['initial_active']
        if name == 'geometry' and args.backend == 'vulkan':
            # Keep this fit large enough to exercise a soft overflow and retry.
            initial = max(65536, 2 * report['initial_active'])
            assert max(s['references'] for s in report['training']) > initial
        print(name, 'held-out capture dB', round(report['final']['psnr_db'], 4))
        scores.append(score(dest/'model.ply', transform, root/f'{name}-fine.png' if args.fine else None))
        if args.compare_classic:
            previous = compare_classic(args, project, dest, report, flags)
            score(previous/'model.ply', transform, root/f'{previous.name}-fine.png' if args.fine else None)
    assert len(schedules[0]) == 3500 and all(schedule == schedules[0] for schedule in schedules[1:])
    baseline, fitted = scores[0], scores[-1]
    assert fitted[0] < .75*baseline[0] and fitted[1] < baseline[1]
    assert fitted[2] <= baseline[2]+.01 and fitted[3] <= baseline[3]+.01
    assert fitted[4] < baseline[4]
    if args.clearance:
        surface = scores[-2]
        assert fitted[0] < surface[0] and fitted[3] <= surface[3]+.005
        assert fitted[1] <= surface[1]+.002 and fitted[2] <= surface[2]+.005
        assert fitted[4] <= surface[4] * 10**(.25/10)
    check_viewer(args, project, transform)
    assert snapshot(project) == before


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    cli.add_argument('--bsfm', type=Path, default=Path('bin/bsfm'))
    cli.add_argument('--bsplat', type=Path, default=Path('bin/bsplat'))
    cli.add_argument('--backend', choices=['metal', 'vulkan', 'cpu'], default='metal')
    cli.add_argument('--surface', action='store_true', help='use surface training in the geometry arm')
    cli.add_argument('--clearance', action='store_true', help='also compare stacked-layer and depth penalties')
    cli.add_argument('--fine', action='store_true', help='also score translated views at 384 px and save comparison PNGs')
    cli.add_argument('--compare-classic', action='store_true',
                     help='repeat each adaptive arm with the old optimizer and verify matching inputs')
    options = cli.parse_args()
    if options.clearance and not options.surface:
        cli.error('--clearance requires --surface')
    check(options)
