#!/usr/bin/env python3
"""Pack a saved Blood SfM run as a self-contained, offline Studio document."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
from buffers import lens_centers, strict_track

HERE = Path(__file__).resolve().parent


def pack(directory, masks=None):
    run = json.loads((directory / "run.json").read_bytes())
    if run.get("model") == "rig" and run.get("schema") == 2:
        from ground import estimate
        centers = lens_centers(run)
        step = len(run["points"])//24000 + 1
        sample = []
        for i, point in enumerate(run["points"]):
            positions = len({o["i"] for o in point["obs"]})
            if strict_track(point, centers, positions):
                point["strict"] = True
            if positions >= 3 and i % step == 0:
                sample.append(point["xyz"])
        run["ground"] = estimate(run, sample)
    scores = directory / "scores.json"
    target = directory.resolve()
    name = target.name
    if name == "result":
        name = target.parent.parent.name if target.parent.name.isdigit() else target.parent.name
    data = {
        "run": run,
        "name": name,
        "scores": json.loads(scores.read_bytes()) if scores.exists() else None,
        "photos": [],
        "masks": [],
    }
    for index, view in enumerate(run["views"]):
        image = directory / f"view-{index}.jpg"
        encoded = base64.b64encode(image.read_bytes()).decode() if image.is_file() else None
        data["photos"].append(encoded)
        if masks is not None:
            lenses = []
            for name in view.get("masks", []):
                path = masks / name
                if Path(name).name != name or path.is_symlink() or not path.is_file():
                    raise ValueError(f"Expected a mask file in {masks} for view {index}")
                raw = path.read_bytes()
                if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError(f"Expected a PNG mask at {path}")
                lenses.append(base64.b64encode(raw).decode())
            data["masks"].append(lenses)

    js = "\n".join((HERE / name).read_text(encoding="utf-8") for name in ("cloud.js", "point.js", "pulse.js", "studio.js"))
    digest = base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()
    page = (HERE / "index.html").read_text(encoding="utf-8")
    page = page.replace("SCRIPT_HASH", digest)
    page = page.replace("/* STYLES */", (HERE / "studio.css").read_text(encoding="utf-8"))
    page = page.replace("/* SCRIPT */", js)
    # JSON is inert. A filename must never close the data element or insert HTML.
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    path = directory / "studio.html"
    if path.is_symlink():
        raise ValueError("Refusing to overwrite a linked Studio document")
    path.write_text(page.replace("<!-- DATA -->", payload), encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Directory containing run.json and view-N.jpg")
    parser.add_argument("--masks", type=Path, help="Also embed the PNG masks from this directory")
    args = parser.parse_args()
    try:
        print(pack(args.run, args.masks))
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(str(error))
