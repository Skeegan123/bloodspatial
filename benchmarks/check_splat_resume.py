"""Check interrupted training, exact CPU resume and refinement on a generated masked room."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from check_splat import digest, masked_project, run, snapshot


def report(path):
    return json.loads((path / 'run.json').read_bytes())


def checkpoint(path):
    data = (path / 'checkpoint.bspc').read_bytes()
    assert data[:8] == b'BSPLAT01' and hashlib.sha256(data[:-32]).digest() == data[-32:]
    size = int.from_bytes(data[8:16], 'little')
    return json.loads(data[16:16+size])


def interrupted(command, path, stop):
    with subprocess.Popen([*command, path, '--checkpoint-every', '237'],
                          stderr=subprocess.PIPE, text=True) as child:
        try:
            for line in child.stderr:
                if line.startswith(f'Saved step {stop} to '):
                    break
            else:
                raise AssertionError(f'did not reach step {stop}')
        finally:
            child.terminate()
    assert child.returncode and len(checkpoint(path)['training']) == stop
    assert not (path / 'run.json').exists() and not (path / 'model.ply').exists()


def compare(a, b):
    assert digest(a / 'model.ply') == digest(b / 'model.ply')
    left, right = report(a), report(b)
    for key in ('initial', 'training', 'density', 'final', 'active', 'sampling_blocked_per_window'):
        assert left[key] == right[key], key
    assert snapshot(a / 'final') == snapshot(b / 'final')


def check_filtered_preview(args, root, project):
    # The short smoke fits never reach a horizon with full filtering.
    train = [args.bsplat, 'train', project, '--backend', args.backend, '--size', '80',
             '--limit', '1536', '--max-splats', '1600', '--steps', '9000', '--detail',
             '--geometry', '--surface', '--clearance', '--min-child-px', '0.5', '--sh-degree', '2',
             '--checkpoint']
    direct, paused, restored = (root / name for name in ('filtered', 'filtered-pause', 'filtered-resume'))
    run(*train, direct)
    run(*train, paused, '--pause-after', '8301')
    saved = checkpoint(paused)
    assert saved['version'] == 9 and saved['recipe']['degree'] == 2 and saved['recipe']['filtered_detail']
    resume = [args.bsplat, 'resume', project, '--from']
    run(*resume, paused / 'checkpoint.bspc', restored)
    compare(direct, restored)
    assert digest(direct / 'checkpoint.bspc') == digest(restored / 'checkpoint.bspc')

    # Repeat an extension from the same completed checkpoint, interrupting the second one.
    extend = [*resume, direct / 'checkpoint.bspc', '--steps', '9200']
    polish, stop, end = (root / name for name in ('polished', 'polish-pause', 'polish-resume'))
    run(*extend, polish)
    run(*extend, stop, '--pause-after', '9101')
    run(*resume, stop / 'checkpoint.bspc', end)
    compare(polish, end)
    assert report(end)['resumed_at'] == 9101 and report(end)['steps'] == 9200
    assert digest(polish / 'checkpoint.bspc') == digest(end / 'checkpoint.bspc')


def check(args, root, degree):
    root.mkdir()
    project, photos, spec = masked_project(args.bsfm, root)
    original = snapshot(project)
    if degree == 3:
        check_filtered_preview(args, root, project)
    command = [args.bsplat, 'train', project, '--backend', args.backend, '--size', '80', '--limit', '1536',
               '--max-splats', '1600', '--steps', '700', '--geometry', '--detail', '--surface',
               '--clearance', '--limit-stretch', '--min-child-px', '0.5', '--sh-degree', str(degree)]
    base, stop, split, end = (root / name for name in ('base', 'stopped', 'split', 'end'))
    run(*command, base)
    uninterrupted = root / 'uninterrupted'
    run(*command, uninterrupted, '--checkpoint-every', '237')
    compare(base, uninterrupted)
    saved = checkpoint(uninterrupted)
    assert saved['recipe']['backend'] == args.backend and saved['recipe']['degree'] == degree
    assert saved['version'] == 9
    for key in ('regularized', 'local_color', 'filtered_detail'):
        assert saved['recipe'][key] and report(uninterrupted)[key]
    interrupted(command, stop, 474)
    before = snapshot(stop)
    resume = [args.bsplat, 'resume', project, '--from']
    source = stop / 'checkpoint.bspc'
    run(*resume, source, split, '--pause-after', '500', '--cache-mib', '0')
    assert checkpoint(split)['active'] > 1536 and not (split / 'run.json').exists()
    last = root / 'last'
    interrupted([*resume, split / 'checkpoint.bspc'], last, 700)
    run(*resume, last / 'checkpoint.bspc', end)
    compare(base, end)
    assert report(end)['resumed_at'] == 700
    assert checkpoint(last) == checkpoint(end)
    assert digest(end / 'checkpoint.bspc') == digest(uninterrupted / 'checkpoint.bspc')
    assert snapshot(stop) == before and snapshot(project) == original

    # An old center second moment is in different units. Leave it on the
    # original schedule even when resuming across the first subdivision.
    original_fit, paused, resumed = (root / name for name in ('classic', 'old', 'classic-resumed'))
    run(*command, original_fit, '--classic-detail')
    run(*command, paused, '--classic-detail', '--checkpoint', '--pause-after', '499')
    legacy = checkpoint(paused)
    assert legacy['version'] == (1 if args.backend == 'cpu' else 4 if degree else 3)
    assert 'regularized' not in legacy['recipe']
    run(*resume, paused / 'checkpoint.bspc', resumed)
    compare(original_fit, resumed)
    assert not report(resumed).get('regularized')

    if args.backend != 'cpu':
        # Cross two 2,048-row transfers, with a single Gaussian in the
        # last block. This also exercises a fit without geometry or growth.
        large, paused, restored = (root / name for name in ('large', 'paused', 'restored'))
        short = [args.bsplat, 'train', project, '--backend', args.backend,
                 '--limit', '4097', '--steps', '17', '--size', '64', '--checkpoint', '--sh-degree', str(degree)]
        run(*short, large)
        run(*short, paused, '--pause-after', '9')
        assert checkpoint(paused)['active'] == 4097
        run(*resume, paused / 'checkpoint.bspc', restored, '--cache-mib', '0')
        for name in ('checkpoint.bspc', 'model.ply'):
            assert digest(large / name) == digest(restored / name), name

    # There are no split rounds left at 701 steps. The final stage still
    # uses the structural loss when the capacity increases.
    fixed, changed = root / 'fixed', root / 'changed'
    run(args.bsplat, 'train', project, fixed, '--backend', args.backend, '--limit', '256', '--size', '32', '--detail',
        '--steps', '700', '--checkpoint', '--sh-degree', str(degree))
    run(*resume, fixed / 'checkpoint.bspc', changed, '--steps', '701', '--max-splats', '512')
    result = report(changed)
    assert result.get('sh_degree', 0) == degree
    assert result['planned_splats'] == 256 and result['max_splats'] == 512
    assert result['density'] == [] and result['loss'] == 'rgb_charbonnier_dssim'
    assert not result.get('regularized')
    assert [s['loss'] for s in result['training_stages']] == ['rgb_charbonnier', result['loss']]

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
    assert new['training_stages'][-1] == dict(completed=700, horizon=1100, capacity=1900,
                                             loss='rgb_charbonnier_dssim')
    # The first segment predates registration. Stop after the field has
    # been updated several times, then require exact continuation.
    registered, restored = root / 'registered', root / 'restored-registration'
    run(*resume, end / 'checkpoint.bspc', registered, '--steps', '1100', '--max-splats', '1900',
        '--pause-after', '1000')
    assert saved['registrations'] == 0
    assert checkpoint(registered)['registrations'] == new['train_views']
    state = registered / 'checkpoint.bspc'
    run(*resume, state, restored)
    compare(longer, restored)
    assert report(restored)['registration_rms_px'] == new['registration_rms_px'] > 0
    assert digest(longer / 'checkpoint.bspc') == digest(restored / 'checkpoint.bspc')
    # A valid checksum cannot make a nonfinite image shift usable.
    invalid = bytearray(state.read_bytes())
    invalid[-36:-32] = bytes.fromhex('0000c07f')
    invalid[-32:] = hashlib.sha256(invalid[:-32]).digest()
    broken = root / 'invalid-field.bspc'
    broken.write_bytes(invalid)
    run(*resume, broken, root / 'bad-field', reject='Invalid checkpoint displacement')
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
    cli.add_argument('--backend', choices=('cpu', 'metal', 'vulkan'), default='cpu')
    args = cli.parse_args()
    if args.backend == 'cpu':
        check(args, args.output, 3)
    else:
        args.output.mkdir()
        for degree in (0, 3):
            check(args, args.output / f'sh{degree}', degree)
