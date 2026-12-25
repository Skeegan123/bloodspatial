"""An internally consistent short track can still be the wrong return."""
import unittest

import numpy as np

from revisit_score import ownership, predict, withhold


class RevisitScore(unittest.TestCase):
    def test_withheld_pixel_cannot_pull_the_fit_toward_itself(self):
        c = np.array([[0., 0., 0.], [1., 0., 0.], [2., 0., 0.], [0., 0., 0.], [0., 0., 0.]])
        d = np.array([0., 0., 4.]) - c
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        d[0] = [1., 0., 0.]
        angles, valid = withhold(np.array([1, 1, 1, 4, 4]), d, c,
                                 np.array([True, False, False, True, False]))
        self.assertEqual(valid.tolist(), [True, False])
        self.assertAlmostEqual(angles[0], 90.)

    def test_repeated_door_and_pure_rotation_do_not_confirm_a_return(self):
        centers = np.array([[[0., 0., 0.], [1., 0., 0.], [2., 1., 0.], [3., 1., 0.]]]*3)
        centers[2, 1] = centers[2, 0]
        target = np.full_like(centers, [1., 0., 5.])
        target[1, 2:, 0] += 2.5
        direction = target-centers
        direction /= np.linalg.norm(direction, axis=2, keepdims=True)
        error, spread, valid = predict(direction, centers)
        self.assertTrue(valid[0] and valid[1])
        self.assertLess(error[0], 1e-9)
        self.assertGreater(error[1], 10.)
        self.assertFalse(spread[2])

    def test_reordering_and_joining_points_cannot_conceal_a_changed_measurement(self):
        keys = np.arange(4, dtype=np.uint64) << 32
        old = np.array([[0, 0, 4, 6], [0, 2, 8, 9], [1, 5, 3, 4], [1, 7, 2, 6]], float)
        new = old[[2, 3, 0, 1]]
        new[:, 0] = 0
        new[1, 2] += .1
        stats, after, before = ownership((keys, old), (keys[[2, 3, 0, 1]], new))
        self.assertEqual((stats["missing"], stats["added"], stats["moved"]), (0, 0, 1))
        self.assertEqual((stats["merged_tracks"], stats["split_tracks"]), (1, 0))
        self.assertEqual(after.tolist(), [0, 0, 0, -1])
        self.assertEqual(before.tolist(), [1, -1, 0, 0])


if __name__ == "__main__":
    unittest.main()
