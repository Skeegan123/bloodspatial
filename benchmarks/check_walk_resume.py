"""SIGKILL the owned synthetic walk group, restart and compare with a clean solve."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
import time

import room
import room_video


def interrupt(args, ready):
    with subprocess.Popen(args, start_new_session=True) as child:
        try:
            deadline = time.monotonic() + 120
            while not ready():
                assert child.poll() is None, 'solver exited before the checkpoint'
                assert time.monotonic() < deadline, 'checkpoint timed out'
                time.sleep(.002)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
    assert child.returncode == -signal.SIGKILL


def check(binary, root, shared=False):
    video, frames = root/'walk.insv', root/'frames'
    room.generate(frames, prefix=14, clock=True)
    room_video.make(video, frames, range(14))
    flags = ['--fixed-interval', '--live', '--step', '1', '--size', '512', '--mask', 'none',
             '--decoder', 'cpu', '--threads', str(min(3, os.cpu_count() or 1)), '--backend', 'cpu']
    clean, dest = root/'clean', root/'interrupt'
    command = [binary, 'walk', video]
    resume = [*command, dest, '--resume']
    subprocess.run([*command, clean, *flags], check=True)
    if shared:
        (root/'.studio-building.json').write_text('{"format":"studio/building/1"}')
    cache = dest/'recovery/cache'
    interrupt([*command, dest, *flags], lambda: (dest/'recovery/batch-0.json').exists())
    frame = min((dest/'prepared/frames').glob('*.png'))
    if shared:
        assert frame.samefile(clean/'prepared/frames'/frame.name)
    frame_stamp = frame.stat()
    interrupt(resume, lambda: any(f.stat().st_size < 50000 for f in cache.glob('*.bin')))
    index = dest/'project/project.json'
    initial = index.read_bytes()
    (cache/'.incomplete').write_bytes(b'unfinished cache write')
    selection = dest/'selected.json'
    saved = selection.read_bytes()
    selection.write_bytes(b'[0,1]')
    assert subprocess.run(resume).returncode
    selection.write_bytes(saved)
    prep = dest/'prepared/preparation.json'
    stamp = prep.stat()
    assert frame.stat().st_ino == frame_stamp.st_ino and frame.stat().st_mtime_ns == frame_stamp.st_mtime_ns
    other = root/'other.insv'
    other.write_bytes(video.read_bytes())
    assert subprocess.run([binary, 'walk', other, dest, '--resume']).returncode
    assert subprocess.run([*resume, '--step', '2']).returncode
    assert index.read_bytes() == initial
    interrupt(resume, lambda: any((dest/'sections').glob('*.receipt')))
    assert index.read_bytes() == initial
    section, = (dest/'sections').glob('*.json')
    assert json.loads(section.read_bytes())['lens_pairs_reused'] > 0
    section_stamp = section.stat()
    interrupt(resume, lambda: any((dest/'sections').glob('*.alignment')))
    assert index.read_bytes() == initial
    result = subprocess.run(resume, check=True, stderr=subprocess.PIPE, text=True)
    assert 'verified global track decision' in result.stderr, result.stderr
    assert prep.stat().st_mtime_ns == stamp.st_mtime_ns and prep.stat().st_ino == stamp.st_ino
    assert section.stat().st_ino == section_stamp.st_ino
    report = json.loads((dest/'measurements.json').read_bytes())
    assert report['attempts'][0]['solves'][0]['reused']
    assert report['registered'] == 14 and report['status'] == 'accepted'
    accepted = index.read_bytes()
    assert subprocess.run(resume).returncode and index.read_bytes() == accepted
    # Simulate the narrow gap between committing the index and marking
    # the walk complete. Replaying publication must preserve the head.
    (dest/'recovery/complete').rename(dest/'recovery/after-publication')
    subprocess.run(resume, check=True)
    assert index.read_bytes() == accepted
    models = []
    for walk in (clean, dest):
        subprocess.run([binary, 'spatial', 'verify', walk/'project'], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([binary, 'spatial', 'export', walk/'project', walk/'run.json'], check=True, stdout=subprocess.DEVNULL)
        models.append(json.loads((walk/'run.json').read_bytes()))
    for name in ('views', 'points', 'tracks3', 'p95_deg'):
        assert models[0][name] == models[1][name], name
    if not shared:
        # Resume full resolution before decoding and again from the first
        # completed batch. The synthetic source is smaller than the full cap.
        full = root/'full'
        policy = ['full' if v == '512' else v for v in flags]
        restart = [*command, full, '--resume']
        interrupt([*command, full, *policy], lambda: (full/'recovery/request.json').exists())
        assert json.loads(json.loads((full/'recovery/request.json').read_bytes())['data'])['size'] == room.SIDE
        interrupt(restart, lambda: (full/'recovery/batch-0.json').exists())
        matching = full/'recovery/cache'
        interrupt(restart, lambda: any(matching.glob('*.bin')))
        result = subprocess.run(restart, env=dict(os.environ, BSFM_STUDIO_PROGRESS='1', BSFM_STUDIO_CACHE_BYTES='0'),
                                check=True, capture_output=True)
        assert not list(matching.glob('*.bin'))
        assert json.loads((full/'prepared/preparation.json').read_bytes())['lens_size'] == room.SIDE

        # A terminal solve failure must survive another resume unchanged.
        still = root/'still.insv'
        room_video.make(still, frames, [0]*14)
        failed = root/'rejected'
        attempt = [binary, 'walk', still, failed]
        interrupt([*attempt, *flags, '--retries', '0'], lambda: (failed/'recovery/batch-0.json').exists())
        assert subprocess.run([*attempt, '--resume'], capture_output=True).returncode
        evidence = failed/'measurements.json'
        rejected = evidence.read_bytes()
        assert json.loads(rejected)['status'] == 'rejected' and json.loads(rejected)['error']
        assert not list((failed/'recovery/cache').glob('*.bin'))
        assert subprocess.run([*attempt, '--resume'], capture_output=True).returncode
        assert evidence.read_bytes() == rejected

    # Keep the path, inode, size and modification time. An in-place edit
    # must still invalidate recovery via the generation or change stamp.
    changed = root/'changed'
    interrupt([*command, changed, *flags], lambda: (changed/'recovery/batch-0.json').exists())
    stamp = video.stat()
    with video.open('r+b') as stream:
        stream.seek(-1, os.SEEK_END)
        last = stream.read(1)
        stream.seek(-1, os.SEEK_END)
        stream.write(bytes([last[0] ^ 1]))
    os.utime(video, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    refused = subprocess.run([*command, changed, '--resume'], capture_output=True, text=True)
    assert refused.returncode and 'Cannot resume' in refused.stderr, refused.stderr
    print('SIGKILL recovery matched uninterrupted cameras, points, tracks and angular error')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--shared', action='store_true', help='interrupt a run using a previous capture’s lens pairs')
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.binary.resolve(), Path(tmp).resolve(), args.shared)
