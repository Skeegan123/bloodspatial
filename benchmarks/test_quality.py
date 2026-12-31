"""Independent geometric cases that can silently reverse a benchmark ranking."""

from functools import partial
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from engines import calibration_digest, matches_calibration
from geometry import score_bearings
from lenses import bearings
import room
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

    def test_masks_apply_only_to_the_edited_frame(self):
        camera = dict(model="mei", fx=100, fy=100, cx=50, cy=50, xi=0, max_angle_deg=80, d=[0]*13)
        centers = np.repeat([[-1., 0, 0], [0., 0, 0], [1., 0, 0]], 2, axis=0)
        obs = np.array([[0, slot, 70-20*(slot//2), 50] for slot in (2, 0, 5, 1, 3, 4)])
        cloud = Cloud(np.tile(np.eye(3), (6, 1, 1)), centers, [camera]*2, np.array([[0., 0., 5.]]), obs)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"masks").mkdir()
            for edited in range(3):
                mask = Image.new("L", (100, 100), 255)
                mask.putpixel((70-20*edited, 50), 0)
                mask.save(root/"masks/edit.png")
                frames = [{}, dict(masks=[]), {}]
                frames[edited]["masks"] = ["edit.png"]*2
                result = score(cloud, dict(frames=frames, width=100, height=100), root)
                self.assertEqual(result["masked"], 2)
                self.assertEqual(result["strict"]["0.15"]["unmasked"], 0)

            # Pillow's default luma rounds across the 127/128 and 128/129
            # cutoffs in both directions for these RGB colors.
            spec = dict(frames=[{}, dict(masks=["edit.png"]*2), {}], width=100, height=100)
            for rgb, gray in [((0, 168, 255), 127), ((255, 87, 0), 128),
                              ((0, 170, 255), 128), ((255, 89, 0), 129)]:
                Image.new("RGB", (100, 100), rgb).save(root/"masks/edit.png")
                for feature_gray in (False, True):
                    result = score(cloud, spec, root, feature_gray=feature_gray)
                    keep = gray > 128 if feature_gray else gray >= 128
                    self.assertEqual(result["masked"], 0 if keep else 2)
                    self.assertEqual(result["strict"]["0.15"]["unmasked"], int(keep))

    def test_clocked_prefix_binds_the_route_and_full_length(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)/"scene"
            with patch.object(room, "_texture", return_value=(None, None)), \
                    patch.object(room, "render", return_value=np.zeros((2, 2), np.uint8)):
                room.generate(root, prefix=4, clock=True)
            frames = json.loads((root/"rig.json").read_bytes())["frames"]
            views = [dict(f, registered=True, r=r.ravel().tolist(), t=(-r@x).tolist())
                     for f, x, r in zip(frames, *room.path())]
            report = root/"run.json"
            report.write_text(json.dumps(dict(views=views, registered=4, points=[])))
            self.assertLess(room.score(report, prefix=4, clock=True)["rmse_cm"], 1e-8)
            sidecar = root/"source-frames.json"
            for variant, count in [("loop", room.COUNT), ("oblique", room.COUNT), ("loop", 96)]:
                truth = root/f"{variant}-{count}.npz"
                room.write_truth(truth, variant, count, prefix=4, clock=True)
                if variant == "loop" and count == room.COUNT:
                    Truth(truth, frames, 0, 4, source_frames=sidecar)
                    continue
                with self.assertRaisesRegex(ValueError, "different recording"):
                    room.score(report, variant, count, prefix=4, clock=True)
                with self.assertRaisesRegex(ValueError, "different recording"):
                    Truth(truth, frames, 0, 4, source_frames=sidecar)
            damaged = json.loads(sidecar.read_bytes())
            damaged["clocks"].clear()
            sidecar.write_text(json.dumps(damaged))
            with self.assertRaisesRegex(ValueError, "sidecar"):
                room.score(report, prefix=4, clock=True)

    def test_room_module_writes_the_same_recording_id_as_the_script(self):
        # Discovery adds benchmarks/ to sys.path, masking broken package imports.
        with TemporaryDirectory() as folder:
            path = Path(folder)/"truth.npz"
            subprocess.run([sys.executable, "-E", "-B", "-m", "benchmarks.room",
                            "--clock", "--prefix", "4", "--truth", path],
                           cwd=Path(__file__).resolve().parents[1], check=True)
            with np.load(path, allow_pickle=False) as data:
                self.assertEqual(data["room_source"].item(), room.recording("loop", room.COUNT))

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

    def test_repeating_a_lens_pair_cannot_reweight_the_walk_score(self):
        pose = dict(r=np.eye(3).ravel(), t=[0., 0., 0.])
        run = dict(sensors=[pose]*2, pairs=[],
                   views=[dict(pose, t=[-i, 0., 0.], registered=True) for i in range(8)])
        rays = np.tile([0., 0., 1.], (2, 1))
        data = dict(images=np.arange(16).reshape(8, 2), pairs=np.array([[0, 14], [1, 15]]),
                    offsets=np.arange(3), left=rays, right=rays)
        self.assertEqual(score_bearings(run, data)["short"]["evaluated"], 2)
        for repeated in ([0, 14], [14, 0]):
            data["pairs"][1] = repeated
            with self.assertRaisesRegex(ValueError, "Duplicate bearing pairs"):
                score_bearings(run, data)


if __name__ == "__main__":
    unittest.main()
