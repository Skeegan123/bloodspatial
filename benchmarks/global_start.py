"""Plan a single follow-up to a rotation-aware global_section replay.

Read only the native trial's diagnostics. Keep the native acceptance checks
and the original exposures. Newly requested views have no pose priors.
"""
import argparse
import hashlib
import json
from pathlib import Path


def plan(section, route, report):
    frames = section['frames']
    ids = [r['frame'] for r in route]
    n = len(ids)
    log = report['slam_route']
    if (n < 3 or len(frames) != n or ids != sorted(set(ids)) or ids != log['frames']
            or len(report['views']) != n):
        raise ValueError('Mismatched exposure sequence')
    for frame, view, k in zip(frames, report['views'], ids):
        if (frame['name'] != f'frame-{k:08d}' or frame['name'] != view['name']
                or frame['images'] != view['images'] or frame.get('masks', []) != view.get('masks', [])):
            raise ValueError('Mismatched source images or masks')
    if not section.get('walk_roll') or section['layout'] != 'separate':
        raise ValueError('Run the pilot with --roll on separate lens images')
    if (report['layout'] != section['layout'] or report['width'] != 2*section['width']
            or report['height'] != section['height']):
        raise ValueError('Mismatched X5 lens dimensions')
    if len(section['sensors']) != 2 or len(report['sensors']) != 2 or any(
            view.get(k) != v for camera, view in zip(section['sensors'], report['sensors'])
            for k, v in camera.items()):
        raise ValueError('Mismatched rig calibration')
    init = log['initialization']
    if not init.get('relative'):
        raise ValueError('This experiment requires a solver with relative start diagnostics')
    rel = init['relative']
    if init['status'] == 'accepted' or rel['status'] == 'accepted':
        return dict(reason='already accepted', add=[], resect=[])

    if not report.get('roll_requests'):
        raise ValueError('No rotated matching attempts in rejected pilot report')

    # A disputed first or last pivot has one camera on its outer side.
    # Let the native resection and held-image checks independently place it.
    defer = []
    joints = rel.get('joints') or {}
    if n > 3 and joints.get('disputed') and not (joints.get('boundary') or {}).get('accepted'):
        for q in joints.get('profile', []):
            # Mirror the mapper's definition of a disputed joint.
            if q['resolved'] < 3 or 2*q['consistent'] > q['resolved']:
                continue
            if q['slot'] not in (1, n-2):
                continue
            k = 0 if q['slot'] == 1 else n-1
            if route[k].get('relative_t') or route[k].get('metric_t'):
                defer.append(ids[k])

    # A cut at k is the gap immediately before camera k. Probe only one
    # pivot per contiguous weak stretch, preferring its lowest depth support.
    cuts = sorted(set(rel.get('weak_cuts') or []))
    weakest = ((rel.get('adjusted') or {}).get('depth') or {}).get('cut')
    # Early rejection occurs before adjusted-depth diagnostics exist.
    training = rel.get('training') or {}
    if not cuts and rel['status'] == 'weak starting geometry' and training.get('cut'):
        cuts = [training['cut']]
    runs = []
    for k in cuts:
        if not 0 < k < n:
            raise ValueError('Invalid cut index')
        if not runs or k != runs[-1][-1]+1:
            runs.append([])
        runs[-1].append(k)
    added = set()
    for run in runs:
        gaps = [k for k in run if ids[k]-ids[k-1] > 1]
        if gaps:
            k = max(gaps, key=lambda i: (i == weakest, ids[i]-ids[i-1]))
            # At a registration break, support the approach and departure
            # too. One bridge image can still leave a thin track on one side.
            views = report['views']
            broken = views[k-1]['registered'] != views[k]['registered']
            for gap in (k-1, k, k+1) if broken else (k,):
                if 0 < gap < n and ids[gap]-ids[gap-1] > 1:
                    added.add((ids[gap-1]+ids[gap])//2)
    return dict(reason=rel['status'], resect=defer, add=sorted(added))


def without_position(row):
    result = dict(row, metric_t=[], relative_t=[])
    result.pop('position_r', None)
    result.pop('position_origin', None)
    return result


def export(section, route, decision):
    frames = {r['frame']: f for r, f in zip(route, section['frames'], strict=True)}
    masked = any(f.get('masks') for f in frames.values())
    if decision['add'] and masked and any(f.get('masks') != f['images'] for f in frames.values()):
        raise ValueError('Adding exposures requires prepared X5 masks on every image or none')
    updated = {r['frame']: dict(r) for r in route}
    for k in decision['resect']:
        updated[k] = without_position(updated[k])
    for k in decision['add']:
        name = f'frame-{k:08d}'
        frames[k] = dict(name=name, images=[f'{name}-{lens}.png' for lens in (0, 1)])
        if masked:
            frames[k]['masks'] = frames[k]['images'].copy()
        updated[k] = dict(frame=k, span=None, r=[], metric_t=[], direct=None, check_rotation=[])
    ids = sorted(updated)
    return dict(rig=dict(section, frames=[frames[k] for k in ids]), indices=ids,
                candidate=[updated[k] for k in ids], decision=decision,
                control=[without_position(updated[k]) for k in ids])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('section', 'report', 'output'):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    rig = json.loads((args.section/'rig.json').read_bytes())
    route = (args.section/'corrected.json').read_bytes()
    report = json.loads(args.report.read_bytes())
    if report['slam_route']['sha256'] != hashlib.sha256(route).hexdigest():
        p.error('Report was produced with different pose priors')
    priors = json.loads(route)
    decision = plan(rig, priors, report)
    print(json.dumps(decision))
    if not decision['add'] and not decision['resect']:
        return
    files = export(rig, priors, decision)
    args.output.mkdir()
    for name, data in files.items():
        (args.output/(name+'.json')).write_text(json.dumps(data, allow_nan=False))


if __name__ == '__main__':
    main()
