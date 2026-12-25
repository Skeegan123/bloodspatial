"""Known two-lens trajectory with scale and heading drift between visits."""
import json
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from graph_bundle import _Landmarks, _Rig, _Tracks, _restore_scale, refine


class GraphBundleTests(unittest.TestCase):
    def test_restart_preserves_scale_along_the_rotated_path(self):
        # The earlier fit turned the path by 90 degrees and stretched it.
        # Restoring the scale must use its rotated increments. A stationary
        # interval has no scale information and borrows from its neighbors.
        x = np.array([0., .25, .5, .5, .75, 1.])
        centers = np.column_stack((x, np.zeros((len(x), 2))))
        turn = Rotation.from_euler("z", 90, degrees=True).as_matrix()
        ref = _Rig(centers, np.tile(np.eye(3), (len(x), 1, 1)), np.ones(len(x)))
        warm = _Rig(1.05*centers @ turn.T, turn @ ref.q, np.ones(len(x)))
        np.testing.assert_allclose(_restore_scale(warm, ref).gain, 1.05, atol=.001)

    def test_common_translation_preserves_a_near_point_and_a_point_at_infinity(self):
        rig = _Rig(np.array([[0., 0., 0.], [.1, 0., 0.]]), np.tile(np.eye(3), (2, 1, 1)), np.ones(2))
        rays = np.array([[0., 0., 1.], [-.2, 0., 1.], [0., 0., 1.], [0., 0., 1.]])
        rays /= np.linalg.norm(rays, axis=1)[:, None]
        tracks = _Tracks(np.array([0, 1, 0, 1]), np.array([0, 0, 1, 1]), rays,
                         np.zeros_like(rays), np.array([False, False]))
        model = _Landmarks(rig, tracks)
        points = np.array([[0., 0., 2.], [0., 0., 0.]])
        step = np.zeros((2, 7))
        # The shift exceeds the near range. Normalizing a finite step by
        # 1-rho*dz would flip its depth or stall the whole graph.
        step[:, :3] = [.15, .1, .8]
        delta = np.zeros_like(points)
        delta[0, :2] = 2*step[0, :3] @ model.tangent[0]
        delta[0, 2] = -4*step[0, 2]
        shift, relative = model.relative_step(points, delta, step)
        np.testing.assert_allclose(relative, 0., atol=1e-12)
        model.anchor += shift
        np.testing.assert_allclose(model.project(rig.step(step), points+relative)[0], 0., atol=1e-12)

    def setUp(self):
        rng = np.random.default_rng(20)
        n = 112
        i = np.arange(n)
        c = np.column_stack([.2*np.minimum(i, n-i), .3*np.sin(.08*i), .3*np.cos(.3*i)])
        q = Rotation.from_euler("y", .03*i).as_matrix()
        # The outbound and inbound legs see the same walls from different
        # positions with opposite headings. One in six returns is distant.
        local = [(j, j+1, j+3, j+4) for j in range(n-4) for _ in range(6)]
        remote = [(j, j+2, n-j-4, n-j-2) for j in range(2, n//2-8) for _ in range(5)]
        views = np.array(local+remote)
        distant = np.arange(len(local), len(views), 6)
        points = c[views[:, 0]]+rng.uniform([-1., -2., 3.], [1., 2., 6.], size=(len(views), 3))
        points[distant, 2] += 100.
        slots = views.ravel()
        lens = np.array([[0., 0., -.02], [0., 0., .02]])[(slots >= n//2).astype(int)]
        ids = np.repeat(np.arange(len(views)), 4)
        rays = np.einsum("nji,nj->ni", q[slots], points[ids]-c[slots])-lens
        rays /= np.linalg.norm(rays, axis=1)[:, None]
        rays += rng.normal(0., .0004, rays.shape)
        rays /= np.linalg.norm(rays, axis=1)[:, None]
        self.data = (slots, ids, rays, lens, np.arange(len(views)) >= len(local))
        drift = Rotation.from_euler("x", .00034*i).as_matrix()
        scale = 1+.04*np.sin(.06*i[:-1])
        steps = np.einsum("nij,nj->ni", drift[:-1], np.diff(c, axis=0))
        seed = c[0]+np.vstack([np.zeros(3), np.cumsum(scale[:, None]*steps, axis=0)])
        self.poses = [dict(r=m.T.ravel().tolist(), t=(-m.T @ x).tolist()) for m, x in zip(drift @ q, seed)]
        self.c, self.q = c, q

    def test_correct_slow_drift_without_closing_real_offset(self):
        report = {}
        result = refine(self.poses, *self.data, report)
        json.dumps(report, allow_nan=False)
        self.assertTrue(report["accepted"], report)
        q = np.array([p["r"] for p in result]).reshape(-1, 3, 3).transpose(0, 2, 1)
        c = -np.einsum("nij,nj->ni", q, [p["t"] for p in result])
        error = Rotation.from_matrix(q @ self.q.transpose(0, 2, 1)).magnitude()
        self.assertLess(np.rad2deg(np.median(error)), .3)
        offset = self.c[-1]-self.c[0]
        self.assertLess(np.linalg.norm(c[-1]-c[0]-offset), .03)

    def test_no_parallax_preserves_input(self):
        frozen = [self.poses[0]]*len(self.poses)
        self.assertIs(refine(frozen, *self.data, {}), frozen)

    def test_incompatible_returns_cannot_replace_the_measured_path(self):
        slots, ids, rays, origins, remote = self.data
        # Nearby groups disagree about the orientation of the second visit.
        # A lower aggregate cost can still leave both groups inconsistent.
        second = remote[ids] & (slots >= len(self.poses)//2)
        wrong = rays.copy()
        angle = np.deg2rad(2)*(-1.)**(slots[second]//3)
        wrong[second] = Rotation.from_euler("x", angle).apply(rays[second])
        self.assertIs(refine(self.poses, slots, ids, wrong, origins, remote, {}), self.poses)
