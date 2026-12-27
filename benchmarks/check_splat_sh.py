"""Check BloodSplat directional color against known views and independent real SH."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image
from scipy.special import eval_legendre, sph_harm_y
from scipy.spatial.transform import Rotation

import room
from check_splat import digest, room_inputs, run, snapshot, write_model
from check_splat_geometry import alignment, translated


def real_sh(directions, degree):
    """SciPy's complex harmonics, converted to real, ordered by l then m."""
    x, y, z = directions.T
    polar, azimuth = np.arccos(z.clip(-1, 1)), np.arctan2(y, x)
    terms = []
    for band in range(1, degree + 1):
        for order in range(-band, band + 1):
            harmonic = sph_harm_y(band, abs(order), polar, azimuth)
            terms.append((np.sqrt(2) if order else 1) * (harmonic.imag if order < 0 else harmonic.real))
    return np.column_stack(terms)


def vertices(path, degree):
    head, body = path.read_bytes().split(b'end_header\n', 1)
    assert hashlib.sha256(body).hexdigest().encode() in head
    count = 3 * degree * (degree + 2)
    names = 'x y z nx ny nz f_dc_0 f_dc_1 f_dc_2'.split()
    names.extend(f'f_rest_{i}' for i in range(count))
    names.extend('opacity scale_0 scale_1 scale_2 rot_0 rot_1 rot_2 rot_3'.split())
    assert [s.split()[-1] for s in head.decode().splitlines() if s.startswith('property')] == names
    rows = np.frombuffer(body, '<f4').reshape(-1, len(names))
    assert np.isfinite(rows).all() and f'element vertex {len(rows)}\n'.encode() in head
    return rows


def directions():
    # Seventy-two distinct unit directions. Every sixth view is held out.
    i = np.arange(72)
    z = 1 - (2*i + 1)/len(i)
    a = i * np.pi * (3 - np.sqrt(5))
    r = np.sqrt(1 - z*z)
    return np.column_stack((r*np.cos(a), r*np.sin(a), z))


def fixture(args, root, band, change=False):
    """One Gaussian, fixed two-unit lens distance. No test colors enter the seed."""
    root.mkdir()
    photos = root/'photos'
    photos.mkdir()
    sensor = dict(model='mei', xi=0., fx=48., fy=48., cx=16., cy=16., max_angle_deg=80., d=[0.]*13)
    y, x = np.indices((32, 32)) + .5 - 16
    r2 = (x*x + y*y)/((48*.023)**2 + .3)
    alpha = np.where(r2 <= 9, .6*np.exp(-.5*r2), 0)
    views, frames, observations = [], [], []
    for i, d in enumerate(directions()):
        # A pure band-l signal in each channel, about three distinct axes.
        color = .5 + .35*eval_legendre(band, d)
        if change and i % 6 == 4:
            color = 1 - color
        pixels = np.rint(255*alpha[:, :, None]*color).astype(np.uint8)
        Image.fromarray(pixels).save(photos/f'{i}.png')
        side = np.cross([0., 0., 1.], d)
        side /= np.linalg.norm(side)
        rotation = np.array([side, np.cross(d, side), d])
        frame = dict(name=str(i), images=[f'{i}.png'])
        frames.append(frame)
        views.append(dict(**frame, registered=True, r=rotation.ravel().tolist(), t=[0., 0., 2.]))
        if i % 6 != 4:
            observations.append(dict(i=i, sensor=0, x=16., y=16., u=16., v=16., error_deg=0.))
    rig = dict(width=32, height=32, layout='separate', sensors=[sensor])
    point = dict(xyz=[0., 0., 0.], rgb=[128]*3, obs=observations)
    report = dict(**rig, schema=2, model='rig', views=views, points=[point])
    (root/'rig.json').write_text(json.dumps(dict(**rig, frames=frames)))
    (root/'run.json').write_text(json.dumps(report, separators=(',', ':')))
    project = root/'project'
    run(args.bsfm, 'spatial', 'init', project, root/'rig.json', photos, '--run', root)
    return project


def replay(args, project, out, options, stage='final'):
    source = out/('model.ply' if stage == 'final' else 'initial.ply')
    dest = out.parent/f'{out.name}-{stage}-replay'
    report = json.loads((out/'run.json').read_bytes())
    # Automatic replay must infer directional color from the PLY.
    backend = ['--backend', args.backend] if args.backend != 'auto' and '--backend' not in options else []
    run(args.bsplat, 'render', project, dest, *options, *backend, '--model', source)
    actual = json.loads((dest/'run.json').read_bytes())
    assert actual['backend'] == report['backend']
    assert actual['final'] == report[stage] and actual['final']['model_sha256'] == digest(source)
    assert actual.get('sh_degree', 0) == report.get('sh_degree', 0)
    assert snapshot(dest/'masks') == snapshot(out/'masks')
    assert snapshot(dest/'final') == snapshot(out/stage)


def fit(args, project, out, degree, options, training):
    before = snapshot(project)
    chosen = args.backend if degree else 'cpu'
    backend = ['--backend', chosen] if chosen != 'auto' and '--backend' not in options else []
    result = subprocess.run([args.bsplat, 'train', project, out, *options, *backend, *training,
                             '--sh-degree', str(degree)], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr)
    report = json.loads((out/'run.json').read_bytes())
    assert report.get('sh_degree', 0) == degree and report['backend'] == ('cpu' if chosen == 'auto' else chosen)
    if degree:
        if chosen == 'auto':
            assert 'selected the CPU backend' in result.stderr
        assert len(report['sh_activation_steps']) == degree
        assert not vertices(out/'initial.ply', degree)[:, 9:-8].any()
        assert vertices(out/'model.ply', degree)[:, 9:-8].any()
    replay(args, project, out, options)
    assert snapshot(project) == before
    print(out.name, 'degree', degree, 'active', report['active'], 'held out', report['eval_views'],
          'PSNR', round(report['final']['psnr_db'], 4), 'training ms', round(report['timing']['training_ms']),
          'model bytes', (out/'model.ply').stat().st_size, flush=True)
    return report


def directional(args, band):
    options = ['--size', '32', '--holdout', '6', '--offset', '4']
    training = ['--steps', '2400', '--seed', '3571']
    root = args.output/f'band-{band}'
    project = fixture(args, root, band)
    control = fit(args, project, root/'dc', 0, options + ['--backend', 'cpu'], training)
    report = fit(args, project, root/'fit', band, options, training)
    replay(args, project, root/'fit', options, 'initial')
    assert (report['train_views'], report['eval_views'], report['active']) == (60, 12, 1)
    assert all(row['slot'] % 6 != 4 for row in report['training'])
    assert report['final']['psnr_db'] >= control['final']['psnr_db'] + 6
    # Decode the actual PLY independently. Compare peak RGB on the unseen
    # directions, holding opacity separate from the fitted color scale.
    row = vertices(root/'fit/model.ply', band)[0].astype(float)
    test = directions()[4::6]
    rays = row[:3] + 2*test
    rays /= np.linalg.norm(rays, axis=1)[:, None]
    rgb = .5 + row[6:9]/np.sqrt(4*np.pi) + real_sh(rays, band) @ row[9:-8].reshape(3, -1).T
    predicted = rgb.clip(0)/(1+np.exp(-row[-8]))
    truth = .6*(.5 + .35*eval_legendre(band, test))
    error = np.sqrt(np.mean((predicted-truth)**2))
    print('independent peak RGB RMSE', round(error, 6))
    assert error < .04
    if band == 3:
        other = fixture(args, root/'changed', band, change=True)
        repeat = fit(args, other, root/'repeat', band, options, training + ['--cache-mib', '0'])
        assert report['training'] == repeat['training'] and report['final']['mse'] != repeat['final']['mse']
        np.testing.assert_array_equal(vertices(root/'fit/model.ply', band), vertices(root/'repeat/model.ply', band))
        reject(args, project, root, options)


def reject(args, project, root, options):
    dest = root/'rejected'
    source = root/'fit/model.ply'
    render = [args.bsplat, 'render', project, dest, *options]
    train = [args.bsplat, 'train', project, dest, *options]
    devices = json.loads(run(args.bsplat, '--devices'))
    for backend in ('vulkan', 'metal'):
        # A missing explicit device must never drop directional terms.
        if not devices[backend]:
            run(*train, '--backend', backend, '--sh-degree', '1', reject='not available')
            run(*render, '--model', source, '--backend', backend, reject='not available')
    run(*render, '--model', source, '--sh-degree', '0', reject='training only')
    run(*train, '--sh-degree', '4', reject='--sh-degree')
    # One seed can reach 4,326 rows in 121 growth windows. Four MiB
    # fits the DC snapshots, report and previews. Degree three needs 4.09.
    run(*train, '--sh-degree', '3', '--steps', '15000', '--max-splats', '5000', '--output-mib', '4', reject='--output-mib')
    run(*train, '--sh-degree', '3', '--max-splats', '1000000', '--steps', '50000',
        '--memory-mib', '2048', '--output-mib', '4096', reject='--memory-mib')
    head = source.read_bytes().split(b'end_header\n', 1)[0]
    rows = vertices(source, 3).copy()
    rows[0, -9] = np.nan
    bad = root/'invalid.ply'
    write_model(bad, head, rows)
    run(*render, '--model', bad, reject='Invalid SH coefficient')
    run(args.bsplat, 'export', project, dest, '--model', source, reject='No reliable floor alignment')
    assert not dest.exists()


def check_viewer(args, project, out):
    original = vertices(out/'model.ply', 3).astype(float)
    for sigma in ('0', '0.45'):
        dest = args.output/f'viewer-{sigma}'
        run(args.bsplat, 'export', project, dest, '--model', out/'model.ply', '--filter-px', sigma)
        report = json.loads((dest/'viewer.json').read_bytes())
        viewer = vertices(dest/'viewer.ply', 3).astype(float)
        assert report['source_sha256'] == digest(out/'model.ply')
        assert report['viewer_sha256'] == digest(dest/'viewer.ply')
        np.testing.assert_array_equal(viewer[:, 3:9], original[:, 3:9])
        matrix = np.reshape(report['viewer_from_world'], (3, 4))
        rotation = matrix[:, :3]
        np.testing.assert_allclose(viewer[:, :3], original[:, :3] @ rotation.T + matrix[:, 3], atol=1e-5)
        def axes(rows):
            return Rotation.from_quat(rows[:, [-3, -2, -1, -4]]).as_matrix()
        np.testing.assert_allclose(axes(viewer), rotation @ axes(original), atol=1e-6)
        if sigma == '0':
            np.testing.assert_array_equal(viewer[:, -8:-4], original[:, -8:-4])
        else:
            assert np.any(viewer[:, -8:-4] != original[:, -8:-4])
        def colors(rows, rays):
            return real_sh(rays, 3) @ rows[:, 9:-8].reshape(-1, 15).T
        error = np.abs(colors(viewer, directions() @ rotation.T) - colors(original, directions())).max()
        print('viewer sigma', sigma, 'worst directional color error', error)
        assert error < 1e-6


def translated_room(path, degree, transform, walls):
    """Use the geometric reference cameras, evaluating color back in project axes."""
    scale, rotation, shift = transform
    g = vertices(path, degree).astype(float)
    centers = scale*g[:, :3] @ rotation + shift
    axes = rotation.T @ Rotation.from_quat(g[:, [-3, -2, -1, -4]]).as_matrix()
    axes *= scale*np.exp(g[:, None, -7:-4])
    opacity = 1/(1 + np.exp(-g[:, -8]))
    scores = []
    for i, forward in enumerate(np.vstack([np.eye(3), -np.eye(3)])):
        eye = np.array([-.45, .65, .2])*(1 if i % 2 else -1)
        color = .5 + g[:, 6:9]/np.sqrt(4*np.pi)
        if degree:
            directions = (centers - eye) @ rotation.T
            directions /= np.linalg.norm(directions, axis=1)[:, None]
            color += np.einsum('ij,ikj->ik', real_sh(directions, degree), g[:, 9:-8].reshape(len(g), 3, -1))
        scores.append(translated((centers, axes, opacity, color.clip(0)), eye, forward, walls))
    metrics = np.mean(scores, axis=0)
    assert np.isfinite(metrics).all()
    print(path.parent.name, 'translated depth cost, early opacity, uncovered, holes, PSNR',
          *np.round([*metrics[:4], -10*np.log10(metrics[4])], 6))


def check(args):
    args.output.mkdir()
    for band in (1, 2, 3):
        directional(args, band)
    project = None
    if args.room:
        project, frames = args.output/'project', args.output/'frames'
        room_inputs(frames)
        run(args.bsfm, 'spatial', 'init', project, frames/'masked.json', frames)
        run(args.bsfm, 'spatial', 'solve', project, '--fresh', '--backend', 'cpu', '--threads', '1')
        run(args.bsfm, 'spatial', 'export', project, args.output/'room.json')
    for name, project, size in [('room', project, '80'), ('fountain', args.fountain, '120')]:
        if project is None:
            continue
        options = ['--size', size, '--limit', '1024', '--max-splats', '1150']
        flags = ['--steps', '700', '--detail', '--geometry', '--surface', '--clearance']
        control = fit(args, project, args.output/f'{name}-dc', 0, options + ['--backend', 'cpu'], flags)
        out = args.output/f'{name}-sh'
        sh = fit(args, project, out, 3, options, flags)
        assert abs(sh['initial']['mse'] - control['initial']['mse']) < 1e-7
        assert sh['active'] > sh['initial_active'] and sh['final']['mse'] < sh['initial']['mse']
        assert snapshot(out/'masks') == snapshot(args.output/f'{name}-dc/masks')
        if name == 'room':
            check_viewer(args, project, out)
            transform = alignment(json.loads((args.output/'room.json').read_bytes()))
            walls, _ = room._texture('loop')
            translated_room(args.output/'room-dc/model.ply', 0, transform, walls)
            translated_room(out/'model.ply', 3, transform, walls)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--bsfm', type=Path, default=Path('bin/bsfm'))
    parser.add_argument('--bsplat', type=Path, default=Path('bin/bsplat'))
    parser.add_argument('--backend', choices=('auto', 'cpu', 'vulkan', 'metal'), default='auto',
                        help='Fit and replay directional models with this backend. DC control uses CPU.')
    parser.add_argument('--room', action='store_true', help='Solve a masked room and check translated views and export')
    parser.add_argument('--fountain', type=Path, help='Solved five-image Fountain project')
    check(parser.parse_args())
