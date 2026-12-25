"""An independently corroborated revisit may move cameras. A visual alias may not."""
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from track_graph import Tracks, triangulate, verify


class ReturnGeometry(unittest.TestCase):
    def scene(self, line=False):
        rng = np.random.default_rng(724)
        n = 64
        # Two passes through the same space with opposite lens origins. The
        # second section has a small rotation and translation in its gauge.
        c = np.column_stack([np.arange(36)%12*.15, np.zeros((36, 2))])
        c[12:24, 0] += 8
        q = np.tile(np.eye(3), (36, 1, 1))
        q[24:] = Rotation.from_rotvec([.01, .015, 0]).as_matrix()
        frames = np.arange(n) % 7
        slot = (np.r_[frames, frames+24][:, None]+np.arange(4)).ravel()
        xyz = rng.uniform([-2., -2., 2.], [3., 2., 7.], size=(n, 3))
        if line:
            xyz[:, 1] = 0
        origin = np.zeros_like(c[slot])
        origin[:, 2] = np.where(slot < 24, -.015, .015)
        ray = np.repeat(np.vstack((xyz, xyz)), 4, axis=0)-c[slot]-origin
        ray /= np.linalg.norm(ray, axis=1)[:, None]
        c[24:] = c[24:] @ q[24].T+[.03, 0., -.02]
        poses = [dict(r=r.T.ravel(), t=-r.T@x) for r, x in zip(q, c)]
        tracks = Tracks(np.arange(2*n)*4, np.full(2*n, 4), slot, None, ray, origin)
        points = triangulate(tracks, poses)
        matches = (np.arange(n), n+np.arange(n), np.ones(n))
        return tracks, points, c, matches

    def test_same_scene_in_two_gauges_and_shuffled_lookalike(self):
        tracks, points, c, (a, b, score) = self.scene()
        verified = verify(tracks, points, c, (a, b, score), {})
        self.assertGreater(len(verified[0]), len(a)*.9)
        alias = verify(tracks, points, c, (a, np.roll(b, 11), score), {})
        self.assertEqual(len(alias[0]), 0)

    def test_repeating_a_single_feature_or_a_line_cannot_prove_a_visit(self):
        tracks, points, c, matches = self.scene(line=True)
        self.assertEqual(len(verify(tracks, points, c, matches, {})[0]), 0)
        tracks, points, c, matches = self.scene()
        copied = tuple(np.repeat(v[:1], 80) for v in matches)
        self.assertEqual(len(verify(tracks, points, c, copied, {})[0]), 0)

    def test_short_chain_cannot_vote_on_both_sides_of_the_holdout(self):
        # Ten landmarks split into three fragments each. The twenty proposed
        # A→B and B→C links all fit but share their middle ten owners.
        c = np.column_stack([np.arange(12)*.15, np.zeros((12, 2))])
        poses = [dict(r=np.eye(3).ravel(), t=-x) for x in c]
        start = np.tile(np.arange(10) % 2, 3)+np.repeat([0, 4, 8], 10)
        slot = (start[:, None]+np.arange(3)).ravel()
        xyz = np.random.default_rng(724).uniform([-2., -2., 2.], [3., 2., 7.], (10, 3))
        ray = np.repeat(np.tile(xyz, (3, 1)), 3, axis=0)-c[slot]
        ray /= np.linalg.norm(ray, axis=1)[:, None]
        tracks = Tracks(np.arange(30)*3, np.full(30, 3), slot, None, ray, np.zeros_like(ray))
        first = np.column_stack((np.arange(10), np.arange(10, 20))).ravel()
        matches = (first, first+10, np.ones(20))
        points = triangulate(tracks, poses)
        self.assertEqual(len(verify(tracks, points, c, matches, {})[0]), 0)

    def test_interrupted_detector_stream_releases_scratch(self):
        import json
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from long_walk import _detector_batches

        def recover(config, folder, _):
            index = json.loads(config.read_bytes())["detection_section"]
            folder.mkdir()
            (folder/"block").write_bytes(bytes([index]))
            if index == 1:
                raise OSError("unavailable detector block")

        with TemporaryDirectory() as root:
            work = Path(root)
            request = {"poses": [{}, {}, {}]}
            for threads in (1, 4):
                batches = _detector_batches(work, [(0, None), (2, None)], request, recover, {}, threads)
                with closing(batches):
                    folder, slots = next(batches)
                    self.assertEqual(list(slots), [0, 1])
                    self.assertEqual((folder/"block").read_bytes(), b"\x00")
                    with self.assertRaisesRegex(OSError, "unavailable detector block"):
                        next(batches)
                self.assertEqual(list(work.iterdir()), [])
