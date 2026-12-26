"""Score translated pinhole views of the generated room independently of BloodSplat."""
import argparse
import json
from pathlib import Path
import shutil

import numpy as np
from scipy.ndimage import map_coordinates
from scipy.spatial.transform import Rotation

import room
from check_splat import backends, model, run, room_inputs, snapshot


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


def translated(scene, eye, forward, walls, side=96):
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
    w, h = (hi-lo).T
    count = w*h
    ids = np.repeat(np.arange(len(p)), count)
    offset = np.arange(len(ids)) - (count.cumsum()-count)[ids]
    px = lo[ids, 0] + offset % w[ids]
    py = lo[ids, 1] + offset // w[ids]
    delta = np.column_stack([px, py]) + .5 - uv[ids]
    inv = np.linalg.inv(cov)
    r2 = np.einsum('ij,ijk,ik->i', delta, inv[ids], delta)
    take = r2 <= 9
    if not np.any(take):
        return 1., 0., 1., 1., (photo**2).mean()
    pixel = (py*side + px)[take]
    ids = ids[take]
    order = np.lexsort((z[ids], pixel))
    pixel, ids = pixel[order], ids[order]
    alpha = opacity[keep][ids] * np.exp(-.5*r2[take][order])
    log_t = np.r_[0, np.cumsum(np.log1p(-alpha))]
    first = np.r_[0, 1 + np.flatnonzero(np.diff(pixel))]
    start = np.repeat(log_t[first], np.diff(np.r_[first, len(ids)]))
    weights = alpha*np.exp(log_t[:-1] - start)
    uncovered = np.clip(1 - np.bincount(pixel, weights, minlength=side**2), 0, 1)
    error = z[ids] - truth[pixel]
    # Charge empty space a full metre. A missing surface cannot improve the score.
    cost = (weights @ np.minimum(np.abs(error), 1) + uncovered.sum()) / side**2
    color = np.stack([np.bincount(pixel, weights*c[ids], minlength=side**2) for c in rgb[keep].T])
    return cost, weights[error < -.15].sum()/side**2, uncovered.mean(), np.mean(uncovered > .2), ((color-photo)**2).mean()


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


def score(ply, transform):
    scene = splats(ply, transform)
    # All six eyes are translated away from the route. Score every pixel,
    # including regions seen very little during training.
    metrics = []
    walls, _ = room._texture('loop')
    for i, forward in enumerate(np.vstack([np.eye(3), -np.eye(3)])):
        eye = np.array([-.45, .65, .2]) * (1 if i % 2 else -1)
        metrics.append(translated(scene, eye, forward, walls))
    dist = abs(np.abs(scene[0]).max(1) - 3)
    values = np.mean(metrics, axis=0)
    print(ply.parent.name, len(dist), 'wall MAE, translated error, early opacity, uncovered, holes, PSNR',
          *np.round([dist.mean(), *values[:4], -10*np.log10(values[4])], 6))
    return values


def variant(args, name):
    """Reimport a frozen solution, changing only scene units or the withheld records."""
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
    if name == 'changed':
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


def check_block(args, project):
    """Hold back a single contiguous segment, including both lenses."""
    bad = args.output/'refused'
    pair = [args.bsplat, 'train', project, *geometry_options(args), '--detail', '--size', '80']
    run(args.bsplat, 'train', project, bad, '--surface', reject='--surface requires train with --geometry')
    run(args.bsplat, 'train', project, bad, '--geometry', '--clearance', reject='--clearance requires --surface')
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
    results = []
    for backend in backends(args.backend if args.backend != 'cpu' else None):
        dest = args.output/f'block-{backend}'
        run(*pair, dest, '--limit', '1536', '--max-splats', '1600', '--steps', '700',
            '--backend', backend, '--cache-mib', '0', *split)
        report = json.loads((dest/'run.json').read_bytes())
        assert report['backend'] == backend
        assert report['holdout_width'] == 6 and report['eval_views'] == 12
        check_policy(report, geometry_options(args))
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
    assert max(results) - min(results) < .25


def check(args):
    check_reference()
    root = args.output
    root.mkdir()
    project, frames = root/'project', root/'frames'
    room_inputs(frames)
    run(args.bsfm, 'spatial', 'init', project, frames/'masked.json', frames)
    run(args.bsfm, 'spatial', 'solve', project, '--fresh', '--backend', 'cpu', '--threads', '1')
    run(args.bsfm, 'spatial', 'export', project, root/'room.json')
    transform = alignment(json.loads((root/'room.json').read_bytes()))
    before = snapshot(project)
    check_units(args, project)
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
        print(name, 'held-out capture dB', round(report['final']['psnr_db'], 4))
        scores.append(score(dest/'model.ply', transform))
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
    assert snapshot(project) == before


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    cli.add_argument('--bsfm', type=Path, default=Path('bin/bsfm'))
    cli.add_argument('--bsplat', type=Path, default=Path('bin/bsplat'))
    cli.add_argument('--backend', choices=['metal', 'vulkan', 'cpu'], default='metal')
    cli.add_argument('--surface', action='store_true', help='use surface training in the geometry arm')
    cli.add_argument('--clearance', action='store_true', help='also compare stacked-layer and depth penalties')
    options = cli.parse_args()
    if options.clearance and not options.surface:
        cli.error('--clearance requires --surface')
    check(options)
