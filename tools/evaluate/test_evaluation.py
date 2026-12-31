"""Regression checks for independent reconstruction diagnostics."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

import loop
import replay
import score
import texture


class EvaluationTest(unittest.TestCase):
    def test_rgb_cutoff_uses_detector_rounding_only_for_masks(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "masks").mkdir()
            color = (0, 168, 255)  # Detector luma 127, photo luma 128.
            image = Image.new("RGB", (64, 32), color)
            image.paste((128, 128, 128), (32, 0, 64, 32))
            image.save(root / "masks" / "a.png")
            image.putpixel((34, 0), color)
            image.save(root / "a.png")
            run = dict(sensors=[dict(model="equirectangular")],
                       views=[dict(images=["a.png"], masks=["a.png"])])
            grid = texture.texture(run, root, 64, 32, None)
            np.testing.assert_equal(grid[0, 0, 0], [np.nan, 0.])

    def test_initial_pair_requires_distinct_view_indices(self):
        source = score.manifest(score.DEFAULT)
        run = {k: v * source["working_scale"] for k, v in source["calibration"].items()}
        ref = {name: (np.eye(3), np.array([i, 0., 0.])) for i, name in enumerate(("a", "b"))}
        pair = dict(valid=True, a=1, b=0, r=np.eye(3), t=[1., 0., 0.])
        views = [dict(name=name, registered=False) for name in ref]
        run.update(views=views, points=[], pairs=[pair])
        result = score.measure(run, ref, score.DEFAULT)
        self.assertEqual(result["initial_pairs"][0]["a"], "b")
        for a, b in ((-1, 0), (1, -1), (2, 0), (0, 2), (True, 0), (1, False), (1., 0), (0, 0)):
            pair.update(a=a, b=b)
            with self.subTest(a=a, b=b), self.assertRaisesRegex(ValueError, "initial pair"):
                score.measure(run, ref, score.DEFAULT)

    def test_two_view_tracks_leave_loop_pose_metrics_available(self):
        views = [dict(name=str(i), images=[loop.filename("loop", i, j, 4) for j in range(2)],
                      registered=True, r=r.ravel().tolist(), t=(-r @ center).tolist())
                 for i, (center, r) in enumerate(zip(*loop.path(count=4)))]
        with TemporaryDirectory() as directory:
            file = Path(directory) / "run.json"
            points = [dict(xyz=[3, 0, 0], obs=[dict(i=0), dict(i=1)])]
            file.write_text(json.dumps(dict(views=views, points=points, registered=4)))
            result = loop.score(file, count=4)
        self.assertAlmostEqual(result["rmse_cm"], 0.)
        for group in ("all3", "faint3"):
            self.assertEqual(result[group], dict(points=0, within_10cm=0, median_cm=None))

    def test_optimized_replay_checks_fixture_before_solving(self):
        with TemporaryDirectory() as directory:
            datasets = Path(directory) / "datasets"
            images = datasets / "local" / "images"
            images.mkdir(parents=True)
            (images / "0005.png").write_bytes(b"changed")
            fixture = dict(images={"0005.png": "bad"})
            (datasets / "fountain-p11.json").write_text(json.dumps(fixture))
            result = subprocess.run([sys.executable, "-O", replay.__file__], cwd=directory,
                                    capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Fixture checksum mismatch for 0005.png", result.stderr)


if __name__ == "__main__":
    unittest.main()
