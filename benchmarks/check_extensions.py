"""Verify ordered graph extensions against independent equidistant observations."""
import argparse
import json
import math
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import time

from check_fusion import boundaries, landmark
from process_stats import rss_command
from project_reader import BINARY, digest, fusion_points, require

TRACKS = 16384
POSITIONS = 240
EXTRA = 10


def point_at(k):
    return [(k%128-64)/40., (k//128-64)/40., 3.5+(k%13)/26.]


def make_graph(folder):
    def emit(name, value):
        path = folder/name
        path.write_text(json.dumps(value, separators=(",", ":"), allow_nan=False))
        return str(path)

    # World to rig, unit scale. The second half retraces the first.
    identity = [1., 0., 0., 0., 1., 0., 0., 0., 1.]
    poses = [dict(r=identity, t=[-1.5*math.sin(math.pi*i/(POSITIONS-1)), 0., 0.]) for i in range(POSITIONS)]
    frames = [dict(name=f"f{i}", images=[f"{i}.png"], masks=[]) for i in range(POSITIONS)]
    sensors = [dict(model="equidistant", f=100., cx=128., cy=128., max_angle_deg=90.)]
    base = dict(width=256, height=256, sensors=sensors, layout="separate",
                threshold_deg=.5, high_detail=False, adaptive=False)
    counts = [25]*POSITIONS
    points = []
    links = folder/"extensions.bin"
    with links.open("xb") as out:
        for k in range(TRACKS):
            xyz = point_at(k)
            initial = [k%20, 32+k%20, 65+k%20]
            obs = []
            for i in initial:
                x, y = project(xyz, poses[i])
                counts[i] += 1
                obs.append(dict(i=i, feature=k+25, sensor=0, x=x, y=y, u=x, v=y, error_deg=0.))
            points.append(dict(xyz=xyz, rgb=[74, 136, 198], obs=obs))
        # Later observations use the previous extension as their anchor.
        for step in range(EXTRA):
            for k, point in enumerate(points):
                target = 150+step*7+k%7
                anchor = k%20 if step == 0 else target-7
                x, y = project(point["xyz"], poses[target])
                out.write(struct.pack("<IIIIdd", anchor, k+25, target, k+25, x, y))
    views = [dict(**f, **poses[i], features=TRACKS+25, features_per_sensor=[TRACKS+25],
                  observations_per_sensor=[counts[i]], feature_key=f"{i:064x}", registered=True)
             for i, f in enumerate(frames)]
    sections = []
    for start, end in boundaries(POSITIONS):
        rows = [landmark(k, poses[start:end]) for k in range(25)]
        if start == 0:
            rig = emit("rig.json", dict(**base, frames=frames[:end]))
            rows.extend(points)
        path = emit(f"s{start}.json", dict(**base, schema=2, model="rig", threads=1, pair_window=5,
                    pairs=[], views=views[start:end], registered=end-start, points=rows))
        sections.append(dict(start=start, r=identity, t=[0., 0., 0.], scale=1., path=path))
    return emit("fusion.json", dict(poses=poses, sections=sections, rig=rig, extensions=str(links)))


def project(xyz, pose):
    # Continuous pixel coordinates, optical axis at (128, 128), y down.
    x, y, z = xyz
    x += pose["t"][0]
    radius = math.hypot(x, y)
    scale = 100*math.atan2(radius, z)/radius if radius else 0
    return 128+x*scale, 128+y*scale


def verify(out):
    seen = set()
    for j in range(len(boundaries(POSITIONS))):
        for p in fusion_points(out/f"points-{j}.json"):
            obs = p["obs"]
            k = obs[0]["feature"]-25
            require(k not in seen and -25 <= k < TRACKS, "Duplicated or unknown landmark")
            seen.add(k)
            require(all(o["error_deg"] < 1e-8 for o in obs), "Incorrect reprojection")
            if k >= 0:
                expected = [k%20, 32+k%20, 65+k%20]+[150+step*7+k%7 for step in range(EXTRA)]
                require(math.dist(point_at(k), p["xyz"]) < 1e-8, "Shifted landmark")
                require([o["i"] for o in obs] == expected and all(o["feature"] == k+25 for o in obs),
                        "Changed detection ownership")
    require(len(seen) == TRACKS+25, "Missing landmark")


def evaluate(name, binary, config, out, threads):
    env = dict(os.environ, BLOOD_THREADS=str(threads), OPENBLAS_NUM_THREADS="1")
    with rss_command([binary, "fuse", config, out]) as (args, peak):
        start = time.monotonic()
        with subprocess.Popen(args, env=env) as child:
            _, status, usage = os.wait4(child.pid, 0)
            wall = time.monotonic()-start
            child.returncode = os.waitstatus_to_exitcode(status)
            require(child.returncode == 0, "Fusion failed")
        rss = peak(usage)
    s = json.loads((out/"summary.json").read_bytes())
    require(s["extensions"]["accepted"] == TRACKS*EXTRA and s["points"] == TRACKS+25 and
            s["observations"] == TRACKS*(EXTRA+3)+25*POSITIONS, "Changed extension support")
    files = {p.name: digest(p) for p in out.iterdir()}
    print(json.dumps(dict(build=name, threads=threads, seconds=wall, peak_bytes=rss,
                          output_bytes=sum(p.stat().st_size for p in out.iterdir()), extensions=s["extensions"])))
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    after = args.binary.resolve(strict=True)
    before = (args.baseline or args.binary).resolve(strict=True)
    require(args.repeat >= 1 and args.threads >= 1, "Positive threads and repeat count required")
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        cfg = make_graph(root)
        ref = evaluate("reference", before, cfg, root/"reference", 1)
        verify(root/"reference")
        for i in range(args.repeat):
            runs = [("before", before), ("after", after)] if args.baseline else [("after", after)]
            if i%2:
                runs.reverse()
            for name, binary in runs:
                with TemporaryDirectory(dir=root) as d:
                    result = evaluate(name, binary, cfg, Path(d)/"out", args.threads)
                    require(result == ref, f"Changed {name} fusion files")


if __name__ == "__main__":
    main()
