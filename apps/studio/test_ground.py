"""The display frame must preserve every camera ray and the reconstruction scale."""
import unittest

from ground import aligned, estimate, np


@unittest.skipIf(np is None, "Floor fitting needs NumPy")
class GroundTests(unittest.TestCase):
    def test_tilted_room_preserves_cameras_and_local_section(self):
        rng = np.random.default_rng(7)
        floor, walls = rng.uniform(-3, 3, (2, 640, 3))
        floor[:, 2] *= .001
        walls[:, 2] = abs(walls[:, 2])
        walls[::2, 0] = 3
        walls[1::2, 1] = -3
        # A table has more points than the floor. Snapping to it loses the lower room.
        table = rng.uniform(-1, 1, (800, 3))
        table[:, 2] = .85
        tilt = np.array([[1, 0, 0], [0, .8, -.6], [0, .6, .8]])
        shift = np.array([13, 2, -7])
        world = np.vstack((floor, walls, table)) @ tilt.T + shift
        camera = np.array([[.8, .6, 0], [0, 0, -1], [-.6, .8, 0]]) @ tilt.T
        views = [dict(registered=True, r=camera.flatten().tolist(),
                      t=(-camera @ (tilt @ [i, 0, 1.6] + shift)).tolist()) for i in range(3)]
        views.append(dict(registered=False))
        section = dict(scale=1.5, r=tilt.flatten().tolist(), t=shift.tolist())
        imu = dict(bundle=dict(accepted=True),
                   observations=[dict(section=i, gravity=[0, 0, 1]) for i in range(2)])
        report = dict(views=views, walk=dict(transforms=[section, section], inertial=imu))
        frame = estimate(report, world)
        self.assertEqual(frame["reference"], "gravity")
        axes = np.reshape(frame["r"], (3, 3))
        self.assertAlmostEqual(np.linalg.det(axes), 1)
        self.assertGreater(axes[0] @ tilt[:, 0], .999)
        h, points = aligned(report, (dict(xyz=x) for x in world[:len(floor)]), frame)
        xyz = np.array([p["xyz"] for p in points])
        self.assertLess(np.max(abs(xyz[:, 2])), .01)
        for old, new in zip(views[:3], h["views"]):
            expected = world[:len(floor)] @ camera.T + old["t"]
            actual = xyz @ np.reshape(new["r"], (3, 3)).T + new["t"]
            np.testing.assert_allclose(actual, expected, atol=1e-10)
        self.assertEqual(h["views"][-1], views[-1])
        local = h["walk"]["transforms"][0]
        np.testing.assert_allclose(local["scale"]*(floor/1.5 @ np.reshape(local["r"], (3, 3)).T)
                                   + local["t"], xyz, atol=1e-10)
        np.testing.assert_array_equal(report["walk"]["transforms"][0]["t"], shift)

    def test_rejects_wall_or_single_row_of_floor_features(self):
        views = [dict(registered=True, r=np.eye(3).ravel(), t=[i, 0, 0]) for i in range(4)]
        wall = np.random.default_rng(1).uniform(-2, 2, (640, 3))
        wall[:, 2] = 2
        self.assertIsNone(estimate(dict(views=views), wall))
        wall[:, 1] = 1.6
        self.assertIsNone(estimate(dict(views=views), wall))
