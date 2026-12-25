"""Inspect saved landmarks, direct pair attempts and cross-visit matching.

Pair endpoints are zero-based. Cut k separates positions k-1 and k (Studio
frames k and k+1). Shared counts describe the final cloud, irrespective of
which attempt produced a match. Absent rows give no pair-level evidence.
"""
import argparse
from collections import Counter
from itertools import accumulate, combinations, pairwise
import json
from pathlib import Path
from statistics import median
import sys

from workspace import Workspace


NEIGHBORS = 12


def _loop_trials(walk, forward):
    """Tag recorded cross-visit pairs from each exhaustive two-visit solve.

    Its private verification cloud supplies evidence for the graph as a whole.
    No part of that evidence is assigned to an individual pair or fused track.
    """
    trials = []
    for index, attempt in enumerate((walk.get("loops") or {}).get("attempts", []), 1):
        checks = [("A", attempt)]
        for kind, key in (("B", "confirmations"), ("C", "incomplete_checks")):
            checks.extend((f"{kind}{i}", v) for i, v in enumerate(attempt.get(key, []), 1))
        for suffix, solve in checks:
            slots = solve["slots"]
            half = len(slots)//2
            if (not half or len(slots) != 2*half or any(type(i) is not int or not 0 <= i < len(forward)
                    for i in slots) or any(a >= b for a, b in pairwise(slots))):
                raise ValueError("Expected two equal ordered loop visits")
            label = f"{index}{suffix}"
            right = set(slots[half:])
            count = 0
            for a in slots[:half]:
                for b in forward[a].keys() & right:
                    forward[a][b].setdefault("loop_trials", []).append(label)
                    count += 1
            geometry = solve.get("geometry") or {}
            trials.append(dict(id=label, slots=slots, pairs=count, crossing=geometry.get("crossing"),
                               strict_crossing=geometry.get("strict_crossing"), verified=geometry.get("accepted"),
                               graph_accepted=solve.get("accepted"), fused=solve.get("fused"),
                               outside=solve.get("section_support", {}).get("outside"),
                               reason=solve.get("reason", geometry.get("reason"))))
    return trials


def measure(header, tracks, max_gap=5):
    """Stream strictly ordered archive observations once. A 3+ track has at
    least three distinct rig positions. Local support requires actual samples
    on either side no more than max_gap positions apart.
    """
    if max_gap < 1:
        raise ValueError("Expected a positive maximum gap")
    n = len(header["views"])
    forward = [{} for _ in range(n)]
    for p in header.get("pairs", []):
        forward[p["a"]][p["b"]] = {}

    crossing, crossing3, local3 = [0]*n, [0]*n, [0]*n
    # A landmark tracked through intermediate views also connects cameras
    # that were never matched directly. Keep those edges out of the trial log.
    two_view, multi_view = Counter(), Counter()
    total = tracks3 = 0
    for indices in tracks:
        first, last = indices[0], indices[-1]
        total += 1
        crossing[first] += 1
        crossing[last] -= 1
        three = len(indices) >= 3
        if three:
            tracks3 += 1
            crossing3[first] += 1
            crossing3[last] -= 1
            # Consecutive sample intervals are disjoint in cut space. Count
            # one landmark once, even when many attempted pairs span a cut.
            for a, b in pairwise(indices):
                if b-a <= max_gap:
                    local3[a] += 1
                    local3[b] -= 1
            multi_view.update(combinations(indices, 2))
        else:
            two_view[first, last] += 1

    walk = header.get("walk", {})
    trials = _loop_trials(walk, forward)
    pairs = []
    for p in header.get("pairs", []):
        row = {k: p[k] for k in ("a", "b", "candidates", "first_candidates", "verified_inliers",
                                 "revisit_links") if k in p}
        a, b = p["a"], p["b"]
        row.update(forward[a][b], shared_tracks=two_view[a, b]+multi_view[a, b],
                   shared3=multi_view[a, b])
        pairs.append(row)
    shared = [[a, b, count+two_view[a, b], count] for (a, b), count in multi_view.items()
              if b not in forward[a]]
    shared.extend([a, b, count, 0] for (a, b), count in two_view.items()
                  if b not in forward[a] and (a, b) not in multi_view)
    joins = {j["cut"] for j in walk.get("joins", [])}
    joins.update(j["cut"] for j in walk.get("fusion", {}).get("joins", []))
    local = list(accumulate(local3))[:-1]
    cuts = []
    for i, (all_tracks, long_tracks) in enumerate(zip(accumulate(crossing), accumulate(crossing3))):
        if i == n-1:
            break
        neighbors = local[max(0, i-NEIGHBORS):i] + local[i+1:i+1+NEIGHBORS]
        baseline = median(neighbors) if neighbors else None
        cuts.append(dict(cut=i+1, crossing=all_tracks, crossing3=long_tracks, local3=local[i],
                         nearby_median=baseline, ratio=local[i]/baseline if baseline else None,
                         join=i+1 in joins, adjacent_attempted=i+1 in forward[i]))

    weakest = sorted(cuts, key=lambda c: (c["local3"], c["crossing3"]))
    dips = sorted((c for c in cuts if c["ratio"] is not None and c["ratio"] < 1),
                  key=lambda c: c["ratio"])
    summary = dict(positions=n, points=total, tracks3=tracks3, attempted_pairs=len(pairs),
                   pairs_without_shared_tracks=sum(p["shared_tracks"] == 0 for p in pairs),
                   loop_pairs=sum("loop_trials" in p for p in pairs),
                   max_gap=max_gap, neighbors_each_side=NEIGHBORS,
                   weakest=[c["cut"] for c in weakest[:10]],
                   relative_weakest=[c["cut"] for c in dips[:10]])
    graph = walk.get("track_graph") or {}
    blocks = graph.get("blocks", [])
    for row in blocks:
        if (len(row) != 5 or any(type(v) is not int or v < 0 for v in row)
                or not row[0] < row[1] < n or row[0] % 4 or row[1] % 4):
            raise ValueError("Expected ordered four-position track groups")
    if graph:
        fusion = walk.get("fusion") or {}
        summary["track_graph"] = dict(accepted=graph.get("accepted"), reason=graph.get("reason"),
                                      merged=fusion.get("graph", {}).get("merged"),
                                      added=fusion.get("extensions", {}).get("accepted"))
    return dict(summary=summary, cuts=cuts, pairs=pairs, loop_trials=trials,
                other_shared=shared, track_blocks=blocks)


def match_map(project, revision=None, max_gap=5):
    with Workspace(project) as w:
        number = w.latest if revision is None else revision
        archive = w.archive(number)
        samples = w.capture(w.revision(number))["lenses"]
    result = measure(archive.header, archive.track_positions(), max_gap)
    saved = archive.buffers(summary_only=True)[2]
    if (result["summary"]["tracks3"] != saved["tracks3"]
            or [c["crossing3"] for c in result["cuts"]] != saved["crossing3"]):
        raise ValueError("Measured support differs from the archived summary")
    result["summary"]["revision"] = number
    times = []
    for row in samples:
        sample = row[0]
        pts, base = sample["pts"], sample["time_base"]
        times.append((sample["frame"], pts*base[0]/base[1] if pts is not None else None))
    result["exposures"] = times
    result["single_clock"] = (len({row[0].get("source") for row in samples}) == 1 and
                              all(t is not None and u is not None and t < u
                                  for (_, t), (_, u) in pairwise(times)))
    for cut, (frame, seconds) in zip(result["cuts"], times[1:], strict=True):
        cut.update(frame=frame, seconds=seconds)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("--revision", type=int, help="Solved revision (default latest)")
    cli.add_argument("--max-gap", type=int, default=5, help="Maximum local observation gap in positions")
    cli.add_argument("-o", "--output", type=Path, help="New JSON file (default stdout)")
    cli.add_argument("--html", type=Path, help="Also write an offline interactive report")
    args = cli.parse_args()
    try:
        data = match_map(args.project, args.revision, args.max_gap)
        encoded = json.dumps(data, separators=(",", ":"), allow_nan=False)
        if args.output:
            with args.output.open("x") as f:
                f.write(encoded+"\n")
            print(json.dumps(data["summary"]), file=sys.stderr)
        else:
            print(encoded)
        if args.html:
            page = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
            with args.html.open("x", encoding="utf-8") as f:
                f.write(page.replace("__MAP__", encoded.replace("<", "\\u003c")))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
