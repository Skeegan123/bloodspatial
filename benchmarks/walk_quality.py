"""Apply the same angle, track-length and coverage checks to saved X5 walk models."""
import argparse
from functools import partial
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.sparse import csr_matrix

from geometry import sensor_poses
from match_compare import image_index, source_rate, summarize
from project_reader import Project, require
from quality import Cloud, score, sparse_model


def measured_support(cloud, point, slots, cells, eligible, *, frames=None, fps=None):
    """Count distinct point/position measurements surviving the per-ray test.

    Returning to the start can give the first and last rays almost no parallax.
    Require three positions and a useful baseline between any two of them.
    """
    xyz, centers, lenses = cloud.xyz, cloud.centers, len(cloud.cameras)
    n = len(centers)//lenses
    rows = np.flatnonzero(eligible)
    key = point[rows]*n + slots[rows]//lenses
    times = np.unique(key)
    enough = np.bincount(times//n, minlength=len(xyz)) >= 3
    rows = rows[enough[point[rows]]]
    rows = rows[np.argsort(point[rows], kind="stable")]
    ids, sensor = point[rows], slots[rows]
    rays = xyz[ids]-centers[sensor]
    rays /= np.linalg.norm(rays, axis=1, keepdims=True)
    ok = np.zeros(len(xyz), dtype=bool)
    # Check successive separations within each track. Stop testing the whole
    # track as soon as one pair of different rig times spans 2 to 178 degrees.
    left = np.arange(len(rows))
    offset = 1
    while len(left):
        left = left[left+offset < len(rows)]
        left = left[ids[left] == ids[left+offset]]
        right = left + offset
        dot = np.einsum("ij,ij->i", rays[left], rays[right])
        useful = (sensor[left]//lenses != sensor[right]//lenses) & (np.abs(dot) <= np.cos(np.radians(2)))
        ok[ids[left[useful]]] = True
        left = left[~ok[ids[left]]]
        offset += 1
    supported = times[ok[times//n]]
    result = dict(points=int(ok.sum()), point_positions=len(supported),
                  cells=len(np.unique(cells[rows[ok[ids]]])))
    if fps is not None:
        require(len(frames) == n, "Mismatched support timestamps")
        counts = np.bincount(supported//n, minlength=len(xyz))
        ptr = np.r_[0, counts[counts > 0].cumsum()]
        tracks = csr_matrix((np.ones(len(supported), np.int32), supported % n, ptr),
                            shape=(int(ok.sum()), n))
        info, _ = summarize(frames, tracks, None, frames, fps)
        result.update(at_least_20=info["cloud"]["all"]["at_least_20"],
                      two_each_side_60s=info["two_each_side_60s"])
    return result


def read_project(project):
    with Project(project) as w:
        rev = w.revision(w.latest)
        arc = w.archive(w.latest)
        spec, capture = w.spec(rev), w.capture(rev)
        w.check_masks(rev)
    require(arc.header["registered"] == len(spec["frames"]) and len(spec["sensors"]) == 2,
            "Expected a registered dual-lens walk")
    rotations, centers = sensor_poses(arc.header)
    xyz = np.empty((arc.count, 3))
    obs = np.empty((arc.observations, 4))
    row = 0
    for i, point in enumerate(arc.points()):
        xyz[i] = point["xyz"]
        for o in point["obs"]:
            s = o["sensor"]
            obs[row] = i, 2*o["i"]+s, o["x"]-s*spec["width"], o["y"]
            row += 1
    require(row == len(obs), "Incomplete archive")
    return Cloud(np.array(rotations), np.array(centers), arc.header["sensors"], xyz, obs), spec, capture


def blood(project):
    cloud, spec, capture = read_project(project)
    samples = capture["lenses"]
    timing = measured_support
    # Image imports can lack a video clock. If present, use actual sample
    # times so variable-rate video retains its real gaps too.
    first = samples[0][0]
    if first["time_base"] and all(lens["source"] == first["source"]
          and lens["time_base"] == first["time_base"] and lens["pts"] is not None
          and lens["pts"] == row[0]["pts"] for row in samples for lens in row):
        ticks = np.array([row[0]["pts"] for row in samples])
        numerator, denominator = first["time_base"]
        if np.all(np.diff(ticks) > 0):
            timing = partial(measured_support, frames=ticks, fps=denominator/numerator)
    return score(cloud, spec, project, penalize_invalid=True, support_report=timing)


def spirula(run, inputs=None, returns=None):
    if inputs is None:
        inputs = run/"inputs"
    sparse = run/"result"/"sparse"
    with (sparse/"0"/"images.bin").open("rb") as f:
        frames, _ = image_index(f, None)
    slots, rig = {}, []
    photos = list((inputs/"images"/"cam0").iterdir())
    names = {int(p.stem): p.name for p in photos}
    require(len(photos) == len(names), "Duplicate input timestamps")
    for frame in frames:
        images = [f"cam{i}/{names[frame]}" for i in range(2)]
        for name in images:
            slots[name] = len(slots)
        masks = [n if n.endswith(".png") else n+".png" for n in images]
        rig.append(dict(images=images, masks=masks))
    with Image.open(photos[0]) as image:
        spec = dict(sensors=[None, None], width=image.width, height=image.height, frames=rig)
    cloud = sparse_model(sparse, spec, slots, component=0)
    timing = measured_support
    if returns:
        model, rig_spec, capture = read_project(returns)
        fps = source_rate(capture["lenses"])
        timing = partial(measured_support, frames=frames, fps=fps)
    result = dict(score(cloud, spec, inputs, feature_gray=True, penalize_invalid=True, support_report=timing),
                  positions_outside_main=len(photos)-len(frames))
    if returns:
        from return_fit import check
        result["return_fit"], result["reverse_return_fit"] = check(
            model, rig_spec, capture, frames, cloud, inputs, spec, fps)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    which = cli.add_mutually_exclusive_group(required=True)
    which.add_argument("--project", type=Path, help="Blood walk project")
    which.add_argument("--spirula", type=Path, help="Run directory containing result/sparse")
    cli.add_argument("--inputs", type=Path, help="Original Spirula input tree if the model was solved elsewhere")
    cli.add_argument("--check-returns", type=Path, metavar="PROJECT",
                     help="Test return pixels from both models against both fixed camera trajectories")
    args = cli.parse_args()
    if (args.inputs or args.check_returns) and not args.spirula:
        cli.error("--inputs and --check-returns require --spirula")
    result = blood(args.project) if args.project else spirula(args.spirula, args.inputs, args.check_returns)
    print(json.dumps(result, indent=2, allow_nan=False))
