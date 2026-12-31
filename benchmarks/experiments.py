"""Inspect benchmark storage or reserve a fresh experiment directory. Never delete runs."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import sys

GIB = 1 << 30
RESERVATION = ".reserve-gib"


def usage(path, seen):
    """Logical bytes per experiment. Count hard links once and never follow symlinks."""
    info = path.stat(follow_symlinks=False)
    if stat.S_ISDIR(info.st_mode):
        with os.scandir(path) as children:
            return sum(usage(child, seen) for child in children)
    identity = info.st_dev, info.st_ino
    if identity in seen:
        return 0
    seen.add(identity)
    return info.st_size


def reserved(path):
    if not stat.S_ISDIR(path.lstat().st_mode):
        return 0
    marker = path / RESERVATION
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return 0
    if stat.S_ISREG(info.st_mode) and info.st_size <= 24:
        value = marker.read_bytes()
        if re.fullmatch(rb"[1-9][0-9]*\n", value):
            return int(value) * GIB
    raise ValueError(f"Inspect damaged reservation {marker}")


def plan(root, args):
    used = charged = 0
    out = sys.stderr if args.create else sys.stdout
    paths = sorted(root.iterdir()) if root.exists() else []
    if args.name:
        target = root / args.name
        if os.path.lexists(target):
            raise ValueError(f"Choose a new experiment name. Already exists at {target}")
        # Reservations are a lower bound. They can rule out a request but
        # cannot approve one, since unreserved files and overruns also count.
        if sum(reserved(path) for path in paths) + args.reserve_gib * GIB > args.budget_gib * GIB:
            raise ValueError("Reservation exceeds the experiment budget based on reservations alone. "
                             "Run without arguments for the full usage report.")
    print(f"{root}\n  Used GiB  Budgeted GiB  Experiment", file=out)
    for path in paths:
        size = usage(path, set())
        charge = max(size, reserved(path))
        print(f"{size/GIB:10.3f}  {charge/GIB:12.3f}  {path.name}", file=out)
        used += size
        charged += charge
    volume = root
    while not volume.exists():
        volume = volume.parent
    free = shutil.disk_usage(volume).free
    room = min(args.budget_gib * GIB - charged, free - args.keep_free_gib * GIB - (charged - used))
    print(f"{used/GIB:10.3f}  {charged/GIB:12.3f}  Total, limit {args.budget_gib} GiB", file=out)
    print(f"{free/GIB:.2f} GiB free, keep {args.keep_free_gib} GiB free, "
          f"{max(0, room)//GIB} GiB available for new runs", file=out)
    if not args.name:
        return
    if os.path.lexists(target):
        raise ValueError(f"Choose a new experiment name. Already exists at {target}")
    if args.reserve_gib * GIB > room:
        raise ValueError("Reservation exceeds the experiment budget or free-space allowance")
    if not args.create:
        print(f"Dry run for {args.reserve_gib} GiB at {target}. Add --create to reserve it.")
        return
    target.mkdir(mode=0o700)
    with (target / RESERVATION).open("x", encoding="ascii") as marker:
        print(args.reserve_gib, file=marker)
    print(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?", help="New experiment name, one folder under ~/BloodSpatial/Experiments")
    parser.add_argument("--reserve-gib", type=int, help="Expected peak including failed attempts and scratch")
    parser.add_argument("--budget-gib", type=int, default=32, help="Total experiment budget (default 32)")
    parser.add_argument("--keep-free-gib", type=int, default=80, help="Free-space floor (default 80)")
    parser.add_argument("--create", action="store_true", help="Reserve a new directory and print its path to stdout")
    args = parser.parse_args()
    if args.budget_gib <= 0 or args.keep_free_gib < 0:
        parser.error("Use a positive budget and a nonnegative free-space floor")
    if args.name is None:
        if args.create or args.reserve_gib is not None:
            parser.error("Supply an experiment name and --reserve-gib together")
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.name) or (args.reserve_gib or 0) <= 0:
        parser.error("Use a simple name starting with a letter or digit and a positive --reserve-gib")

    root = Path.home().resolve(strict=True) / "BloodSpatial" / "Experiments"
    for folder in (root.parent, root):
        if folder.is_symlink():
            raise ValueError(f"Refusing linked directory {folder}")
        if args.create:
            folder.mkdir(mode=0o700, exist_ok=True)
    if not args.create:
        return plan(root, args)
    # Serialize the budget check with the exclusive creation of its reservation.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        plan(root, args)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
