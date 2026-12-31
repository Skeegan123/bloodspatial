"""Recognize only the pinned dependency's reach-analysis failures, never test results."""

import json
import sys


def smear_only(report):
    expected = {
        "route": "query-v2", "scope": "Reaching", "listing": True, "ok": False,
        "exit_code": 2, "listed": 0, "executed": 0, "failed": 0, "omitted": 0,
    }
    if any(report.get(k) != v for k, v in expected.items()):
        return False
    rows = report["refusals"]
    if not rows or len(rows) != report["refused"]:
        return False
    for row in rows:
        name, why = row["name"], row["why"]
        if not why.startswith("incomplete reach: [check] rejected service_wiring at expression "):
            return False
        if name in {"hevc.apple.tools.main", "hevc.cli.main", "hevc.fuzz.main"}:
            if "only the project itself may wire `std.sys.Host`" not in why:
                return False
        elif name in {"mp4.add_tracks_wide", "mp4.copy_wide", "mp4.fuzz.try_input", "mp4.pack_wide",
                      "mp4.save_wide", "mp4.tool.command", "mp4.tool.join_files", "mp4.tool.run", "mp4.write_file_wide"}:
            if "needs `std.tasks.Tasks` (`.Scheduler`)" not in why:
                return False
        else:
            return False
    return True


if __name__ == "__main__":
    sys.exit(0 if smear_only(json.load(sys.stdin)) else 1)
