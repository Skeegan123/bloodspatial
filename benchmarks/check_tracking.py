"""Check equivalent tracking runs before comparing their timings.

Run spatial verify on both saved projects first. Also accepts two previews.
Policy experiments that intentionally change selection need compare_walks.py.
"""
import argparse
import json
from pathlib import Path

from project_reader import Project, digest, require


def load(path):
    return json.loads(path.read_bytes())


def stable(row, ignore=()):
    # Only top-level timers vary. Preserve every nested clock, fit and diagnostic.
    return {k: v for k, v in row.items() if k not in ignore and k not in ("binary_sha256", "seconds")
            and not k.endswith("_s")}


def evidence(plan):
    result = stable(plan, ("peak_raw_bytes", "gpu_pairs", "mask_batches", "mask_workers"))
    if plan.get("prefetch"):
        # The receipt includes worker grouping. Check the actual coverage rows
        # here and the resulting image, mask and detector identities below.
        result["prefetch"] = stable(plan["prefetch"], ("batches", "workers", "receipt", "coverage_hash"))
    return result


def saved(root):
    with Project(root/"project") as project:
        revision = project.revision(project.latest)
        capture = project.capture(revision)
        archive = project.archive(project.latest)
        return (project.latest, capture["lenses"], capture["hashes"], project.spec(revision),
                archive.header["views"], archive.header["pairs"], archive.chunks, archive.summary)


def compare(baseline, candidate):
    previous = None
    times = {}
    for name, root in (("baseline", baseline), ("candidate", candidate)):
        plan = load(root/"keyframes.json")
        log = load(root/"measurements.json")
        require(log["status"] in ("preview only", "accepted") and log["status"] == plan["status"]
                and plan["binary_sha256"] == log["binary_sha256"], "Incomplete run or mixed reports")
        fields = ("options", "status", "slam", "keyframes", "revisits", "selected", "omitted",
                  "points", "registered", "tracks3", "p95_deg", "min_cut", "seeded_pairs", "direct_seeded_pairs")
        check = dict(policy={k: log.get(k) for k in fields}, tracking=evidence(plan),
                     repairs=[a["added"] for a in log["attempts"]])
        timing = {k: plan.get(k) for k in ("binary_sha256", "tracking_s", "preview_s", "decode_s",
                  "decoder_wait_s", "lens_prepare_s", "gpu_pairs", "peak_raw_bytes")}
        timing.update({k: log.get(k) for k in ("selection_s", "revisit_overlap_s", "through_save_s", "seconds")})
        if log.get("revisits"):
            report = load(root/"revisits.json")
            require(report["source"] == plan["source"] and report["binary_sha256"] == plan["binary_sha256"],
                    "Revisit provenance mismatch")
            if report["verdict"]["accepted"]:
                require(digest(root/"revisits-before.json") == report["before_sha256"], "Changed original poses")
            check["returns"] = stable(report)
            timing["revisits"] = {k: report[k] for k in ("probes", "matching_s", "exhausted", "max_match_ns")}
        if log["status"] == "accepted":
            check["project"] = saved(root)
            check["prepared"] = [digest(root/"prepared"/f) for f in ("motion.json", "rig.json", "source-frames.json")]
        if previous is not None:
            for key in check.keys() | previous.keys():
                require(previous.get(key) == check.get(key), f"Changed {key} evidence")
        previous = check
        times[name] = timing
    return dict(times=times, views=len(plan["views"]), poses=plan["poses"], losses=plan["losses"],
                selected=len(plan["selected"]), attempts=len(log["attempts"]), omitted=log.get("omitted", []),
                registered=log.get("registered"), tracks3=log.get("tracks3"), points=log.get("points"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.baseline, args.candidate), indent=2, allow_nan=False))
