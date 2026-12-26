"""Exercise native still-image reconstruction without project storage or video."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import room


def smoke(binary, root):
    frames, output = root / "input frames", root / "room result"
    room.generate(frames, prefix=24, clock=True)
    env = dict(os.environ, BLOOD_THREADS=str(min(4, os.cpu_count() or 1)), OPENBLAS_NUM_THREADS="1")
    subprocess.run([binary, "rig", frames / "rig.json", frames, output, "--backend", "cpu",
                    "--window", "5"], env=env, check=True)
    # The same route and tolerances as test_harness.NativeWalk, without Unix file locks.
    metrics = room.score(output / "run.json", prefix=24, clock=True)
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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="bsfm smoke ") as work:
        smoke(Path(sys.argv[1]).resolve(strict=True), Path(work))
