"""Exercise native still-image reconstruction and the Windows project lock."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import room


def check_project(binary, root, frames):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    project = root / "room project"
    subprocess.run([binary, "spatial", "init", project, frames / "rig.json", frames],
                   capture_output=True, check=True)
    index = (project / "project.json").read_bytes()
    verify = [binary, "spatial", "verify"]
    # The index is replaced atomically. Its stable lock must reject a
    # competing process, retain existing contents and release on close.
    lock = project / ".project.lock"
    subprocess.run([*verify, project], capture_output=True, check=True)
    if not lock.is_file() or lock.stat().st_size:
        raise RuntimeError("Expected the first verification to create an empty lock file")
    sentinel = b"retain these bytes"
    lock.write_bytes(sentinel)
    with lock.open("r+b") as handle:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LockFile.argtypes = [wintypes.HANDLE] + [wintypes.DWORD] * 4
        if not kernel.LockFile(msvcrt.get_osfhandle(handle.fileno()), 0, 0, 0xffffffff, 0xffffffff):
            raise ctypes.WinError(ctypes.get_last_error())
        result = subprocess.run([*verify, project], capture_output=True, timeout=10)
        if result.returncode != 2 or b"This project is already open" not in result.stderr:
            raise RuntimeError(f"Expected a nonblocking lock failure: {result}")
    for path in (project.name, project.as_posix(), project, str(project) + "\\"):
        subprocess.run([*verify, path], cwd=root, capture_output=True, check=True)
    if lock.read_bytes() != sentinel or (project / "project.json").read_bytes() != index:
        raise RuntimeError("Project verification changed the index or lock contents")
    result = subprocess.run([*verify, root], capture_output=True)
    if result.returncode != 1 or b"project.json" not in result.stderr or (root / ".project.lock").exists():
        raise RuntimeError(f"Expected a missing index and no lock outside the project: {result}")
    bad = root / "bad lock"
    (bad / ".project.lock").mkdir(parents=True)
    (bad / "project.json").write_bytes(index)
    result = subprocess.run([*verify, bad], capture_output=True)
    if result.returncode not in (1, 2) or b"lock" not in result.stderr:
        raise RuntimeError(f"Expected a nonregular lock to be rejected: {result}")


def smoke(binary, root):
    frames, output = root / "input frames", root / "room result"
    room.generate(frames, prefix=24, clock=True)
    env = dict(os.environ, BLOOD_THREADS=str(min(4, os.cpu_count() or 1)))
    subprocess.run([binary, "rig", frames / "rig.json", frames, output, "--backend", "cpu",
                    "--window", "5"], env=env, check=True)
    # The same route and tolerances as test_harness.NativeWalk.
    metrics = room.score(output / "run.json", prefix=24, clock=True, source_frames=frames / "source-frames.json")
    print(json.dumps(metrics, allow_nan=False))
    if not (metrics["rmse_cm"] < 2 and metrics["p95_rotation_deg"] < .5
            and metrics["all3"]["median_cm"] < 5):
        raise RuntimeError("Generated room failed the geometry checks")

    bad, rejected = root / "bad calibration.json", root / "rejected"
    bad.write_text("{}", encoding="ascii")
    result = subprocess.run([binary, bad, frames, rejected, "--backend", "cpu"], env=env,
                            capture_output=True)
    if result.returncode != 2 or b"Invalid camera configuration" not in result.stderr or rejected.exists():
        raise RuntimeError(f"Expected invalid calibration to leave no output: {result}")
    if os.name == "nt":
        check_project(binary, root, frames)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="bsfm smoke ") as work:
        smoke(Path(sys.argv[1]).resolve(strict=True), Path(work).resolve(strict=True))
