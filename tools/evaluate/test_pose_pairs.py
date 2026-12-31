"""Check independent pose and repair scoring against the same lens archive."""
import unittest

import numpy as np

from pose_pairs import score
from repair import heldout


class BearingPairs(unittest.TestCase):
    def test_unique_lens_pairs_may_share_frames_but_not_repeat_in_either_order(self):
        images = np.arange(16).astype(str).reshape(8, 2)
        pose = dict(r=np.eye(3).ravel(), t=[0., 0., 0.])
        views = [dict(pose, name=str(i), images=row, registered=True, t=[-i, 0., 0.])
                 for i, row in enumerate(images)]
        run = dict(sensors=[pose]*2, pairs=[], views=views)
        rays = np.tile([0., 0., 1.], (2, 1))
        data = dict(images=images, pairs=np.array([[0, 14], [1, 15]]), offsets=np.arange(3),
                    left=rays, right=rays)
        self.assertEqual(score(run, data)["short"]["evaluated"], 2)
        self.assertEqual(heldout(data, [run, run], 0, 8)["evaluated"], 2)
        for repeated in ([0, 14], [14, 0]):
            data["pairs"][1] = repeated
            with self.assertRaisesRegex(ValueError, "Duplicate bearing pairs"):
                score(run, data)
            with self.assertRaisesRegex(ValueError, "Duplicate bearing pairs"):
                heldout(data, [run, run], 0, 8)


if __name__ == "__main__":
    unittest.main()
