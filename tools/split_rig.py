"""Prepare two independent sections and a repair manifest from an ordered rig.

Use inclusive frame numbers as displayed in Studio. A slice of the original
manifest keeps its numbering for both arguments. No images are copied.
"""
import argparse
import json
from pathlib import Path


def split(spec, gap, selection, out, stride=1):
    frames = spec["frames"]
    first, last = selection or (1, len(frames))
    lo, hi = gap
    if not 1 <= first < lo <= hi < last <= len(frames):
        raise ValueError("The gap must lie inside the selection with frames on both sides")
    if stride < 1:
        raise ValueError("Sampling stride must be positive")
    # Anchor both sections to the same source index. Restarting the stride
    # on the right would change the frames in a previously solved section.
    sampled = range(first-1, last, stride)
    left = [frames[i] for i in sampled if i < lo-1]
    right = [frames[i] for i in sampled if i >= hi]
    inserted = frames[lo-1:hi]
    full = left + inserted + right
    if len(full) > 256 or min(len(left), len(right)) < 3 or len(inserted) > 58:
        raise ValueError("Select at most 256 frames, with at least three on each side and at most 58 in the gap")
    # Keep detector settings identical even if a component drops below
    # the long-walk threshold or only one section is longer than 64.
    if spec.get("raw_tracks"):
        raise ValueError("Repair requires refined tracks")
    if spec.get("adaptive") is None:
        spec["adaptive"] = len(full) > 64 and not spec.get("high_detail")
    out.mkdir(parents=True)
    for name, group in (("left", left), ("right", right), ("broken", left+right),
                        ("full", full)):
        (out/(name+".json")).write_text(json.dumps(dict(spec, frames=group), indent=2)+"\n")
    overlap = min(5, len(left), len(right), (64-len(inserted))//2)
    print(f"{len(left)} left + {len(inserted)} inserted + {len(right)} right. Use --overlap {overlap}.")
    if stride != 1:
        print(f"Gap in the sampled manifest: {len(left)+1}–{len(left)+len(inserted)}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("out", type=Path, help="New directory for the four manifests")
    parser.add_argument("--gap", type=int, nargs=2, required=True, metavar=("FIRST", "LAST"))
    parser.add_argument("--range", type=int, nargs=2, metavar=("FIRST", "LAST"))
    parser.add_argument("--stride", type=int, default=1,
                        help="Sample every Nth frame from the start of the range, keeping all frames in the gap")
    args = parser.parse_args()
    try:
        split(json.loads(args.manifest.read_bytes()), args.gap, args.range, args.out, args.stride)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
