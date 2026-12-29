"""Geometry checks for the standalone global route experiment."""
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from global_section import section
from global_slam import input_id, optimize, register, similarity, triangulate, unit, verify


class GlobalRoute(unittest.TestCase):
    def test_export_preserves_missing_orientation_and_rejects_stale_input(self):
        raw = dict(frame=7, state='tracked', span=7, submap=7, reliable=False,
                   rotation_only=False, r=np.eye(3).ravel().tolist(), t=[1., 0., 0.])
        track = dict(views=[raw], selected=[7], submaps=[
            dict(anchor=7, scale_source='visual-inertial', calibration_units_per_unit=1.)])
        rig = dict(layout='separate', sensors=[dict(model='mei')]*2,
                   frames=[dict(name='frame-00000007')])
        result = dict(input_id=input_id(rig, track), poses=[dict(raw, t=[2., 0., 0.])])
        data = section(rig, track, result, 0, 1, True)
        self.assertEqual(data['raw'][0]['relative_t'], raw['t'])
        row = data['corrected'][0]
        self.assertEqual(row['relative_t'], [2., 0., 0.])
        self.assertEqual((row['r'], row['metric_t']), ([], []))
        raw['t'][0] += 1.
        with self.assertRaises(ValueError):
            section(rig, track, result, 0, 1, True)

    def test_depth_needs_parallax(self):
        x = np.array([[0., 0., 3.], [1., 0., 5.]])
        origin = np.array([1., 0., 0.])
        a = unit(x)
        b = unit(x-origin)
        b[1] = a[1]
        points, confidence = triangulate(np.zeros(3), origin, a, b)
        self.assertGreater(confidence[0], 0.)
        self.assertEqual(confidence[1], 0.)
        np.testing.assert_allclose(points[0], x[0], atol=1e-9)
        line = np.arange(15.).reshape(5, 3)
        self.assertIsNone(similarity(line, line))

    def test_independent_visits_recover_a_changed_origin(self):
        rng = np.random.default_rng(420)
        q = Rotation.from_euler('z', .72).as_matrix()
        offset = [19., 3., 1.]
        r = np.tile(np.eye(3), (8, 1, 1))
        c = rng.normal(size=(8, 3))
        reference = c.copy()
        r[4:] = q
        c[4:] = 1.12*c[4:]@q+offset
        spans = np.repeat([0, 4], 4)
        obs = []
        for k in range(4):
            x = rng.normal(size=(15, 3)) + [0., 0., 6.]
            y = 1.12*x@q+offset
            y[-2:] += 10.
            obs.append((k, k+4, x, y))
        edges = list(verify(obs, c))
        groups, rotations, centers, _, bridges = register(edges, spans, r, c)
        self.assertEqual(len(bridges), 1)
        np.testing.assert_array_equal(groups, np.zeros(8))
        np.testing.assert_allclose(centers, reference, atol=1e-8)
        np.testing.assert_allclose(rotations, np.tile(np.eye(3), (8, 1, 1)), atol=1e-8)
        # Repeating a single plausible pair cannot establish a common origin.
        groups, _, centers, links, bridges = register(edges[:1]*5, spans, r, c)
        self.assertEqual((links, bridges), ([], []))
        np.testing.assert_array_equal(groups, spans)
        np.testing.assert_array_equal(centers, c)

    def test_propagate_a_return_only_inside_its_component(self):
        r = np.tile(np.eye(3), (10, 1, 1))
        c = np.zeros((10, 3))
        c[:, 0] = np.arange(10)
        spans = np.repeat([0, 5], 5)
        x = np.array([[1., 0., 2.], [1., 0., 3.], [2., 2., 1.]])
        links = [(0, 4, x, x+[0., .1, 0.], np.full(len(x), .01))]
        _, moved = optimize(r, c, spans, spans, links, 2)
        self.assertLess(moved[2, 1], 0.)
        self.assertLess(moved[4, 1], moved[2, 1])
        np.testing.assert_allclose(moved[0], c[0], atol=1e-9)
        np.testing.assert_allclose(moved[5:], c[5:], atol=1e-9)
