"""Known similarities, local drift and rejected joins without image data."""
import json
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from section_graph import align
from long_walk import boundaries, retain_windows


def view(i, center, gauge=0):
    # Generate local observations by applying the inverse known similarity.
    scale = 1 + gauge*.3
    offset = np.array([1., -3., 2.])*gauge
    q = Rotation.from_rotvec([.7*gauge, .2*gauge, -.1*gauge]).as_matrix()
    r = Rotation.from_rotvec([0, .01*i, 0]).as_matrix() @ q
    local = q.T @ (center-offset)/scale
    return dict(name=str(i), feature_key=f"frame-{i}", registered=True,
                r=r.ravel().tolist(), t=(-r @ local).tolist())


def centers(graph):
    return np.stack([-np.array(p["r"]).reshape(3, 3).T @ p["t"] for p in graph["poses"]])


def shape_error(graph, reference):
    # Compare after one global similarity, since each solve is free to set its gauge.
    x = centers(graph)
    x -= x.mean(axis=0)
    y = reference-reference.mean(axis=0)
    u, singular, vt = np.linalg.svd(x.T @ y)
    assert np.linalg.det(u @ vt) > 0
    return np.linalg.norm(x @ (u @ vt)*(singular.sum()/(x*x).sum()) - y)


class SectionGraphTests(unittest.TestCase):
    def test_rebalance_failed_or_expanded_windows_without_moving_other_measurements(self):
        original = list(range(0, 1024, 2))
        windows = boundaries(len(original))
        previous = dict(status="rejected", source="walk", source_frames=original, count=len(original),
                        sections=[dict(start=a, count=b-a, accepted=i != 1)
                                  for i, (a,b) in enumerate(windows)])

        def samples(frames):
            return [[dict(source="walk", frame=k)] for k in sorted(frames)]

        new = samples(original + [11, 13, 15, 17])
        layout = retain_windows(new, previous)
        self.assertEqual(layout[:2], boundaries(len(new))[:2])
        for (a,b), (c,d) in zip(windows[2:], layout[2:], strict=True):
            self.assertEqual([original[a], original[b-1]], [new[c][0]["frame"], new[d-1][0]["frame"]])
        self.assertEqual(layout[1][1]-layout[2][0], 46)
        with self.assertRaises(ValueError):
            retain_windows(new, dict(previous, source="other"))
        self.assertEqual(retain_windows(samples(range(1023)), previous), boundaries(1023))

    def test_straight_corridor_preserves_registered_roll_and_observed_motion(self):
        path = np.zeros((64, 3))
        path[:, 0] = np.linspace(.1, 4, 64)**2
        sections = [(start, [view(i, path[i], j) for i in range(start, start+32)])
                    for j, start in enumerate((0, 16, 32))]
        graph = align(sections)
        json.dumps(graph, allow_nan=False)
        np.testing.assert_allclose(centers(graph), path, atol=1e-9)
        np.testing.assert_allclose([p["r"] for p in graph["poses"]],
                                   [view(i, c)["r"] for i, c in enumerate(path)], atol=1e-9)
        np.testing.assert_allclose([s["scale"] for s in graph["transforms"]], [1, 1.3, 1.6])
        self.assertEqual([join["cut"] for join in graph["joins"]], [24, 40])

    def test_regular_backbone_does_not_undo_a_measured_metric_scale(self):
        path = np.zeros((320, 3))
        path[:, 0] = np.arange(len(path))
        sections = [(s, [view(i, path[i]) for i in range(s, s+192)]) for s in (0, 128)]
        anchors = {i: view(i, path[i]) for i in range(0, len(path), 2)}
        observations = [dict(section=i, scale=1.001, sigma=.01, gravity=[0, 1, 0]) for i in (0, 1)]
        graph = align(sections, anchors, observations=observations)
        self.assertTrue(graph["constraints"][0]["accepted"])
        np.testing.assert_allclose(centers(graph), path*1.001, atol=1e-8)

    def test_sparse_constraints_reduce_accumulated_drift(self):
        t = np.linspace(0, 4, 164)
        path = np.column_stack((np.sin(t), np.cos(t), t/3))
        # Vertical drift accumulates locally in the same direction on every section.
        sections = [(start, [view(i, path[i] + [0, 0, .018*((i-start)/55)**2], j)
                             for i in range(start, start+56)])
                    for j, start in enumerate((0, 36, 72, 108))]
        chain = align(sections)
        anchors = {i: view(i, path[i]) for i in range(0, len(t), 7)}
        bridge = {i: view(i, path[i], 4) for i in range(0, len(t), 2)}
        for graph in (align(sections, anchors=anchors), align(sections, bridges=[bridge])):
            self.assertTrue(graph["constraints"][0]["accepted"])
            self.assertLess(shape_error(graph, path), .9*shape_error(chain, path))

    def test_follow_coherent_backbone_residuals_but_ignore_oscillating_controls(self):
        i = np.arange(320)
        path = np.column_stack((.03*i, 2*np.sin(i/70) + .001*(-1)**i, .32*np.cos(i/33)))

        def shifted(k, gauge, z, roll):
            pose = view(k, path[k] + [0, 0, z], gauge)
            q = Rotation.from_rotvec([roll, 0, 0], degrees=True).as_matrix()
            pose["r"] = (q @ np.reshape(pose["r"], (3, 3))).ravel().tolist()
            pose["t"] = (q @ pose["t"]).tolist()
            return pose

        reference = Rotation.from_rotvec(np.column_stack((0*i, .01*i, 0*i)))
        for bend in (True, False):
            # Either the sections share a slow bend, or the sparse solve
            # wanders quickly enough to corrupt a reliable dense path.
            def local(k, gauge):
                if bend:
                    return shifted(k, gauge, .015*np.sin(k/31), .1*np.cos(k/31))
                return view(k, path[k], gauge)
            sections = [(s, [local(k, j) for k in range(s, s+128)])
                        for j, s in enumerate((0, 96, 192))]
            anchors = {k: view(k, path[k]) if bend else shifted(k, 0, .02*np.sin(k/9), .18*np.cos(k/9))
                       for k in range(0, len(path), 5)}
            with self.subTest(bend=bend):
                graph = align(sections, anchors)
                self.assertTrue(graph["constraints"][0]["accepted"])
                rotations = Rotation.from_matrix(np.array([p["r"] for p in graph["poses"]]).reshape(-1, 3, 3))
                # Check positions missing from the coarse solve too.
                self.assertLess(np.linalg.norm(centers(graph)-path, axis=1).max(), .005)
                self.assertLess(np.rad2deg((rotations * reference.inv()).magnitude()).max(), .03)

    def test_reject_inconsistent_bridge_and_do_not_hide_one_pose_jump_in_p95(self):
        path = np.zeros((132, 3))
        path[:, 0] = np.linspace(0, 12, len(path))
        sections = [(start, [view(i, path[i], j) for i in range(start, start+90)])
                    for j, start in enumerate((0, 42))]
        # Both halves fit their sections exactly, yet the union contradicts
        # the observed overlap. Neither half should bias the final alignment.
        broken = {i: view(i, path[i] + [0, 0, 0 if i < 40 else 2])
                  for i in [*range(0, 40, 3), *range(92, 132, 3)]}
        graph = align(sections, bridges=[broken])
        self.assertFalse(graph["constraints"][0]["accepted"])
        np.testing.assert_allclose(centers(graph), path, atol=1e-9)
        sections[1][1][24] = view(66, path[66] + [10, 1, 0], 1)
        with self.assertRaisesRegex(ValueError, "Rejected join"):
            align(sections)

    def test_optional_cycles_cannot_bend_a_short_required_overlap(self):
        path = np.zeros((164, 3))
        path[:, 0] = np.arange(len(path))*.1
        sections = [(s, [view(i, path[i], j) for i in range(s, s+90)])
                    for j, s in enumerate((0, 74))]
        # A 28 cm shift looks small over the long arms of two bridges.
        # Together they pull the accurate 1.5 m overlap out of tolerance.
        bridges = [{i: view(i, path[i] + [0, 0, 0 if i < 74 else .28])
                    for i in [*range(j, 74), *range(90, 164-j)]} for j in range(2)]
        graph = align(sections, bridges=bridges)
        self.assertEqual([c["accepted"] for c in graph["constraints"]], [False, False])
        np.testing.assert_allclose(centers(graph), path, atol=1e-9)

    def test_reject_degenerate_join_bad_geometry_or_exposure_alias(self):
        def sections():
            return [(start, [view(i, [i*.1, 0., 0.]) for i in range(start, start+24)])
                    for start in (0, 12)]
        for failure in ("no motion", "reversed", "wrong exposure", "unregistered"):
            local = sections()
            shared = local[1][1]
            for i in range(12):
                if failure == "no motion":
                    shared[i]["t"] = [0, 0, 0]
                elif failure == "reversed":
                    shared[i] = view(i+12, [(23-i)*.1, 0., 0.])
                elif failure == "unregistered":
                    shared[i]["registered"] = False
                else:
                    shared[i]["feature_key"] = "different"
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                align(local)


if __name__ == "__main__":
    unittest.main()
