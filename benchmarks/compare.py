#!/usr/bin/env python3
"""Compare median benchmark metrics. Optional budgets fail with exit status 1."""

import argparse
import json
import math
from pathlib import Path


# Short, stable names for quantities agents actually optimize. The limits use
# these units, so changing a display format cannot silently change a budget.
def metrics(summary, name):
    m = summary["results"][name]["median"]
    values = {k: m[k] for k in (
        "wall_seconds", "cpu_seconds", "tracks3", "tracks5", "grid3", "masked", "median3_deg", "p95_3_deg"
    )}
    values.update(rss_mib=m["peak_rss_bytes"]/2**20, binary_bytes=summary["variants"][name]["binary_bytes"],
                  strict=m["strict"]["0.15"]["points"], strict_cells=m["strict"]["0.15"]["cells"],
                  strict_unmasked=m["strict"]["0.15"]["unmasked"])
    for group in ("short", "long", "gap_128_plus"):
        row = m.get("pose", {}).get(group, {})
        if row.get("evaluated"):
            for stat in ("median_deg", "p90_deg"):
                values[f"{group}_{stat}"] = row[stat]
    if "truth" in m:
        truth = m["truth"]
        for k in ("center_rmse_mm", "sensor_rmse_mm", "endpoint_error_mm", "p95_rotation_deg"):
            values[k] = truth[k]
        for group, prefix in (("surface3", ""), ("surface5", "five_"), ("surface_strict", "strict_")):
            if group not in truth:
                continue
            band = truth[group]
            values[prefix+"within_1cm"] = band["within_1cm"]
            # A distance is undefined when one trial lost this entire subset.
            if "median_cm" in band and "p90_cm" in band:
                values[prefix+"surface_cm"] = band["median_cm"]
                values[(prefix or "surface_")+"p90_cm"] = band["p90_cm"]
    if not all(math.isfinite(v) for v in values.values()):
        raise ValueError("Nonfinite metric")
    return values


def stage_times(row):
    times = row.get("solver", {})
    fields = ["decode_ms", "features_ms", "match_ms", "refine_ms"]
    # Older builds timed verification inside mapping.
    if "verify_ms" in times:
        fields.extend(("verify_ms", "map_ms", "backend_ms"))
    result = {k: times[k] for k in fields if k in times}
    if not all(math.isfinite(v) and v >= 0 for v in result.values()):
        raise ValueError("Invalid stage time")
    return result


def compatible(a, b):
    if not a["complete"] or not b["complete"]:
        raise ValueError("Incomplete comparison")
    if a.get("rss_method", "wait4") != b.get("rss_method", "wait4"):
        raise ValueError("Different RSS measurement methods. Rerun both variants with the same harness.")
    for field in ("schema", "fixture_sha256", "effective_spec_sha256", "protocol", "window", "start",
                  "frames", "masked", "threads", "truth_sha256", "archive_sha256", "pose_evidence",
                  "evaluated_rows_sha256"):
        if a.get(field) != b.get(field):
            raise ValueError(f"Incompatible {field}. Measure both variants together in one rig.py run.")
    if a is not b and a["archive_sha256"] and not a.get("evaluated_rows_sha256"):
        raise ValueError("Separate summaries need evidence of identical pose pairs")
    if a["environment"]["host"] != b["environment"]["host"]:
        raise ValueError("Different measurement hosts")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="summary.json containing the baseline and usually both variants")
    parser.add_argument("baseline", help="variant key in the summary")
    parser.add_argument("candidate", help="variant key to measure against the baseline")
    parser.add_argument("--candidate-summary", type=Path, help="another run of the same experiment")
    for flag in ("min", "max"):
        parser.add_argument("--"+flag, action="append", default=[], metavar="METRIC=VALUE",
                            help="inclusive bound in native units or a factor of the baseline such as 1.02x")
    args = parser.parse_args()
    try:
        a = json.loads(args.summary.read_text())
        b = json.loads(args.candidate_summary.read_text()) if args.candidate_summary else a
        compatible(a, b)
        ref, new = metrics(a, args.baseline), metrics(b, args.candidate)
        if ref.keys() != new.keys():
            raise ValueError("Different available metrics")
        earlier = stage_times(a["results"][args.baseline]["median"])
        later = stage_times(b["results"][args.candidate]["median"])
        for k in earlier:
            if k in later:
                ref[k], new[k] = earlier[k], later[k]
        report = {k: dict(baseline=v, candidate=new[k], ratio=new[k]/v if v else None) for k, v in ref.items()}
        failures = []
        for kind, bounds in (("min", args.min), ("max", args.max)):
            for expression in bounds:
                key, value = expression.split("=")
                if key not in new:
                    raise ValueError(f"No shared measurement for {key}. Run without bounds to list available metrics.")
                limit = float(value.removesuffix("x")) * (ref[key] if value.endswith("x") else 1)
                if not math.isfinite(limit) or limit < 0:
                    raise ValueError(f"Invalid budget {expression}")
                if (new[key] < limit if kind == "min" else new[key] > limit):
                    failures.append(dict(metric=key, bound=kind, limit=limit, actual=new[key]))
        print(json.dumps(dict(baseline=args.baseline, candidate=args.candidate, metrics=report,
                              failures=failures), indent=2, allow_nan=False))
        return int(bool(failures))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(f"Invalid summary, variant or budget: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
