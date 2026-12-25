"""Known image rotations and the ambiguous antipodal case."""
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from track_rotation import angle, roll, similarity, tangent


class PatchRotation(unittest.TestCase):
    def test_off_axis_turn_and_descriptor_direction(self):
        # Two rays in the same meridian. Pitching the sensor moves the
        # optical center but leaves the image twist due only to roll.
        p, q = Rotation.from_euler("y", [-72., 64.], degrees=True).as_matrix()[:, :, 2]
        q = np.tile(q, (4, 1))
        p = np.tile(p, (4, 1))
        turns = np.array([90., -90., 180., 0.])
        camera = (Rotation.from_euler("y", 32., degrees=True) *
                  Rotation.from_euler("z", -turns, degrees=True))
        u = tangent(p, np.eye(3))
        r = tangent(q, camera.as_matrix())
        np.testing.assert_allclose((angle(p, u, q, r)-turns+180) % 360-180, 0., atol=1e-6)

        rng = np.random.default_rng(886)
        patch = rng.random((4, 4, 8), dtype=np.float32)
        patch /= np.linalg.norm(patch)
        expected = np.array([np.roll(np.rot90(patch, -k), 2*k, axis=2).ravel()
                             for k in (1, -1, 2, 0)])
        source = np.tile(patch.ravel(), (4, 1))
        np.testing.assert_allclose(roll(source, turns), expected, atol=1e-6)
        # A duplicate in a competing slot must retain its identical score.
        ids = np.arange(4)
        candidates = np.column_stack((ids, (ids+1) % 4, ids))
        scores = similarity(p, u, q, r, source, expected, candidates)
        np.testing.assert_allclose(scores[:, [0, 2]], 1., atol=1e-6)
        self.assertTrue(np.all(scores[:, 1] < scores[:, 0]))

    def test_opposite_rays_cannot_corroborate_a_match(self):
        p, u = np.eye(3)[[2]], np.eye(3)[[0]]
        rows = np.eye(1, 128, dtype=np.float32)
        scores = similarity(p, u, -p, u, rows, rows, np.array([[0]]))
        self.assertEqual(scores.item(), 0.)
