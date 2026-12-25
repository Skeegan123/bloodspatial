"""Check guided reassociation against a calibrated dual-lens walk."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.spatial import cKDTree

from inertial_bundle import measured_rays
from track_extension import _Guidance, _LINK, _appearance, extend, revisit_extensions
from track_graph import Tracks, Landmarks


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        sensors = [dict(model="mei", xi=0., d=[0]*13, max_angle_deg=80, fx=100., fy=100.,
                        cx=128., cy=128., r=np.diag([sign, 1., sign]).ravel().tolist(), t=[.1, 0., 0.])
                   for sign in (1., -1.)]
        self.spec = dict(width=256, height=256, sensors=sensors)
        self.poses = [dict(r=np.eye(3).ravel().tolist(), t=[-.25, 0., 0.]) for i in range(17)]
        # Two points on opposite sides of the rig. A third local point
        # already owns the first target detection on frame 3.
        self.tracks = Tracks(np.arange(3)*2, np.full(3, 2), np.array([0, 1, 0, 1, 3, 4]),
                             np.array([0, 0, 1, 1, 0, 0]), None, None)
        xyz = np.array([[1.15, 0., 4.], [-.65, 0., -4.], [1.15, 0., 4.]])
        self.points = Landmarks(xyz, None, None, np.ones(3), np.array([0., 0., 1.]))
        self.desc = np.eye(128, dtype=np.float32)[:3]
        self.peers = [[] for _ in self.poses]
        self.peers[16] = [1]
        rows = np.zeros(6, [("xy", "<f8", 2), ("desc", "u1", 128)])
        rows["xy"] = [(153, 128), (128, 153), (153, 153), (409, 128), (384, 153), (409, 153)]
        rows["desc"][np.arange(6), [0, 2, 3, 1, 2, 3]] = 255
        for i in range(len(self.poses)):
            rows.tofile(self.folder/f"detections-{i}.bin")
        self.rows = rows

    def search(self):
        batches = [(self.folder, range(5)), (self.folder, range(5, len(self.poses)))]
        return extend(batches, self.spec, self.poses, self.tracks, self.points,
                      self.desc, self.peers, {})[0]

    def test_real_corners_on_both_lenses_keep_owners_and_respect_verified_peers(self):
        links = self.search()
        self.assertEqual(links.dtype.itemsize, 32)
        self.assertTrue(np.all(links["anchor"] == 1))
        self.assertEqual(set(links["frame"]), set(range(2, 14)) | {16})
        self.assertCountEqual(links[links["frame"] == 16].tolist(),
                              [(1, 0, 16, 0, 153., 128.), (1, 1, 16, 3, 409., 128.)])
        self.assertEqual(links[links["frame"] == 3].tolist(), [(1, 1, 3, 3, 409., 128.)])

    def test_nearby_appearance_tie_and_inaccurate_ray_do_not_extend_a_track(self):
        self.rows["desc"][1] = self.rows["desc"][0]
        self.rows["xy"][3, 1] += 1.5
        self.rows.tofile(self.folder/"detections-16.bin")
        self.assertFalse(np.any(self.search()["frame"] == 16))

    def test_return_uses_real_unused_corners_and_excludes_previous_proposals(self):
        # A supported return at slot 16. Two other points visible at slot
        # zero predict detectors on opposite lenses. Only the rear is new.
        tr = Tracks(np.arange(14)*2, np.full(14, 2), np.array([0, 1]*2+[0, 16]*12),
                    np.repeat(np.arange(14), 2), None, None)
        points = Landmarks(np.tile(self.points.xyz[:2], (7, 1)), None, None, np.ones(14), np.zeros(14))
        corners = self.rows["xy"].copy()
        corners[3, 0] += .25
        other = corners[:, 0] >= 256
        rays, _ = measured_rays(self.spec["sensors"], 256, np.column_stack((other, corners)))
        tried, guided = self.folder/"tried", self.folder/"guided"
        np.array([(1, 0, 16, 0, 153., 128.)], dtype=_LINK).tofile(tried)
        for dt, claimed, expected in ((1., -1, 1), (.1, -1, 0), (1., 2, 0)):
            search = _Guidance(tr, points, self.poses, np.arange(17)*dt)
            taken = np.full(len(corners), -1)
            taken[3] = claimed
            search.search(16, self.spec["sensors"], corners, rays, other, taken)
            self.assertEqual(search.write(guided, tried), expected)
            if expected:
                self.assertEqual(np.fromfile(guided, dtype=_LINK).tolist(), [(1, 1, 16, 3, 409.25, 128.)])

    def test_tied_detector_positions_keep_the_full_neighborhood_order(self):
        rows = np.zeros(12, self.rows.dtype)
        rows["xy"][:, 0] = 128
        rows["xy"][:, 1] = 135+np.arange(12)
        rows["xy"][[0, 2]] = (153, 128)
        samples = np.column_stack((np.zeros(len(rows)), rows["xy"]))
        rays, _ = measured_rays(self.spec["sensors"], 256, samples)
        # The narrow query may choose the other detector at this exact pixel.
        winner = cKDTree(rays).query(rays[0], k=len(rows))[1][0]
        rows["desc"][:, 2] = 255
        rows["desc"][winner] = self.rows["desc"][0]
        rows.tofile(self.folder/"detections-16.bin")
        links = self.search()
        self.assertEqual(links["feature"][links["frame"] == 16].tolist(), [winner])

    def test_revisit_appearance_counts_retained_support_and_skips_new_detectors(self):
        # The first track has two measurements from owner 0 and one from
        # owner 2. The second has an even split. The third has no original.
        fused = Tracks(np.array([0, 4, 6]), np.array([4, 2, 2]),
                       np.array([0, 1, 2, 3, 0, 4, 2, 3]),
                       np.array([0, 0, 5, 0, 1, 0, 1, 1]), None, None)
        pooled, source = _appearance(self.tracks, self.desc, fused)
        expected = np.zeros_like(self.desc)
        expected[0, [0, 2]] = [2., 1.]
        expected[1, [1, 2]] = 1.
        expected /= np.maximum(1, np.linalg.norm(expected, axis=1))[:, None]
        np.testing.assert_array_equal(pooled, expected)
        np.testing.assert_array_equal(source, [0, 2, -1])

    def test_second_pass_requires_depth_and_a_supported_remote_neighborhood(self):
        # A two-view wall point has enough parallax at a 30 cm baseline.
        # The same observations from effectively one center cannot seed a return.
        wall = dict(xyz=self.points.xyz[0], obs=[dict(i=i, feature=0, error_deg=.01) for i in (0, 1)])
        for baseline, expected in ((.30, 1), (.01, 0)):
            self.poses[0]["t"] = [baseline-.25, 0., 0.]
            path = self.folder/f"extra-{baseline}"
            batches = [(self.folder, range(len(self.poses)))]
            revisit_extensions([wall], batches, self.spec, self.poses, self.tracks, self.desc,
                               self.peers, {}, 1, path, 10)
            self.assertEqual(path.stat().st_size, 32*expected)
            if expected:
                ids = np.fromfile(path, dtype="<u4", count=4)
                self.assertEqual(ids.tolist(), [1, 0, 16, 0])

    def test_refined_preview_retests_nearby_frames_without_opening_unverified_returns(self):
        self.poses[0]["t"] = [.05, 0., 0.]
        wall = dict(xyz=self.points.xyz[0], obs=[dict(i=i, feature=0, error_deg=.01) for i in (0, 1)])
        path = self.folder/"refined"
        batches = [(self.folder, range(len(self.poses)))]
        revisit_extensions([wall], batches, self.spec, self.poses, self.tracks, self.desc,
                           self.peers, {}, 1, path, 32, refined=True)
        frames = np.fromfile(path, dtype="<u4").reshape(-1, 8)[:, 2]
        self.assertIn(2, frames)
        self.assertNotIn(1, frames)
        self.assertNotIn(15, frames)
        self.assertIn(16, frames)

    def rolled_rear_lens(self):
        xy = self.rows["xy"][[0, 0, 3, 3, 0, 0]]
        self.tracks.lens = xy[:, 0] >= 256
        samples = np.column_stack((self.tracks.lens, xy))
        self.tracks.ray, self.tracks.origin = measured_rays(self.spec["sensors"], 256, samples)
        # Rear sensor sees the same landmark, with a 90-degree clockwise
        # turn. The upper left cell, bin 0, becomes the upper right, bin 2.
        r = np.array([[0., 1., 0.], [1., 0., 0.], [0., 0., -1.]])
        self.poses[16] = dict(r=r.ravel().tolist(), t=[0., -.25, 0.])
        self.rows["xy"][3] = (386.5, 150.5)
        self.rows["desc"][3] = 0
        self.rows["desc"][3, 26] = 255
        self.rows.tofile(self.folder/"detections-16.bin")

    def test_rolled_rear_lens_needs_verified_peer_and_unique_descriptor(self):
        self.rolled_rear_lens()
        links = self.search()
        self.assertEqual(links[links["frame"] == 16].tolist(), [(1, 0, 16, 3, 386.5, 150.5)])
        self.peers[16] = []
        self.assertFalse(np.any(self.search()["frame"] == 16))
        self.peers[16] = [1]
        self.rows["desc"][4] = self.rows["desc"][3]
        self.rows.tofile(self.folder/"detections-16.bin")
        self.assertFalse(np.any(self.search()["frame"] == 16))

    def test_rotation_cannot_displace_an_upright_match_or_take_an_owned_corner(self):
        self.rolled_rear_lens()
        # Both landmarks predict the same detector. Preserve the upright
        # match even though rotating the first descriptor is equally good.
        self.points.xyz[1] = self.points.xyz[0]
        self.desc[1] = self.rows["desc"][3]/255.
        links = self.search()
        self.assertEqual(links[links["frame"] == 16].tolist(), [(1, 1, 16, 3, 386.5, 150.5)])
        self.points.error[1] = 1.
        self.tracks.slot[4:] = [15, 16]
        self.tracks.feature[4:] = 3
        self.assertFalse(np.any(self.search()["frame"] == 16))

    def test_rotated_revisit_needs_a_retained_local_descriptor(self):
        self.rolled_rear_lens()
        self.poses[0]["t"] = [.05, 0., 0.]
        # The median detector on frame 1 came from the first extension.
        # Only the retained local measurement on frame 0 supplies appearance.
        for first, expected in ((0, 1), (2, 0)):
            obs = [dict(i=i, feature=j, error_deg=.01) for i, j in enumerate((first, 2))]
            wall = dict(xyz=self.points.xyz[0], obs=obs)
            path = self.folder/f"roll-{first}"
            batches = [(self.folder, range(len(self.poses)))]
            revisit_extensions([wall], batches, self.spec, self.poses, self.tracks, self.desc,
                               self.peers, {}, 1, path, 10)
            self.assertEqual(path.stat().st_size, 32*expected)
            if expected:
                self.assertEqual(np.fromfile(path, dtype="<u4", count=4).tolist(), [1, 2, 16, 3])
