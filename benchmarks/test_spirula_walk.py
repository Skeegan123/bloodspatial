"""Protect source frame, scale and orientation conventions in long-walk comparisons."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from compare_walks import agreement
from lenses import LensInversionError
from quality import angular_errors
from return_fit import fits, incompatible, quartets, transfer
from spirula_walk import name_masks
from walk_pixels import score


class WalkComparison(unittest.TestCase):
    def test_invalid_rim_pixel_cannot_pass_or_discard_neighboring_rays(self):
        lens = dict(model="THIN_PRISM_FISHEYE", params=[1, 1, 1, 1, -.5]+[0]*7)
        xy = np.array([[1., 1.], [2., 1.], [1., 1.]])
        rays = np.tile([0., 0., 1.], (3, 1))
        with self.assertRaises(LensInversionError):
            angular_errors(lens, xy, rays, penalize_invalid=False)
        errors, rejected = angular_errors(lens, xy, rays, penalize_invalid=True)
        self.assertEqual(rejected, 1)
        np.testing.assert_allclose(errors, [0., 180., 0.])

    def test_fixed_cameras_distinguish_feasible_impossible_and_ambiguous_returns(self):
        # Two nearby observations per visit. Lens mates at the same instant
        # cannot complete an arm. Only the wider of two gaps counts.
        frames = np.array([0, 1, 11, 12, 72, 73])
        obs = np.array([[0, i] for i in (0, 2, 4, 6, 8, 10)] + [[1, i] for i in (0, 1, 8, 10)])
        rows, gaps = quartets(obs, frames, 1)
        self.assertEqual(rows.tolist(), [[2, 3, 4, 5]])
        self.assertEqual(gaps.tolist(), [60])
        c = np.array([[0., 0., 0.], [.1, 0, 0], [1., 0, 0], [1.1, 0, 0]])
        d = [0., 0., 4.] - c
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        rays = np.stack([d, d, d])
        origins = np.stack([30*c+5, c, c*0])
        origins[1, 2:, 1] += .1
        self.assertEqual(fits(rays, origins, .25).tolist(), [True, False, False])
        self.assertEqual(incompatible(rays, origins, .25).tolist(), [False, True, False])

    def test_return_transfer_preserves_lens_and_skips_missing_exposures(self):
        times = np.array([0, 1, 2, 62, 63])
        obs = np.array([[p, k, 50, 50] for p, lenses in enumerate(((0, 5, 6, 9), (0, 3, 6, 9)))
                        for k in lenses])
        # Exposure 1 is absent in the other model. Its second lens must
        # not wrap around to the final lens image or borrow exposure 2.
        n, _, mapped, _, gap = transfer(obs, times, np.array([0, -1, 1, 2, 3]), 1, 100)
        self.assertEqual(n, 2)
        self.assertEqual(mapped.tolist(), [[0, 3, 4, 7]])
        self.assertEqual(gap.tolist(), [60])

    def test_masks_follow_reported_frame_numbers_instead_of_directory_order(self):
        with TemporaryDirectory() as work:
            images, masks = Path(work)/"images", Path(work)/"masks"
            images.mkdir()
            masks.mkdir()
            for i, name in enumerate(("00219", "00037")):
                (images/(name+".jpg")).touch()
                (masks/f"frame_{i:05d}.png").write_text(name)
            log = "frame 0: 00219.jpg -- kept 75.0%\n"
            with self.assertRaises(ValueError):
                name_masks(images, masks, log)
            name_masks(images, masks, log+"frame 1: 00037.jpg -- kept 80.0%\n")
            self.assertEqual((masks/"00219.png").read_text(), "00219")

    def test_similarities_do_not_hide_a_bad_held_out_pose_or_missing_frame(self):
        q = np.array([[0., -1, 0], [1, 0, 0], [0, 0, 1]])
        source = {k: (np.array([k, k*k%3, 0]), np.eye(3)) for k in range(14)}
        ref = {k: (3*x @ q + [1., 2., 3.], q) for k, (x, _) in source.items()}
        trial = dict(source)
        del trial[13]
        trial[11] = (source[11][0]+[1., 0., 0.], q.T)
        result = agreement({"exact": source, "trial": trial}, ref, 1)
        self.assertEqual((result["common"], result["held_out"]), (13, 6))
        exact, test = result["models"].values()
        self.assertLess(exact["center_rms_percent"], 1e-10)
        self.assertLess(exact["rotation_p95_degrees"], 1e-10)
        self.assertEqual(test["missing"], 1)
        self.assertAlmostEqual(test["rotation_p95_degrees"], 67.5)
        self.assertGreater(test["last_quarter_rms_percent"], 1.)
        self.assertEqual(test["worst_after_first_quarter"]["frame"], 11)
        line = {k: (np.array([k, 0., 0.]), r) for k, (_, r) in source.items()}
        with self.assertRaises(ValueError):
            agreement({"line": line}, ref, 1)

    def test_revisit_uses_landmark_ids_across_lens_swaps_and_resolutions(self):
        # A horizontal baseline leaves y unchanged. A vertical one cannot
        # explain these pairs. The last image repeats the same physical pose.
        ids = np.arange(20)
        uv = np.column_stack((.5+.01*(ids % 4), .5+.02*(ids//4)))
        tracks = {(0, 0): (ids, uv), (1800, 1): (ids[::-1], uv[::-1]-[.1, 0]),
                  (1801, 1): (ids, uv-[.1, 0])}
        def model(size, step):
            lens = dict(model="mei", fx=size, fy=size, cx=size/2, cy=size/2,
                        xi=0, max_angle_deg=80, d=[0]*13)
            return {k: (np.eye(3), np.array(step) if k[0] else np.zeros(3), lens, size) for k in tracks}

        r = score({"a": model(100, [1., 0, 0]), "b": model(200, [0., 1, 0])}, tracks, 30)
        self.assertEqual(r["degenerate_pairs"], 1)
        long = r["at_least_60s"]
        self.assertEqual((long["lens_pairs"], long["matches"]), (2, 40))
        self.assertLess(long["a"]["p90_deg"], 1e-9)
        self.assertGreater(long["b"]["median_deg"], 1.)

    def test_return_pixel_cannot_move_the_triangulated_point_or_hide_a_failed_fit(self):
        # The first two centers see (0, 0, 5). A second lens at the
        # original instant cannot give landmark 8 its third position.
        tracks = {(0, 0): (np.array([7, 8]), np.array([[.5, .5], [.6, .5]])),
                  (0, 1): (np.array([8]), np.array([[.3, .5]])),
                  (1, 0): (np.array([7]), np.array([[.3, .5]])),
                  (61, 1): (np.array([8, 7]), np.array([[.6, .3], [.5, .3]]))}
        lens = dict(model="mei", fx=100., fy=100., cx=50., cy=50.,
                    xi=0, max_angle_deg=80, d=[0]*13)

        def model(x, y):
            centers = {0: [0., 0., 0.], 1: [x, 0., 0.], 61: [0., y, 0.]}
            return {k: (np.eye(3), np.array(centers[k[0]]), lens, 100) for k in tracks}

        models = dict(exact=model(1., 1.), shifted=model(1., 0.), collapsed=model(0., 1.))
        result = score(models, tracks, 1)["prediction"]["at_least_60s"]
        self.assertEqual(result["landmarks"], 1)
        self.assertLess(result["exact"]["median_deg"], 1e-9)
        self.assertAlmostEqual(result["shifted"]["median_deg"], np.degrees(np.arctan(.2)))
        self.assertEqual(result["collapsed"]["failed"], 1)
        self.assertEqual(result["collapsed"]["within_one_deg"], 0)
