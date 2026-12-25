"""Independent geometric cases that can silently reverse a benchmark ranking."""

from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engines import calibration_digest, matches_calibration
from lenses import bearings
from walk_quality import measured_support
from quality import Cloud, PoseArchive, Truth, score


class Geometry(unittest.TestCase):
    def test_saved_bearings_accept_exact_lens_limits_across_importers(self):
        def spec(angle, focal=820.4):
            return dict(width=1024, height=1024, sensors=[dict(max_angle_deg=angle, fx=focal)])

        old = calibration_digest(spec(96))
        self.assertTrue(matches_calibration(spec(96.0), old))
        self.assertTrue(matches_calibration(spec(96), calibration_digest(spec(96.0))))
        self.assertFalse(matches_calibration(spec(96.000001), old))
        self.assertFalse(matches_calibration(spec(96.0, 820.400001), old))

    def test_lens_mates_do_not_substitute_for_a_third_time(self):
        # Three camera centers at x = -1, 0, +1. With zero distortion and
        # xi=0, Mei reduces to a pinhole of focal length 100 px.
        camera = dict(model="mei", fx=100, fy=100, cx=50, cy=50, xi=0, max_angle_deg=80, d=[0]*13)
        centers = np.repeat([[-1., 0, 0], [0., 0, 0], [1., 0, 0]], 2, axis=0)
        xyz = np.array([[0., 0, 5], [0., 1, 5], [0., 0, 500]])
        observations = np.array([
            [0, 0, 70, 50], [0, 2, 50, 50], [0, 4, 30, 50],
            [1, 0, 70, 70], [1, 0, 70.1, 70], [1, 1, 70, 70], [1, 5, 30, 70],
            [2, 0, 50.2, 50], [2, 2, 50, 50], [2, 4, 49.8, 50],
        ])
        cloud = Cloud(np.tile(np.eye(3), (6, 1, 1)), centers, [camera]*2, xyz, observations)
        result = score(cloud, dict(frames=[{}]*3, width=100, height=100), None, support_report=measured_support)
        self.assertEqual(result["tracks3"], 2)
        self.assertEqual(result["extra_lens_observations"], 1)
        self.assertEqual(result["strict"]["0.15"]["points"], 1)  # Too little parallax at z=500.
        self.assertEqual(result["support_0.15"]["point_positions"], 3)
        self.assertEqual(result["unsupported_lens_images"], 1)

    def test_return_to_start_has_an_interior_baseline_and_one_bad_ray(self):
        camera = dict(model="mei", fx=100, fy=100, cx=50, cy=50, xi=0, max_angle_deg=80, d=[0]*13)
        centers = np.array([[0., 0, 0], [1., 0, 0], [-1., 0, 0], [0., 0, 0]])
        # Interleaved frames, a repeated detection and a poor measurement at position 2.
        pixels = np.array([[0, 0, 50, 50], [0, 3, 50, 50], [0, 2, 75, 50],
                           [0, 1, 30, 50], [0, 3, 50, 50]])
        cloud = Cloud(np.tile(np.eye(3), (4, 1, 1)), centers, [camera], np.array([[0., 0, 5]]), pixels)
        report = partial(measured_support, frames=np.array([0, 1, 60, 62]), fps=1)
        info = score(cloud, dict(frames=[{}]*4, width=100, height=100), None, support_report=report)
        self.assertEqual(info["strict"]["0.15"]["points"], 0)
        support = info["support_0.15"]
        self.assertEqual((support["points"], support["point_positions"], support["cells"]), (1, 3, 3))
        self.assertEqual(support["two_each_side_60s"], 0)

    def test_reference_keeps_one_scale_and_rotation_for_poses_and_surface(self):
        # A quarter-turn, translation and 2x scale change the gauge of
        # a triangular path. One camera faces the wrong direction.
        images = np.array([["a"], ["b"], ["c"]])
        centers = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
        with TemporaryDirectory() as directory:
            path = Path(directory)/"reference.npz"
            np.savez(path, images=images, centers_m=centers[:, None],
                     rotations=np.tile(np.eye(3), (3, 1, 1, 1)), room_half_extent_m=[3., 3., 3.])
            truth = Truth(path, [{"images": f} for f in images], 0, 3)
        cloud = Cloud(np.array([[[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]]]*2+[np.eye(3)]),
                      np.array([[5., 4., 2.], [5., 6., 2.], [3., 4., 2.]]), [],
                      np.array([[5., 4., 8.], [5., 4., 7.5]]), np.empty((0, 4)))
        result = truth.score(cloud, np.array([3, 2]))
        self.assertLess(result["center_rmse_mm"], 1e-8)
        self.assertAlmostEqual(result["meters_per_unit"], .5)
        self.assertLess(result["median_rotation_deg"], 1e-5)
        self.assertAlmostEqual(result["p95_rotation_deg"], 81., places=4)
        self.assertLess(result["surface3"]["median_cm"], 1e-9)
        self.assertAlmostEqual(result["surface2"]["median_cm"], 25.)

    def test_rear_fisheye_rays_keep_their_hemisphere(self):
        camera = dict(model="THIN_PRISM_FISHEYE", params=[100, 100, 200, 200] + [0]*8)
        uv = np.array([[200 + 100*np.deg2rad(95), 200]])
        np.testing.assert_allclose(bearings(camera, uv), [[0.996194698, 0, -0.087155743]], atol=1e-8)

    def test_one_training_pair_excludes_both_lenses(self):
        images = np.arange(26).reshape(-1, 2).astype(str)
        rays = np.tile([0., 0, 1], (3, 1))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "pairs.npz"
            np.savez(path, images=images, pairs=[[0, 14], [1, 15], [0, 24]],
                     offsets=np.arange(4), left=rays, right=rays)
            archive = PoseArchive(path, [{"images": f} for f in images], 0, len(images))
        centers = np.zeros((26, 3))
        centers[:, 0] = np.arange(26)//2
        short = archive.score(np.tile(np.eye(3), (26, 1, 1)), centers, {(0, 7)})["short"]
        self.assertEqual((short["excluded"], short["evaluated"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
