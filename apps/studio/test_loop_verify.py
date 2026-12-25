"""Independent two-visit solve against a synthetic out-and-back route."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from long_walk import _close_loop, accumulate
from loop_verify import balanced_groups, verify_loop
from section_graph import align
from visit_support import corroborated


def view(i, x, gauge=0):
    q = Rotation.from_euler("z", 26*gauge, degrees=True).as_matrix()
    return dict(name=str(i), feature_key=f"key-{i}", registered=True,
                r=q.ravel().tolist(), t=[(gauge-x)/(1+.5*gauge), 0., 0.])


class LoopTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "run.json"
        self.indices = [*range(6), *range(58, 64)]
        self.route = np.r_[np.linspace(0, 8, 32), np.linspace(8, .8, 32)]
        self.sections = [(s, [view(i, self.route[i], g) for i in range(s, s+40)])
                         for g, s in enumerate((0, 24))]
        self.views = [view(i, self.route[i]) for i in self.indices]

    def report(self, views, height=1., scale=1., slots=None):
        # Independent pinhole observations of a wall. The return visit
        # ends 0.8 units away from the start even without any drift.
        points = []
        for j in range(35):
            x, y = scale*(j%7-3), scale*height*(j//7-2)
            obs = []
            for k in range(len(views)) if slots is None else slots:
                u = 128 + 16*(x+views[k]["t"][0])/scale
                v = 128 + 16*y/scale
                obs.append(dict(i=k, sensor=0, feature=j, error_deg=0, x=u, y=v, u=u, v=v))
            points.append(dict(xyz=[x, y, 4*scale], obs=obs, rgb=[1, 2, 3]))
        report = dict(schema=2, model="rig", width=256, height=256, sensors=[{}],
                      registered=len(views), suspect_scale=False, views=views, points=points)
        self.path.write_text(json.dumps(report))
        return report

    def verify(self, drift=.3, **options):
        self.report(self.views, **options)
        base = [view(i, x+drift*np.clip((i-5)/53, 0, 1), 2) for i, x in enumerate(self.route)]
        result = verify_loop(self.path, 6, self.indices, self.sections, base)
        json.dumps(result, allow_nan=False)
        return result

    def test_true_offset_return_and_indistinguishable_distant_room(self):
        result = self.verify()
        self.assertTrue(result["accepted"], result)
        self.assertEqual(result["strict_crossing"], 35)
        self.assertGreater(result["cycle_shift_over_span"], 0)
        # The same landmarks and both local trajectories still fit perfectly.
        # Only the cycle with the independent route rules this out.
        repeated = self.verify(drift=4)
        self.assertFalse(repeated["accepted"])
        self.assertGreater(repeated["cycle_shift_over_span"], .3)

    def test_reject_disconnected_one_sided_collinear_or_distant_landmarks(self):
        for kwargs in (dict(slots=range(6)), dict(slots=range(7)), dict(height=.01), dict(scale=100)):
            with self.subTest(**kwargs):
                self.assertFalse(self.verify(**kwargs)["accepted"])

    def test_close_alias_needs_independent_camera_pairs(self):
        # Repeated geometry within the allowed drift is indistinguishable
        # in one fit. A second group seeing a different offset vetoes it.
        alias = self.verify(drift=.6)
        self.assertTrue(alias["accepted"])
        base = align(self.sections)
        for offset in (0., .6):
            def run(ids, label, **kwargs):
                # Both rooms give coherent tracks. Only one of the two
                # independent groups sees the conflicting room offset.
                delta = offset if label.endswith("-check-1") else 0
                views = [view(i, self.route[i]+(delta if i >= 48 else 0)) for i in ids]
                self.path = self.path.with_name(label+".json")
                return dict(accepted=True), self.report(views), self.path

            attempts = []
            result = _close_loop(base, self.sections, None, [], [dict(a=0,b=63)], run, attempts)
            first, second = attempts[0]["confirmations"]
            self.assertTrue(set(first["slots"]).isdisjoint(second["slots"]))
            if offset:
                self.assertIs(result, base)
                self.assertIn("disagree", attempts[0]["reason"])
            else:
                self.assertTrue(attempts[0]["accepted"], attempts)
                self.assertAlmostEqual(result["poses"][-1]["t"][0], -.8)

    def test_local_section_must_agree_even_when_global_cycle_closes(self):
        self.sections[1][1][-2] = view(62, 4., 1)
        self.assertFalse(self.verify(drift=0.)["accepted"])

    def test_missing_first_check_cannot_hide_a_bad_second_visit(self):
        # A missing independent fit allows fixed-pose fusion. A fit with
        # enough matches but only a single edge must veto that fallback.
        def run(ids, label, **kwargs):
            if label.endswith("-check-0"):
                return dict(accepted=False), None, None
            self.path = self.path.with_name(label+".json")
            views = [view(i, self.route[i]) for i in ids]
            height = .01 if label.endswith("-check-1") else 1.
            return dict(accepted=True), self.report(views, height=height), self.path

        attempts, fixed, returns = [], [], []
        _close_loop(align(self.sections), self.sections, None, [], [dict(a=0,b=63)],
                    run, attempts, returns, width=8, fixed=fixed)
        self.assertIn("Concentrated", attempts[0]["reason"])
        self.assertFalse(fixed or returns)

    def test_local_landmarks_must_predict_unseen_views_in_both_directions(self):
        sensors = [dict(model="mei", d=[0]*13, xi=0, max_angle_deg=80, fx=100., fy=100.,
                        cx=128., cy=128., r=np.eye(3).ravel().tolist(), t=[x,0.,0.])
                   for x in (-.016,.016)]
        spec = dict(sensors=sensors, width=256)
        sections = []
        files = []
        slots = [*range(1,9), *range(11,19)]
        visit = dict(slots=slots, trial=0, path=self.path,
                     views=[view(i, (i%10)*.1) for i in slots])
        links = [dict(obs=[dict(i=i, feature=k) for i in (1, 2, 9, 10)]) for k in range(25)]
        self.path.write_text(json.dumps(dict(schema=2, model="rig", points=links)))
        for side in (0,1):
            # World-to-rig projections in two unrelated local gauges.
            start = 10*side
            rows = [view(start+i, i*.1, side) for i in range(10)]
            sections.append((start, rows))
            files.append(dict(start=start, path=self.path.with_name(f"section-{side}.json")))

        def check(unseen, offset):
            for side, (_, rows) in enumerate(sections):
                points = []
                for k in range(25):
                    p = np.array([k%5-2., k//5-2., 4.])
                    r = np.reshape(rows[0]["r"], (3,3))
                    xyz = r.T @ ((p-[side,0,0])/(1+.5*side))
                    obs = []
                    for i in (unseen, 2, 3):
                        x,y,z = r @ xyz+rows[i]["t"]+sensors[side]["t"]
                        if i == unseen and side == 0:
                            x += offset
                        obs.append(dict(i=i, feature=k, sensor=side, error_deg=0.,
                                        x=side*256+128+100*x/z, y=128+100*y/z))
                    points.append(dict(xyz=xyz.tolist(), obs=obs))
                files[side]["path"].write_text(json.dumps(dict(schema=2, model="rig", points=points)))
            return list(corroborated([visit], [{}], sections, files, spec))

        self.assertEqual(check(0, 0.), [visit])
        self.assertFalse(check(1, 0.))  # All observations inside the joint solve.
        self.assertFalse(check(0, .25))  # Only the reverse prediction fails.

    def test_independent_checks_need_two_disjoint_sets_of_observed_tracks(self):
        slots = [*range(8), *range(30, 38)]
        # Alternating cameras would split every measured pair.
        left = [[0, 1, 8, 9]]*20
        right = [[4, 5, 12, 13]]*20
        a, b = balanced_groups(slots, left+right)
        self.assertTrue(set(a).isdisjoint(b))
        self.assertTrue({0, 1, 30, 31} <= set(a))
        self.assertTrue({4, 5, 34, 35} <= set(b))
        self.assertIsNone(balanced_groups(slots, left+right[:-1]))

    def test_distant_returns_cannot_conceal_a_broken_local_walk(self):
        report = dict(views=[{} for _ in range(20)], sensors=[{}], pairs=[], walk={})
        def point(slots):
            return dict(obs=[dict(i=k, sensor=0, error_deg=.01) for k in slots])
        tracks = [point(range(10)), point(range(10,20)), point([0,1,18,19])]*20
        summary = dict(points=60, tracks3=60, observations=480, visit_tracks=20)
        with self.assertRaisesRegex(ValueError, "cut 10"):
            list(accumulate(tracks, report, summary))
        self.assertEqual(report["walk"]["weak_fused"], [10])
