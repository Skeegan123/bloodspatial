#!/usr/bin/env python3
"""Make a self-contained local report of complete reconstruction benchmarks."""
import argparse
import json
import math
from pathlib import Path
import re

from compare import stage_times


def title(key, variant):
    if variant["engine"] == "blood":
        if variant.get("legacy_cpu"):
            return "Blood · Earlier CPU"
        name = "Blood"
        if m := re.match(r"blood-(\d+)", key):
            name += " " + m[1]
        device = variant.get("backend")
        if device in ("metal", "vulkan", "cpu", "auto"):
            name += " · " + ("CPU" if device == "cpu" else device.title())
        return name
    if variant["engine"] == "colmap":
        return "COLMAP · " + ("fixed" if variant["rig"] == "fixed" else "refined")
    if variant["engine"] == "spirula":
        return "Spirula"
    raise ValueError("Unsupported engine")


def columns(row, variant):
    # Allow only aggregate numbers. In particular, exclude the raw argument
    # list, paths, command logs, model data, image names and user labels.
    d = dict(wall=row["wall_seconds"], cpu=row["cpu_seconds"], rss=row["peak_rss_bytes"]/2**20,
             size=variant["binary_bytes"]/2**20, registered=row["registered"],
             points=row["points"], three=row["tracks3"], five=row["tracks5"], cells=row["grid3"],
             strict=row["strict"]["0.15"]["points"], coverage=row["strict"]["0.15"]["cells"],
             masked=row["masked"], median=row["median3_deg"], p95=row["p95_3_deg"])
    d.update(stage_times(row))
    for group in ("short", "long", "gap_128_plus"):
        band = row.get("pose", {}).get(group, {})
        if band.get("evaluated"):
            d[group] = band["p90_deg"]
            d[group+"_median"] = band["median_deg"]
            d[group+"_pairs"] = band["evaluated"]
    if "truth" in row:
        t = row["truth"]
        d.update(rms=t["center_rmse_mm"], end=t["endpoint_error_mm"], rotation=t["p95_rotation_deg"])
        for group, prefix in (("surface2", "two_"), ("surface3", ""),
                              ("surface5", "five_"), ("surface_strict", "strict_")):
            if group not in t:
                continue
            band = t[group]
            d[prefix+"near"] = band["within_1cm"]
            if "median_cm" in band and "p90_cm" in band:
                d[prefix+"surface"] = band["median_cm"]*10
                d[prefix+"tail"] = band["p90_cm"]*10
    if not all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in d.values()):
        raise ValueError("Unexpected non-numeric, negative or nonfinite result")
    return d


def dataset(path, name):
    doc = json.loads(path.read_bytes())
    if (not isinstance(doc, dict) or doc.get("schema") != 1
            or doc.get("complete") is not True or not doc.get("results")):
        raise ValueError("Expected a complete schema 1 summary")
    rows = []
    for key, entry in doc["results"].items():
        if len(entry["trials"]) != doc["repeat"]:
            raise ValueError("Incomplete set of measured trials")
        variant = doc["variants"][key]
        rows.append(dict(name=title(key, variant), **{
            k: columns(entry[k], variant) for k in ("median", "minimum", "maximum")
        }))
    if doc["protocol"] not in ("matched", "recommended"):
        raise ValueError("Unknown pairing protocol")
    return dict(name=name, rows=rows, frames=int(doc["frames"]), mask=bool(doc["masked"]),
                threads=int(doc["threads"]), repeat=int(doc["repeat"]), protocol=doc["protocol"],
                window=int(doc["window"]), opaque=doc.get("pose_evidence") == "consistency_only_opaque_auto_pairs")


FORMAT = "bloodspatial-report-1"


def snapshot(suites):
    """Keep one value for constant measurements, and ranges for the rest."""
    records = []
    for suite in suites:
        rows = []
        for row in suite["rows"]:
            low, high = row["minimum"], row["maximum"]
            spread = {k: [low[k], high[k]] for k in row["median"] if low[k] != high[k]}
            rows.append(dict(name=row["name"], median=row["median"], ranges=spread))
        records.append({**suite, "rows": rows})
    return dict(format=FORMAT, suites=records)


def load_snapshot(path):
    doc = json.loads(path.read_bytes())
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not doc.get("suites"):
        raise ValueError("Expected a report snapshot. Use --suite for full benchmark summaries.")
    suites = []
    for s in doc["suites"]:
        if s["protocol"] not in ("matched", "recommended") or not s["rows"]:
            raise ValueError("Invalid report suite")
        rows = []
        for r in s["rows"]:
            median = r["median"]
            if not {"wall","rss","size","registered","three","strict","median"} <= median.keys():
                raise ValueError("Incomplete measurement set")
            low, high = median.copy(), median.copy()
            for k, v in median.items():
                low[k], high[k] = r["ranges"].get(k, (v, v))
                values = (low[k], v, high[k])
                if (not all(type(x) in (int, float) and math.isfinite(x) for x in values)
                        or not 0 <= low[k] <= v <= high[k]):
                    raise ValueError("Invalid range for " + k)
            rows.append(dict(name=r["name"], median=median, minimum=low, maximum=high))
        suites.append(dict(name=s["name"], rows=rows, frames=int(s["frames"]), mask=bool(s["mask"]),
                           threads=int(s["threads"]), repeat=int(s["repeat"]), protocol=s["protocol"],
                           window=int(s["window"]), opaque=bool(s["opaque"])))
    return suites


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--suite", nargs=2, action="append", metavar=("TITLE", "SUMMARY"),
                        help="Short public title and a summary.json. Repeat to add independent suites.")
    source.add_argument("--snapshot", type=Path, help="Saved report JSON instead of private summaries")
    p.add_argument("--out", type=Path, required=True, help="New .html report or .json snapshot")
    args = p.parse_args()
    try:
        rows = (load_snapshot(args.snapshot) if args.snapshot else
                [dataset(Path(path), name) for name, path in args.suite])
        if args.out.suffix.lower() == ".json":
            content = json.dumps(snapshot(rows), allow_nan=False, indent=2, ensure_ascii=False) + "\n"
        else:
            encoded = json.dumps(rows, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
            template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
            content = template.replace("<!-- DATA -->", encoded)
        with args.out.open("x", encoding="utf-8") as output:
            output.write(content)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
