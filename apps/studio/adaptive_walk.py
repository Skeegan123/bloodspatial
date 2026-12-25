"""Adaptive retry policy for a single new, private walk project."""
from bisect import bisect_left
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
import subprocess
from time import perf_counter

from buffers import read
from workspace import MAX_IMAGE, Workspace, digest, encode, file_hash, publish, require, solver_input
from long_walk import MIN_RETAINED, boundaries
from insv_seek import extract_extra
from masking.prepare import mask_people
from source_frames import write_sidecar


def remap(windows, old, new):
    """Keep endpoints in source order. Split only windows exceeding the native budget."""
    result = []
    for a,b in windows:
        lo, hi = bisect_left(new, old[a]), bisect_left(new, old[b-1]+1)
        ranges = [(lo,hi)] if hi-lo <= 256 else [(lo+i,lo+j) for i,j in boundaries(hi-lo)]
        for start, end in ranges:
            if result and end <= result[-1][1]:
                continue
            while result and start <= result[-1][0]:
                result.pop()
            result.append((start,end))
    require(result[0][0] == 0 and result[-1][1] == len(new) and
            all(a < c <= b-8 and b < d for (a,b),(c,d) in zip(result,result[1:])),
            "Retry has no safe overlap")
    return result


def trim_duplicates(windows, sections, indices):
    """Re-solve without a duplicate endpoint only if a complete neighbor registered it."""
    plan = list(windows)
    trimmed = {}
    for i, (a,b) in enumerate(windows):
        missing = sections[i].get("missing", [])
        if missing == [a] and i and sections[i-1]["accepted"] and windows[i-1][1]-a > MIN_RETAINED:
            plan[i] = a+1,b
        elif (missing == [b-1] and i+1 < len(windows) and sections[i+1]["accepted"]
              and b-windows[i+1][0] > MIN_RETAINED):
            plan[i] = a,b-1
        else:
            continue
        trimmed[i] = indices[missing[0]]
    return plan, trimmed


def expand(indices, failure, excluded, strict, trimmed=()):
    """Locate a broken connection by measured registration boundaries or weak track cuts."""
    n = len(indices)
    cuts, isolated = set(), set()
    for number, section in enumerate(failure["sections"]):
        if section["accepted"] or number in trimmed:
            continue
        start = section["start"]
        end = start+section["count"]
        missing = set(section.get("missing", ()))
        for i in range(start+1,end):
            if (i-1 in missing) != (i in missing):
                cuts.add(i)
        if len(missing) == 1 and not strict:
            i = next(iter(missing))
            if start+2 <= i < end-2 and all(i in s.get("missing", ()) for s in failure["sections"]
                                            if s["start"] <= i < s["start"]+s["count"]):
                isolated.add(i)
    if failure.get("weak_fused"):
        cuts.update(failure["weak_fused"])
    else:
        cuts.update(row["cut"] for row in failure.get("weak_cuts", []) if row["crossing3"] < 40)
        if "failed_overlap" in failure:
            overlap = failure["failed_overlap"]
            region = range(overlap["start"]+1,overlap["start"]+overlap["count"])
            if not cuts.intersection(region):
                cuts.update(region)
    omit = []
    for i in sorted(isolated):
        if (not omit or i-omit[-1]["slot"] > 3) and not any(indices[i-2] <= k <= indices[i+2] for k in excluded):
            omit.append(dict(frame=indices[i], slot=i, left=indices[i-1], right=indices[i+1],
                             reason="Single unregistered exposure after wide retry"))
    drop = {m["frame"] for m in omit}
    extra = set()
    for k in cuts:
        for j in range(max(1,k-3),min(n,k+4)):
            a,b = indices[j-1:j+1]
            parts = min(b-a, 3 if abs(j-k) <= 1 else 2)
            extra.update(a+round((b-a)*x/parts) for x in range(1,parts))
    return sorted(extra-excluded-drop), omit


def _insert(args, workspace, current, extra, folder, row):
    """Add only new pixels. The parent capture retains its own masks and clocks."""
    started = perf_counter()
    fresh, clocks = extract_extra(args.source, folder/"frames", extra, 1024, args.decoder)
    decoded = perf_counter()
    cap = workspace.capture(workspace.revision(workspace.latest))
    spec = cap["spec"]
    root = Path(cap["images"])
    if args.mask == "x5":
        mask_people(folder/"frames", fresh, 1024, "x5", 14, spec["sensors"])
    row.update(extraction_s=decoded-started, masking_s=perf_counter()-decoded if args.mask=="x5" else 0)
    previous = [[[s["stream"],s["pts"],s["time_base"]] for s in pair] for pair in cap["lenses"]]
    data = dict(zip(current, zip(spec["frames"],previous,strict=True), strict=True))
    for i,f,pair in zip(extra,fresh,clocks,strict=True):
        require(i not in data, "Cannot replace a prepared exposure")
        for name in f["images"]:
            (root/name).hardlink_to(folder/"frames"/name)
            if f.get("masks"):
                (root/"masks"/name).hardlink_to(folder/"frames/masks"/name)
        data[i] = f,pair
    spec["frames"], times = map(list, zip(*(data[k] for k in sorted(data))))
    write_sidecar(folder/"source-frames.json", spec, args.source, times)
    (folder/"rig.json").write_bytes(encode(spec))
    workspace.import_rig(folder/"rig.json", root, parent=workspace.latest, video=args.source)
    return sorted(data)


class Retry:
    """In-memory index of immutable section outputs scoped to one invocation."""
    def __init__(self, root, grid, motion):
        self.root = root
        self.grid = set(grid)
        self.imu = motion
        self.results = {}
        self.early = deque()
        self.descriptors = {}
        self.pairs = {}
        self.omitted = []
        self.windows = None

    def begin(self, frames, row):
        self.row = row
        self.frames = frames
        self.motion = None
        if self.windows is None and len(frames)>256:
            self.windows = boundaries(len(frames))
        if self.imu is not None:
            keys = [j for j,i in enumerate(frames) if i in self.grid]
            if len(keys) >= 12:
                self.motion = self.imu.frames(frames)
                self.motion.update(keyframes=keys,
                                   key_forces=self.imu.frames([frames[j] for j in keys])["forces"])

    def invoke(self, config, out, budget, invoke, label):
        # The binary, solver settings, inputs and source clocks are immutable
        # for this invocation. Check report bytes again at every reuse.
        key = digest(config.read_bytes()+encode(budget))
        first = self.early.popleft() if self.early else None
        if first:
            require((first["label"], first["key"]) == (label, key) and key in self.results,
                    "Prepared section does not match imported capture")
        remade = key not in self.results
        started = perf_counter()
        if remade:
            code = invoke(config, out, True, budget)
            path = self.root/(key+".json")
            path.hardlink_to(out/"run.json")
            self.results[key] = (code,path,file_hash(path))
        else:
            code,path,checksum = self.results[key]
            require(file_hash(path)==checksum, "Saved section changed")
            out.mkdir()
            (out/"run.json").hardlink_to(path)
        # Count work carried out during preparation exactly once. Subsequent
        # retries only pay for verifying and linking the saved report.
        reused = not remade and first is None
        row = dict(label=label, key=key, reused=reused, exit=code, seconds=perf_counter()-started)
        if first:
            row["early_s"] = first["seconds"]
        self.row["solves"].append(row)
        return code, reused

    def merge_pairs(self, pairs):
        require(not self.early, "Unconsumed prepared section")
        # Keep attempts available for exclusion and comparisons even when
        # a subsequent solve changes the window or surface feature count.
        for (a,b), p in pairs.items():
            key = self.frames[a], self.frames[b]
            best = self.pairs.setdefault(key, dict(p))
            if best["candidates"] < p["candidates"]:
                best.setdefault("first_candidates",best["candidates"])
                best["candidates"] = p["candidates"]
            if p.get("verified_inliers") is not None:
                best["verified_inliers"] = max(best.get("verified_inliers") or 0,p["verified_inliers"])
        slots = {x:i for i,x in enumerate(self.frames)}
        pairs.clear()
        for (a,b), row in self.pairs.items():
            if a in slots and b in slots:
                pairs[slots[a],slots[b]] = dict(row,a=slots[a],b=slots[b],shared_tracks=0)
        self.row.update(unique_pairs=len(self.pairs), excluded_pairs=len(self.pairs)-len(pairs))

    def validate(self, report):
        require(report["p95_deg"] <= .2, "Excessive final angular residual")
        require(report["tracks3"] >= 120*len(self.frames), "Insufficient three-view density")
        direct = {(p["a"],p["b"]):p["shared_tracks"] for p in report["pairs"]}
        for row in self.omitted:
            k = bisect_left(self.frames,row["frame"])
            require(0 < k < len(self.frames), "Omission outside measured range")
            if direct.get((k-1,k),0) < 20:
                report.setdefault("walk", {})["weak_fused"] = [k]
                raise ValueError("Omission lacks a directly supported bridge")


def _pipeline(args, workspace, retry, report, settings, save):
    """Solve a prefix using the normal window order while later frames decode."""
    from long_walk import solve
    inputs = {}
    stats = report["overlap"] = dict(solves=[], positions=0)
    retry.begin(report["selected"], stats)

    @contextmanager
    def consume(images, spec):
        batches, done = SimpleQueue(), Event()
        samples = []
        frames = spec["frames"]

        def fill(end):
            # Only this reader ever grows the solver's frame and clock lists.
            while len(frames) < end:
                item = batches.get()
                if item is None or done.is_set():
                    return False
                batch, times, hashes = item
                inputs.update(hashes)
                for frame, pair in zip(batch, times, strict=True):
                    masks = [workspace._put(read(images/"masks"/name, MAX_IMAGE), True)+".png"
                             for name in frame["masks"]]
                    frames.append(dict(frame, masks=masks))
                    samples.append([dict(pts=t, time_base=b) for _, t, b in pair])
            return not done.is_set()

        def ready(end):
            if not fill(end):
                return False
            stats["positions"] = end
            save()
            return True

        def run():
            if not fill(retry.windows[0][1]):
                return
            with TemporaryDirectory(dir=args.out) as tmp, workspace._trim_schedule(retry) as account:
                invoke = workspace._runner(args.binary, images, settings, True, account)
                first = solver_input(spec, settings["detector"])
                solve(Path(tmp), first, samples, settings["window"], invoke, {}, all_sections=True,
                      adaptive=retry, ready=ready)

        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(run)

            def push(batch, times, hashes):
                if pending.done():
                    pending.result()
                batches.put((batch, times, hashes))

            try:
                yield push
            finally:
                # Wake an idle reader and join any active command before the
                # decoder renames or removes its private image directory.
                done.set()
                batches.put(None)
                pending.result()
        retry.early.extend(stats.pop("solves"))
        stats.update(requests=len(retry.early), native_s=sum(r["seconds"] for r in retry.early))

    return consume, inputs


def reconstruct(args, report, motion, grid, save, unchanged, opts):
    from long_insv import prepare
    prepared = args.out/"prepared"
    sections = args.out/"sections"
    sections.mkdir()
    retry = Retry(sections,grid,motion)
    report.update(omitted=retry.omitted)
    frames = report["selected"]
    measured = set(frames)
    settings = dict(window=5, backend=args.backend, detector="default", threads=args.threads, loops=args.loops)
    with Workspace(args.out/"project",create=True,budget=4096,reuse_images=True) as w:
        consume, inputs = None, {}
        if not opts.reuse and len(frames) > 256 and args.decoder == "videotoolbox" and args.mask == "x5":
            consume, inputs = _pipeline(args, w, retry, report, settings, save)
        report["preparation"] = prepare(opts, prepared, consume=consume, require_manifest=True)
        unchanged()
        save()
        started = perf_counter()
        w.import_rig(prepared/"rig.json",prepared/"frames",video=args.source)
        if inputs:
            hashes = w.capture(w.revision(w.latest))["hashes"]
            require(all(hashes.get(k) == v for k, v in inputs.items()), "Prepared images changed during import")
        report["import_s"] = perf_counter()-started
        for i in range(args.retries+1):
            folder = args.out/f"attempt-{i}"
            folder.mkdir()
            row = dict(positions=len(frames),solves=[],revision=w.latest)
            report["attempts"].append(row)
            report.update(measured=len(measured), selected=frames, distinct_lens_images=2*len(measured),
                          masks=2*len(measured) if args.mask=="x5" else 0)
            save()
            print(f"Round {i+1} · {len(frames)} positions",flush=True)
            retry.begin(frames,row)
            old = frames
            evidence = {}
            started = perf_counter()
            try:
                options = settings
                if args.loops and len(frames) <= 256:
                    row["loops_skipped"] = "Single native section"
                    options = dict(settings, loops=False)
                rev = w.solve(w.latest,args.binary,options,all_sections=True,evidence=evidence,
                              adaptive=retry,commit=lambda accept: (unchanged(),accept())[1])
            except (ValueError, subprocess.CalledProcessError) as exc:
                evidence.update(status="rejected",reason=str(exc))
                row.update(error=str(exc))
                publish(folder/"rejected.json",encode(evidence))
                if (i == args.retries or "sections" not in evidence or
                        not (evidence.get("failed_overlap") or evidence.get("failed_fusion")
                             or any(s.get("accepted") is False for s in evidence["sections"]))):
                    raise
                retry.windows, trimmed = trim_duplicates(retry.windows, evidence["sections"], frames)
                row["trimmed_duplicates"] = [dict(section=j,frame=k) for j,k in trimmed.items()]
                extra, omit = expand(frames,evidence,measured-set(frames),args.strict,trimmed)
                if not (extra or omit or trimmed):
                    raise
            else:
                archive = w.archive(rev["id"])
                h = archive.header
                walk = h.get("walk", {})
                report["matcher"] = {k:h[k] for k in ("backend", "gpu_pairs", "gpu_revisit_pairs",
                                                         "gpu_expanded", "gpu_fallbacks") if k in h}
                report.update(revision=w.latest, points=archive.count, registered=h["registered"],
                              tracks3=h["tracks3"], p95_deg=h["p95_deg"],
                              min_cut=walk.get("min_local3", walk.get("min_crossing3")))
                return
            finally:
                row.update(solve_s=perf_counter()-started)
                save()
            if omit:
                w.omit(w.latest,omit)
                retry.omitted.extend(dict(o,attempt=i) for o in omit)
                frames = [k for k in frames if k not in {o["frame"] for o in omit}]
            row.update(added=extra,omitted=omit)
            if extra:
                print(f"Adding {len(extra)} measured positions",flush=True)
                started = perf_counter()
                frames = _insert(args,w,frames,extra,folder,row)
                measured.update(extra)
                row.update(insertion_s=perf_counter()-started)
            retry.windows = remap(retry.windows, old, frames)
            unchanged()
