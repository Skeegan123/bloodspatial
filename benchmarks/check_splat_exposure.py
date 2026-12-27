"""Calibrate a two-lens exposure sequence with known geometry and illumination."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from check_splat import run


def gain(slot, lens):
    if slot % 5 == 0:
        return 1.0
    return np.exp((0.18 if slot % 5 <= 2 else -0.18) + (0.05 if lens else -0.05))


def board(bsfm, root, change=False, slots=10):
    """X right, Y down, Z forward. Pixel centers are offset by half a pixel."""
    frames, views, points = [], [], []
    photos = root/'images'
    photos.mkdir(parents=True)
    rotation = np.eye(3).ravel().tolist()
    sensors = [dict(model='mei', xi=0., fx=96., fy=96., cx=48., cy=40., max_angle_deg=70.,
                    d=[0.]*13, r=rotation, t=[lens/48, 0., 0.]) for lens in range(2)]
    # A fronto-parallel surface at z=2. Camera shifts are integral pixels.
    y, x = np.indices((80, 96))
    for slot in range(slots):
        shift = slot % 10 - 5
        frame = dict(name=str(slot), images=[f'{slot}-{lens}.png' for lens in range(2)])
        frames.append(frame)
        views.append(dict(**frame, registered=True, r=rotation, t=[shift/48, 0., 0.]))
        for lens, name in enumerate(frame['images']):
            neutral = 102 + 22*np.sin((x-shift-lens)/7) + 14*np.cos(y/9)
            level = gain(slot, lens)
            if change and slot % 5 == 0:
                level = 1.48
            values = (neutral*level).round().astype('uint8')
            Image.fromarray(values).convert('RGB').save(photos/name)
    for row in range(9, 73, 4):
        for col in range(12, 85, 4):
            obs = []
            for slot in range(slots):
                # A track sees only one sensor per position. Vary the sensor
                # to connect the two gain estimates through shared landmarks.
                lens = ((len(points)*37 + slot*19) % 11) % 2
                u = col+0.5 + slot % 10 - 5 + lens + lens*96
                v = row+0.5
                obs.append(dict(i=slot, sensor=lens, feature=len(points), x=u, y=v, u=u, v=v, error_deg=0.))
            points.append(dict(xyz=[(col+.5-48)/48, (row+.5-40)/48, 2.], rgb=[102]*3, obs=obs))
    rig = dict(width=96, height=80, layout='separate', sensors=sensors)
    (root/'rig.json').write_text(json.dumps(dict(**rig, frames=frames)))
    report = dict(rig, width=192, schema=2, model='rig', views=views, points=points)
    (root/'run.json').write_text(json.dumps(report, separators=(',', ':')))
    project = root/'project'
    run(bsfm, 'spatial', 'init', project, root/'rig.json', photos, '--run', root)
    return project


def check(args):
    out = args.output
    out.mkdir()
    project = board(args.bsfm, out/'sequence')
    other = board(args.bsfm, out/'modified', change=True)
    common = ['--steps', '400', '--size', '96', '--holdout', '5', '--offset', '0', '--backend', 'cpu']
    flags = [*common, '--balance-exposure']
    raw, fit, repeat, stop, restored = (out/key for key in ('raw', 'fit', 'repeat', 'stop', 'restored'))
    run(args.bsplat, 'train', project, raw, *common)
    run(args.bsplat, 'train', project, fit, *flags)
    run(args.bsplat, 'train', other, repeat, *flags, '--cache-mib', '0')
    run(args.bsplat, 'train', project, stop, *flags, '--pause-after', '7')
    run(args.bsplat, 'resume', project, restored, '--from', stop/'checkpoint.bspc', '--cache-mib', '0')
    a, b, c, d = [json.loads((dest/'run.json').read_bytes()) for dest in (raw, fit, repeat, restored)]
    errors = []
    for photo in b['photographs']:
        if photo['held_out']:
            assert 'training_gain' not in photo
            continue
        errors.append(np.log(photo['training_gain']/gain(photo['slot'], photo['lens'])))
    assert len(errors) == 16 and np.abs(errors).max() < .02, errors
    assert b['final']['psnr_db'] >= a['final']['psnr_db'] + 3
    assert b['training'] == c['training'] == d['training']
    assert b['final']['mse'] != c['final']['mse']
    assert (fit/'model.ply').read_bytes() == (restored/'model.ply').read_bytes()
    assert (fit/'model.ply').read_bytes().split(b'end_header\n', 1)[1] == (
        repeat/'model.ply').read_bytes().split(b'end_header\n', 1)[1]
    run(args.bsplat, 'render', project, out/'rejected', '--model', fit/'model.ply',
        '--balance-exposure', reject='training only')
    assert not (out/'rejected').exists()
    # With 32 usable observations per track, a fixed stride of two
    # leaves half of the photographs completely uncalibrated.
    long_project = board(args.bsfm, out/'long', slots=40)
    run(args.bsplat, 'train', long_project, out/'long-fit', *flags, '--geometry')
    photos = json.loads((out/'long-fit'/'run.json').read_bytes())['photographs']
    residuals = [np.log(p['training_gain']/gain(p['slot'], p['lens']))
                 for p in photos if not p['held_out']]
    assert len(residuals) == 64 and np.abs(residuals).max() < .025, residuals
    print('Training gain RMS log error', round(np.linalg.norm(errors)/4, 6),
          'held-out neutral PSNR', a['final']['psnr_db'], b['final']['psnr_db'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--bsfm', type=Path, default=Path('bin/bsfm'))
    parser.add_argument('--bsplat', type=Path, default=Path('bin/bsplat'))
    check(parser.parse_args())
