"""Partition the frozen workspace inventory without assuming a test filename pattern."""

import json
import subprocess
import sys


def shard(path):
    if path.startswith("apps/cli/"):
        return "cli-tests"
    if path.startswith(("packages/sfm/", "packages/adjust/", "packages/vision/", "packages/walk/")):
        return "solver-tests"
    if path.startswith("packages/"):
        return "package-tests"
    # Keep Studio and any new workspace members in the job with GTK.
    return "app-tests"


def tests(command):
    inventory = json.loads(subprocess.check_output([*command, "--list", "--json"]))
    choices = inventory["choices"]
    if inventory["omitted"] or not (len(choices) == inventory["listed"] == inventory["picked"]):
        sys.exit("Incomplete Blood test inventory")
    return choices


def main(store, task):
    command = ["blood", "--db", store, "--frozen", "test"]
    selected = [item for item in tests(command) if shard(item["path"]) == task]
    if not selected:
        sys.exit(f"No tests selected for {task}")
    command.append("--exact")
    for item in selected:
        command.extend(["-k", item["name"]])
    # Fail if the compiler resolves even one filter differently from the full list.
    if sorted(item["id"] for item in tests(command)) != sorted(item["id"] for item in selected):
        sys.exit(f"Blood test selection changed for {task}")
    sys.exit(subprocess.call(command))


if __name__ == "__main__":
    main(*sys.argv[1:])
