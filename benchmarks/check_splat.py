"""Replay BloodSplat on a generated room and optionally the five public Fountain images."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image

import room


def backends(gpu):
    return ['cpu', gpu] if gpu else ['cpu']


def run(*args, reject=None, env=None):
    result = subprocess.run(args, text=True, capture_output=True, env=env)
    if reject is None:
        if result.returncode:
            raise RuntimeError(f"{args}: {result.stderr}")
    elif not result.returncode or reject not in result.stderr:
        raise AssertionError(f"expected rejection containing {reject!r}, got {result}")
    return result.stdout


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(project):
    return {p.relative_to(project): digest(p) for p in project.rglob('*') if p.is_file()}


def model(root, stage):
    name = "initial.ply" if stage == "initial" else "model.ply"
    path = root / name
    report = json.loads((root / 'run.json').read_bytes())
    assert report[stage]['model_sha256'] == digest(path)
    head, body = path.read_bytes().split(b'end_header\n', 1)
    assert hashlib.sha256(body).hexdigest().encode() in head
    assert report['revision_sha256'].encode() in head
    assert [line.split()[-1] for line in head.decode().splitlines() if line.startswith('property')] == (
        'x y z nx ny nz f_dc_0 f_dc_1 f_dc_2 opacity scale_0 scale_1 scale_2 rot_0 rot_1 rot_2 rot_3'.split())
    points = np.frombuffer(body, '<f4').reshape(-1, 17)
    count = report.get('initial_active', report['active']) if stage == 'initial' else report['active']
    assert len(points) == count and np.isfinite(points).all()
    assert np.max(np.abs(np.linalg.norm(points[:, 13:], axis=1) - 1)) < 1e-6
    return points


def room_inputs(root):
    room.generate(root, prefix=24, clock=True)
    spec = json.loads((root / 'rig.json').read_bytes())
    (root / 'masks').mkdir()
    for lens in range(2):
        # Different masks with boundaries through the middle of output pixels.
        pixels = np.full((500, 500), 255, np.uint8)
        pixels[123:324, 81+210*lens:117+210*lens] = 0
        Image.fromarray(pixels).save(root / 'masks' / f'{lens}.png')
    for frame in spec['frames']:
        frame['masks'] = ['0.png', '1.png']
    (root / 'masked.json').write_text(json.dumps(spec))
    return spec


def score(root, photos, spec, steps=32):
    """Independent box averages and circular field for the undistorted Mei room."""
    report = json.loads((root / 'run.json').read_bytes())
    assert (report['train_views'], report['eval_views']) == (42, 6)
    assert len(report['training']) == steps and all(row['slot'] % 8 != 4 for row in report['training'])
    for i in range(0, steps, 42):
        epoch = report['training'][i:i+42]
        assert len({(row['slot'], row['lens']) for row in epoch}) == len(epoch)
    assert all(row['held_out'] == (row['slot'] % 8 == 4) for row in report['photographs'])
    a, b = model(root, 'initial'), model(root, 'final')
    for group in (slice(3), slice(6, 9), 9, slice(10, 13), slice(13, 17)):
        assert np.max(np.abs(a[:, group] - b[:len(a), group])) > 1e-5
    errors = {'initial': [], 'final': []}
    for slot in range(4, 24, 8):
        for lens, sensor in enumerate(spec['sensors']):
            frame = spec['frames'][slot]
            src = np.asarray(Image.open(photos / frame['images'][lens]).convert('RGB'))
            truth = src.reshape(100, 5, 100, 5, 3).mean(axis=(1, 3)) / 255
            mask = np.asarray(Image.open(photos / 'masks' / frame['masks'][lens]))
            y, x = (np.indices((100, 100)) + .5)*5
            radius = np.hypot(x-250, y-250) / sensor['fx']
            theta = np.deg2rad(sensor['max_angle_deg'])
            keep = radius <= np.sin(theta)/(np.cos(theta)+sensor['xi'])
            keep &= (mask >= 128).reshape(100, 5, 100, 5).all(axis=(1, 3))
            assert (keep & (radius > 1/sensor['xi'])).any()
            name = f'{slot}-{lens}.png'
            np.testing.assert_array_equal(keep, np.asarray(Image.open(root / 'masks' / name)) > 0)
            for stage in errors:
                image = np.asarray(Image.open(root / stage / name).convert('RGB'))
                assert not image[~keep].any()
                errors[stage].append((image[keep]/255 - truth[keep])**2)
    quality = []
    for stage, values in errors.items():
        mse = np.concatenate(values).mean()
        db = -10*np.log10(mse)
        assert abs(db - report[stage]['psnr_db']) < .03
        quality.append(db)
    assert quality[1] > quality[0] + 1
    print(root.name, len(b), 'Gaussians, 8-bit held-out PSNR', *np.round(quality, 4))
    return quality


def write_model(path, head, rows):
    body = rows.tobytes()
    lines = []
    for line in head.splitlines():
        if line.startswith(b'element vertex '):
            line = f'element vertex {len(rows)}'.encode()
        if line.startswith(b'comment vertex_sha256 '):
            line = f'comment vertex_sha256 {hashlib.sha256(body).hexdigest()}'.encode()
        lines.append(line)
    path.write_bytes(b'\n'.join(lines)+b'\nend_header\n'+body)


def dense_tile(args, project, cpu):
    """One non-power-of-two list spanning multiple on-device merge runs."""
    head, body = (cpu/'initial.ply').read_bytes().split(b'end_header\n', 1)
    vertices = np.frombuffer(body, '<f4').reshape(-1, 17)
    rows = np.repeat(vertices[:1], 2053, axis=0)
    # Equal depths break ties in seed order. An unordered scatter or a
    # stale tail after early termination changes the foreground color.
    rows[:, 6:9] = 0.
    rows[:, 6] = np.linspace(-1.7, 1.7, len(rows))
    rows[:8, 7] = 1.6
    rows[:, 9] = -.2
    rows[:, 10:13] += 1.0
    model_file = args.output/'dense.ply'
    write_model(model_file, head, rows)
    images = []
    for backend in backends(args.gpu):
        dest = args.output/f'dense-{backend}'
        run(args.bsplat, 'render', project, dest, '--model', model_file,
            '--backend', backend, '--size', '101', '--cache-mib', '0')
        images.append(np.stack([np.asarray(Image.open(p).convert('RGB'), dtype=int)
                                for p in sorted((dest/'final').glob('*.png'))]))
    assert images[0].max() > 150
    assert np.abs(images[0]-images[1]).max() <= 1
    # A full 16 x 16 grid of broad footprints exceeds two million
    # references. Enforce an explicit memory budget on buffer retries.
    rows = np.repeat(vertices[:1], 8500, axis=0)
    rows[:, 10:13] += 6.
    huge = args.output/'huge.ply'
    write_model(huge, head, rows)
    for backend in backends(args.gpu):
        dest = args.output/f'huge-{backend}'
        run(args.bsplat, 'render', project, dest, '--model', huge,
            '--backend', backend, '--size', '128', '--memory-mib', '360', reject='Tile budget exceeded')
        assert not (dest/'run.json').exists()


def detail_check(args, train, project, photos, spec, cpu):
    classic = model(cpu, 'initial')
    results = []
    for backend in backends(args.gpu):
        out = args.output/f'detail-{backend}'
        run(*train, out, '--backend', backend, '--detail', '--cache-mib', '0')
        results.append(score(out, photos, spec))
        report = json.loads((out/'run.json').read_bytes())
        assert report['detail'] and report['loss'] == 'rgb_charbonnier' and report['metric'] == 'rgb_mse'
        assert report['cache_bytes'] == 0 and report['temporary_target_bytes'] > 0
        initial = model(out, 'initial')
        np.testing.assert_array_equal(initial[:, :9], classic[:, :9])
        np.testing.assert_allclose(initial[:, 9], -.7)
        scale = np.exp(initial[:, 10:13]-classic[:, 10:13])
        assert .17999 <= scale.min() < .95 and scale.max() <= 1.25001
        dest = args.output/f'detail-replay-{backend}'
        run(args.bsplat, 'render', project, dest, '--model', out/'model.ply',
            '--backend', backend, '--size', '100')
        assert snapshot(dest/'final') == snapshot(out/'final')
    assert np.max(np.abs(np.subtract(results[0], results[-1]))) < .02


def adaptive_check(args, project, photos=None, spec=None):
    """Exercise the three windows of a 1,000-step fit and exact model replay."""
    room_fixture = photos is not None
    name = 'room' if room_fixture else 'fountain'
    size = '100' if room_fixture else '120'
    train = [args.bsplat, 'train', project, '--size', size, '--steps', '1000',
             '--detail', '--limit', '1024', '--seed', '3571']
    render = [args.bsplat, 'render', project, '--size', size, '--model']
    bad = args.output/'rejected-growth'
    for option in ('--limit', '--max-splats'):
        for value in (0, 1 << 25, (1 << 64)-1):
            run(args.bsplat, 'train', project, bad, option, str(value), reject=option)
    for option in ('--memory-mib', '--cache-mib', '--scratch-mib', '--output-mib'):
        run(*train, bad, option, str(1 << 44), reject='overflows')
    run(*train, bad, '--max-splats', '1023', reject='below initial count')
    run(*train, bad, '--cache-mib', '0', '--scratch-mib', '0', reject='--scratch-mib')
    # Raising allowances alone must not cause a large allocation.
    small = args.output/f'{name}-wide-budgets'
    run(args.bsplat, 'train', project, small, '--backend', 'cpu', '--size', size, '--steps', '1',
        '--limit', '10000000', '--max-splats', '10000000', '--memory-mib', '98304',
        '--cache-mib', '65537', '--output-mib', '81920', '--scratch-mib', '131072')
    preview = json.loads((small/'run.json').read_bytes())
    assert preview['planned_splats'] == preview['active'] == preview['landmarks']
    assert preview['working_buffer_bytes'] < 1024 << 20
    # A long schedule can really reach 10M. Reject before creating files.
    full = [args.bsplat, 'train', project, bad, '--steps', '60000', '--size', size, '--limit', '1024',
            '--max-splats', '10000000', '--backend', 'cpu']
    run(*full, '--memory-mib', '2048', reject='--memory-mib')
    run(*full, '--memory-mib', '32768', '--output-mib', '512', reject='--output-mib')
    assert not bad.exists()
    results = []
    for backend in backends(args.gpu):
        out = args.output/f'{name}-growth-{backend}'
        run(*train, out, '--backend', backend, '--max-splats', '1150')
        report = json.loads((out/'run.json').read_bytes())
        assert report['loss'] == 'rgb_charbonnier_dssim' and report['dssim_weight'] == .2
        assert report['initial_active'] == report['limit'] == 1024
        assert report['active'] == report['max_splats'] == 1150
        assert [r['step'] for r in report['density']] == [500, 600, 700]
        rounds = {r['step']: r for r in report['density']}
        active = 1024
        assert len(report['training']) == 1000
        for step, row in enumerate(report['training'], 1):
            assert row['step'] == step and row['slot'] % 8 != 4
            assert row['active'] == active and row['updated'] <= active
            if step in rounds:
                r = rounds[step]
                assert r['before'] == active and 0 < r['split'] <= r['eligible']
                assert 0 <= r['recycled'] <= min(r['weak'], active//50, r['split'])
                active += r['split'] - r['recycled']
                assert active == r['active'] == min(1150, r['before'] + (r['before']+19)//20)
        assert active == report['active']
        initial, final = model(out, 'initial'), model(out, 'final')
        assert len(np.unique(final[:, :3], axis=0)) == len(final) > len(initial)
        if room_fixture:
            results.append(score(out, photos, spec, steps=1000))
            if backend == args.gpu:
                repeat = args.output/f'{out.name}-repeat'
                run(*train, repeat, '--backend', backend, '--max-splats', '1150', '--cache-mib', '0')
                assert digest(out/'model.ply') == digest(repeat/'model.ply')
                assert report['density'] == json.loads((repeat/'run.json').read_bytes())['density']
                # Only three windows can grow the model. Exercise a device
                # allocation below the requested cap, including staged reload.
                roomy = args.output/f'{out.name}-roomy'
                run(*train, roomy, '--backend', backend, '--max-splats', '10000000',
                    '--memory-mib', '512', '--output-mib', '2')
                result = json.loads((roomy/'run.json').read_bytes())
                assert result['max_splats'] == 10000000 and result['planned_splats'] == result['active'] == 1187
                assert result['working_buffer_bytes'] <= 512 << 20 and result['output_budgeted_bytes'] <= 2 << 20
                assert [r['active'] for r in result['density']] == [1076, 1130, 1187]
                replay = args.output/f'{out.name}-roomy-replay'
                run(*render, roomy/'model.ply', replay, '--backend', backend, '--max-splats', '10000000',
                    '--memory-mib', '512', '--output-mib', '1')
                assert json.loads((replay/'run.json').read_bytes())['planned_splats'] == 1187
                for directory in ('final', 'masks'):
                    assert snapshot(replay/directory) == snapshot(roomy/directory)
        else:
            quality = [report[stage]['psnr_db'] for stage in ('initial', 'final')]
            assert quality[1] > quality[0] + 1
            print(out.name, active, 'Gaussians, held-out PSNR', *np.round(quality, 4))
            results.append(quality)
        run(*render, out/'model.ply', bad, '--max-splats', '1149', reject='exceeds active count')
        dest = args.output/f'{out.name}-replay'
        run(*render, out/'model.ply', dest, '--backend', backend, '--max-splats', '1150')
        for directory in ('final', 'masks'):
            assert snapshot(dest/directory) == snapshot(out/directory)
    assert not bad.exists()
    assert np.max(np.abs(np.subtract(results[0], results[-1]))) < .25


def large_replay(args, project, cpu):
    """Cross the old reader limit with synthetic vertices, without a large fit."""
    head, body = (cpu/'initial.ply').read_bytes().split(b'end_header\n', 1)
    vertices = np.frombuffer(body, '<f4').reshape(-1, 17)
    rows = vertices[np.arange(1000001) % len(vertices)]
    source = args.output/'large-reader.ply'
    write_model(source, head, rows)
    for backend in backends(args.gpu):
        dest = args.output/f'large-reader-{backend}'
        run(args.bsplat, 'render', project, dest, '--size', '16', '--model', source,
            '--backend', backend, '--limit', '10000000', '--max-splats', '10000000', '--memory-mib', '2048')
        report = json.loads((dest/'run.json').read_bytes())
        assert report['active'] == report['initial_active'] == len(rows)
        assert report['reference_limit'] == 4*len(rows) and report['density'] == []
        assert report['final']['model_sha256'] == digest(source)
    # 500 pixels produce 63 x 63 tiles. Make the total cross 2**32,
    # with a wrapped value that would look eligible for a buffer retry.
    count = (1 << 32) // (63 * 63) + 2200
    rows = np.repeat(vertices[:1], count, axis=0)
    rows[:, 10:13] += 6.
    huge = args.output/'wrapped-refs.ply'
    write_model(huge, head, rows)
    for backend in backends(args.gpu):
        dest = args.output/f'wrapped-refs-{backend}'
        run(args.bsplat, 'render', project, dest, '--size', '500', '--model', huge,
            '--backend', backend, '--max-splats', '4000000', '--memory-mib', '6144',
            reject='Tile budget exceeded')
        assert not (dest/'run.json').exists()


def interrupted(args, project):
    """Stop our own CPU job after the first spilled target has been read."""
    dest = args.output/'interrupted'
    with subprocess.Popen([args.bsplat, 'train', project, dest, '--backend', 'cpu',
                           '--cache-mib', '0', '--size', '100', '--steps', '8192'],
                          stderr=subprocess.PIPE, text=True) as child:
        try:
            for line in child.stderr:
                if line.startswith('step 1/8192 '):
                    assert not list(args.output.glob('.spatial-*'))
                    break
            else:
                raise AssertionError('spill test never reached training')
        finally:
            child.terminate()
    assert child.returncode != 0 and (dest/'initial.ply').is_file()
    assert not (dest/'run.json').exists() and not (dest/'model.ply').exists()


def fountain(args):
    """Use checksum-pinned images and calibration only. No reference cameras."""
    datasets = Path(__file__).resolve().parents[1]/'datasets'
    manifest = json.loads((datasets/'fountain-p11.json').read_bytes())
    photos, project = args.output/'fountain', args.output/'pinhole'
    photos.mkdir()
    camera = manifest['calibration']
    w, h = camera['width']//2, camera['height']//2
    lens = {k: camera[k]*.5 for k in ('fx', 'fy', 'cx', 'cy')}
    sensor = dict(model='mei', xi=0, **lens, max_angle_deg=80, d=[0.]*13)
    frames = []
    for name, sha in manifest['images'].items():
        source = datasets/'local/images'/name
        if digest(source) != sha:
            raise ValueError(f'Incorrect Fountain input {name}')
        with Image.open(source) as image:
            image.convert('RGB').resize((w, h), Image.Resampling.BOX).save(photos/name)
        frames.append(dict(name=name, images=[name]))
    rig = photos/'rig.json'
    rig.write_text(json.dumps(dict(width=w, height=h, sensors=[sensor], frames=frames)))
    run(args.bsfm, 'spatial', 'init', project, rig, photos)
    run(args.bsfm, 'spatial', 'solve', project, '--fresh', '--backend', 'cpu', '--threads', '4')
    if args.adaptive:
        adaptive_check(args, project)
    engines = backends(args.gpu)
    for detail in (False, True):
        scores = []
        for backend in engines:
            out = args.output/('fountain-'+backend+('-detail' if detail else ''))
            run(args.bsplat, 'train', project, out, '--steps', '32', '--size', '120',
                '--backend', backend, '--cache-mib', '0', *(['--detail'] if detail else []))
            report = json.loads((out/'run.json').read_bytes())
            assert (report['train_views'], report['eval_views']) == (4, 1)
            assert report['temporary_target_bytes'] > 0
            scores.append([report[stage]['psnr_db'] for stage in ('initial', 'final')])
            assert scores[-1][1] > scores[-1][0]+1
            print(out.name, report['active'], 'Gaussians, held-out PSNR', *np.round(scores[-1], 4))
            for stage, ply in [('initial', 'initial.ply'), ('final', 'model.ply')]:
                dest = args.output/f'{out.name}-{stage}'
                run(args.bsplat, 'render', project, dest, '--size', '120',
                    '--backend', backend, '--model', out/ply)
                assert snapshot(dest/'final') == snapshot(out/stage)
        assert np.max(np.abs(np.subtract(scores[0], scores[-1]))) < .02

    # Both fit the memory budget. Replay must grow beyond the old
    # 4,194,304-reference cutoff, even when the model is small.
    cpu = args.output/'fountain-cpu'
    head = (cpu/'initial.ply').read_bytes().split(b'end_header\n', 1)[0]
    vertices = model(cpu, 'initial')
    for count in (700, 1000):
        rows = np.repeat(vertices[:1], count, axis=0)
        rows[:, :3] = np.median(vertices[:, :3], axis=0)
        rows[:, 10:13] = 5.
        source = args.output/f'wide-{count}.ply'
        write_model(source, head, rows)
        for backend in engines:
            dest = args.output/f'wide-{count}-{backend}'
            run(args.bsplat, 'render', project, dest, '--size', '648', '--max-splats', '400000',
                '--backend', backend, '--model', source)
            report = json.loads((dest/'run.json').read_bytes())
            assert report['planned_splats'] == count
            assert report['reference_limit'] == count * 81 * 54


def capacity_project(args):
    """Stream ten million distinct two-view tracks without a resident JSON tree."""
    photos, project = args.output/'grid', args.output/'grid-project'
    photos.mkdir()
    lens = dict(model='mei', xi=0., fx=40., fy=40., cx=64., cy=64.,
                max_angle_deg=80., d=[0.]*13)
    base = dict(width=128, height=128, sensors=[lens], layout='separate')
    frames = [dict(name=str(i), images=[f'{i}.png']) for i in range(2)]
    views = []
    for i, frame in enumerate(frames):
        Image.new('RGB', (128, 128), 'black').save(photos/frame['images'][0])
        views.append(dict(**frame, registered=True, r=np.eye(3).ravel().tolist(), t=[i/40, 0., 0.]))
    (photos/'rig.json').write_text(json.dumps(dict(**base, frames=frames)))
    header = dict(**base, schema=2, model='rig', views=views)
    # Z=1, world to camera translation +1/40 on X in the held-out view.
    # Use an isolated foreground marker in the very last optimizer slot.
    row = ('{"xyz":[%s,%s,1],"rgb":[255,0,0],"obs":['
           '{"i":0,"sensor":0,"x":%s,"y":%s,"u":%s,"v":%s,"error_deg":0},'
           '{"i":1,"sensor":0,"x":%s,"y":%s,"u":%s,"v":%s,"error_deg":0}]}')
    columns = [(str((i-1600)/2000), str(32+i/50), str(33+i/50)) for i in range(3200)]
    with (photos/'run.json').open('x', encoding='ascii') as stream:
        stream.write(json.dumps(header)[:-1]+',"points":[')
        for j in range(3125):
            y, v = str((j-1562)/2000), str((3200+j-1562)/50)
            stream.write(''.join(row % (x, y, a, v, a, v, b, v, b, v)+','
                                 for x, a, b in columns[:3199 if j == 3124 else 3200]))
        stream.write(row % (-1.3875, .0125, 8.5, 64.5, 8.5, 64.5, 9.5, 64.5, 9.5, 64.5)+']}')
    run(args.bsfm, 'spatial', 'init', project, photos/'rig.json', photos, '--run', photos)
    return project


def capacity_check(args, project):
    """Check actual projection, optimizer tail, PLY publication and replay."""
    count = 10_000_000
    results = []
    for backend in backends(args.gpu):
        out = args.output/f'capacity-{backend}'
        bad = args.output/'capacity-refused'
        flags = ['--backend', backend, '--size', '128', '--offset', '1', '--max-splats', str(count)]
        train = [args.bsplat, 'train', project, *flags, '--limit', str(count), '--steps', '1']
        run(*train, bad, '--memory-mib', '8192', '--output-mib', '1536', reject='--memory-mib')
        run(*train, bad, '--memory-mib', '12288', '--output-mib', '512', reject='--output-mib')
        assert not bad.exists()
        run(*train, out, '--memory-mib', '12288', '--output-mib', '1536')
        report = json.loads((out/'run.json').read_bytes())
        assert report['backend'] == backend and report['initial_active'] == report['active'] == count
        step, = report['training']
        assert step['active'] == count and step['references'] > 16_000_000 and step['updated'] > 4_000_000
        assert step['references'] <= report['reference_limit']
        rows = []
        for name, stage in [('initial.ply', 'initial'), ('model.ply', 'final')]:
            with (out/name).open('rb') as stream:
                assert hashlib.file_digest(stream, 'sha256').hexdigest() == report[stage]['model_sha256']
                stream.seek(0)
                header = stream.read(1024).split(b'end_header\n', 1)[0]
                assert f'element vertex {count}\n'.encode() in header
                assert (out/name).stat().st_size == len(header)+len(b'end_header\n')+68*count
                stream.seek(-68, 2)
                rows.append(np.frombuffer(stream.read(), '<f4'))
        np.testing.assert_allclose(rows[0][:3], [-1.3875, .0125, 1.])
        assert rows[1][9] < rows[0][9]-.04 and rows[1][6] < rows[0][6]-.04
        replay = args.output/f'capacity-replay-{backend}'
        run(args.bsplat, 'render', project, replay, *flags, '--memory-mib', '12288',
            '--output-mib', '1', '--model', out/'model.ply')
        assert json.loads((replay/'run.json').read_bytes())['final'] == report['final']
        for folder in ('masks', 'final'):
            assert snapshot(out/folder) == snapshot(replay/folder)
        results.append(report['final']['psnr_db'])
        print(out.name, step['updated'], 'updates,', step['references'], 'references, last slot updated')
    assert abs(results[0]-results[-1]) < .05


def native_corner(args):
    """The last partial tile needs both coordinates above 255 and a grid larger than 65535."""
    photos, project = args.output/'corner', args.output/'corner-project'
    photos.mkdir()
    w, h = 2051, 2049
    lens = dict(model='mei', xi=0., fx=1024., fy=1024., cx=1024.5, cy=1024.5,
                max_angle_deg=80., d=[0.]*13)
    base = dict(width=w, height=h, sensors=[lens], layout='separate')
    frames = [dict(name=str(i), images=[f'{i}.png']) for i in range(2)]
    views, obs = [], []
    for i, frame in enumerate(frames):
        Image.new('RGB', (w, h), 'black').save(photos/frame['images'][0])
        # World to camera, in scene units. Slot 1 sees the point at the last pixel center.
        views.append(dict(**frame, registered=True, r=np.eye(3).ravel().tolist(), t=[(i-1)/32, 0., 0.]))
        x, y = w-.5+32*(i-1), h-.5
        obs.append(dict(i=i, sensor=0, x=x, y=y, u=x, v=y, error_deg=0.))
    point = dict(xyz=[1026/1024, 1., 1.], rgb=[255, 0, 0], obs=obs)
    (photos/'rig.json').write_text(json.dumps(dict(**base, frames=frames)))
    report = dict(**base, schema=2, model='rig', views=views, points=[point])
    (photos/'run.json').write_text(json.dumps(report))
    run(args.bsfm, 'spatial', 'init', project, photos/'rig.json', photos, '--run', photos)
    bad = args.output/'bad-size'
    for flags, error in [(['--size', str(w+1)], '--size'),
                         (['--size', str(w), '--memory-mib', '512'], '--memory-mib'),
                         (['--size', str(w), '--output-mib', '1'], '--output-mib')]:
        run(args.bsplat, 'train', project, bad, '--offset', '1', *flags, reject=error)
        assert not bad.exists()
    for backend in backends(args.gpu):
        out = args.output/f'corner-{backend}'
        dest = args.output/f'corner-{backend}-replay'
        flags = ['--backend', backend, '--size', str(w), '--offset', '1']
        run(args.bsplat, 'train', project, out, *flags, '--steps', '1')
        with Image.open(out/'initial'/'1-0.png') as image:
            assert image.size == (w, h) and image.getpixel((w-1, h-1))[:3] == (57, 0, 0)
        run(args.bsplat, 'render', project, dest, *flags, '--model', out/'model.ply')
        assert snapshot(dest/'final') == snapshot(out/'final')
        assert snapshot(dest/'masks') == snapshot(out/'masks')

    # 245 full-frame footprints need 16,182,005 references. Resource
    # limits must reject the tight run before publishing a score.
    head, body = (args.output/'corner-cpu'/'initial.ply').read_bytes().split(b'end_header\n', 1)
    # Two nearly parallel rows lose the 0.3 variance floor in float32.
    # An accurate determinant alone still leaves a singular rounded
    # inverse. Check both axes of the ellipse, away from the center.
    oblique = np.frombuffer(body, '<f4').reshape(1, 17).copy()
    oblique[0, :3] = (3/8, 3/8, 3/8)
    oblique[0, 9:13] = (0, -12, -12, 0)
    oblique[0, 13:] = (1, 0, 0, 0)
    thin = args.output/'corner-oblique.ply'
    write_model(thin, head, oblique)
    for backend in backends(args.gpu):
        dest = args.output/f'corner-oblique-{backend}'
        run(args.bsplat, 'render', project, dest, '--backend', backend, '--size', str(w),
            '--offset', '1', '--model', thin)
        with Image.open(dest/'final'/'1-0.png') as image:
            # Along the diagonal d² = (2048 * 3/8 / 1024)²,
            # so the far corner should have red 127.5*exp(-0.5625/2).
            assert 95 <= image.getpixel((0, 0))[0] <= 97
            assert 41 <= image.getpixel((1, 0))[0] <= 43
            red, green, blue = image.getpixel((2048, 2048))[:3]
            assert 126 <= red <= 129 and green == blue == 0

    rows = np.repeat(np.frombuffer(body, '<f4').reshape(1, 17), 245, axis=0)
    rows[:, 9:13] = 5.
    single = args.output/'one-wide.ply'
    write_model(single, head, rows[:1])
    for mib in (818, 819):
        dest = args.output/f'corner-decoder-{mib}'
        run(args.bsplat, 'render', project, dest, '--backend', 'cpu', '--size', str(w), '--offset', '1',
            '--model', single, '--memory-mib', str(mib), env=dict(os.environ, BLOOD_THREADS='2'))
        assert json.loads((dest/'run.json').read_bytes())['reference_limit'] == 66049
    source = args.output/'corner-wide.ply'
    write_model(source, head, rows)
    for backend in backends(args.gpu):
        for mib in (1300, 2048):
            dest = args.output/f'corner-wide-{backend}-{mib}'
            run(args.bsplat, 'render', project, dest, '--backend', backend, '--size', str(w), '--offset', '1',
                '--model', source, '--max-splats', '245', '--memory-mib', str(mib),
                reject='Tile budget exceeded' if mib == 1300 else None)
            assert (dest/'run.json').exists() == (mib == 2048)


def check_devices(args, train, cpu):
    devices = json.loads(run(args.bsplat, '--devices'))
    assert devices['cpu'] and devices[devices['preferred']]
    if args.gpu:
        assert devices[args.gpu] and devices['preferred'] == args.gpu
    if sys.platform == 'darwin':
        return
    clean = os.environ.copy()
    clean.pop('BSPLAT_VULKAN_LIBRARY', None)
    failed = args.output/'unavailable'
    for env in (clean, dict(clean, BSPLAT_VULKAN_LIBRARY='relative.dll')):
        assert json.loads(run(args.bsplat, '--devices', env=env)) == dict(
            cpu=True, metal=False, vulkan=False, preferred='cpu')
        run(*train, failed, '--backend', 'vulkan', reject='vulkan not available', env=env)
        assert not failed.exists()
    fallback = args.output/'fallback'
    run(*train, fallback, '--backend', 'auto', env=clean)
    assert json.loads((fallback/'run.json').read_bytes())['backend'] == 'cpu'
    assert digest(fallback/'model.ply') == digest(cpu/'model.ply')


def replay(args):
    root = args.output
    root.mkdir()
    photos, project = root / 'frames', root / 'project'
    spec = room_inputs(photos)
    run(args.bsfm, 'spatial', 'init', project, photos / 'masked.json', photos)
    run(args.bsfm, 'spatial', 'solve', project, '--fresh', '--backend', 'cpu', '--threads', '1')
    before = snapshot(project)
    train = [args.bsplat, 'train', project, '--size', '100', '--steps', '32', '--seed', '3571']
    cpu = root / 'cpu'
    run(*train, cpu, '--backend', 'cpu')
    baseline = score(cpu, photos, spec)
    check_devices(args, train, cpu)
    run(*train, root / 'repeat', '--backend', 'cpu', '--cache-mib', '0')
    assert digest(cpu / 'model.ply') == digest(root / 'repeat' / 'model.ply')
    detail_check(args, train, project, photos, spec, cpu)
    if args.adaptive:
        adaptive_check(args, project, photos, spec)
        large_replay(args, project, cpu)
    render = [args.bsplat, 'render', project, '--size', '100', '--backend', 'cpu', '--model']
    for name, stage in [('initial.ply', 'initial'), ('model.ply', 'final')]:
        dest = root / f'replay-{stage}'
        run(*render, cpu / name, dest)
        assert snapshot(dest / 'final') == snapshot(cpu / stage)
    if args.gpu:
        device = root / args.gpu
        run(*train, device, '--backend', args.gpu)
        assert json.loads((device/'run.json').read_bytes())['backend'] == args.gpu
        scores = score(device, photos, spec)
        assert np.max(np.abs(np.subtract(scores, baseline))) < .02
        repeat = root/f'{args.gpu}-repeat'
        run(*train, repeat, '--backend', args.gpu, '--cache-mib', '0')
        assert digest(device/'model.ply') == digest(repeat/'model.ply')
        for name, stage in [('initial.ply', 'initial'), ('model.ply', 'final')]:
            dest = root/f'{args.gpu}-{stage}'
            run(args.bsplat, 'render', project, dest, '--model', device/name, '--size', '100', '--backend', args.gpu)
            assert snapshot(dest/'final') == snapshot(device/stage)
        dense_tile(args, project, cpu)
    old = snapshot(cpu)
    run(*train, cpu, reject='already exists')
    assert old == snapshot(cpu)
    bad = root / 'bad'
    run(*train, bad, '--memory-mib', '1', reject='--memory-mib')
    run(*train, bad, '--output-mib', '1', reject='--output-mib')
    run(*render, cpu / 'model.ply', bad, '--detail', reject='Use train')
    run(*train, project / 'new', reject='outside the project')
    corrupt = bytearray((cpu / 'model.ply').read_bytes())
    corrupt[-4] ^= 1
    (root / 'corrupt.ply').write_bytes(corrupt)
    run(*render, root / 'corrupt.ply', bad, reject='Corrupt')
    # Header-only counts must never drive allocation or publish a replay.
    head, body = (cpu/'model.ply').read_bytes().split(b'end_header\n', 1)
    forged = root/'giant-count.ply'
    forged.write_bytes(head.replace(b'element vertex ', b'element vertex 18446744073709551616')+
                       b'end_header\n'+body)
    run(*render, forged, bad, '--max-splats', '10000000', reject='Corrupt')
    interrupted(args, project)
    assert not bad.exists() and before == snapshot(project)
    run(args.bsfm, 'spatial', 'mask', project, '--frame', '1', '--lens', '0',
        '--exclude', '210', '210', '24', '24')
    run(*train, bad, reject='no accepted solution')
    run(*render, cpu / 'model.ply', root / 'old', '--revision', '1')
    assert snapshot(root / 'old' / 'final') == snapshot(cpu / 'final')
    # Only mutate our generated fixture. The previously accepted revision
    # still points at these exact bytes and must now be refused.
    report = json.loads((cpu/'run.json').read_bytes())
    trained = {(row['slot'], row['lens']) for row in report['training']}
    unvisited = next(row for row in report['photographs']
                     if not row['held_out'] and (row['slot'], row['lens']) not in trained)
    path = photos / spec['frames'][unvisited['slot']]['images'][unvisited['lens']]
    original = path.read_bytes()
    try:
        path.write_bytes(original + b'changed')
        run(*train, bad, '--revision', '1', '--cache-mib', '0', reject='Changed photo')
    finally:
        path.write_bytes(original)
    assert not bad.exists()
    assert not list(root.glob('.spatial-*'))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    cli.add_argument('--bsfm', type=Path, default=Path('bin/bsfm'))
    cli.add_argument('--bsplat', type=Path, default=Path('bin/bsplat'))
    gpu = cli.add_mutually_exclusive_group()
    gpu.add_argument('--metal', dest='gpu', action='store_const', const='metal')
    gpu.add_argument('--vulkan', dest='gpu', action='store_const', const='vulkan')
    cli.add_argument('--adaptive', action='store_true', help='Check bounded splits, replay and larger PLYs')
    cli.add_argument('--fountain', action='store_true', help='Also run the local hash-pinned Fountain images')
    cli.add_argument('--capacity', action='store_true', help='Also train and replay 10M generated rows (reserve 8 GiB disk)')
    cli.add_argument('--native-corner', action='store_true', help='Also check a native 2051 by 2049 border tile')
    options = cli.parse_args()
    replay(options)
    if options.capacity:
        capacity_check(options, capacity_project(options))
    if options.native_corner:
        native_corner(options)
    if options.fountain:
        fountain(options)
