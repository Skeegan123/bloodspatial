"""Restore six exposures in a rendered room and compare a repair with a fresh solve."""
from argparse import ArgumentParser
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import numpy as np
from scipy.spatial.distance import pdist
from scipy.spatial.transform import Rotation

from compare_walks import agreement, fit, pose_arrays
from project_reader import BINARY, Project, digest, require
from project_replay import measure, run_stage
import room

COUNT = 269
MISSING = range(54, 60)
BRUSH = 32


def plan(scene, folder):
    rig = json.loads((scene/"rig.json").read_bytes())
    require(rig["frames"] == [room.frame("loop", i, COUNT, clock=True) for i in range(COUNT)],
            "Expected the clocked 269-position room")
    room.check_recording(scene/"source-frames.json", room.recording("loop", COUNT), rig["frames"])
    rig["frames"] = [frame for i, frame in enumerate(rig["frames"]) if i not in MISSING]
    shutil.copyfile(scene/"source-frames.json", folder/"source-frames.json")
    gap = folder/"gap.json"
    gap.write_text(json.dumps(rig))
    return gap


def pose(view):
    r = np.asarray(view["r"]).reshape(3, 3)
    return -r.T @ view["t"], r


def local_errors(model, reference, original):
    """Fit centers to the room in meters, holding out the gap and six cameras on each side."""
    left = [i*room.STEP for i in range(MISSING.start-6, MISSING.start)]
    right = [i*room.STEP for i in range(MISSING.stop, MISSING.stop+6)]
    anchors = [i for i in sorted(original)[::2] if i not in left+right]
    x, _ = pose_arrays(model, anchors)
    y, _ = pose_arrays(reference, anchors)
    q, scale, offset = fit(x, y)
    new = sorted(set(reference)-set(original))
    require(new == [i*room.STEP for i in MISSING], "Wrong held-out insertion")
    all_centers, _ = pose_arrays(reference, sorted(reference))
    span = pdist(all_centers).max()

    def errors(frames):
        points, rotations = pose_arrays(model, frames)
        target, axes = pose_arrays(reference, frames)
        distance = np.linalg.norm(scale*(points @ q)+offset-target, axis=1)
        angle = Rotation.from_matrix(rotations @ q @ axes.transpose(0, 2, 1)).magnitude()
        return dict(frames=frames, max_center_percent=float(100*distance.max()/span),
                    max_rotation_degrees=float(np.degrees(angle.max())))

    result = dict(left=errors(left), right=errors(right))
    if model.keys() != original.keys():
        result["inserted"] = errors(new)
    return result


def snapshot(p, number):
    rev = p.revision(number)
    a = p.archive(number)
    h = a.header
    slots = rev["walk_plan"]["frames"]
    require(slots == [row[0]["frame"] for row in p.capture(rev)["lenses"]], "Solution changed source frames")
    require(len(slots) == len(h["views"]) == h["registered"], "Unregistered rig position")
    sections = h["walk"]["sections"]
    model = {s: pose(v) for s, v in zip(slots, h["views"], strict=True)}
    cuts = np.zeros(len(slots), dtype=int)
    for row in a.positions():
        if len(row) >= 3:
            for i, j in zip(row, row[1:]):
                if j-i <= 12:
                    cuts[i] += 1
                    cuts[j] -= 1
    support = cuts.cumsum()[:-1]
    local = [int(support[i]) for i, s in enumerate(slots[:-1])
             if (MISSING.start-1)*room.STEP <= s < MISSING.stop*room.STEP]
    quality = dict(registered=h["registered"], points=a.count, tracks3=a.summary["tracks3"],
                   observations=a.observations, p95_deg=a.summary["p95"], min_local=int(support.min()),
                   weakest_cut=int(support.argmin())+1, gap_support=local,
                   rejected_views=len(slots)-h["registered"], rejected_tracks=h["walk"]["fusion"]["rejected"],
                   reused=[i for i, w in enumerate(sections) if w["cached_section"]],
                   rebuilt=[i for i, w in enumerate(sections) if not w["cached_section"]],
                   windows=[[w["start"], w["count"]] for w in sections])
    quality["insertion_support"] = h["walk"].get("insertion_support", [])
    # The optional cache keys disappear on --fresh. The actual feature
    # digests, camera payload, pairs and every landmark shard must agree.
    clean = [{k: v for k, v in row.items() if k != "lens_feature_keys"} for row in h["views"]]
    return model, quality, (clean, h["pairs"], a.chunks, rev["capture"], rev["constraints"])


def check_capture(project, current, scene):
    with Project(project) as p:
        old = p.revision(2)
        new = p.revision(current)
        p.check_masks(new)
        before = p.capture(old)["lenses"]
        after = p.capture(new)["lenses"]
        actual = [[s["frame"] for s in lenses] for lenses in after]
        require(actual == [[i*room.STEP]*2 for i in range(COUNT)], "Changed exposure order")
        require([row for i, row in enumerate(after) if i not in MISSING] == before, "Rebound lens or clock")
        source = json.loads((scene/"source-frames.json").read_bytes())["source"]
        for i, row in enumerate(after):
            for lens, sample in enumerate(row):
                key = json.dumps(["insv/v1", source, i*room.STEP, lens, lens], separators=(",", ":"))
                require(sample["id"] == hashlib.sha256(key.encode()).hexdigest() and sample["source"] == source
                        and sample["sensor"] == sample["stream"] == lens and sample["pts"] == i*room.STEP*room.TICKS
                        and sample["time_base"] == [1, room.TIMESCALE], "Incorrect exposure identity or timestamp")
        require(p.spec(old)["frames"][BRUSH]["masks"] == p.spec(new)["frames"][BRUSH]["masks"],
                "Lost an earlier mask edit")


def check_connection(report, quality, right):
    link = report["connection"]
    require(link["cut"] == MISSING.start and link["sections"] == [0]
            and [link["local_tracks3"]] == quality["gap_support"], "Wrong local cut support")
    require(link["left_slot"] == MISSING.start-1 and link["right_slot"] == right
            and report["source_frames"][link["left_slot"]] == (MISSING.start-1)*room.STEP
            and report["source_frames"][right] == MISSING.stop*room.STEP, "Rebound a gap endpoint")
    left_frame = (MISSING.start-1)*room.STEP
    right_frame = MISSING.stop*room.STEP
    stride = right_frame-left_frame if right == MISSING.start else room.STEP
    gap = link["source_gap"]
    require(gap["left_frame"] == left_frame and gap["right_frame"] == right_frame
            and gap["unselected_count"] == right_frame-left_frame-(right-link["left_slot"])
            and gap["unselected_ranges"] == [dict(first=i+1, last=i+stride-1)
                                              for i in range(left_frame, right_frame, stride)]
            and gap["candidate_frame"] == left_frame+stride//2, "Wrong remaining source coverage")


def check_plan(project, path, quality):
    report = json.loads(path.read_bytes())
    check_connection(report, quality, MISSING.stop)
    require(report["revision"] == 3 and report["positions"] == COUNT, "Preview for a different revision")
    require(report["source_frames"] == [i*room.STEP for i in range(COUNT)], "Preview changed frames")
    changes = report["changes"]
    require(changes["prior"] == 1 and changes["inserted"] == list(MISSING), "Preview missed the inserted span")
    require(report["checked_insertions"] == list(MISSING), "Wrong insertion guard")
    require({"slot": BRUSH, "lens": 0} in changes["changed_masks"], "Preview missed a mask edit")
    # Initially unmasked pairs also get a white mask for the other lens.
    # Compute the expected changes by comparing lens IDs on each branch.
    with Project(project) as p:
        old = p.revision(1)
        new = p.revision(3)
        a = {row["name"]: row.get("masks", [None, None]) for row in p.spec(old)["frames"]}
        expected = {(i, j) for i, row in enumerate(p.spec(new)["frames"])
                    for j, key in enumerate(row.get("masks", [None, None])) if a.get(row["name"], [None, None])[j] != key}
    require({(m["slot"], m["lens"]) for m in changes["changed_masks"]} == expected, "Wrong mask difference")
    sections = report["sections"]
    require(len(sections) == 2 and all(sections[0].get(k) == "new" for k in ("narrow", "wide"))
            and "cached" in (sections[1]["narrow"], sections[1]["wide"]), "Wrong eligibility")
    require([s["edited_slots"] for s in sections] == [[BRUSH, *MISSING], []], "Misplaced section edits")
    print("Before solving", report["connection"], changes, sections, flush=True)
    return [[w["start"], w["count"]] for w in sections]


def repeated_room(scene, out, binary, settings, original, *, mixed):
    """Make the missing interval an exact repeat of another side of the room."""
    with TemporaryDirectory(dir=out) as d:
        tmp = Path(d)
        project = tmp/"project"
        shutil.copytree(out/"project", project)
        frames = json.loads((scene/"rig.json").read_bytes())["frames"]
        repeated = tmp/"repeated"
        repeated.mkdir()
        wrong = MISSING[1:-1] if mixed else MISSING
        for i, frame in enumerate(frames):
            src = frames[i+130] if i in wrong else frame
            for source, dest in zip(src["images"], frame["images"], strict=True):
                shutil.copyfile(scene/source, repeated/dest)
        measure(binary, tmp, "insert", "insert", scene/"rig.json", repeated)
        check_capture(project, 3, scene)
        manifest = digest(project/"project.json")
        row = run_stage(binary, tmp, "repeat", "solve", *settings)
        evidence = json.loads((tmp/"repeat.json").read_bytes())
        support = evidence["insertion_support"]
        print("Rejection", evidence["reason"], support, flush=True)
        require(row["exit_code"] == 2 and evidence["status"] == "rejected"
                and evidence["reason"].startswith("Inserted position")
                and len(support) == 1 and support[0]["start"] == MISSING.start
                and support[0]["count"] == len(MISSING)
                and support[0]["minimum"] < 20, "Wrong rejection")
        boundary = min(support[0]["before"], support[0]["after"])
        require((boundary >= 20) == mixed, "Wrong failure case")
        require(digest(project/"project.json") == manifest and not list((project/"scratch").iterdir()),
                "A repeated room changed the manifest or left scratch behind")
        row["insertion_support"] = support
        with Project(project) as p:
            require(p.latest == 3 and snapshot(p, 1)[1] == original, "Lost the accepted solution")
        measure(binary, tmp, "read-old", "verify")
        return row


def failed_join(out, binary, settings, original):
    """Replay the fitted sections with contradictory camera order in their shared interval."""
    with TemporaryDirectory(dir=out) as d:
        tmp = Path(d)
        project = tmp/"project"
        shutil.copytree(out/"project", project, ignore=shutil.ignore_patterns("cache"))
        manifest = digest(project/"project.json")
        with Project(project) as p:
            left, right = p.archive(4).header["walk"]["sections"]
            requests = p.revision(4)["walk_plan"]["requests"]
            files = [str(out/"project"/"cache"/(requests[s["section_key"]]["hash"]+".sec")) for s in (left, right)]
        overlap = dict(start=right["start"], count=left["start"]+left["count"]-right["start"])
        # Keep the actual local reports and landmark streams. Force the same
        # conflict on both wider retries, before fusion or insertion checks.
        wrapper = tmp/"conflicting-worker"
        wrapper.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
dest = Path(sys.argv[4])
if sys.argv[1] != "rig" or not dest.resolve().is_relative_to(Path({str(project/'scratch')!r})):
    sys.exit(1)
section = int(dest.name.split("-")[1])
data = Path({files!r}[section]).read_bytes()
end = data.index(b',"points":[')
report = json.loads(data[:end]+b'}}')
report.update(cache_enabled=False, pair_window=int(sys.argv[sys.argv.index("--window")+1]))
if section == 1:
    shared = report["views"][:{overlap["count"]}]
    for view, (r, t) in zip(shared, [(v["r"], v["t"]) for v in reversed(shared)], strict=True):
        view.update(r=r, t=t)
dest.mkdir()
with (dest/"run.json").open("xb") as f:
    f.write(json.dumps(report, separators=(",", ":")).encode()[:-1])
    f.write(memoryview(data)[end:])
""")
        wrapper.chmod(0o700)
        row = run_stage(binary, tmp, "join", "solve", "--revision", "3", *settings, "--fresh", "--binary", wrapper)
        evidence = json.loads((tmp/"join.json").read_bytes())
        require(row["exit_code"] == 2 and evidence["status"] == "rejected"
                and evidence["reason"] == "Inconsistent section overlap after retries"
                and evidence["failed_overlap"] == overlap and not evidence.get("failed_fusion")
                and not evidence.get("insertion_support"), "Wrong overlap rejection")
        sections, retries = evidence["sections"], evidence["retries"]
        starts = sorted(s["start"] for s in retries)
        require(len(sections) == 2 and all(s["accepted"] for s in sections)
                and starts == [left["start"], right["start"]]
                and all(s["registered"] == s["count"] for s in sections+retries)
                and all(s["wide"] and not s["accepted"] and s["reason"] == "Replacement failed its neighbors"
                        for s in retries), "Expected two local fits and two failed replacements")
        require(digest(project/"project.json") == manifest and not list((project/"scratch").iterdir()),
                "Failed join changed history or left scratch behind")
        with Project(project) as p:
            require(snapshot(p, 1)[1] == original, "Lost the accepted solution after a failed join")
        measure(binary, tmp, "verify-join", "verify")
        print("Rejection", evidence["reason"], overlap, flush=True)
        row.update(failed_overlap=overlap, retry_starts=starts)
        return row


def interrupted(out, binary, settings, original):
    """Interrupt a disposable worker between opening a new shard and finishing it."""
    project = out/"project"
    manifest = digest(project/"project.json")
    scratch = sorted((project/"scratch").iterdir())
    wrapper = out/"incomplete-worker"
    failed = out/"made-partial-shard"
    wrapper.write_text(f"""#!{sys.executable}
import os, signal, sys
from pathlib import Path
if sys.argv[1] == 'fuse' and Path(sys.argv[3]).name == 'fused':
    dest = Path(sys.argv[3])
    if not dest.resolve().is_relative_to(Path({str(project/'scratch')!r})):
        sys.exit(1)
    dest.mkdir()
    (dest/'points-0.json').write_bytes(b'[{{"xyz":[')
    Path({str(failed)!r}).touch()
    os.kill(os.getpid(), signal.SIGKILL)
os.execv({str(binary)!r}, [{str(binary)!r}, *sys.argv[1:]])
""")
    wrapper.chmod(0o700)
    result = run_stage(binary, out, "partial", "solve", *settings, "--binary", wrapper)
    require(result["exit_code"] != 0 and failed.is_file(), "Did not reach final fusion")
    require(manifest == digest(project/"project.json") and sorted((project/"scratch").iterdir()) == scratch,
            "Partial fusion changed project or left scratch behind")
    with Project(project) as p:
        require(p.latest == 3 and snapshot(p, 1)[1] == original, "Lost the solution after interruption")
    measure(binary, out, "verify-partial", "verify")
    return result


def edit_after_repair(out, binary, settings):
    """Changing a mask after acceptance must keep the insertion checks active."""
    with TemporaryDirectory(dir=out) as folder:
        tmp = Path(folder)
        project = tmp/"project"
        shutil.copytree(out/"project", project)
        brush = ["--frame", str(MISSING.start+1), "--lens", "0", "--exclude", "207", "203", "34", "30"]
        measure(binary, tmp, "before-mask", "mask", "--revision", "3", *brush)
        measure(binary, tmp, "before-plan", "solve", *settings, "--plan")
        changes = json.loads((tmp/"before-plan.json").read_bytes())["changes"]
        require(changes["prior"] == 1 and changes["inserted"] == list(MISSING)
                and {m["lens"] for m in changes["changed_masks"] if m["slot"] == MISSING.start} == {0, 1},
                "Lost masks on a new exposure before acceptance")
        measure(binary, tmp, "mask", "mask", "--revision", "4", *brush)
        measure(binary, tmp, "plan", "solve", *settings, "--plan")
        report = json.loads((tmp/"plan.json").read_bytes())
        changes = report["changes"]
        require(changes["prior"] == 4 and not changes["inserted"]
                and report["checked_insertions"] == list(MISSING), "Lost insertion history on a branch")
        row = measure(binary, tmp, "remasked", "solve", *settings)
        with Project(project) as p:
            check = p.archive(p.latest).header["walk"]["insertion_support"]
            require(len(check) == 1 and check[0]["minimum"] >= 20 and check[0]["start"] == MISSING.start
                    and check[0]["count"] == len(MISSING), "Skipped rechecking an inserted camera")
        return row


def replay(scene, out, binary, threads, failures):
    project = out/"project"
    stages = {}

    def step(name, action, *args):
        row = measure(binary, out, name, action, *args)
        stages[name] = row

    settings = ["--backend", "cpu", "--imu", "off", "--window", "5", "--threads", str(threads),
                "--loops", "--all-sections"]
    step("init", "init", plan(scene, out), scene)
    step("seed", "solve", *settings)
    with Project(project) as p:
        first = snapshot(p, 1)
    cut = ["--plan", "--cut", str(MISSING.start)]
    step("locate", "solve", *cut, *settings)
    check_connection(json.loads((out/"locate.json").read_bytes()), first[1], MISSING.start)
    step("brush", "mask", "--frame", str(BRUSH+1), "--lens", "0", "--exclude", "205", "201", "35", "29")
    # The imported cameras carry the same clocks and pixels. The edit
    # belongs to the preceding revision and must survive the insertion.
    if failures:
        stages["repeat"] = repeated_room(scene, out, binary, settings, first[1], mixed=False)
        stages["mixed"] = repeated_room(scene, out, binary, settings, first[1], mixed=True)
    step("add", "insert", scene/"rig.json", scene)
    check_capture(project, 3, scene)
    with Project(project) as p:
        before = list(p.history)
        require(p.latest == 3 and [p.revision(j)["parent"] for j in (1, 2, 3)] == [0, 1, 2],
                "Unexpected lineage before solving")
        print("Restore exposures", [i*room.STEP for i in MISSING], "with the existing edit at",
              BRUSH*room.STEP, "lens 0. Expected rebuild in section 0 and hit in section 1.", flush=True)
        print(first[1], flush=True)
    manifest = digest(project/"project.json")
    step("weakest", "solve", "--plan", *settings)
    weakest = json.loads((out/"weakest.json").read_bytes())["connection"]
    require(weakest["cut"] == first[1]["weakest_cut"] and weakest["local_tracks3"] == first[1]["min_local"],
            "Preview disagrees with measured local support")
    step("preview", "solve", *cut, *settings)
    require(digest(project/"project.json") == manifest and not list((project/"scratch").iterdir()),
            "Preview changed the project")
    predicted = check_plan(project, out/"preview.json", first[1])
    if failures:
        # A failed worker can populate usable feature and match caches.
        # Keep that experiment outside the timed repair project.
        with TemporaryDirectory(dir=out) as directory:
            tmp = Path(directory)
            shutil.copytree(project, tmp/"project")
            stages["incomplete"] = interrupted(tmp, binary, settings, first[1])
    step("incremental", "solve", *settings)
    step("fresh", "solve", "--revision", "3", "--fresh", *settings)
    step("verify", "verify")
    check_capture(project, 5, scene)
    with Project(project) as p:
        require(p.latest == 5 and p.history[:4] == before and p.revision(4)["parent"] == p.revision(5)["parent"] == 3,
                "Replaced an accepted revision or solved different inputs")
        incremental, fresh = snapshot(p, 4), snapshot(p, 5)
    if failures:
        stages["join"] = failed_join(out, binary, settings, first[1])
        stages["remasked"] = edit_after_repair(out, binary, settings)
    slots = np.arange(COUNT)*room.STEP
    truth = dict(zip(map(int, slots), zip(*room.path("loop", COUNT)), strict=True))
    trials = dict(seed=first, incremental=incremental, fresh=fresh)
    score = agreement({k: x[0] for k, x in trials.items()}, truth, room.STEP)
    errors = {k: local_errors(x[0], truth, first[0]) for k, x in trials.items()}
    print("Held-out gap and neighbors", errors["incremental"], flush=True)
    results = dict(stages=stages, quality={k: x[1] for k, x in trials.items()}, agreement=score,
                   added_errors=errors["incremental"]["inserted"], local_errors=errors,
                   identical=incremental[2] == fresh[2])
    (out/"comparison.json").write_text(json.dumps(results, allow_nan=False, indent=2))
    print(incremental[1], fresh[1], results["identical"], flush=True)
    require(results["identical"] and predicted == incremental[1]["windows"] == fresh[1]["windows"],
            "Repair disagrees with fresh geometry")
    require(incremental[1]["reused"] == [1] and not fresh[1]["reused"], "Unexpected section invalidation")
    require(min(incremental[1]["gap_support"]) > min(first[1]["gap_support"]), "No local support gain")
    require(errors["incremental"] == errors["fresh"], "Different local poses")
    for group, values in errors["incremental"].items():
        require(values["max_center_percent"] < 0.1 and values["max_rotation_degrees"] < 0.1,
                f"Large pose error in {group}")
    checks = incremental[1]["insertion_support"]
    require(checks == fresh[1]["insertion_support"] and len(checks) == 1
            and min(checks[0]["before"], checks[0]["after"], checks[0]["minimum"]) >= 20, "Unanchored repair")
    print("Held-out positions", score["held_out"], flush=True)
    for name, values in score["models"].items():
        print(name, values["center_rms_percent"], "% center RMS,", values["rotation_median_degrees"],
              "deg median rotation", flush=True)
    require(score["held_out"] >= 130 and score["models"]["incremental"] == score["models"]["fresh"],
            "Different held-out camera agreement")
    for key in ("center_rms_percent", "rotation_median_degrees"):
        require(score["models"]["incremental"][key] <= score["models"]["seed"][key]+0.001, "Camera regression")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New output directory inside a reserved experiment")
    parser.add_argument("--scene", type=Path, help="Reuse an existing generated, clocked 269-position room")
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--threads", type=int, default=min(os.cpu_count() or 1, 8))
    parser.add_argument("--failures", action="store_true", help="Test wrong rooms, a failed join and a partial worker write")
    args = parser.parse_args()
    require(0 < args.threads <= min(64, os.cpu_count() or 1), "Invalid thread count")
    os.environ.update(BLOOD_THREADS=str(args.threads))
    binary = args.binary.resolve(strict=True)
    args.out.mkdir(parents=True)
    scene = args.scene or args.out/"render"
    if args.scene is None:
        room.generate(scene, "loop", COUNT, clock=True)
    replay(scene.resolve(strict=True), args.out.resolve(), binary, args.threads, args.failures)
