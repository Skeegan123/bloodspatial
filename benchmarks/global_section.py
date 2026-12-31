"""Export paired native solver inputs for one calibrated slice of a global replay."""
import argparse
import json
from pathlib import Path

from global_slam import input_id, tracking


def section(rig, track, result, start, stop, relative):
    if result['input_id'] != input_id(rig, track):
        raise ValueError("Global result belongs to different tracking or calibration inputs")
    ids, spans, _, _ = tracking(track, rig)
    if not 0 <= start < stop <= len(ids):
        raise ValueError("Expected a nonempty half-open range of selected frames")
    views = {v['frame']: v for v in track['views']}
    if [v['frame'] for v in result['poses']] != [k for k, span in zip(ids, spans) if span >= 0]:
        raise ValueError("Global result does not match the prepared exposure IDs")
    adjusted = {v['frame']: v for v in result['poses']}
    measured = {m['anchor'] for m in track['submaps'] if m['scale_source'] == 'visual-inertial'}
    raw, corrected = [], []
    for k in ids[start:stop]:
        view = views[k]
        if (view['submap'] not in measured or k not in adjusted or
                view['span'] != views[ids[start]]['span'] or
                view['state'] not in ('tracked', 'bootstrap', 'recovered')):
            raise ValueError("Pick a section within one continuous visual-inertial span")
        for rows, pose in ((raw, view), (corrected, adjusted[k])):
            row = dict(frame=k, span=view['span'], direct=None, check_rotation=[],
                       r=pose['r'] if view['reliable'] or view['rotation_only'] else [],
                       metric_t=pose['t'] if view['reliable'] else [])
            if relative:
                row['relative_t'] = pose['t']
                if not row['r']:
                    row['position_r'] = pose['r']
            rows.append(row)
    return dict(rig=dict(rig, frames=rig['frames'][start:stop]), raw=raw, corrected=corrected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('prepared', 'keyframes', 'result', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('start', type=int)
    parser.add_argument('stop', type=int)
    parser.add_argument('--roll', action='store_true', help='Try rotated descriptors on weak pairs')
    parser.add_argument('--relative', action='store_true', help='For solvers accepting relative_t')
    args = parser.parse_args()
    files = section(json.loads((args.prepared/'rig.json').read_text()),
                    json.loads(args.keyframes.read_text()), json.loads(args.result.read_text()),
                    args.start, args.stop, args.relative)
    if args.roll:
        files['rig']['walk_roll'] = True
    args.output.mkdir()
    for name, data in files.items():
        (args.output/(name+'.json')).write_text(json.dumps(data, allow_nan=False))
