"""Connect bounded Blood section solves using measured shared poses and features."""
from array import array
from importlib import import_module
from itertools import pairwise
import json
import math
from pathlib import Path
import resource
from statistics import median
import subprocess
import sys
import time

from buffers import _points, header, read, regular
from project import require, same_cameras, same_frames
from workspace import encode, reuse, digest

SECTION = 192
OVERLAP = 48
MIN_RETAINED = 3*OVERLAP//4
VERSION = "overlap-sim3/v2"


def _return_rank(check):
    applied = check.get("applied", False)
    supported = check.get("supported", 0)
    links = max(0, supported-check.get("shared", 0)) if applied else 0
    return applied, check.get("submitted", False), links, supported, check.get("keys", 0), check.get("tested", 0)


def merge_pair(best, pair):
    """Keep the strongest counts, but never detach accepted links from their return check."""
    if pair["candidates"] > best["candidates"]:
        best.setdefault("first_candidates", best["candidates"])
        best["candidates"] = pair["candidates"]
    if pair.get("verified_inliers") is not None:
        best["verified_inliers"] = max(pair["verified_inliers"], best.get("verified_inliers") or 0)
    check, old = pair.get("return_check"), best.get("return_check")
    links, previous = pair.get("revisit_links", 0), best.get("revisit_links", 0)
    if check is None:
        if old is None and links > previous:
            best["revisit_links"] = links
    elif links >= previous and (old is None or _return_rank(check) > _return_rank(old)):
        best.update(revisit_links=links, return_check=check)


def boundaries(count):
    """Balance the final window instead of leaving a short, low-parallax tail."""
    windows = math.ceil((count - OVERLAP) / (SECTION - OVERLAP))
    step = (count - OVERLAP) / windows
    return [(round(i*step), round((i+1)*step)+OVERLAP) for i in range(windows)]


def retain_windows(samples, previous):
    """Keep successful, unmodified source intervals when neighbors still overlap."""
    frames = previous["source_frames"]
    selected = [s[0]["frame"] for s in samples]
    require(previous.get("status") == "rejected" and previous["count"] == len(frames)
            and previous["source"] == samples[0][0]["source"] and len(frames) > 256
            and all(s[0]["source"] == previous["source"] for s in samples),
            "Need rejected long-walk diagnostics from this recording")
    require(all(type(k) is int and k >= 0 for k in frames + selected)
            and frames == sorted(set(frames)) and selected == sorted(set(selected))
            and frames[0] == selected[0] and frames[-1] == selected[-1] and set(frames) <= set(selected),
            "New selection must preserve all source positions and endpoints")
    slot = {frame: i for i, frame in enumerate(selected)}
    result = boundaries(len(samples))
    rows = previous["sections"]
    mapped = []
    rebalance = len(rows) == len(result)
    end = 0
    last = -1
    for i, row in enumerate(rows):
        a, size = row["start"], row["count"]
        require(type(a) is int and type(size) is int and 0 <= a and 2 <= size <= min(256, len(frames)-a)
                and (a == 0 if not i else last < a and a+MIN_RETAINED <= end < a+size),
                "Invalid section plan or insufficient overlap")
        last, end = a, a+size
        start, stop = slot[frames[a]], slot[frames[end-1]]+1
        mapped.append((start, stop))
        if rebalance:
            low, high = result[i]
            rebalance = max(abs(start-low), abs(stop-high)) <= OVERLAP-MIN_RETAINED
        if not rebalance or not row["accepted"] or stop-start != size:
            continue
        # Rebalance failed and changed windows. Never shrink a neighboring
        # overlap below three quarters of its planned size or nest windows.
        if i and not (result[i-1][0] < start and start+MIN_RETAINED <= result[i-1][1] < stop):
            continue
        if i+1 < len(rows) and not (start < result[i+1][0] <= stop-MIN_RETAINED and stop < result[i+1][1]):
            continue
        result[i] = (start, stop)
    require(end == len(frames), "Incomplete section plan, use --all-sections")
    # A large localized insertion can displace every following window.
    # Prefer the old source boundaries if they still fit native windows.
    if not rebalance:
        return mapped if all(b-a <= 256 for a,b in mapped) else boundaries(len(samples))
    return result


def point_stream(folder, count):
    for i in range(count):
        with regular(folder / f"points-{i}.json") as f:
            require(f.read(1) == b"[", "Malformed fusion output")
            yield from _points(f, suffix="")


def weak_cuts(files, sections, limit=20):
    """Find actual three-view support dips in the measured local sections."""
    from buffers import _header
    from itertools import accumulate

    cuts = []
    complete = ((i,row) for i,row in enumerate(sections) if row["accepted"])
    for part, (i, row) in zip(files, complete, strict=True):
        crossing = [0]*row["count"]
        with regular(part["path"]) as stream:
            _header(stream)
            for point in _points(stream):
                obs = point["obs"]
                if len(obs) >= 3:
                    crossing[obs[0]["i"]] += 1
                    crossing[obs[-1]["i"]] -= 1
        cuts.extend(dict(section=i, cut=row["start"]+k, crossing3=count)
                    for k, count in enumerate(accumulate(crossing[:-1]), 1) if count < limit)
    return cuts


def accumulate(points, report, summary):
    """Recount only attempted pairs. Avoid a dense view-by-view matrix."""
    import numpy as np

    views = report["views"]
    pairs = [{} for _ in views]
    for pair in report["pairs"]:
        pairs[pair["a"]][pair["b"]] = pair
    for view in views:
        view["observations_per_sensor"] = [0]*len(report["sensors"])
    lengths = array("d")
    crossing = [0]*len(views)
    # A long return can span many disconnected cuts. On adaptive walks
    # count support only through measured steps inside a local window.
    local = crossing.copy() if summary.get("visit_tracks") else None
    total = tracks3 = 0
    for point in points:
        obs = point["obs"]
        positions = {o["i"] for o in obs}
        total += 1
        if len(obs) >= 3:
            tracks3 += 1
            crossing[obs[0]["i"]] += 1
            crossing[obs[-1]["i"]] -= 1
            if local is not None:
                for left, right in pairwise(obs):
                    if right["i"]-left["i"] <= 12:
                        local[left["i"]] += 1
                        local[right["i"]] -= 1
        for o in obs:
            i = o["i"]
            views[i]["observations_per_sensor"][o["sensor"]] += 1
            lengths.append(o["error_deg"])
            for b in positions.intersection(pairs[i]):
                pairs[i][b]["shared_tracks"] += 1
        yield point
    require(total and total == summary["points"] and tracks3 == summary["tracks3"]
            and len(lengths) == summary["observations"], "Inconsistent fusion counts")
    require(all(sum(v["observations_per_sensor"]) >= 8 for v in views), "Insufficient measured view support")
    cuts = np.cumsum(crossing)[:-1]
    report["walk"]["min_crossing3"] = int(min(cuts))
    if local is not None:
        cuts = np.cumsum(local)[:-1]
        report["walk"]["min_local3"] = int(min(cuts))
    if min(cuts) < 20:
        report["walk"]["weak_fused"] = (np.flatnonzero(cuts < 20)+1).tolist()
    require(min(cuts) >= 20, f"Insufficient 3-view tracks across cut {int(cuts.argmin()) + 1}")
    report["tracks3"] = tracks3
    report["median_deg"], report["p95_deg"] = np.percentile(
        np.frombuffer(lengths, dtype="float64"), [50, 95], overwrite_input=True).tolist()


def offsets(samples, indices, budget, retry=False):
    # For densely sampled video the nearest positions have too little
    # translation. Use overlapping triangles at several temporal scales.
    if budget != 5:
        return []
    if samples[0][0]["pts"] is None:
        return list(range(1, 13)) if retry else []
    seconds = [samples[i][0]["pts"] * samples[i][0]["time_base"][0] /
               samples[i][0]["time_base"][1] for i in indices]
    dt = median(b-a for a, b in zip(seconds, seconds[1:]))
    if 0 < dt < .05:
        return [3, 5, 8, 13, 21] + ([29, 34, 42, 55, 63] if retry else [])
    if 0 < dt < .10:
        return [1, 2, 3, 5, 8] + ([13, 21, 29, 34] if retry else [])
    return list(range(1, 13)) if retry else []


def _confirm(groups, trial, run, label, local, poses, *, check_both):
    """An incomplete check can leave a fixed-pose candidate. Contradictions veto it."""
    from loop_verify import verify_loop
    trial["confirmations"] = []
    complete = True
    for j, group in enumerate(groups):
        sub, _, report = run(group, f"{label}-check-{j}", candidate=True, exhaustive=True,
                             swapped=trial["proposal"].get("swapped", False))
        entry = dict(slots=group, solve=sub)
        trial["confirmations"].append(entry)
        if not sub["accepted"]:
            if not check_both:
                return False
            complete = False
            continue
        result = verify_loop(report, len(group)//2, group, local, poses, confirmation=True)
        entry.update(geometry=result)
        if result.get("strict_crossing", 20) < 20:
            if not check_both:
                return False
            complete = False
            continue
        require(result["accepted"], "Independent check failed: "+result["reason"])
    return complete


def _close_loop(base, local, anchors, bridges, proposals, run, attempts, returns=None, width=16, fixed=None):
    """Collect corroborated visits for joint adjustment or fit one visual cycle."""
    from loop_verify import balanced_groups, confirmation_groups, corroborate, verify_loop
    from section_graph import align

    n = len(base["poses"])
    for proposal in proposals:
        i = len(attempts)
        swapped = proposal.get("swapped", False)
        starts = [min(max(0, proposal[k]-width//2), n-width) for k in ("a", "b")]
        ids = [j for start in starts for j in range(start, start+width)]
        info, h, path = run(ids, f"loop-{i}", candidate=True, exhaustive=True, swapped=swapped)
        trial = dict(proposal=proposal, slots=ids, solve=info, accepted=False)
        attempts.append(trial)
        if not info["accepted"]:
            trial.update(reason="Incomplete or unreliable joint reconstruction")
            continue
        tracks = [] if width == 8 else None
        check = verify_loop(path, width, ids, local, base["poses"], tracks=tracks)
        trial.update(geometry=check, reason=check["reason"])
        if not check["accepted"]:
            continue
        visit = dict(slots=ids, views=h["views"], path=path, trial=i)
        try:
            groups = confirmation_groups(ids, check["support"], 4 if width == 8 else 2)
            ok = _confirm(groups, trial, run, f"loop-{i}", local, base["poses"], check_both=fixed is not None)
            if not ok and tracks:
                other = balanced_groups(ids, tracks)
                if other and other != groups:
                    trial["incomplete_checks"] = trial["confirmations"]
                    ok = _confirm(other, trial, run, f"loop-{i}-balanced", local, base["poses"], check_both=True)
            if not ok and fixed is not None:
                fixed.append(visit)
            require(ok, "Insufficient independent confirmation")
            trial.update(agreement=corroborate(trial, base["poses"]))
            if returns is not None:
                returns.append(visit)
                trial.update(reason="Corroborated, awaiting joint fit")
                continue
            bridge = dict(zip(ids, h["views"], strict=True))
            graph = align(local, anchors=anchors, bridges=bridges, loop=bridge)
            control = graph["constraints"][-1]
            trial.update(constraint=control)
            # Two graph links can cover just one visit in overlapping windows.
            # Check both arms again after optional edges have been pruned.
            require(control["accepted"] and all(
                any(local[j][0] <= start and start+width <= local[j][0]+len(local[j][1])
                    for j in control["sections"]) for start in starts),
                "Global fit lost a loop visit")
            for old, new in zip(base["constraints"], graph["constraints"][:-1], strict=True):
                require(not old["accepted"] or (new["accepted"]
                        and set(old["sections"]).issubset(new["sections"])),
                        "Loop displaced an existing graph constraint")
            final = verify_loop(path, width, ids, local, graph["poses"])
            require(final["accepted"], "Adjusted graph disagrees with the independent model")
            trial.update(final_cycle={k: final[k] for k in ("cycle_shift_over_span", "cycle_angle_deg", "scale_ratio")})
        except ValueError as exc:
            trial.update(reason=str(exc))
            continue
        trial.update(accepted=True, reason="Both visits retained by the section graph")
        return graph
    return base


def _joint(poses, visits, local, files, spec, motion, fit, cache):
    """Keep each proposal in its own gauge, then check all cycles after fitting."""
    from inertial_bundle import adjust
    from loop_verify import verify_loop
    updated = adjust(poses, files, spec, dict(motion, returns=visits), fit, cache=cache)
    if not fit["accepted"]:
        return None
    checks = [verify_loop(r["path"], len(r["slots"])//2, r["slots"], local, updated) for r in visits]
    if not all(check["accepted"] for check in checks):
        fit.update(accepted=False, reason="Joint solution failed a cycle check")
        return None
    return updated, checks


def _adjust_returns(graph, local, files, spec, motion, cache, loops, returns, run, inputs, adaptive):
    from return_search import candidates
    from loop_verify import verify_loop
    from visit_support import corroborated, conflicting
    initial = graph["poses"]
    trials = loops["attempts"]
    retained = []
    def apply(visits, key):
        fit = dict(trials=[v["trial"] for v in visits])
        loops[key] = fit
        result = _joint(initial, visits, local, files, spec, motion, fit, cache)
        if result is None:
            for visit in visits:
                row = trials[visit["trial"]]
                if not row["accepted"]:
                    row.update(reason=fit["reason"])
            return False
        graph["poses"], checks = result
        retained[:] = visits
        for visit, check in zip(visits, checks, strict=True):
            trials[visit["trial"]].update(accepted=True, final_cycle=check, reason="Joint bundle accepted")
        return True

    if returns:
        apply(returns, "bundle")
    # Search in the corrected trajectory. Re-fit from the original poses
    # to avoid applying either the IMU or the endpoint correction twice.
    search = {}
    started = time.perf_counter()
    proposals = candidates(spec, *inputs, local, graph["poses"], motion["times"], search, adaptive.descriptors)
    proposals = [p for p in proposals if not any(
        p["a"] in v["slots"][:16] and p["b"] in v["slots"][16:] for v in retained)]
    search.update(seconds=round(time.perf_counter()-started, 4), proposals=proposals)
    loops["distributed"] = search
    added, fixed = [], []
    _close_loop(graph, local, None, [], proposals, run, trials, added, width=8, fixed=fixed)
    if added:
        apply(retained+added, "distributed_bundle")

    # A failed split with no contradiction may have independent evidence
    # in the original section clouds. Never sacrifice an accepted visit.
    started = time.perf_counter()
    extra = list(corroborated(fixed, trials, local, files, spec))
    loops["section_check_seconds"] = round(time.perf_counter()-started, 4)
    if extra and not apply(retained+extra, "section_bundle"):
        rejected = conflicting(retained, extra, loops["section_bundle"])
        if rejected:
            loops["section_bundle"]["excluded"] = sorted(rejected)
            other = [v for v in extra if v["trial"] not in rejected]
            if other:
                apply(retained+other, "section_retry")

    # Fixed-camera candidates still need the final cycle, separate 2+2
    # support and angular spread after fitting all original rays.
    eligible = {v["trial"]: v for v in retained}
    for v in returns+added+fixed:
        if v["trial"] in eligible:
            continue
        check = verify_loop(v["path"], len(v["slots"])//2, v["slots"], local, graph["poses"])
        if check["accepted"]:
            trials[v["trial"]]["final_cycle"] = check
            eligible[v["trial"]] = v
    visits = []
    for index, v in sorted(eligible.items()):
        trials[index]["fusion_index"] = len(visits)
        visits.append(dict(path=v["path"], slots=v["slots"]))
    _extend_visits(graph["poses"], local, trials, visits, run)
    # Fixed-camera visits alone do not change the section poses.
    return visits, bool(retained)


def _extend_visits(poses, local, trials, visits, run):
    """Spend a wider match window only on well-supported short visits.

    The larger solve can supply additional landmarks but no new pose prior.
    Keep the first solve even if a peripheral camera fails to register.
    """
    from loop_verify import verify_loop
    for index, trial in enumerate(trials.copy()):
        if "fusion_index" not in trial or len(trial["slots"]) != 16:
            continue
        check = trial["final_cycle"]
        if (check["strict_crossing"] < 80 or check["cycle_shift_over_span"] > .01
                or check["cycle_angle_deg"] > .5 or check["scale_ratio"] > 1.05):
            continue
        p = trial["proposal"]
        starts = [min(max(0, p[key]-8), len(poses)-16) for key in ("a", "b")]
        if starts[1]-starts[0] < 28:
            continue
        slots = [i for start in starts for i in range(start, start+16)]
        info, _, path = run(slots, f"loop-{index}-wide", candidate=True, exhaustive=True, swapped=p["swapped"])
        row = dict(slots=slots, proposal=p, solve=info, accepted=False, expanded_from=index,
                   reason="Incomplete extended visit")
        trials.append(row)
        if info["accepted"]:
            result = verify_loop(path, 16, slots, local, poses)
            row.update(geometry=result, reason=result["reason"])
            if result["accepted"]:
                row.update(fusion_index=len(visits), reason="Fixed-camera extension only")
                visits.append(dict(path=path, slots=slots))


def _detector_batches(work, local, request, invoke, stats, threads):
    """Keep at most the current and next detector section in private scratch."""
    from concurrent.futures import ThreadPoolExecutor
    from shutil import disk_usage, rmtree
    from tempfile import TemporaryDirectory

    def recover(i):
        folder = Path(tmp)/f"detectors-{i}"
        config = Path(tmp)/"index.json"
        config.write_bytes(encode(dict(request, detection_section=i)))
        t = time.perf_counter()
        invoke(config, folder, False)
        return folder, sum(f.stat().st_size for f in folder.iterdir()), time.perf_counter()-t

    # The worker must finish before temporary files are removed, including
    # when matching fails partway through a section.
    with TemporaryDirectory(dir=work) as tmp, ThreadPoolExecutor(max_workers=1) as worker:
        pending = None
        previous = 0
        for i, (start, _) in enumerate(local):
            end = local[i+1][0] if i+1 < len(local) else len(request["poses"])
            folder, size, elapsed = pending.result() if pending else recover(i)
            stats["detector_peak_bytes"] = max(stats.get("detector_peak_bytes", 0), previous+size)
            stats["detector_seconds"] = stats.get("detector_seconds", 0.)+elapsed
            pending = None
            previous = 0
            if threads >= 4 and i+1 < len(local) and disk_usage(tmp).free >= 2*size:
                pending = worker.submit(recover, i+1)
                previous = size
            yield folder, range(start, end)
            rmtree(folder)


def _track_graph(work, spec, invoke, inputs, local, files, poses, visits, times, threads, cache, stats):
    from contextlib import closing
    from shutil import rmtree
    from tempfile import TemporaryDirectory
    from loop_verify import verify_loop
    from section_motion import seeds
    from track_graph import connect, load
    from track_extension import revisit_extensions
    from track_refinement import adjust, supported

    def sections(current):
        return [dict(f, **transform) for f, transform in zip(files, seeds(local, current), strict=True)]

    def consistent(current, evidence):
        for i, visit in enumerate(visits):
            slots = visit["slots"]
            cycle = verify_loop(visit["path"], len(slots)//2, slots, local, current)
            if not cycle["accepted"]:
                evidence.update(accepted=False, reason="Graph contradicts an earlier visit", conflict=i)
                return False
        return True

    def preview(folder, current, links):
        config.write_bytes(encode(dict(rig=rig, sections=sections(current), poses=current,
                                       visits=visits, **links)))
        invoke(config, folder, False)
        return json.loads(read(folder/"summary.json"))

    def refine_preview(fused, before, current, links, info):
        # Keep the original preview until the same visits and proposals
        # have survived native fusion in the candidate gauge.
        candidate = adjust(point_stream(fused, len(local)), times, spec, current, poses, info)
        if not info["accepted"] or not consistent(candidate, info):
            return fused, current
        trial = fused.with_name("refined")
        try:
            after = preview(trial, candidate, links)
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 3:
                raise
            info.update(accepted=False, reason="Native refinement rejected")
            return fused, current
        info["preview_bytes"] = sum(f.stat().st_size for f in trial.iterdir())
        if not supported(before, after):
            info.update(accepted=False, reason="Fused support declined")
            return fused, current
        return trial, candidate

    print("Connecting measured tracks across visits", file=sys.stderr, flush=True)
    started = time.perf_counter()
    config = work/"index.json"
    rig = str(work/"section-0.json")
    request = dict(rig=rig, sections=sections(poses), poses=poses, index_cache=str(cache or ""),
                   index_images=str(inputs[0]), index_masks=str(inputs[1]))

    def batches():
        return closing(_detector_batches(work, local, request, invoke, stats, threads))

    try:
        with TemporaryDirectory(dir=work) as tmp:
            folder = Path(tmp)/"index"
            config.write_bytes(encode(request))
            invoke(config, folder, False)
            stats.update(index_seconds=round(time.perf_counter()-started, 4),
                         index_bytes=sum(f.stat().st_size for f in folder.iterdir()))
            tracks, descriptors = load(folder, local, spec, stats)
        with batches() as rows:
            updated, links, peers = connect(work, rows, tracks, descriptors, spec, poses, times, threads, stats)
        if not links:
            return poses, {}
        # Verify the old independent loops again in the proposed gauge.
        if not consistent(updated, stats):
            return poses, {}
        room = 1_000_000-stats["extension"]["proposed"]
        if room and any(peers):
            print("Checking additional measurements on fused tracks", file=sys.stderr, flush=True)
            with TemporaryDirectory(dir=work) as tmp:
                fused = Path(tmp)/"preview"
                before = preview(fused, updated, links)
                stats["revisit"] = dict(preview_bytes=sum(f.stat().st_size for f in fused.iterdir()))
                info = stats["refinement"] = {}
                t = time.perf_counter()
                fused, updated = refine_preview(fused, before, updated, links, info)
                info["total_seconds"] = round(time.perf_counter()-t, 4)
                # The rejected or superseded preview is no longer a fallback.
                unused = fused.with_name("preview" if fused.name == "refined" else "refined")
                if unused.exists():
                    rmtree(unused)
                can_recheck = (spec.get("layout", "separate") == "separate"
                               and spec["width"] == spec["height"] and len(spec["sensors"]) == 2
                               and all(s["model"] == "mei" for s in spec["sensors"]))
                guided = work/"guided.bin" if can_recheck else None
                with batches() as rows:
                    revisit_extensions(point_stream(fused, len(local)), rows, spec, updated, tracks,
                                       descriptors, peers, stats["revisit"], threads, links["extensions"], room,
                                       refined=info["accepted"], times=times, guided=guided)
                appended = stats["revisit"]["appended"]
                if can_recheck and 0 < appended < room:
                    links["recheck"] = dict(images=request["index_images"], masks=request["index_masks"],
                                            start=stats["extension"]["proposed"])
                    if stats["revisit"].get("guided"):
                        links["recheck"]["guided"] = str(guided)
        return updated, links
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 3:
            raise
        stats.update(accepted=False, reason="Native track index or trial fusion rejected")
        return poses, {}
    finally:
        stats["total_seconds"] = round(time.perf_counter()-started, 4)


def solve(work, spec, samples, window, invoke, evidence, *, all_sections=False, loop_inputs=None, previous=None,
          adaptive=None, threads=1, feature_cache=None, ready=None):
    """Return a rig header and lazy checked point stream, never a full walk in RAM."""
    from section_graph import align, check_overlap

    require(not spec.get("raw_tracks"), "Long walks require refined tracks")
    frames = spec["frames"]
    count = len(frames)
    motion = adaptive.motion if adaptive else None
    pairs = {}
    reports = []
    local = []
    files = []
    sections, sparse = [], []
    failures = []
    evidence.update(algorithm=VERSION, sections=sections, sparse=sparse, joins=[], count=count)
    totals = {key: 0 for key in ("features", "feature_total", "frames", "matches",
                                 "match_total", "pairs", "returns", "write_failures")}
    memory = 0

    def run(indices, label, optional=False, retry=False, candidate=False, exhaustive=False, wide_first=False,
            swapped=False):
        nonlocal memory
        indices = list(indices)
        chosen = [frames[i] for i in indices]
        config = work / (label+".json")
        out = work / label
        gaps = [] if exhaustive else offsets(samples, indices, window, retry)
        # Pay for roll hypotheses only in wide sections. Preserve the
        # upright cache and the original schedule on optional anchors.
        roll = retry and any(g <= 3 for g in gaps)
        settings = dict(spec, frames=chosen, walk_gaps=gaps, walk_roll=roll)
        if swapped:
            settings["walk_swap_after"] = len(indices)//2
        if motion and not exhaustive and not optional:
            settings.update(walk_rotations=[sum(motion["rotations"][j], []) for j in indices],walk_gyro_ba=True)
        config.write_bytes(encode(settings))
        info = dict(start=indices[0], count=len(indices), stride=None if exhaustive else indices[1]-indices[0], gaps=gaps,
                    roll=roll, wide=retry)
        if not candidate:
            (sparse if optional else sections).append(info)
        action = "Checking" if adaptive and adaptive.early else "Solving"
        print(f"{action} {label} · positions {indices[0]+1}–{indices[-1]+1}", file=sys.stderr, flush=True)
        started = time.perf_counter()
        budget = len(indices)-1 if exhaustive else len(gaps) if retry else window
        if adaptive:
            code, cached = adaptive.invoke(config,out,budget,invoke,label)
            info.update(cached_section=cached, section_key=adaptive.row["solves"][-1]["key"])
        else:
            code = invoke(config, out, True, budget)
        h = header(out/"run.json")
        require(same_cameras(h, spec) and same_frames(h["views"], chosen),
                f"Incompatible frame selection for {label}")
        hits = reuse(h)
        if adaptive:
            adaptive.row["solves"][-1].update(registered=h["registered"],positions=len(indices),
                                               gyro_pairs=h.get("gyro_pairs",0),gyro_factors=h.get("gyro_factors",0))
            if cached:
                hits = dict.fromkeys(hits,0)
        memory = max(memory, h["peak_bytes"])
        earlier = adaptive.row["solves"][-1].get("early_s", 0.) if adaptive else 0.
        info.update(seconds=round(time.perf_counter()-started+earlier, 4), reused=hits,
                    verified_pairs=h["verified_pairs"], attempted_pairs=len(h["pairs"]),
                    registered=h["registered"], suspect_scale=h["suspect_scale"],
                    rejected_quality=h["quality_rejected_tracks"], rejected_projection=h["projection_rejected_tracks"],
                    peak_bytes=h["peak_bytes"], p95_deg=h["p95_deg"])
        for key in totals:
            totals[key] += hits[key]
        for pair in h["pairs"]:
            a, b = indices[pair["a"]], indices[pair["b"]]
            # The exclusion set is the union of every attempt. Report the
            # strongest proposal count while retaining the initial signal
            # for scheduling more exposures in a rejected section.
            seen = pairs.setdefault((a,b), dict(pair, a=a, b=b, shared_tracks=0))
            merge_pair(seen, pair)
        valid = code == 0 and h["registered"] == len(indices) and not h["suspect_scale"]
        info["accepted"] = valid
        if not valid:
            info["missing"] = [i for i, v in zip(indices,h["views"]) if not v["registered"]]
        if candidate:
            return info, h, str(out/"run.json")
        path = str(out/"run.json")
        if wide_first and not valid:
            other, model, alternative = run(indices, label+"-narrow", candidate=True)
            evidence.setdefault("retries", []).append(info if other["accepted"] else other)
            if other["accepted"]:
                sections[-1], h, path, valid = other, model, alternative, True
        if not valid:
            if optional:
                return None
            if not retry and window == 5:
                # Only widen an unsupported local solve. Keep attempted pairs
                # in the exclusion table even if their model was discarded.
                evidence.setdefault("retries", []).append(sections.pop())
                return run(indices, label+"-wide", retry=True)
            error = (f"Rejected {label} ({h['registered']}/{len(indices)} registered, "
                     f"suspect scale {h['suspect_scale']}, starting at position {indices[0]+1})")
            if all_sections:
                failures.append(error)
                return
            raise ValueError(error)
        if optional:
            return dict(zip(indices, h["views"], strict=True))
        reports.append(h)
        local.append((indices[0], h["views"]))
        files.append(dict(start=indices[0], path=path))

    windows = adaptive.windows if adaptive else boundaries(count) if previous is None else retain_windows(samples, previous)
    if previous is not None:
        evidence.update(retained_windows=True)
    # Learn the matching budget from the first consecutive failures in
    # sparse footage. Reset on dense intervals. Retain the other schedule
    # as a fallback so switching never forces an otherwise avoidable gap.
    narrow_failures = 0
    for i, (start, end) in enumerate(windows):
        # During preparation, stop at the first window without complete,
        # immutable inputs. Only the normal pass may publish a solution.
        if ready is not None and not ready(end):
            return
        sparse_window = (motion and window == 5 and
                         (motion["times"][end-1]-motion["times"][start])/(end-start-1) > .2)
        wide_first = bool(sparse_window and narrow_failures >= 2)
        if wide_first:
            adaptive.row.setdefault("wide_first", []).append(i)
        label = f"section-{i}" + ("-wide" if wide_first else "")
        run(range(start, end), label, retry=wide_first, wide_first=wide_first)
        narrow_failures = narrow_failures+1 if sparse_window and sections[-1]["wide"] else 0
    if ready is not None:
        return
    if adaptive:
        adaptive.merge_pairs(pairs)
        adaptive.row.update(native_reuse=totals)
    if failures:
        if adaptive:
            # Batch holes already visible in registered sections with
            # missing exposures, before paying for another import.
            evidence.update(weak_cuts=weak_cuts(files, sections))
        evidence.update(pairs=list(pairs.values()), registered=0,
                        source_frames=[row[0]["frame"] for row in samples],
                        source=samples[0][0]["source"])
        raise ValueError(" / ".join(failures))

    # A complete local reconstruction can still contain a scale or pose jump.
    # On a rejected overlap try the less-supported endpoint first, once per
    # section. Replacements must agree with both neighbors independently.
    attempted = {i for i, row in enumerate(sections) if row["wide"] or window != 5
                 or adaptive and i in adaptive.row.get("wide_first", ())}
    def shared(left):
        return windows[left][1]-windows[left+1][0]

    for right in range(1, len(local)):
        left = right-1
        n = shared(left)
        ends = {left: local[left][1][-n:], right: local[right][1][:n]}
        try:
            check_overlap(ends[left], ends[right])
            continue
        except ValueError as exc:
            reason = str(exc)
        choices = sorted(ends, key=lambda i: min(sum(v["observations_per_sensor"]) for v in ends[i]))
        for i in choices:
            if i in attempted:
                continue
            attempted.add(i)
            start, views = local[i]
            info, h, path = run(range(start, start+len(views)), f"section-{i}-wide", retry=True, candidate=True)
            new = h["views"]
            if info["accepted"]:
                try:
                    if i:
                        check_overlap(local[i-1][1][-shared(i-1):], new[:shared(i-1)])
                    if i+1 < len(local):
                        check_overlap(new[-shared(i):], local[i+1][1][:shared(i)])
                except ValueError as exc:
                    info.update(accepted=False, reason=str(exc))
            retries = evidence.setdefault("retries", [])
            if not info["accepted"]:
                retries.append(info)
                continue
            retries.append(dict(sections[i], accepted=False, reason=reason))
            sections[i], reports[i], local[i], files[i]["path"] = info, h, (start, new), path
            break
        else:
            if adaptive:
                adaptive.merge_pairs(pairs)
            evidence.update(pairs=list(pairs.values()), registered=0,
                            source_frames=[row[0]["frame"] for row in samples], source=samples[0][0]["source"],
                            failed_overlap=dict(start=local[right][0], count=n))
            if all_sections:
                evidence.update(weak_cuts=weak_cuts(files, sections))
            raise ValueError(f"Rejected join {left}/{right}: {reason}")

    # Use independently reconstructed wider baselines for long-range edges.
    # A coarse solve can fail at large time steps. In that case only use
    # shorter, fully registered bridges passing the same pose checks.
    stride = math.ceil(count/256)
    # The adaptive grid is based on source times. Every other slot can be
    # seconds apart on sparse input, or near-identical in a turn.
    sparse_grid = motion and (motion["times"][-1]-motion["times"][0])/(count-1) > .2
    anchors = None if sparse_grid else run(range(0, count, stride), "backbone", True)
    bridges = []
    if anchors is None and stride > 2 and not sparse_grid:
        for start in range(0, count-256, 288):
            bridge = run(range(start, min(start+480,count), 2), f"bridge-{start}", True)
            if bridge:
                bridges.append(bridge)
    modules = ["section_graph"]
    observations = []
    cache = {}
    if motion:
        from section_motion import observe
        from inertial_bundle import adjust
        modules.extend(["section_motion","inertial_bundle"])
        imu = dict(backbone="sparse timing" if sparse_grid else "attempted", bundle={})
        evidence.update(inertial=imu)
        observations = observe(local,motion,imu)
    try:
        graph = align(local, anchors=anchors, bridges=bridges,observations=observations)
    except ValueError as exc:
        if not observations:
            raise
        imu.update(reason=str(exc))
        graph = align(local, anchors=anchors, bridges=bridges)
    if motion:
        graph["poses"] = adjust(graph["poses"],files,spec,motion,imu["bundle"],cache=cache)
    visits, joint_accepted = [], False
    graph_files = {}
    if loop_inputs is not None:
        from loop_search import candidates
        modules.extend(["loop_search", "loop_verify"])
        started = time.perf_counter()
        loops = dict(attempts=[])
        evidence.update(loops=loops, algorithm=VERSION+"+visual-loop/v1")
        proposals = candidates(spec, *loop_inputs, local, evidence=loops)
        loops.update(proposals=proposals, search_seconds=round(time.perf_counter()-started, 4))
        returns = [] if motion else None
        graph = _close_loop(graph, local, anchors, bridges, proposals, run, loops["attempts"],returns)
        if motion:
            modules.extend(["return_search", "visit_support"])
            visits, joint_accepted = _adjust_returns(graph, local, files, spec, motion, cache, loops, returns,
                                                     run, loop_inputs, adaptive)
            if imu["bundle"]["accepted"]:
                evidence["track_graph"] = {}
                graph["poses"], graph_files = _track_graph(
                    work, spec, invoke, loop_inputs, local, files, graph["poses"], visits,
                    motion["times"], threads, feature_cache, evidence["track_graph"])
                modules.extend(["track_graph", "track_search", "track_rotation", "track_extension",
                                "graph_bundle", "graph_storage", "track_refinement"])
                evidence["algorithm"] += "+track-graph/v3"
        loops.update(seconds=round(time.perf_counter()-started, 4))
    if adaptive:
        adaptive.merge_pairs(pairs)
        evidence.update(omitted=adaptive.omitted, algorithm=evidence["algorithm"]+"+adaptive/v2")
        modules.append("adaptive_walk")
        if motion:
            modules.append("x5_motion")
    if motion and (imu["bundle"]["accepted"] or joint_accepted):
        from section_motion import seeds
        graph["transforms"] = seeds(local, graph["poses"])
    poses, transforms = graph.pop("poses"), graph.pop("transforms")
    require(len(poses) == count and len(transforms) == len(files), "Incomplete pose graph")
    evidence.update(graph)
    for part, transform in zip(files, transforms, strict=True):
        part.update(transform)
    config = work / "fusion.json"
    config.write_bytes(encode(dict(rig=str(work/"section-0.json"), sections=files, poses=poses,
                                   visits=visits, **graph_files)))
    result = work / "fused"
    started = time.perf_counter()
    def fusion_failure():
        if all_sections:
            evidence.update(pairs=list(pairs.values()), registered=0, failed_fusion=True,
                            source_frames=[row[0]["frame"] for row in samples], source=samples[0][0]["source"])
            if adaptive:
                evidence.update(candidate_poses=poses)
            if not evidence.get("weak_fused"):
                evidence.update(weak_cuts=weak_cuts(files, sections, limit=100))

    try:
        invoke(config, result, False)
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 3:
            fusion_failure()
        raise
    evidence["fusion_seconds"] = round(time.perf_counter()-started, 4)
    evidence["child_peak_bytes"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * (
        1 if sys.platform == "darwin" else 1024)
    summary = json.loads(read(result/"summary.json"))
    evidence.update(fusion=summary)
    if summary.get("recheck") is not None:
        evidence["algorithm"] += "+patches/v1"
    if summary.get("guided") is not None:
        evidence["algorithm"] += "+guided/v1"
    if visits:
        require(len(visits) == len(summary["visits"]), "Missing visit fusion diagnostics")
        for trial in loops["attempts"]:
            if "fusion_index" in trial:
                trial["fused"] = summary["visits"][trial["fusion_index"]]["accepted"]
    require(len(summary["joins"]) == len(files)-1 and all(j["support"] >= 20 for j in summary["joins"]),
            "Inadequate shared landmark support")

    views = [None]*count
    for (start, section), row in zip(local, sections, strict=True):
        for i, v in enumerate(section, start):
            if views[i] is None:
                views[i] = dict(v, **poses[i])
    require(all(views), "Missing measured pose")
    info = dict(evidence, transforms=transforms, algorithm_sha256=digest(
        Path(__file__).read_bytes() + b"".join(Path(import_module(m).__file__).read_bytes() for m in modules)))
    h = dict(reports[0], views=views, pairs=list(pairs.values()), registered=count, walk=info,
             pair_window=window,
             features_reused=totals["frames"], pairs_reused=totals["pairs"],
             lens_features_reused=totals["features"], lens_pairs_reused=totals["matches"],
             revisit_pairs=totals["returns"], cache_write_failures=totals["write_failures"],
             peak_bytes=memory, tracks3=summary["tracks3"], median_deg=None, p95_deg=None)
    for field in ("aligned", "pose_tracks", "patch_rejected_tracks", "projection_rejected_tracks",
                  "projection_rejected_obs", "quality_rejected_tracks", "quality_rejected_obs",
                  "revisit_verified", "revisit_inliers", "gpu_pairs", "gpu_revisit_pairs", "gpu_expanded",
                  "gpu_fallbacks", "verified_pairs", "backend_ms", "verify_ms", "decode_ms", "features_ms",
                  "match_ms", "map_ms", "refine_ms"):
        h[field] = sum(r[field] for r in reports)
    for field in ("gyro_pairs", "gyro_factors"):
        if field in h:
            h[field] = sum(r[field] for r in reports)
    def checked_points():
        try:
            yield from accumulate(point_stream(result, len(files)), h, summary)
            if adaptive:
                adaptive.validate(h)
        except ValueError:
            if "weak_fused" in h["walk"]:
                evidence.update(weak_fused=h["walk"]["weak_fused"])
            fusion_failure()
            raise

    return h, checked_points(), totals
