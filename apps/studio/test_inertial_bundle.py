"""A curved walk with known motion, perturbed poses and independent image formation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from scipy.spatial.transform import Rotation

from inertial_bundle import adjust


class BundleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name).resolve()/"section.json"
        i = np.arange(120)
        dt = .5
        # Camera-to-world, metres. The IMU is offset from the camera centers.
        c = np.column_stack([.22*np.minimum(i, 120-i), .44*np.sin(.7*i), .6*np.cos(.6*i)])
        q = Rotation.from_euler("y", .12*np.sin(.4*i)).as_matrix()
        lever = [.014, -.035, .025]
        acc = np.diff(c+q @ lever, n=2, axis=0)/dt**2
        force = np.einsum("nji,nj->ni", q[1:-1], acc+[0., 9.81, 0.])
        self.motion = dict(lever=lever, times=(dt*i).tolist(), rotations=q.transpose(0, 2, 1).tolist(),
                           keyframes=i.tolist(), key_forces=force.tolist())
        # Uncalibrated local scale and angular drift in the initial visual solve.
        gains = 1+.06*np.sin(.05*i[1:])
        seed = c[0]+np.vstack([np.zeros(3), np.cumsum(gains[:, None]*np.diff(c, axis=0), axis=0)])
        r = Rotation.from_euler("x", .0005*i).as_matrix() @ q.transpose(0, 2, 1)
        self.poses = [dict(r=m.ravel().tolist(), t=(-m @ x).tolist()) for m, x in zip(r, seed)]
        sensors = [dict(model="mei", d=[0]*13, xi=0, max_angle_deg=80, fx=100., fy=100., cx=128., cy=128.,
                        r=np.eye(3).ravel().tolist(), t=[shift, 0., 0.]) for shift in (-.016, .016)]
        frames = [dict(name=str(k)) for k in i]
        self.spec = dict(sensors=sensors, width=256, height=256, frames=frames)
        points = []
        for k in range(len(i)-2):
            for s in range(2):
                for dx, dy in [(-1., -1.), (-1., 1.), (1., -1.), (1., 1.)]:
                    xyz = c[k]+q[k] @ [dx, dy, 4.]
                    obs = []
                    for j in range(k, k+3):
                        x, y, z = q[j].T @ (xyz-c[j])+sensors[s]["t"]
                        obs.append(dict(i=j, sensor=s, feature=len(points), x=s*256+128+100*x/z,
                                        y=128+100*y/z, error_deg=0.))
                    points.append(dict(obs=obs))
        path.write_text(json.dumps(dict(schema=2, model="rig", views=frames, points=points)))
        self.files = [dict(start=0, path=path)]
        self.reference = q
        self.centers = c

    def test_recovers_orientation_and_reduces_scale_drift_in_a_measured_rig(self):
        report = {}
        fit = adjust(self.poses, self.files, self.spec, self.motion, report)
        json.dumps(report, allow_nan=False)
        self.assertTrue(report["accepted"], report)

        def errors(poses):
            q = np.array([p["r"] for p in poses]).reshape(-1, 3, 3).transpose(0, 2, 1)
            c = -np.einsum("nij,nj->ni", q, [p["t"] for p in poses])
            angle = Rotation.from_matrix(self.reference.transpose(0, 2, 1) @ q).magnitude()
            steps = np.linalg.norm(np.diff(c, axis=0), axis=1)
            scale = steps/np.linalg.norm(np.diff(self.centers, axis=0), axis=1)
            return angle.mean(), np.std(scale)/np.mean(scale)

        initial, final = errors(self.poses), errors(fit)
        self.assertLess(final[0], initial[0]/2)
        self.assertLess(final[1], initial[1]/2)
        self.assertLess(report["validation_after_deg"], report["validation_before_deg"])

    def test_reject_unobservable_motion_and_wrong_gyro_without_changing_cameras(self):
        straight = [dict(t=[-k, 0., 0.], r=np.eye(3).ravel().tolist()) for k in range(len(self.poses))]
        fixed = dict(self.motion, rotations=[np.eye(3).tolist()]*len(straight))
        for poses in (straight, self.poses):
            report = {}
            self.assertIs(adjust(poses, self.files, self.spec, fixed, report), poses)
            self.assertFalse(report["accepted"])

    def test_inaccurate_finite_step_retries_before_publishing_a_pose(self):
        report = {}
        with patch("inertial_bundle.splu") as factor:
            factor.return_value.solve.side_effect = np.zeros_like
            adjust(self.poses, self.files, self.spec, self.motion, report)
            self.assertTrue(report["accepted"], report)
            self.assertGreater(report["pivot_fallbacks"], 0)
            with patch("inertial_bundle.spsolve", side_effect=lambda a,b: np.zeros_like(b)):
                self.assertIs(adjust(self.poses, self.files, self.spec, self.motion, {}), self.poses)

    def test_loop_observes_a_real_offset_in_an_independent_scale(self):
        def visit(start, width, scale):
            slots = [*range(start, start+width), *range(120-start-width, 120-start)]
            views = [dict(r=self.reference[k].T.ravel().tolist(),
                          t=(-self.reference[k].T @ self.centers[k]*scale).tolist()) for k in slots]
            return dict(slots=slots, views=views)

        wide, short = visit(0, 16, 3.), visit(20, 8, .5)
        motion = dict(self.motion, returns=[wide, short])
        report = {}
        result = adjust(self.poses, self.files, self.spec, motion, report)
        self.assertTrue(report["accepted"], report)
        self.assertEqual(len(report["returns_after"]), 2)
        for fitted in report["returns_after"]:
            self.assertLess(fitted["center_over_span"], .01)
        c = np.array([-np.reshape(p["r"], (3, 3)).T @ p["t"] for p in result])
        offset = self.centers[-1]-self.centers[0]
        self.assertLess(np.linalg.norm(c[-1]-c[0]-offset), .1*np.linalg.norm(offset))
        # One contradictory short visit must veto the whole joint update.
        for v in short["views"][8:]:
            v["t"] = (v["t"]+np.reshape(v["r"], (3, 3)) @ [0., 30., 0.]).tolist()
        self.assertIs(adjust(self.poses, self.files, self.spec, motion, {}), self.poses)
