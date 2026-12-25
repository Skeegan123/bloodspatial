"""Compare same-name lens masks and optionally score manually marked pixels.

Requires Pillow and NumPy. Labels use original lens image names and zero-based
integer [x,y] pixels, e.g. {"a.png":{"person":[[17,5]],"background":[[4,8]]}}.
The reference is a comparison run. Only hand labels score correctness.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
from PIL import Image


def exclusions(root, name, size):
    with Image.open(root / name) as image:
        if image.format != "PNG" or image.size != size or image.mode != "L":
            raise ValueError(f"Expected a grayscale PNG at working resolution for {name}")
        return np.asarray(image) < 128


def measure(mask, marks):
    n = int(mask.sum())
    data = Counter(images=1, pixels=mask.size, excluded=n,
                   empty=int(n == 0), full=int(n == mask.size))
    for kind, locations in marks.items():
        if kind not in ("person", "background"):
            raise ValueError(f"Unknown label {kind}")
        for x, y in locations:
            if (type(x) is not int or type(y) is not int
                    or not 0 <= x < mask.shape[1] or not 0 <= y < mask.shape[0]):
                raise ValueError("Expected labeled pixels inside the working image")
            data[kind + "_marked"] += 1
            data[kind + ("_excluded" if kind == "person" else "_retained")] += int(
                bool(mask[y, x]) == (kind == "person"))
    return data


def score(spec, masks, reference, labels):
    size = spec["width"], spec["height"]
    views = spec["frames"]
    if not views or spec.get("layout", "separate") != "separate":
        raise ValueError("Expected a separate-lens rig manifest")
    count = len(spec["sensors"])
    if not count:
        raise ValueError("Expected at least one lens")
    groups = {"candidate": [Counter() for _ in range(count)]}
    if reference:
        groups["reference"] = [Counter() for _ in range(count)]
    seen = set()
    same = changed = intersection = union = 0
    for frame in views:
        if len(frame["images"]) != count or len(frame["masks"]) != count:
            raise ValueError("Expected one mask and one image for every lens")
        for j, (image, name) in enumerate(zip(frame["images"], frame["masks"])):
            if image in seen or Path(name).name != name or not name or name == "..":
                raise ValueError("Expected unique lens images and mask basenames")
            seen.add(image)
            current = exclusions(masks, name, size)
            marks = labels.get(image, {})
            groups["candidate"][j].update(measure(current, marks))
            if reference:
                base = exclusions(reference, name, size)
                groups["reference"][j].update(measure(base, marks))
                diff = int(np.count_nonzero(current != base))
                same += diff == 0
                changed += diff
                intersection += int(np.count_nonzero(current & base))
                union += int(np.count_nonzero(current | base))
    if labels.keys() - seen:
        raise ValueError("Some labels refer to images outside this manifest")
    result = {"frames": len(views)}
    for method, lenses in groups.items():
        total = Counter()
        for lens in lenses:
            total.update(lens)
        result[method] = dict(**total, excluded_fraction=total["excluded"]/total["pixels"],
                              by_lens=lenses)
    if reference:
        result["agreement"] = dict(identical_images=same, changed_pixels=changed,
                                   exclusion_iou=intersection/union if union else None)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Candidate rig.json")
    parser.add_argument("--masks", type=Path, help="Defaults to frames/masks next to the manifest")
    parser.add_argument("--reference", type=Path, help="Comparison mask folder with the same filenames")
    parser.add_argument("--labels", type=Path, help="Optional private point annotations in JSON")
    args = parser.parse_args()
    try:
        annotations = json.loads(args.labels.read_text()) if args.labels else {}
        summary = score(json.loads(args.manifest.read_text()),
                        args.masks or args.manifest.parent / "frames" / "masks",
                        args.reference, annotations)
        print(json.dumps(summary, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        parser.error(str(exc))
