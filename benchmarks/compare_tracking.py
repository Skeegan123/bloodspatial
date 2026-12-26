"""Compare X5 tracking and saved cameras against a separate Spirula v4 run.

Only for a complete, continuous metric walk. All matches use original display
indices, including the two camera images at each adjusted position. Neither
the external track nor the adjusted cameras establish ground truth.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial.transform import Rotation

from compare_walks import agreement, blood_poses, project_inputs, spirula_poses
from match_compare import model_files, source_rate
from project_reader import require


def rotations(q):
    require(np.isfinite(q).all() and np.allclose(np.linalg.norm(q, axis=-1), 1, atol=1e-6, rtol=0),
            "Invalid tracking quaternion")
    return Rotation.from_quat(np.roll(q, -1, axis=-1)).as_matrix()


def track(stream, count, fps):
    """The v4 rig has lens-to-rig extrinsics. Score lens zero and the two-center midpoint."""
    first = stream.readline(256)
    require(first.strip() == b"spirula-track 4", "Expected Spirula tracking format 4")
    digest = hashlib.sha256(first)
    lenses, chunks, frames = {}, {}, []
    rate = None
    for line in stream:
        digest.update(line)
        row = line.split()
        if not row:
            continue
        if row[0] == b"video":
            require(rate is None and len(row) >= 2, "Expected one reference video")
            rate = float(row[1])
        elif row[0] == b"lens":
            require(len(row) == 9 and int(row[1]) not in lenses, "Invalid reference lens")
            lenses[int(row[1])] = rotations(np.array(row[2:6], float)), np.array(row[6:9], float)
        elif row[0] == b"chunk":
            require(len(row) == 8 and int(row[1]) not in chunks, "Invalid reference chunk")
            chunks[int(row[1])] = int(row[2])
        elif row[0] == b"frame":
            require(len(row) == 17 and len(frames) < count, "Unexpected reference frame")
            frames.append(row[1:])
    require(rate is not None and abs(rate-fps) < 1e-5 and 2 <= len(frames) <= count,
            "Frame count or rate mismatch")
    a = np.asarray(frames, dtype=float)
    # At 60 Hz the tracker can record every second exposure. Never
    # interpret the row number as a frame number or synthesize the gaps.
    step = 2 if fps > 59 and len(a) < count else 1
    schedule = np.arange(0, count, step)
    require(np.isfinite(a).all() and np.array_equal(a[:, 0], schedule)
            and np.all(np.diff(a[:, 3]) > 0), "Unexpected reference display schedule")
    require(set(lenses) == {0, 1} and len(chunks) == 1 and chunks.get(a[0, 1]) == 1
            and np.all(a[:, 1] == a[0, 1]), "Expected a single metric dual-lens chunk")
    state, support = a[:, 2], a[:, 13]
    require(np.isin(state, (0, 1, 2, 3)).all() and np.all(support >= 0)
            and np.array_equal(support, np.round(support)), "Invalid reference support or state")
    valid = (state == 1) & (support > 0)
    ids = schedule[valid]
    require(len(ids), "Reference has no measured poses")
    r = rotations(a[valid, 4:8])
    offset = (lenses[0][1]+lenses[1][1])/2
    require(np.isfinite(offset).all(), "Invalid reference lens offsets")
    centers = a[valid, 8:11] + np.einsum("nji,j->ni", r, offset)
    front = lenses[0][0].T @ r
    counts = dict(frames=count, sampled=len(a), measured=len(ids), first=int(ids[0]), last=int(ids[-1]),
                  unsupported=int(((state == 1) & ~valid).sum()), interpolated=int((state == 2).sum()),
                  untracked=int((state == 0).sum()), bridged=int((state == 3).sum()),
                  sha256=digest.hexdigest())
    times = np.full(count, np.nan)
    times[schedule] = a[:, 3]
    return dict(zip(ids.tolist(), zip(centers, front))), times, counts


def clock_offset(indices, times, external):
    """Use shutter clocks, since nominal presentation time can drift over a long video."""
    require(len(indices) == len(times) and len(indices) >= 2 and np.all(np.diff(indices) > 0)
            and indices[0] >= 0 and indices[-1] < len(external), "Invalid shutter schedule")
    delta = external[indices]-times
    require(np.isfinite(delta).all() and np.ptp(delta) < 2e-6, "Reference shutter clocks disagree")
    return float(np.median(delta))


def check_clocks(motion, external, video):
    require(motion.get("motion") and "times" in motion["motion"], "Missing Blood shutter clock")
    indices = motion["indices"]
    centers = motion["motion"]["times"]
    if video is None:
        offset = clock_offset(indices, centers, external)
        return dict(basis="selected shutter centres", samples=len(indices), offset_seconds=offset)
    # The native tracker uses mid-exposure times. A raw camera track can
    # instead follow the shutter ticks, a variable half-exposure later.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
    try:
        from source_frames import _source
        from x5_motion import exposure_clocks
    finally:
        sys.path.pop(0)
    require(_source(video) == motion["source"], "Video fingerprint mismatch")
    ticks, expected = exposure_clocks(video, len(external))
    require(abs(clock_offset(indices, centers, expected)) < 2e-6, "Blood shutter centres disagree")
    schedule = np.flatnonzero(np.isfinite(external))
    offset = clock_offset(schedule, ticks[schedule], external)
    return dict(basis="camera shutter ticks", samples=len(schedule), offset_seconds=offset,
                checked_centers=len(indices))


def preview_poses(ids, rows, sensors):
    require(len(ids) == len(rows) and len(sensors) == 2, "Incomplete dual-lens trajectory")
    r = np.array([v["r"] for v in rows]).reshape(-1, 3, 3)
    t = np.array([v["t"] for v in rows])
    lenses = np.array([s["r"] for s in sensors]).reshape(2, 3, 3)
    midpoint = np.mean([-q.T @ s["t"] for q, s in zip(lenses, sensors)], axis=0)
    centers = np.einsum("nji,nj->ni", r, midpoint-t)
    return {i: (c, q) for i, c, q in zip(ids, centers, lenses[0] @ r, strict=True)}


def compare(walk, reference, video=None, adjusted=None):
    plan = json.loads((walk/"keyframes.json").read_bytes())
    motion = json.loads((walk/"prepared/motion.json").read_bytes())
    views = plan["views"]
    count = len(views)
    require(plan["status"] == "accepted" and plan["continuous"] and plan["spans"] == 1
            and plan["calibration_units_per_unit"] == 1 and plan["start"] == 0
            and motion["source"] == plan["source"] and motion["count"] == count,
            "Expected a complete metric walk")
    samples = [v["lenses"] for v in views]
    require(all(v["frame"] == i and len(row) == 2 and [s["sensor"] for s in row] == [0, 1]
                and row[0]["frame"] == i and row[0]["source"] == plan["source"]
                for i, (v, row) in enumerate(zip(views, samples))), "Invalid Blood display schedule")
    fps = float(source_rate(samples))
    (sensors, _, _), inputs = project_inputs(walk/"project")
    require(motion["indices"] == list(inputs)
            and motion["lenses"] == [inputs[i][0] for i in inputs] == [samples[i] for i in inputs],
            "Preview, motion and project exposure records disagree")
    if reference.suffix == ".track":
        with reference.open("rb") as stream:
            raw, times, counts = track(stream, count, fps)
    else:
        with model_files(reference) as member, member("tracks/images.track") as stream:
            raw, times, counts = track(stream, count, fps)
        if adjusted is None:
            adjusted = reference
    clocks = check_clocks(motion, times, video)
    ids = [v["frame"] for v in views if v["r"] and v["inliers"] > 0]
    require(ids and len(ids) == plan["poses"] and ids == list(range(ids[0], count)), "Interrupted Blood track")
    models = {"blood_preview": preview_poses(ids, views[ids[0]:], sensors)}
    if (walk/"revisits.json").exists():
        log = json.loads((walk/"revisits.json").read_bytes())
        if log["verdict"]["accepted"]:
            before = (walk/"revisits-before.json").read_bytes()
            require(log["first_pose"] == ids[0] and log["source"] == plan["source"]
                    and log["binary_sha256"] == plan["binary_sha256"]
                    and log["calibration_sha256"] == plan["calibration_sha256"]
                    and log.get("before") == "revisits-before.json"
                    and hashlib.sha256(before).hexdigest() == log["before_sha256"],
                    "Changed uncorrected track")
            models["blood_before_revisits"] = preview_poses(ids, json.loads(before), sensors)
    report = dict(spirula=counts, blood=dict(frames=count, measured=len(ids), first=ids[0],
                                           losses=plan["losses"], missing_after_start=plan["post_bootstrap_missing"]),
                  clocks=clocks, against_track=agreement(models, raw, 1))
    if adjusted is None:
        return report
    external = spirula_poses(adjusted)
    require(all(0 <= i < count for i in external), "Adjusted frame outside source recording")
    tracked = dict(models, spirula_track=raw)
    report["against_adjusted"] = agreement(tracked, external, 1)
    report["with_saved"] = agreement(dict(tracked, blood_saved=blood_poses(walk/"project")), external, 1)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("walk", type=Path, help="Completed walk directory with a verified project")
    parser.add_argument("reference", type=Path, help="Spirula v4 .track file, or a dataset directory or ZIP")
    parser.add_argument("--video", type=Path, help="Original X5 video for variable exposures or subsampled tracks")
    parser.add_argument("--adjusted", type=Path, help="Separate adjusted Spirula dataset with sparse/0")
    args = parser.parse_args()
    print(json.dumps(compare(args.walk, args.reference, args.video, args.adjusted), indent=2, allow_nan=False))
