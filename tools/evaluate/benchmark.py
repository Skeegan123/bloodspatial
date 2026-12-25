"""Replay pinned CPU fixtures on macOS or Linux. Score outside the timed processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import time

import score


def timed(command, log, partial=False):
    args = [str(value) for value in command]
    with log.open("xb") as stream:
        redirect = [(os.POSIX_SPAWN_DUP2, stream.fileno(), fd) for fd in (1, 2)]
        start = time.perf_counter()
        pid = os.posix_spawn(args[0], args, os.environ, file_actions=redirect)
        _, status, usage = os.wait4(pid, 0)
        elapsed = time.perf_counter() - start
    code = os.waitstatus_to_exitcode(status)
    if code != 0 and not (partial and code == 3):
        raise RuntimeError(f"Exit {code}, see {log}")
    rss = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return dict(argv=args, seconds=elapsed, peak_bytes=rss, status=code)


def colmap(exe, scene, images, out):
    import colmap_reference
    import pycolmap

    sparse = out / "sparse"
    sparse.mkdir()
    source = score.manifest(scene)
    k = source["calibration"]
    params = ",".join(str(k[key]) for key in ("fx", "fy", "cx", "cy"))
    common = ["--database_path", out / "db.db", "--default_random_seed", 3571]
    stages = [
        ["feature_extractor", *common, "--image_path", images, "--ImageReader.single_camera", 1,
         "--ImageReader.camera_model", "PINHOLE", "--ImageReader.camera_params", params,
         "--FeatureExtraction.max_image_size", int(k["width"] * source["working_scale"]),
         "--FeatureExtraction.num_threads", -1, "--FeatureExtraction.use_gpu", 0,
         "--SiftExtraction.max_num_features", 8192, "--SiftExtraction.first_octave", -1],
        ["exhaustive_matcher", *common, "--FeatureMatching.num_threads", -1,
         "--FeatureMatching.use_gpu", 0],
        ["mapper", *common, "--image_path", images, "--output_path", sparse,
         "--Mapper.min_model_size", 2, "--Mapper.num_threads", -1, "--Mapper.random_seed", 3571,
         "--Mapper.ba_refine_focal_length", 0, "--Mapper.ba_refine_principal_point", 0,
         "--Mapper.ba_refine_extra_params", 0, "--Mapper.ba_use_gpu", 0],
    ]
    times = [timed([exe, *args], out / f"{args[0]}.log") for args in stages]
    models = [pycolmap.Reconstruction(path) for path in sorted(sparse.iterdir()) if path.is_dir()]
    if not models:
        raise RuntimeError(f"No reconstruction, see {out / 'mapper.log'}")
    best = max(models, key=lambda m: m.num_reg_images())
    return times, colmap_reference.score_model(best, scene)


def blood(exe, scene, images, out):
    path = out / "result"
    command = [exe, score.DATASETS / f"{scene}.json", images, path]
    stage = timed(command, out / "bsfm.log", partial=True)
    run = json.loads((path / "run.json").read_bytes())
    result = score.score(run, score.references(scene), scene)
    result.update({k: v for k, v in run.items() if k.endswith("_ms")})
    return [stage], result


def replay(scene, args):
    images = score.local(scene) / "images"
    expected = score.manifest(scene)["images"]
    if set(p.name for p in images.iterdir() if not p.name.startswith(".")) != set(expected):
        raise ValueError(f"Unexpected or missing inputs in {images}")
    for name, sha in expected.items():
        if hashlib.sha256((images / name).read_bytes()).hexdigest() != sha:
            raise ValueError(f"Modified input {images / name}")
    records = []
    for i in range(0 if args.trials > 1 else 1, args.trials + 1):
        out = args.output / scene / str(i)
        out.mkdir(parents=True)
        if args.colmap:
            stages, result = colmap(args.colmap, scene, images, out)
        else:
            stages, result = blood(args.binary, scene, images, out)
        dest = out if args.colmap else out / "result"
        (dest / "scores.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
        record = {k: v for k, v in result.items() if not k.endswith("_pairs")}
        record.update(seconds=sum(s["seconds"] for s in stages),
                      peak_mib=max(s["peak_bytes"] for s in stages) / 2**20, stages=stages)
        (out / "measurement.json").write_text(json.dumps(record, indent=2, allow_nan=False) + "\n")
        print(f"{scene} {i or 'warmup'}  {result['registered']}/{len(expected)} views  "
              f"{result['points']} points  {result['tracks3']} in 3+  "
              f"{record['seconds']:.3f} s  {record['peak_mib']:.1f} MiB", flush=True)
        if i:
            records.append(record)
    medians = {k: statistics.median(r[k] for r in records) for k in records[0]
               if all(type(r[k]) in (int, float) for r in records)}
    return dict(passed=all(r["passed"] for r in records), medians=medians, trials=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for measurements and model files")
    engine = parser.add_mutually_exclusive_group()
    engine.add_argument("--binary", type=Path, default=Path("bin/bsfm"))
    engine.add_argument("--colmap", type=Path, help="Use the native COLMAP 4.2.1 executable")
    parser.add_argument("--dataset", choices=score.SCENES, help="Default is all fixtures")
    parser.add_argument("--trials", type=int, default=1, help="Multiple trials include an extra warmup")
    args = parser.parse_args()
    if args.trials < 1 or sys.platform not in ("darwin", "linux"):
        parser.error("Use macOS or Linux and a positive trial count")
    exe = args.colmap or args.binary
    summary = dict(platform=platform.platform(), executable=str(exe), bytes=exe.stat().st_size,
                   sha256=hashlib.sha256(exe.read_bytes()).hexdigest(), scenes={})
    args.output.mkdir(parents=True)
    for scene in [args.dataset] if args.dataset else score.SCENES:
        summary["scenes"][scene] = replay(scene, args)
        (args.output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    return 0 if all(s["passed"] for s in summary["scenes"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
