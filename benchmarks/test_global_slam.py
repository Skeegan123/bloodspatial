"""Geometry checks for the standalone global route experiment."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from global_section import section
from global_slam import input_id, optimize, register, similarity, source_times, triangulate, unit, verify
from source_clock import seal


class GlobalRoute(unittest.TestCase):
    def test_export_preserves_missing_orientation_and_rejects_stale_input(self):
        raw = dict(frame=7, state='tracked', span=7, submap=7, reliable=False,
                   rotation_only=False, r=np.eye(3).ravel().tolist(), t=[1., 0., 0.])
        track = dict(views=[dict(raw, frame=6), raw], selected=[7], submaps=[
            dict(anchor=7, scale_source='visual-inertial', calibration_units_per_unit=1.)])
        rig = dict(layout='separate', sensors=[dict(model='mei')]*2,
                   frames=[dict(name='frame-00000007')])
        result = dict(input_id=input_id(rig, track), poses=[dict(raw, t=[2., 0., 0.])])
        data = section(rig, track, result, 0, 1, True)
        self.assertEqual(data['raw'][0]['relative_t'], raw['t'])
        row = data['corrected'][0]
        self.assertEqual(row['relative_t'], [2., 0., 0.])
        self.assertEqual((row['r'], row['metric_t']), ([], []))
        self.assertEqual(row['position_r'], raw['r'])
        with self.assertRaisesRegex(ValueError, "exposure IDs"):
            section(rig, track, dict(result, poses=result['poses']+[raw]), 0, 1, True)
        repeated = dict(track, views=track['views']+[raw])
        with self.assertRaisesRegex(ValueError, "tracking exposure"):
            section(rig, repeated, dict(result, input_id=input_id(rig, repeated)), 0, 1, True)
        raw['t'][0] += 1.
        with self.assertRaises(ValueError):
            section(rig, track, result, 0, 1, True)

    def test_interval_filter_checks_both_tracking_clocks_and_the_recording(self):
        source = "a"*64
        sidecar = dict(version=1, source=source, clocks={})
        track = dict(selected=[7, 13], views=[], source=source)
        rig = dict(frames=[])
        for k in track['selected']:
            name = f'frame-{k:08d}'
            images = [f'{name}-{s}.png' for s in range(2)]
            rig['frames'].append(dict(name=name, images=images))
            pair = [[0, k, [1, 1]], [1, 2*k, [1, 2]]]
            sidecar['clocks'][name] = pair
            lenses = [dict(id=seal(["insv/v1", source, k, s, s]), source=source, frame=k,
                           sensor=s, stream=s, pts=t, time_base=base, image=images[s]) for s, t, base in pair]
            track['views'].append(dict(frame=k, lenses=lenses))
        with TemporaryDirectory() as folder:
            path = Path(folder)/"source-frames.json"

            def times():
                path.write_text(json.dumps(dict(sidecar, sha256=seal(sidecar))))
                return source_times(path, rig, track)

            self.assertEqual(times(), [7, 13])
            sidecar['source'] = "b"*64
            with self.assertRaisesRegex(ValueError, "different recording"):
                times()
            sidecar['source'] = source
            pair[1][1] += 1
            with self.assertRaisesRegex(ValueError, "differs from tracking"):
                times()
            lenses[1]['pts'] += 1
            with self.assertRaisesRegex(ValueError, "Unsynchronized"):
                times()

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
            if k == 0:
                y[:, 0] += 8.  # Consistent within one pair, rejected by the other visits.
            obs.append((k, k+4, x, y))
        edges = list(verify(obs, c))
        groups, rotations, centers, ties, bridges = register(edges, spans, r, c)
        self.assertEqual(len(bridges), 1)
        used = {(i, j) for i, j, *_ in ties}
        self.assertEqual(used, {(1, 5), (2, 6), (3, 7)})
        self.assertIn(tuple(bridges[0][:2]), used)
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

    def test_indirect_bridge_keeps_support_and_weights_under_a_change_of_scale(self):
        spans = np.repeat([0, 4, 8], [4, 4, 3])
        r = np.tile(np.eye(3), (11, 1, 1))
        c = np.zeros((11, 3))
        points = np.random.default_rng(4).normal(size=(15, 3))*3 + [0., 0., 24.]
        # Three noisy visits support the second bridge. A fourth pair fits
        # its own observations but disagrees with the connection.
        shifts = [[0., .47, 0.], [.47, 0., 0.], [-.47, 0., 0.]]
        visits = [(i+4, i+8, points, points+d) for i, d in enumerate(shifts)]
        outlier = (4, 9, points, points+[0., -.93, 0.])
        for scale in (1., 1.6, .65):
            first = [(i, i+4, points*scale, points) for i in range(4)]
            edges = list(verify(first+visits+[outlier], c))
            groups, _, _, links, bridges = register(edges, spans, r, c)
            self.assertEqual(len(edges), 8)
            self.assertEqual(len(bridges), 2)
            np.testing.assert_array_equal(groups, np.zeros(11))
            used = {(i, j) for i, j, *_ in links}
            self.assertEqual(used, {(i, j) for i, j, *_ in first+visits})
            self.assertTrue(all((i, j) in used for i, j, _ in bridges))
            residuals = [np.linalg.norm(x-y, axis=1)/tol for _, _, x, y, tol in links]
            if scale == 1.:
                reference = residuals
            else:
                np.testing.assert_allclose(residuals, reference, atol=1e-10)


if __name__ == '__main__':
    unittest.main()
