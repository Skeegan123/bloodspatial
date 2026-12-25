"""Plan a denser selection from attempted matches without using reference poses."""
import argparse
from bisect import bisect_right
import json
from pathlib import Path
import sys

from source_frames import read_metadata, records


def _expand(selection, failure, source, grid):
    """Spend the next exposures only at boundaries of disconnected components."""
    if (failure.get("status") != "rejected" or failure.get("count") != len(selection)
            or failure.get("source") != source or failure.get("source_frames") != selection):
        raise ValueError("Expected a rejection for exactly the preceding targeted selection")
    cuts = set()
    rows = list(failure["sections"])
    if "failed_overlap" in failure:
        # Use isolated holes in a nearly complete wide replacement. A
        # discarded component alone is poor evidence of a specific gap.
        rows.extend(r for r in failure.get("retries", [])
                    if r.get("wide") and 0 < len(r.get("missing", [])) <= .05*r["count"])
    for row in rows:
        if row["accepted"]:
            continue
        start, size = row["start"], row["count"]
        if not (0 <= start and 2 <= size <= len(selection)-start):
            raise ValueError("Invalid rejected section")
        missing = set(row["missing"])
        cuts.update(i for i in range(start, start+size-1) if (i in missing) != (i+1 in missing))
    if "failed_overlap" in failure:
        overlap = failure["failed_overlap"]
        start, size = overlap["start"], overlap["count"]
        if not (0 <= start and 2 <= size <= len(selection)-start):
            raise ValueError("Invalid rejected overlap")
        if not any(start < row["cut"] < start+size for row in failure.get("weak_cuts", [])):
            cuts.update(range(start, start+size-1))
    # Include one neighboring interval on each side to build multi-view
    # support. Avoid filling the entire unregistered part of a section.
    result = set(selection)
    for row in failure.get("weak_cuts", []):
        k, support = row["cut"], row["crossing3"]
        if not 0 < k < len(selection) or not 0 <= support < (100 if failure.get("failed_fusion") else 20):
            raise ValueError("Invalid support cut")
        if failure.get("failed_fusion"):
            # The entire trajectory registered but landmark fusion lost
            # support. Revisit a full five-offset neighborhood on each side.
            cuts.update(range(max(0,k-5), min(len(selection)-1,k+4)))
            continue
        a, b = selection[k-1:k+1]
        candidates = grid[bisect_right(grid, a):bisect_right(grid, b-1)]
        # Fill the weakest gaps first. One midpoint is enough for a mild
        # dip, two evenly spaced exposures if support fell below half.
        if support < 10:
            result.update([*candidates[:1], *candidates[-1:]])
        elif candidates:
            result.add(min(candidates, key=lambda t: abs(2*t-a-b)))
    for cut in cuts:
        if not 0 <= cut < len(selection)-1:
            raise ValueError("Invalid missing boundary")
        a = selection[max(0, cut-1)]
        b = selection[min(len(selection)-1, cut+2)]
        result.update(grid[bisect_right(grid, a):bisect_right(grid, b)])
    if len(result) == len(selection):
        raise ValueError("No unused subdivisions at the rejected boundaries")
    return sorted(result)


def suggest(samples, failure, count, *, targeted=False, after=()):
    """Retain the selected originals and add intermediate exposures in weak regions."""
    if (failure.get("status") != "rejected" or len(samples) != failure["count"]
            or not 2 <= count <= len(samples)):
        raise ValueError("Expected rejected diagnostics from the same selection and a valid prefix")
    indices = [row[0]["frame"] for row in samples]
    if any(type(i) is not int or i < 0 for i in indices) or any(b <= a for a,b in zip(indices,indices[1:])):
        raise ValueError("Expected increasing video frame indices")
    if ("source_frames" in failure and failure["source_frames"] != indices
            or "source" in failure and failure["source"] != samples[0][0]["source"]):
        raise ValueError("Diagnostics refer to different exposure indices")
    if not failure.get("pairs"):
        raise ValueError("Need attempted pairs from a solve with --all-sections")
    pairs = {(p["a"], p["b"]): p.get("first_candidates", p["candidates"]) for p in failure["pairs"]}
    weak = set()
    regions = list(failure["sections"])
    if "failed_overlap" in failure:
        regions.append(dict(failure["failed_overlap"], accepted=False))
    for row in regions:
        start, size = row["start"], row["count"]
        if not (type(start) is int and type(size) is int and 0 <= start and 2 <= size <= len(indices)-start):
            raise ValueError("Invalid section range")
        if not row["accepted"]:
            weak.update(range(start, start + size - 1))
    result = [indices[0]]
    grid = []
    for i in range(count-1):
        a, b = indices[i:i+2]
        if targeted or i in weak:
            # Candidate counts are a scheduling hint, never geometric support.
            # A two-step match tests whether a third view might share a track.
            direct = pairs.get((i, i+1), 0)
            before = pairs.get((i-1, i+1), 0)
            forward = pairs.get((i, i+2), 0)
            across = max(before, forward)
            if direct >= 1600 and across >= 500:
                parts = 1
            elif direct >= 800 and across >= 180:
                parts = 2
            elif direct >= 300 and across >= 60:
                parts = 3
            elif direct >= 100:
                parts = 4
            else:
                parts = 6
            parts = min(parts, b-a)
            slots = range(1, parts)
            if targeted:
                grid.extend(a + (j*(b-a)+parts//2)//parts for j in slots)
                # Coarsen the same subdivision grid so any later expansion
                # can reuse every exposure. Protect weak triangles even in
                # complete sections, as new windows cross old boundaries.
                if direct >= 400 and across >= 120:
                    slots = []
                elif parts == 6:
                    slots = [2, 4]
                elif parts > 1:
                    slots = [(parts+int(forward < before))//2]
            result.extend(a + (j*(b-a)+parts//2)//parts for j in slots)
        result.append(b)
    for retry in after:
        if not targeted:
            raise ValueError("Use --after with --targeted")
        result = _expand(result, retry, samples[0][0]["source"], grid)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("prep", type=Path)
    cli.add_argument("diagnostics", type=Path, help="Rejected solve.json from --all-sections")
    cli.add_argument("output", type=Path)
    cli.add_argument("--prefix", type=int, help="Only plan the first N original positions")
    cli.add_argument("--targeted", action="store_true",
                     help="Insert at most two measurements per weak interval across the whole walk")
    cli.add_argument("--after", action="append", type=Path, default=[],
                     help="Rejected --targeted solve to expand at missing boundaries (repeat in order)")
    args = cli.parse_args()
    try:
        spec = json.loads(read_metadata(args.prep/"rig.json"))
        samples = records(spec, sidecar=args.prep/"source-frames.json")
        failure = json.loads(read_metadata(args.diagnostics))
        if "source" not in failure:
            print("Warning: older diagnostics have no recording identity. Check the input selection.", file=sys.stderr)
        n = len(samples) if args.prefix is None else args.prefix
        indices = suggest(samples, failure, n, targeted=args.targeted,
                          after=(json.loads(read_metadata(path)) for path in args.after))
        with args.output.open("x") as f:
            json.dump(indices, f)
        print(f"{n} originals + {len(indices)-n} intermediate exposures", file=sys.stderr)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
