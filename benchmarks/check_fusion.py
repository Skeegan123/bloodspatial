"""Check native fusion and archive indexing beyond 4,096 positions without a video.

The solver never sees the images. One blank PNG stands in for every exposure so
that a normal project import can publish and verify the fused landmarks.
"""
import argparse
from itertools import chain
import json
import math
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image

from project_reader import BINARY, Project, fusion_points, require

SECTION, OVERLAP = 192, 48


def boundaries(count):
    """Cover the walk with nearly equal windows sharing OVERLAP positions."""
    windows = math.ceil((count-OVERLAP)/(SECTION-OVERLAP))
    step = (count-OVERLAP)/windows
    return [(round(i*step), round((i+1)*step)+OVERLAP) for i in range(windows)]


def project(xyz, pose):
    # Continuous pixel coordinates, optical axis at (128, 128), y down.
    x, y, z = xyz
    x += pose["t"][0]
    radius = math.hypot(x, y)
    scale = 100*math.atan2(radius, z)/radius if radius else 0
    return 128+x*scale, 128+y*scale


def landmark(k, poses):
    # Stationary grid, moving equidistant camera. Project in continuous
    # pixel coordinates about (128,128), with x right, y down and z forward.
    xyz = [k%5-2., k//5-2., 3.]
    obs = []
    for i, pose in enumerate(poses):
        u, v = project(xyz, pose)
        obs.append(dict(i=i, feature=k, sensor=0, x=u, y=v, u=u, v=v, error_deg=0.))
    return dict(xyz=xyz, rgb=[95, 111, 130], obs=obs)


def check(root, binary, count, graph=False):
    def emit(name, value):
        path = root/name
        path.write_text(json.dumps(value))
        return str(path)

    rotation = [1., 0., 0., 0., 1., 0., 0., 0., 1.]
    poses = [dict(r=rotation, t=[-1.5*math.sin(i*.024), 0., 0.]) for i in range(count)]
    frames = [dict(name=f"f{i}", images=[f"{i}.png"], masks=[]) for i in range(count)]
    views = [dict(**f, **poses[i], features=25, features_per_sensor=[25], observations_per_sensor=[25],
                  feature_key=f"{i:064x}", registered=True) for i, f in enumerate(frames)]
    sensors = [dict(model="equidistant", f=100., cx=128., cy=128., max_angle_deg=90.)]
    base = dict(width=256, height=256, sensors=sensors, layout="separate",
                threshold_deg=.5, high_detail=False, adaptive=False)
    header = dict(**base, schema=2, model="rig", threads=1, pair_window=5, pairs=[])
    sections = []
    windows = boundaries(count)
    a, b = windows[len(windows)//2]
    split = (a+b)//2  # Interior of one window, clear of both overlaps.
    for start, end in windows:
        if not start:
            rig = emit("rig.json", dict(**base, frames=frames[:end]))
        points = [landmark(k, poses[start:end]) for k in range(25)]
        if graph and start < split < end:
            # Leave two disjoint owners for the last landmark. Only the
            # global link below can restore the original continuous track.
            p = points.pop()
            cut = split-start
            points.extend([dict(p, obs=p["obs"][:cut]), dict(p, obs=p["obs"][cut:])])
        path = emit(f"s{start}.json", dict(**header, views=views[start:end], registered=end-start, points=points))
        sections.append(dict(start=start, r=rotation, t=[0., 0., 0.], scale=1., path=path))

    request = dict(poses=poses, sections=sections, rig=rig)
    if graph:
        links = root/"links.bin"
        with links.open("xb") as f:
            # Merge, repeat, try a conflicting track, then probe an absent ID.
            for target in [24, 24, 0, (1 << 32)-1]:
                f.write(struct.pack("<IIII", 0, 24, count-1, target))
            # Touch every measured detector. After the merge, both ends
            # of every adjacent link must resolve to the same owner.
            for i in range(count-1):
                for k in range(25):
                    f.write(struct.pack("<IIII", i, k, i+1, k))
        request["links"] = str(links)
    config = emit("fusion.json", request)
    out = root/"fused"
    subprocess.run([binary, "fuse", config, out], check=True)
    summary = json.loads((out/"summary.json").read_bytes())
    if graph:
        adjacent = 25*(count-1)
        require(summary["graph"] == dict(candidates=adjacent+4, merged=1, redundant=adjacent+1,
                                         conflicts=1, missing=1, rejected=0),
                "Changed graph merge, conflict or missing detector handling")
    require(summary["points"] == summary["tracks3"] == 25 and summary["observations"] == 25*count,
            "Fusion lost or split a landmark")
    report = dict(**header, views=views, registered=count, tracks3=summary["tracks3"], walk={})
    fused = list(chain.from_iterable(fusion_points(out/f"points-{i}.json") for i in range(len(sections))))
    emit("run.json", dict(report, points=fused))
    images = root/"images"
    images.mkdir()
    blank = root/"blank.png"
    Image.new("L", (256, 256)).save(blank)
    for f in frames:
        os.link(blank, images/f["images"][0])
    project = root/"project"
    full = emit("full.json", dict(**base, frames=frames))
    for command in (["init", project, full, images, "--run", root], ["verify", project]):
        subprocess.run([binary, "spatial", *command], check=True, stdout=subprocess.DEVNULL)
    with Project(project) as w:
        archive = w.archive(w.latest)
        archive.audit()
        require(min(archive.summary["crossing3"]) == 25, "Lost support across a cut")
        saved = list(archive.points())
    require(saved == fused, "The archive changed a fused landmark")
    errors = sorted(o["error_deg"] for p in saved for o in p["obs"])
    p95 = errors[math.ceil(.95*len(errors))-1]
    require(len(saved) == 25 and p95 < 1e-8, "Lost or distorted a landmark")
    for point in saved:
        require(len(point["obs"]) == count and all(o["i"] == i for i, o in enumerate(point["obs"])),
                "Changed measurement slots")
    print(json.dumps(dict(positions=count, joins=len(summary["joins"]), tracks=len(saved),
                          observations=summary["observations"], p95_deg=p95)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--graph", action="store_true", help="Require a graph link to rejoin one split track")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp).resolve(), args.binary.resolve(strict=True), 4097, args.graph)
