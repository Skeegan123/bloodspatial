"""Check interrupted training, exact CPU resume and refinement on a generated masked room."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from check_splat import digest, room_inputs, run, snapshot


def report(path):
    return json.loads((path / 'run.json').read_bytes())


def checkpoint(path):
    data = (path / 'checkpoint.bspc').read_bytes()
    assert data[:8] == b'BSPLAT01' and hashlib.sha256(data[:-32]).digest() == data[-32:]
    size = int.from_bytes(data[8:16], 'little')
    return json.loads(data[16:16+size])


def interrupted(command, path):
    # Terminate after the second atomic replacement, mid density window.
    with subprocess.Popen([*command, path, '--checkpoint-every', '237'],
                          stderr=subprocess.PIPE, text=True) as child:
        try:
            for line in child.stderr:
                if line.startswith('Saved step 474 to '):
                    break
            else:
                raise AssertionError('did not reach second save')
        finally:
            child.terminate()
    assert child.returncode and len(checkpoint(path)['training']) == 474
    assert not (path / 'run.json').exists() and not (path / 'model.ply').exists()


def compare(a, b):
    assert digest(a / 'model.ply') == digest(b / 'model.ply')
    left, right = report(a), report(b)
    for key in ('initial', 'training', 'density', 'final', 'active', 'sampling_blocked_per_window'):
        assert left[key] == right[key], key
    assert snapshot(a / 'final') == snapshot(b / 'final')


def check(args):
    root = args.output
    root.mkdir()
    project, photos = root / 'project', root / 'frames'
    spec = room_inputs(photos)
    run(args.bsfm, 'spatial', 'init', project, photos / 'masked.json', photos)
    run(args.bsfm, 'spatial', 'solve', project, '--fresh', '--backend', 'cpu', '--threads', '1')
    original = snapshot(project)
    command = [args.bsplat, 'train', project, '--backend', 'cpu', '--size', '80', '--limit', '1536',
               '--max-splats', '1600', '--steps', '700', '--geometry', '--detail', '--surface',
               '--clearance', '--limit-stretch', '--min-child-px', '0.5', '--sh-degree', '3']
    base, stop, split, end = (root / name for name in ('base', 'stopped', 'split', 'end'))
    run(*command, base)
    interrupted(command, stop)
    before = snapshot(stop)
    resume = [args.bsplat, 'resume', project, '--from']
    source = stop / 'checkpoint.bspc'
    run(*resume, source, split, '--pause-after', '500', '--cache-mib', '0')
    assert checkpoint(split)['active'] > 1536 and not (split / 'run.json').exists()
    run(*resume, split / 'checkpoint.bspc', end)
    compare(base, end)
    assert report(end)['resumed_at'] == 500
    assert snapshot(stop) == before and snapshot(project) == original

    reject = root / 'reject'
    run(*resume, source, reject, '--steps', '699', reject='training budget')
    run(*resume, source, reject, '--max-splats', '1599', reject='training budget')
    run(*resume, source, reject, '--output-mib', '1', reject='--output-mib')
    assert not reject.exists()
    damaged = root / 'damaged.bspc'
    payload = bytearray(source.read_bytes())
    payload[-1] ^= 1
    damaged.write_bytes(payload)
    run(*resume, damaged, reject, reject='corrupt training checkpoint')
    assert not (reject / 'run.json').exists() and not (reject / 'model.ply').exists()
    damaged.write_bytes(payload[:-96])
    run(*resume, damaged, root / 'short', reject='Truncated')

    # A new mask must not change the revision used for refinement.
    run(args.bsfm, 'spatial', 'mask', project, '--frame', '1', '--lens', '0',
        '--exclude', '210', '210', '24', '24')
    accepted = snapshot(project)
    longer = root / 'refined'
    run(*resume, end / 'checkpoint.bspc', longer, '--steps', '1100', '--max-splats', '1900')
    old, new = report(end), report(longer)
    assert old['revision_sha256'] == new['revision_sha256']
    assert new['training'][:700] == old['training']
    assert 1600 < new['active'] <= 1900 and new['steps'] == 1100
    assert new['training_stages'][-1] == dict(completed=700, horizon=1100, capacity=1900)
    photo = photos / spec['frames'][1]['images'][0]
    initial = photo.read_bytes()
    try:
        photo.write_bytes(initial + b'changed')
        run(*resume, source, root / 'modified', reject='Changed photo')
    finally:
        photo.write_bytes(initial)
    assert snapshot(project) == accepted and snapshot(stop) == before
    print('Identical resumed PLY', digest(end / 'model.ply'), 'refined to', new['active'], 'Gaussians')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    cli.add_argument('--bsfm', type=Path, default=Path('bin/bsfm'))
    cli.add_argument('--bsplat', type=Path, default=Path('bin/bsplat'))
    check(cli.parse_args())
