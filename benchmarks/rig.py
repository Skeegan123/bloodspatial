#!/usr/bin/env python3
"""Time and independently score sparse reconstruction of a dual-Mei rig.

Each invocation requires a new private output directory. See benchmarks/README.md
for dependencies, pairing protocols, measurement boundaries and scoring limits.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time

from process_stats import rss_command


ROOT = Path(__file__).resolve().parents[1]


def arguments():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("spec", type=Path, help="ordered rig.json with separate PNG lens images")
    p.add_argument("images", type=Path, help="image directory containing optional masks/")
    p.add_argument("output", type=Path, help="new comparison directory, never reused")
    p.add_argument("--engines", choices=["blood", "colmap", "spirula"], nargs="+", default=["blood"])
    p.add_argument("--protocol", choices=["matched", "recommended"], default="matched",
                   help="same local pairs, or each engine's video search policy (default matched)")
    p.add_argument("--window", type=int, default=5, help="temporal window, Blood only under recommended")
    p.add_argument("--binary", action="append", help="Blood executable, repeat for multiple builds (bin/bsfm)")
    p.add_argument("--legacy-cpu", metavar="PATH",
                   help="also measure an earlier CPU-only Blood build that lacks --backend")
    p.add_argument("--backend", choices=["cpu", "metal", "vulkan", "auto"], action="append",
                   help="repeat for each Blood backend to compare, omit for legacy binaries")
    p.add_argument("--extra-arg", action="append", default=[],
                   help="one extra Blood CLI token, repeat as --extra-arg=--flag --extra-arg=value")
    p.add_argument("--colmap", default="colmap", help="COLMAP CLI path (CPU)")
    p.add_argument("--colmap-rig", choices=["fixed", "refine", "both"],
                   help="COLMAP relative pose adjustment, default fixed for matched and refine for recommended")
    p.add_argument("--spirula", default="spirula", help="Spirula CLI path")
    p.add_argument("--spirula-pairs", choices=["auto", "sequential"],
                   help="recommended only, keep Spirula's automatic policy or request video neighbors with loop closure")
    p.add_argument("--archive", type=Path, help="fixed NPZ of independently matched sensor bearings")
    p.add_argument("--truth", type=Path, help="NPZ of true sensor poses and optional room bounds, for scoring only")
    p.add_argument("--start", type=int, default=0, help="first manifest position (zero-based)")
    p.add_argument("--count", type=int, help="contiguous frame count, default through end")
    p.add_argument("--threads", type=int, default=8, help="CPU thread setting, default 8")
    p.add_argument("--warmup", type=int, default=0, help="untallied rounds per variant, default 0")
    p.add_argument("--repeat", type=int, default=1, help="measured rounds per variant, default 1")
    p.add_argument("--timeout", type=float, default=1800, help="seconds per reconstruction, default 1800")
    p.add_argument("--label", default="", help="build provenance or experiment note recorded verbatim")
    args = p.parse_args()
    if (args.start < 0 or not 1 <= args.window <= 63 or args.threads < 1 or args.repeat < 1
            or args.warmup < 0 or not 0 < args.timeout < math.inf):
        p.error("Invalid frame range, window, thread count, trial count or timeout")
    if len(set(args.engines)) != len(args.engines):
        p.error("Duplicate engine")
    if "colmap" not in args.engines and args.colmap_rig:
        p.error("--colmap-rig requires the colmap engine")
    if args.spirula_pairs and ("spirula" not in args.engines or args.protocol != "recommended"):
        p.error("--spirula-pairs requires the spirula engine and --protocol recommended")
    if "blood" not in args.engines and (args.binary or args.backend or args.legacy_cpu or args.extra_arg):
        p.error("Blood options require the blood engine")
    if args.legacy_cpu and not args.backend:
        args.backend = ["cpu"]
    if any(x.split("=")[0] in ("--cache", "--window", "--backend") for x in args.extra_arg):
        p.error("Cache reuse and overriding the window or backend through extra arguments are disallowed")
    if sys.platform not in ("darwin", "linux"):
        p.error("The process accounting implementation requires macOS or Linux")
    for key in ("spec", "images", "output", "archive", "truth"):
        if getattr(args, key):
            setattr(args, key, getattr(args, key).resolve())
    return args


def probe(argv, cwd=None):
    result = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=15, check=True)
    return result.stdout.strip()


def environment(external):
    import numpy
    import PIL

    versions = dict(python=platform.python_version(), numpy=numpy.__version__, pillow=PIL.__version__)
    if external:
        import scipy
        import pycolmap
        versions.update(scipy=scipy.__version__, pycolmap=pycolmap.__version__)
    host = dict(os=platform.system(), release=platform.mac_ver()[0] or platform.release(),
                machine=platform.machine(), logical_cpus=os.cpu_count())
    if sys.platform == "darwin":
        for key, sysctl in (("processor", "machdep.cpu.brand_string"), ("ram_bytes", "hw.memsize")):
            try:
                host[key] = probe(["sysctl", "-n", sysctl])
                if key == "ram_bytes":
                    host[key] = int(host[key])
            except (OSError, subprocess.SubprocessError):
                host[key] = None
    else:
        host["ram_bytes"] = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                host["processor"] = line.split(":", 1)[1].strip()
                break
    try:
        # A copy of the harness may sit inside an unrelated repository.
        top = Path(probe(["git", "rev-parse", "--show-toplevel"], ROOT)).resolve()
        checkout = dict(commit=probe(["git", "rev-parse", "HEAD"], ROOT),
                        dirty=bool(probe(["git", "status", "--porcelain"], ROOT))) if top == ROOT else None
    except (OSError, subprocess.SubprocessError):
        checkout = None
    workspace = ROOT / "workspace.blood"
    pin = re.search(r'toolchain:\s*"([^"]+)"', workspace.read_text()) if workspace.is_file() else None
    return dict(host=host, versions=versions, checkout=checkout, blood_toolchain_pin=pin[1] if pin else None)


def variants(args):
    from engines import digest

    result = {}
    for engine in args.engines:
        binaries = (args.binary or ["bin/bsfm"]) if engine == "blood" else [getattr(args, engine)]
        backends = (args.backend or [None]) if engine == "blood" else [None]
        builds = [(engine + (f"-{i}" if len(binaries) > 1 else ""), name, False)
                  for i, name in enumerate(binaries, 1)]
        if engine == "blood" and args.legacy_cpu:
            builds.insert(0, ("blood-legacy", args.legacy_cpu, True))
        for prefix, name, legacy in builds:
            path = shutil.which(name)
            if not path:
                raise ValueError(f"Missing executable {name}")
            path = Path(path).resolve()
            version = None
            if engine != "blood":
                version = probe([path, "-h" if engine == "colmap" else "--version"]).splitlines()[0]
            for backend in ([None] if legacy else backends):
                key = prefix
                if backend:
                    key += "-"+backend
                if key in result:
                    raise ValueError("Duplicate backend")
                result[key] = dict(engine=engine, binary=str(path), backend=backend, version=version,
                                   binary_bytes=path.stat().st_size, sha256=digest(path))
                matched = args.protocol == "matched"
                if engine == "blood":
                    if legacy:
                        result[key]["legacy_cpu"] = True
                    plugin = os.environ.get("BSFM_VULKAN_LIBRARY")
                    if (not legacy and backend in (None, "vulkan", "auto") and plugin
                            and Path(plugin).is_absolute() and Path(plugin).is_file()):
                        result[key]["vulkan_plugin"] = dict(path=plugin, bytes=Path(plugin).stat().st_size, sha256=digest(Path(plugin)))
                    result[key].update(calibration="native Mei, fixed",
                                       pairs="local only" if matched else "local plus manifest revisit policy")
                if engine == "colmap":
                    base = result.pop(key)
                    rig = args.colmap_rig or ("fixed" if matched else "refine")
                    for policy in (("fixed", "refine") if rig == "both" else (rig,)):
                        variant = key+"-"+policy if rig == "both" else key
                        result[variant] = dict(base, calibration="fitted thin prism, fixed intrinsics",
                                               rig=policy, acceleration="CPU",
                                               pairs="explicit list" if matched else "sequential matcher defaults")
                if engine == "spirula":
                    result[key]["video_option"] = "--data-type" in probe([path, "sfm", "auto", "--help"])
                    pairing = "sequential" if matched else args.spirula_pairs or "auto"
                    result[key].update(calibration="fitted thin prism, axial rig refinement", pairing=pairing,
                                       pairs="sequential, no loops or rig expansion" if matched else
                                       "sequential, default overlap and loops" if pairing == "sequential" else "automatic")
    return result


def deadline_expired(*_):
    raise TimeoutError("Per-reconstruction timeout exceeded")


def interrupted(*_):
    raise KeyboardInterrupt("Interrupted")


def stage(name, argv, dest, env, deadline):
    """Measure one command in its own process group, including startup."""
    from engines import write_json

    argv = list(map(str, argv))
    log = dest / (name+".log")
    with log.open("xb") as stream, rss_command(argv) as (cmd, peak):
        start = time.monotonic()
        if start >= deadline:
            deadline_expired()
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, env=env,
                                start_new_session=True)
        try:
            signal.setitimer(signal.ITIMER_REAL, max(1e-6, deadline-time.monotonic()))
            _, status, stats = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
        except BaseException:
            # Each child group is private to one stage. Never target a shared app.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        elapsed = time.monotonic()-start
        rss = peak(stats)
    record = dict(stage=name, argv=argv, exit_code=proc.returncode, wall_seconds=elapsed,
                  user_seconds=stats.ru_utime, system_seconds=stats.ru_stime,
                  peak_rss_bytes=rss)
    write_json(dest / (name+".json"), record)
    if proc.returncode:
        raise RuntimeError(f"{name} exited {proc.returncode}, see {log}")
    return record


def trial(args, fixture, variant, dest, truth):
    from engines import commands, colmap_pairs, spirula_pairs, write_json
    from quality import blood_model, sparse_model, score

    dest.mkdir()
    engine, backend = variant["engine"], variant["backend"]
    plan = commands(variant, fixture, args, dest)
    overrides = dict(BLOOD_THREADS=str(args.threads)) if engine == "blood" else {}
    write_json(dest / "commands.json", dict(environment=overrides, commands=[list(map(str, a)) for _, a in plan]))
    deadline = time.monotonic()+args.timeout
    stages = [stage(name, argv, dest, os.environ | overrides, deadline) for name, argv in plan]
    timing = dict(wall_seconds=sum(s["wall_seconds"] for s in stages),
                  cpu_seconds=sum(s["user_seconds"]+s["system_seconds"] for s in stages),
                  peak_rss_bytes=max(s["peak_rss_bytes"] for s in stages))
    write_json(dest / "timing.json", timing)
    if engine == "blood":
        cloud, pairs, metadata = blood_model(dest / "result" / "run.json", fixture.spec, fixture.window, backend)
        if variant.get("legacy_cpu") and ("backend" in metadata or metadata.get("gpu_pairs")):
            raise ValueError("This Blood binary supports backend selection. Use --binary with --backend cpu.")
        if metadata.get("threads") != args.threads:
            raise ValueError(f"Blood used {metadata.get('threads')} threads, expected {args.threads}")
        if not fixture.local <= pairs or (fixture.matched and pairs != fixture.local):
            raise ValueError("Blood frame pair schedule differs from the requested comparison")
    else:
        pairs, metadata = (colmap_pairs if engine == "colmap" else spirula_pairs)(fixture, dest)
        if (engine == "spirula" and variant["pairing"] == "sequential"
                and metadata["pairing"] not in ("sequential", "sequential + loop closure")):
            raise ValueError("Spirula did not confirm sequential pairing")
        cloud = sparse_model(dest / "result" / "sparse", fixture.spec, fixture.slots)
        metadata["cameras"] = cloud.cameras
        if engine == "colmap":
            fitted = json.loads((fixture.root / "colmap.json").read_bytes())[0]["cameras"]
            if any(c["params"] != f["camera_params"] for c, f in zip(cloud.cameras, fitted, strict=True)):
                raise ValueError("COLMAP changed the fixed lens calibration")
    quality = score(cloud, fixture.spec, fixture.images, truth)
    write_json(dest / "quality.json", dict(quality=quality, engine=metadata, frame_pairs=sorted(pairs)))
    return dict(path=dest.name, timing=timing, quality=quality, engine=metadata), pairs, cloud.rotations, cloud.centers


def aggregate(rows, operation):
    result = {}
    for k, value in rows[0].items():
        column = [r[k] for r in rows]
        if isinstance(value, dict):
            result[k] = aggregate(column, operation)
        elif all(type(x) in (int, float) for x in column):
            result[k] = operation(column)
    return result


def run(args):
    from engines import Fixture, digest, write_json
    from quality import PoseArchive, Truth

    builds = variants(args)
    env = environment(any(b["engine"] != "blood" for b in builds.values()))
    fixture = Fixture(args)
    archive = None
    if args.archive:
        archive = PoseArchive(args.archive, fixture.all_frames, args.start, fixture.n, fixture=fixture)
    truth = Truth(args.truth, fixture.all_frames, args.start, fixture.n,
                  source_frames=args.images/"source-frames.json") if args.truth else None
    settings = dict(schema=1, started=datetime.now(timezone.utc).isoformat(), cwd=str(Path.cwd()),
                    argv=[sys.executable, *sys.argv], environment=env, variants=builds, label=args.label,
                    protocol=args.protocol, window=fixture.window, threads=args.threads, timeout_seconds=args.timeout,
                    warmup=args.warmup, repeat=args.repeat, start=args.start, frames=fixture.n, masked=fixture.masked,
                    sensor_fit=fixture.fits, fixture_sha256=fixture.fingerprint,
                    effective_spec_sha256=digest(fixture.root / "rig.json"),
                    archive_sha256=digest(args.archive) if archive else None,
                    archive_binding=archive.binding if archive else None,
                    truth_sha256=digest(args.truth) if truth else None,
                    cache="new output and feature state per trial, OS and driver caches uncontrolled",
                    scope="solver processes from prepared lens PNGs through sparse output, excluding scoring",
                    rss_method="gnu-time" if sys.platform == "linux" else "wait4",
                    rss="largest solver stage process RSS in bytes, excludes separate GPU allocations",
                    binary_size="executable only, excludes dependencies, app resources and weights")
    write_json(args.output / "manifest.json", settings)
    rows = {k: [] for k in builds}
    geometry = {}
    poses, exclusions = [], set()
    order = list(builds)
    for i in range(args.warmup+args.repeat):
        warmup = i < args.warmup
        prefix = f"warmup-{i+1}" if warmup else f"trial-{i+1-args.warmup}"
        for key in order:
            dest = args.output / f"{prefix}-{key}"
            print(f"Running {dest.name}", flush=True)
            record, pairs, r, c = trial(args, fixture, builds[key], dest, truth)
            if builds[key]["engine"] == "blood":
                # Only compare identical binaries. Different builds may intentionally
                # change the reconstruction and should be judged by the quality scores.
                signature = record["engine"]["geometry_sha256"]
                original, oracle = geometry.setdefault(builds[key]["sha256"], (dest.name, signature))
                if signature != oracle:
                    raise ValueError(f"Blood poses, points or observations differ between {original} and {dest.name}")
            q, t = record["quality"], record["timing"]
            print(f"  {t['wall_seconds']:.3f} s, {t['peak_rss_bytes']/2**20:.1f} MiB, "
                  f"{q['tracks3']} tracks in 3+ frames, {q['strict']['0.15']['points']} strict", flush=True)
            if not warmup:
                rows[key].append(record)
                exclusions.update(pairs)
                poses.append((record, r, c))
        order = order[1:] + order[:1]

    fixture.verify()
    if any(digest(Path(b["binary"])) != b["sha256"] for b in builds.values()):
        raise ValueError("An executable changed during the comparison")
    for build in builds.values():
        plugin = build.get("vulkan_plugin")
        if plugin and digest(Path(plugin["path"])) != plugin["sha256"]:
            raise ValueError("Vulkan plugin changed during the comparison")
    if truth and digest(args.truth) != settings["truth_sha256"]:
        raise ValueError("Reference geometry changed during the comparison")
    if archive:
        if digest(args.archive) != settings["archive_sha256"]:
            raise ValueError("Bearing archive changed during the comparison")
        evaluated = archive.evaluation_rows(exclusions).astype("<u8").tobytes()
        settings["evaluated_rows_sha256"] = hashlib.sha256(evaluated).hexdigest()
        for record, r, c in poses:
            record["quality"]["pose"] = archive.score(r, c, exclusions)
        write_json(args.output / "excluded-frame-pairs.json", sorted(exclusions))
    result = {}
    for key, trials in rows.items():
        values = [t["timing"] | t["quality"] for t in trials]
        for row, t in zip(values, trials):
            row["solver"] = {k: v for k, v in t["engine"].items()
                             if k.endswith("_ms") or k in ("gpu_pairs", "gpu_fallbacks", "verified_pairs", "sensor_pairs")}
        result[key] = dict(median=aggregate(values, statistics.median), minimum=aggregate(values, min),
                           maximum=aggregate(values, max), trials=trials)
    summary = dict(**settings, complete=True, results=result)
    if archive:
        summary["pose_evidence"] = ("consistency_only_opaque_auto_pairs"
                                    if not fixture.matched and "spirula" in builds
                                    else "outside_reported_and_configured_frame_pairs")
    write_json(args.output / "summary.json", summary)
    print(args.output / "summary.json", flush=True)


def main():
    args = arguments()
    os.umask(0o077)
    signal.signal(signal.SIGALRM, deadline_expired)
    signal.signal(signal.SIGTERM, interrupted)
    try:
        args.output.mkdir(parents=True)
    except OSError as exc:
        raise SystemExit(f"Cannot create new output directory: {exc}") from exc
    try:
        run(args)
    except (Exception, KeyboardInterrupt) as exc:
        failure = dict(complete=False, error=type(exc).__name__, message=str(exc))
        with (args.output / "failure.json").open("x") as f:
            json.dump(failure, f, indent=2)
        print(f"Comparison failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        raise SystemExit(130 if isinstance(exc, KeyboardInterrupt) else 1) from exc


if __name__ == "__main__":
    main()
