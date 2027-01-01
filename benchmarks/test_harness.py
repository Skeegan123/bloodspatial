"""Exercise the project readers and walk scorers on a small rendered room.

Uses bin/bsfm, or the executable named by BSFM_BINARY. Only this directory and
that executable are needed. The native cases are skipped without a build.
"""
import base64
from contextlib import redirect_stdout
import hashlib
import io
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from scipy.spatial.transform import Rotation

import compare_walks
import external_model
from geometry import alignment, score_bearings
import match_compare
from project_reader import BINARY, Project, Report
import project_replay
import revisit_score
import rig
import room
import room_video
from spirula_walk import check_clocks
import walk_density
import walk_pixels
import walk_quality
from walk_replay import verify_export

NATIVE = Path(os.environ.get("BSFM_BINARY", BINARY))
COUNT = 24
# Match the solver's process affinity in containers and restricted runners.
CPUS = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
THREADS = str(min(4, CPUS))
PAIR_THREADS = str(min(2, CPUS))


class Accounting(unittest.TestCase):
    def test_small_stage_does_not_inherit_scorer_memory(self):
        # Touch the pages so the parent is measurably larger than the shell.
        live = b"x" * (32 * 2**20)
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            cmd = ["/bin/sh", "-c", "echo measured"]
            row = rig.stage("small", cmd, dest, os.environ, time.monotonic()+10)
            self.assertEqual((dest/"small.log").read_text(), "measured\n")
            self.assertLess(row["peak_rss_bytes"], len(live))
            with self.assertRaisesRegex(RuntimeError, "failed exited 7"):
                rig.stage("failed", ["/bin/sh", "-c", "exit 7"], dest, os.environ, time.monotonic()+10)


class PairedWalk(unittest.TestCase):
    @staticmethod
    def project(start):
        w = MagicMock()
        w.__enter__.return_value = w
        w.masks = Path("masks")
        lens = dict(model="mei", fx=100., fy=100., cx=50., cy=50., xi=0, max_angle_deg=80,
                    d=[0]*13, r=np.eye(3).ravel().tolist(), t=[0., 0., 0.])
        rows, frames, views, hashes = [], [], [], {}
        for t in range(start, start+15):
            images = [f"{t}-{side}.png" for side in (0, 1)]
            hashes.update({image: "hash-"+image for image in images})
            rows.append([dict(frame=t, pts=t*1001, time_base=[1, 30000], source="video", sensor=i,
                              image=image, id=image) for i, image in enumerate(images)])
            frames.append(dict(images=images, masks=["left.png", "right.png"]))
            views.append(dict(registered=True, feature_key=str(t), r=lens["r"],
                              t=[-t, -((t-1)*(t-2) % 5), 0.]))
        w.archive.return_value.header = dict(registered=len(rows), sensors=[lens, lens],
                                             width=200, height=100, views=views)
        w.capture.return_value = dict(lenses=rows, hashes=hashes)
        w.spec.return_value = dict(width=100, height=100, frames=frames)
        return w

    def test_noncoincident_lenses_use_their_midpoint_and_sensor_zero_in_either_order(self):
        w = self.project(0)
        h = w.archive.return_value.header
        rig = Rotation.from_euler("xy", [.3, -.4]).as_matrix()
        origin = np.array([4., 3., -2.])
        offsets = np.array([[.3, .1, 0.], [.1, -.2, .4]])
        lenses = Rotation.from_euler("zx", [[.6, .1], [2.8, -.2]]).as_matrix()
        h["sensors"] = [dict(r=r.ravel(), t=-r @ c) for r, c in zip(lenses, offsets)]
        h["views"][3].update(r=rig.ravel(), t=-rig @ origin)
        with patch.object(compare_walks, "Project", return_value=w):
            blood = compare_walks.blood_poses("synthetic")[3]
        with TemporaryDirectory() as folder:
            directory = Path(folder)/"sparse"/"0"
            directory.mkdir(parents=True)
            with (directory/"images.bin").open("wb") as f:
                f.write(struct.pack("<Q", 2))
                for i in (1, 0):
                    r = lenses[i] @ rig
                    c = origin + rig.T @ offsets[i]
                    q = np.roll(Rotation.from_matrix(r).as_quat(), 1)
                    f.write(struct.pack("<I7dI", i+1, *q, *(-r @ c), i+1))
                    f.write(f"cam{i}/000003.png".encode()+b"\0"+struct.pack("<Q", 0))
            pc = compare_walks.spirula_poses(Path(folder))[3]
        for center, rotation in (blood, pc):
            np.testing.assert_allclose(center, origin+rig.T @ offsets.mean(axis=0), atol=1e-12)
            np.testing.assert_allclose(rotation, lenses[0] @ rig, atol=1e-12)

    def test_pair_rejects_a_changed_second_lens_and_shared_clock_offset(self):
        for field in ("clock", "offset", "image", "mask", "key", "calibration"):
            with self.subTest(field=field):
                new, old = self.project(0), self.project(1)
                cap, spec = new.capture.return_value, new.spec.return_value
                header = new.archive.return_value.header
                if field == "clock":
                    cap["lenses"][5][1]["pts"] += 1
                elif field == "offset":
                    for row in cap["lenses"]:
                        for sample in row:
                            sample["pts"] += 1
                elif field == "image":
                    cap["hashes"]["5-1.png"] = "changed"
                elif field == "mask":
                    spec["frames"][5]["masks"][1] = "other.png"
                elif field == "key":
                    header["views"][5]["feature_key"] = "other"
                else:
                    header["sensors"][0]["fx"] += 1
                with patch.object(compare_walks, "Project", side_effect=[new, old]), self.assertRaises(ValueError):
                    compare_walks.shared_inputs("new", "old")

    def test_pixels_use_one_reference_for_both_blood_selections(self):
        new, old = self.project(0), self.project(1)
        old.archive.return_value.header["views"][1]["t"][1] -= .5
        projects = {Path("new"): new, Path("old"): old}
        ids = np.arange(20)
        uv = np.column_stack((.5+.01*(ids % 4), .5+.02*(ids//4)))
        tracks = {(1, 0): (ids, uv), (2, 0): (ids, uv-[.1, 0])}
        output = io.StringIO()
        argv = ["compare_walks", "new", "pc", "--baseline-project", "old", "--reference-pixels"]
        with patch.object(compare_walks, "Project", side_effect=projects.__getitem__), \
                patch.object(walk_pixels, "Project", side_effect=projects.__getitem__), \
                patch.object(walk_pixels, "external", return_value=tracks) as external, \
                patch("sys.argv", argv), redirect_stdout(output):
            reference = {**compare_walks.blood_poses(Path("old")), **compare_walks.blood_poses(Path("new"))}
            with patch.object(compare_walks, "spirula_poses", return_value=reference):
                compare_walks.main()
        result = json.loads(output.getvalue())
        self.assertEqual(result["blood_inputs"], dict(shared=14, only_project=1, only_baseline=1))
        self.assertEqual([m["missing"] for m in result["models"].values()], [1, 1])
        self.assertEqual(external.call_count, 1)
        self.assertEqual(external.call_args.args[1], set(range(1, 15)))
        near = result["reference_pixels"]["under_10s"]
        self.assertLess(near["blood"]["median_deg"], 1e-8)
        self.assertGreater(near["baseline"]["median_deg"], 1.)


class Geometry(unittest.TestCase):
    def test_changed_selection_uses_one_held_out_split(self):
        reference = {i: (np.array([i, i % 3, i % 5], dtype=float), np.eye(3)) for i in np.arange(17)}
        baseline, candidate = reference.copy(), reference.copy()
        del baseline[0]
        del candidate[16]
        # Frame 2 is held out only when the common rows are selected before splitting.
        candidate[2] = (np.array([200., 0., 0.]), np.eye(3))
        result = compare_walks.agreement(dict(blood=candidate, baseline=baseline), reference, 1)
        self.assertEqual((result["common"], result["held_out"]), (15, 7))
        self.assertEqual(json.loads(json.dumps(result))["source_range"], [1, 15])
        self.assertLess(result["models"]["baseline"]["center_rms_percent"], 1e-8)
        self.assertGreater(result["models"]["blood"]["center_rms_percent"], 10)
        self.assertLess(result["models"]["blood"]["rotation_median_degrees"], 1e-6)

    def test_absolute_orientation_changes_even_when_relative_turns_are_identical(self):
        q = Rotation.from_euler("z", 51, degrees=True).as_matrix()
        bias = Rotation.from_euler("y", 7, degrees=True).as_matrix()
        source = {i: (np.array([i, i % 2, i % 5]), Rotation.from_euler("x", .1*i).as_matrix())
                  for i in range(16)}
        reference = {i: (3*x @ q + [1., 2., 3.], r @ q) for i, (x, r) in source.items()}
        # The common right factor cancels in every relative turn R_j R_i^T.
        biased = {i: (x, r @ bias) for i, (x, r) in source.items()}
        rows = compare_walks.agreement(dict(exact=source, biased=biased), reference, 1)["models"]
        self.assertLess(rows["exact"]["rotation_median_degrees"], 1e-8)
        self.assertAlmostEqual(rows["biased"]["rotation_median_degrees"], 7.)
        self.assertLess(rows["biased"]["center_rms_percent"], 1e-8)

    def test_held_out_motion_cannot_rescue_a_collinear_fit_or_an_invalid_rotation(self):
        ref = {i: (np.array([i, i % 3, i % 5]), np.eye(3)) for i in range(16)}
        line = {i: (np.array([i, i % 2, 0]), np.eye(3)) for i in ref}
        with self.assertRaisesRegex(ValueError, "Insufficient motion"):
            compare_walks.agreement(dict(blood=line), ref, 1)
        for invalid in (np.zeros((3, 3)), np.diag([1., 1., -1.])):
            bad = dict(ref)
            bad[3] = (ref[3][0], invalid)
            with self.assertRaisesRegex(ValueError, "rotation"):
                compare_walks.agreement(dict(blood=bad), ref, 1)

    def test_similarity_recovers_scale_and_flags_one_moved_camera(self):
        q = np.array([[0., 1, 0], [-1, 0, 0], [0, 0, 1]])
        centers = np.array([[0., 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 3]])

        def views(r, c):
            return [dict(r=r.ravel().tolist(), t=(-r @ x).tolist()) for x in c]

        # Row-vector centers map by 3 C Q + 5, world-to-rig rotations by R Q.
        source, target = views(np.eye(3), centers), views(q, 3*centers @ q + 5)
        # Rounding one axis in a text export must not look like camera motion.
        target[1]["r"][1] -= 1e-7
        result, delta, angle = alignment(source, target, 10.)
        self.assertAlmostEqual(result["scale"], 3.)
        self.assertLess(np.abs(delta).max()+angle.max(), 1e-6)
        target[3]["r"] = np.eye(3).ravel().tolist()
        self.assertGreater(alignment(source, target, 10.)[0]["rotation_max_deg"], 80.)
        with self.assertRaises(ValueError):
            alignment(source, views(np.eye(3), centers*0), 10.)

    def test_offered_frame_pairs_stay_out_of_the_bearing_score(self):
        n = 9
        point = np.array([[1., 2., 6.], [-2., 1., 5.], [0., -1., 7.]])
        centers = np.column_stack([np.arange(n), np.zeros(n), np.zeros(n)])

        def rays(i):
            d = point-centers[i]
            return d/np.linalg.norm(d, axis=1)[:, None]

        eye = np.eye(3).ravel().tolist()
        run = dict(sensors=[dict(r=eye, t=[0., 0., 0.])], pairs=[dict(a=1, b=8)],
                   views=[dict(registered=True, r=eye, t=(-c).tolist()) for c in centers])
        pairs = np.array([[0, 7], [1, 8], [8, 0]])
        data = dict(images=np.arange(n).astype(str)[:, None], pairs=pairs, offsets=np.array([0, 3, 6, 9]),
                    left=np.concatenate([rays(a) for a, _ in pairs]),
                    right=np.concatenate([rays(b) for _, b in pairs]))
        short = score_bearings(run, data)["short"]
        self.assertEqual((short["available"], short["excluded"], short["evaluated"]), (3, 1, 2))
        self.assertLess(short["p90_deg"], 1e-6)
        self.assertEqual(score_bearings(run, data, [dict(pairs=[dict(a=7, b=0)])])["short"]["evaluated"], 1)
        run["views"][7]["registered"] = False
        self.assertEqual(score_bearings(run, data)["short"]["missing"], 1)


class SourceClock(unittest.TestCase):
    def test_recording_must_reproduce_every_saved_sample(self):
        lenses = [[dict(frame=f, sensor=s, pts=f*1001) for s in range(2)] for f in (32, 0, 16)]
        with TemporaryDirectory() as tmp:
            reply, reader = Path(tmp)/"reply.json", Path(tmp)/"reader"
            reader.write_text(f"#!/bin/sh\nexec cat '{reply}'\n")
            reader.chmod(0o700)
            rows = sorted(lenses, key=lambda row: row[0]["frame"])
            reply.write_text(json.dumps(dict(lenses=rows)))
            check_clocks(reader, "walk.insv", lenses, Path(tmp)/"indices.json")
            shifted = [[dict(o, pts=o["pts"]+1) for o in row] for row in rows]
            reply.write_text(json.dumps(dict(lenses=shifted)))
            with self.assertRaisesRegex(ValueError, "sample clock changed"):
                check_clocks(reader, "walk.insv", lenses, Path(tmp)/"indices.json")
            self.assertFalse((Path(tmp)/"indices.json").exists())


@unittest.skipUnless(NATIVE.is_file(), f"No native executable at {NATIVE}")
class NativeWalk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.binary = NATIVE.resolve()
        cls.frames, cls.project, cls.model = (cls.root/k for k in ("frames", "project", "model"))
        room.generate(cls.frames, prefix=COUNT, clock=True)
        spec = json.loads((cls.frames/"rig.json").read_bytes())
        (cls.frames/"masks").mkdir()
        mask = room.Image.new("L", (room.SIDE, room.SIDE), 255)
        mask.paste(0, (0, 430, room.SIDE, room.SIDE))
        for f in spec["frames"]:
            f["masks"] = f["images"]
            for name in f["images"]:
                mask.save(cls.frames/"masks"/name)
        (cls.frames/"rig.json").write_text(json.dumps(spec))
        cls.native("init", cls.project, cls.frames/"rig.json", cls.frames)
        cls.native("solve", cls.project, "--backend", "cpu", "--threads", THREADS, "--window", "5")
        cls.native("export", cls.project, cls.root/"run.json")
        external_model.write(cls.project, cls.model)

    @classmethod
    def native(cls, action, *args):
        call = subprocess.run([cls.binary, "spatial", action, *args], capture_output=True)
        if call.returncode:
            raise AssertionError(f"spatial {action} failed ({call.returncode}): {call.stderr.decode(errors='replace')}")

    def test_missing_cache_path_cannot_consume_a_solver_flag(self):
        with TemporaryDirectory() as tmp:
            result = subprocess.run([self.binary, "rig", self.frames/"rig.json", self.frames, "trial",
                                     "--backend", "cpu", "--cache", "--refine-lenses"],
                                    cwd=tmp, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse((Path(tmp)/"--refine-lenses").exists())

    def test_export_and_audit_agree_with_the_native_archive(self):
        self.assertGreater(verify_export(self.project, self.root/"run.json"), 1000)
        with Project(self.project) as w:
            archive = w.archive(w.latest)
            self.assertEqual(archive.audit()["registered"], COUNT)
            self.assertEqual([len(p["obs"]) for p in archive.points()], [len(p) for p in archive.positions()])
            archive.summary["tracks3"] += 1
            with self.assertRaisesRegex(ValueError, "Saved support differs"):
                archive.audit()

    def test_known_room_geometry(self):
        result = room.score(self.root/"run.json", prefix=COUNT, clock=True, source_frames=self.frames/"source-frames.json")
        self.assertLess(result["rmse_cm"], 2.)
        self.assertLess(result["p95_rotation_deg"], .5)
        self.assertLess(result["all3"]["median_cm"], 5.)
        with self.assertRaisesRegex(ValueError, "of this route"):
            room.score(self.root/"run.json", "oblique", prefix=COUNT)

    def test_visual_slam_measures_new_edges_and_keeps_source_time(self):
        out = self.root/"slam"
        # The quality control uses the full image. The gap case below
        # separately tests the project masks and an interrupted trajectory.
        spec = json.loads((self.frames/"rig.json").read_bytes())
        for frame in spec["frames"]:
            del frame["masks"]
        rig = self.frames/"full.json"
        rig.write_text(json.dumps(spec))
        self.native("init", self.root/"control", rig, self.frames)
        self.native("solve", self.root/"control", "--threads", THREADS, "--backend", "cpu", "--window", "5")
        self.native("export", self.root/"control", self.root/"control.json")
        cmd = [self.binary, "slam", rig, self.frames, out, "--threads", THREADS, "--backend", "cpu"]
        subprocess.run(cmd, check=True, capture_output=True)
        self.native("verify", out/"project")
        trace = json.loads((out/"slam.json").read_bytes())
        self.assertEqual(trace["version"], 1)
        self.assertEqual(trace["status"], "map constraints verified")
        self.assertEqual(trace["binary_sha256"], hashlib.sha256(self.binary.read_bytes()).hexdigest())
        self.assertEqual(trace["lost"], 0)
        self.assertGreaterEqual(trace["localized"], 20)
        self.assertEqual(trace["anchor"], 0)
        self.assertEqual(len(trace["views"]), COUNT)
        for i, view in enumerate(trace["views"]):
            self.assertEqual(view["index"], i)
            self.assertLessEqual(len(view["keys"]), trace["key_limit"])
            self.assertLessEqual(view["landmarks"], trace["key_limit"]*trace["ray_limit"])
            for lens in view["lenses"]:
                self.assertEqual(lens["frame"], i*room.STEP)
                self.assertEqual(lens["pts"], i*room.STEP*room.TICKS)
                self.assertEqual(lens["time_base"], [1, room.TIMESCALE])
        # Align the online result alone. Its first key is the coordinate
        # origin once the baseline succeeds, with no pose at arrival.
        anchor = dict(r=np.eye(3).reshape(-1), t=np.zeros(3))
        online = [anchor] + [v for v in trace["views"] if v["r"]]
        pos, rot = room.path()
        indices = [trace["anchor"]] + [v["index"] for v in trace["views"] if v["r"]]
        target = [dict(r=rot[i], t=-rot[i] @ pos[i]) for i in indices]
        metrics, _, _ = alignment(online, target, 1.)
        self.assertLess(metrics["center_rmse_over_span"], .10)
        self.assertLess(metrics["rotation_p95_deg"], 3.)
        control = json.loads((self.root/"control.json").read_bytes())
        model = json.loads((out/"run.json").read_bytes())
        self.assertEqual(model["registered"], COUNT)
        local = {(p["a"], p["b"]) for p in control["pairs"]}
        extra = {(p["a"], p["b"]): p for p in model["pairs"] if (p["a"], p["b"]) not in local}
        self.assertGreater(trace["verified_edges"], 0)
        self.assertEqual(sum(p["verified_inliers"] for p in extra.values()), trace["verified_links"])
        # Check the original full detector numbers against the final
        # tracks, including a lens whose indices shift under prefix capping.
        samples = {(e["a"], l["a"], e["b"], l["b"]) for e in trace["constraints"]
                   if e["verified"] for l in e["sample"]}
        found = {a["sensor"] for point in model["points"] for a in point["obs"] for b in point["obs"]
                 if (a["i"], a["feature"], b["i"], b["feature"]) in samples}
        self.assertEqual(found, {0, 1})
        self.assertGreaterEqual(model["tracks3"], .9*control["tracks3"])
        final = room.score(out/"run.json", prefix=COUNT, clock=True, source_frames=self.frames/"source-frames.json")
        self.assertLess(final["rmse_cm"], 2.)
        self.assertLess(final["p95_rotation_deg"], .5)
        index = out/"project"/"project.json"
        before = index.read_bytes()
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual(index.read_bytes(), before)

    def test_slam_rejects_repeated_exposure_times_even_with_a_valid_checksum(self):
        frames = self.root/"repeated-time"
        shutil.copytree(self.frames, frames)
        path = frames/"source-frames.json"
        data = json.loads(path.read_bytes())
        del data["sha256"]
        first, second = list(data["clocks"])[:2]
        data["clocks"][second] = data["clocks"][first]
        payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        path.write_text(json.dumps(dict(data, sha256=hashlib.sha256(payload).hexdigest())))
        out = self.root/"invalid-clock"
        result = subprocess.run([self.binary, "slam", frames/"rig.json", frames, out, "--track-only"],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"non-increasing INSV source timestamps", result.stderr)
        self.assertFalse((out/"slam.json").exists())
        self.assertFalse((out/"run.json").exists())

    def require_x264(self):
        if b"libx264 " not in subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"]):
            self.skipTest("Synthetic tagged video needs libx264")

    @unittest.skipUnless(shutil.which("ffmpeg"), "Frame reuse needs FFmpeg")
    def test_project_walk_reuses_exact_exposures_across_live_rates(self):
        self.require_x264()
        video = self.root/"rates.insv"
        room_video.make(video, self.frames, [i//15 for i in range(360)], fps=60)
        project = self.root/"building"
        project.mkdir()
        (project/".studio-building.json").write_text(json.dumps({"format": "studio/building/1"}))
        originals = {}
        for name, rate, reused in [("a", 2, 0), ("b", 4, 12), ("c", 3, 6), ("d", 2, 12)]:
            dest = project/name
            cmd = [self.binary, "walk", video, dest, "--fixed-interval", "--live", "--step", str(60//rate),
                   "--size", "full" if name == "a" else "500", "--mask", "none", "--decoder", "cpu", "--backend", "cpu",
                   "--threads", THREADS, "--retries", "0"]
            call = subprocess.run(cmd, capture_output=True)
            self.assertEqual(call.returncode, 0, call.stderr.decode(errors="replace"))
            self.native("verify", dest/"project")
            ids = list(range(0, 360, 60//rate))
            self.assertEqual(json.loads((dest/"selected.json").read_bytes()), ids)
            prep = dest/"prepared"
            report = json.loads((prep/"preparation.json").read_bytes())
            manifest = json.loads((prep/"png-manifest.json").read_bytes())
            hits = [i for i in ids if i in originals]
            self.assertEqual(manifest.get("project_frames", []), hits)
            self.assertEqual(report["reused_frames"], reused)
            shared = fresh = 0
            for i in ids:
                for lens in (0, 1):
                    leaf = f"frame-{i:08d}-{lens}.png"
                    image = prep/"frames"/leaf
                    if i in originals:
                        self.assertTrue(image.samefile(originals[i]/leaf))
                        shared += image.stat().st_size
                    else:
                        fresh += image.stat().st_size
                originals.setdefault(i, prep/"frames")
            self.assertEqual((report["new_png_bytes"], report["shared_png_bytes"]), (fresh, shared))
        self.native("verify", project/"a/project")

        # Replace a single pathname in a private copy. The remaining sibling
        # must miss the whole pair and preserve the damaged evidence.
        isolated = self.root/"separate"
        isolated.mkdir()
        # An interrupted initial preparation supplies no authority. Only
        # the completed retry has a valid receipt for these exposures.
        (isolated/"old/prepared").mkdir(parents=True)
        retry = isolated/"old/attempt-0"
        shutil.copytree(project/"a/prepared", retry/"prepared")
        shutil.copyfile(project/"a/selected.json", retry/"selected.json")
        damaged = retry/"prepared/frames/frame-00000000-0.png"
        damaged.write_bytes(b"broken")
        cmd[3] = isolated/"repair"
        call = subprocess.run(cmd+["--reuse-project"], capture_output=True)
        self.assertEqual(call.returncode, 0, call.stderr.decode(errors="replace"))
        self.native("verify", cmd[3]/"project")
        result = json.loads((cmd[3]/"prepared/preparation.json").read_bytes())
        self.assertEqual(result["reused_frames"], 11)
        self.assertEqual(damaged.read_bytes(), b"broken")
        self.assertFalse((cmd[3]/"prepared/frames/frame-00000000-1.png").samefile(
            damaged.with_name("frame-00000000-1.png")))

    @unittest.skipUnless(shutil.which("ffmpeg"), "Video selection needs FFmpeg")
    def test_slam_selects_video_before_preparation_and_verifies_the_route(self):
        self.require_x264()
        route = list(range(COUNT))+list(range(COUNT-2, COUNT-12, -1))
        video = self.root/"curved.insv"
        dest = self.root/"keyframes"
        room_video.make(video, self.frames, route)
        flags = ["--step", "1", "--imu", "off", "--mask", "none", "--threads", THREADS,
                 "--backend", "cpu", "--decoder", "cpu", "--slam", "--keyframes", "--retries", "0"]
        subprocess.run([self.binary, "walk", video, dest, *flags], check=True, capture_output=True)
        self.native("verify", dest/"project")
        result = self.root/"selected.json"
        self.native("export", dest/"project", result)
        model = json.loads(result.read_bytes())
        trace = json.loads((dest/"keyframes.json").read_bytes())
        ids = trace["selected"]
        self.assertEqual(trace["status"], "accepted")
        preview = self.root/"preview"
        subprocess.run([self.binary, "walk", video, preview, *flags, "--preview-only"],
                       check=True, capture_output=True)
        measured = json.loads((preview/"keyframes.json").read_bytes())
        for key in ("views", "selected", "submaps", "direct_pairs"):
            self.assertEqual(measured[key], trace[key], key)
        self.assertTrue(trace["single_decode"], trace["decode_fallback"])
        self.assertGreater(trace["early_pairs"], 0)
        self.assertEqual(ids, [v["frame"] for v in trace["views"] if v["keep"]])
        self.assertEqual((ids[0], ids[-1]), (0, len(route)-1))
        self.assertEqual(set(np.diff(ids)), {1, 2})
        self.assertFalse((dest/"slam.json").exists())
        self.assertEqual(model["registered"], len(ids))
        self.assertLess(len(model["pairs"]), len(route)*5-15)
        for i, row in enumerate(trace["views"]):
            self.assertEqual(row["frame"], i)
            self.assertEqual([l["pts"] for l in row["lenses"]], [i*2000]*2)
            if not row["keep"]:
                self.assertGreaterEqual(min(row["bridge_front"], row["bridge_rear"]), 20)
                self.assertTrue(row["reliable"])
        use = trace["attempts"][0]["sections"][0]
        self.assertEqual(use, model["slam_route"])
        self.assertEqual(use["frames"], ids)
        self.assertGreater(len(use["seeded"]), 0)
        self.assertEqual(trace["guidance"], "verified rotations")
        self.assertTrue(use["direct"] and set(use["direct"]) <= set(use["seeded"]))
        for code in use["seeded"]:
            a, b = divmod(code, 256)
            left, right = (trace["views"][ids[j]] for j in (a, b))
            if code in use["direct"]:
                self.assertEqual(left["frame"], right["direct"]["from"])
                self.assertGreaterEqual(right["direct"]["confirmed"], 12)
            else:
                self.assertTrue(left["reliable"] and right["reliable"])
                self.assertEqual(left["span"], right["span"])
        accepted = {p["a"]*256+p["b"] for p in model["pairs"] if p["verified_inliers"]}
        self.assertTrue(set(use["seeded"]).issubset(accepted))
        # The independent room path is used only after the native solve.
        centers, rotations = room.path()
        target = [dict(r=rotations[i], t=-rotations[i] @ centers[i]) for i in (route[j] for j in ids)]
        metrics, _, _ = alignment(model["views"], target, 1.)
        self.assertLess(metrics["center_rmse_over_span"], .02)
        self.assertLess(metrics["rotation_p95_deg"], .5)
        control = self.root/"ordinary"
        subprocess.run([self.binary, "x5", "prepare", video, control, "--indices", dest/"selected.json",
                        "--imu", "off", "--decoder", "cpu"], check=True, capture_output=True)
        for leaf in ("source-frames.json", "png-manifest.json"):
            self.assertEqual((control/leaf).read_bytes(), (dest/"prepared"/leaf).read_bytes())
        images = dest/"prepared/frames"
        self.assertEqual(len(list(images.glob("*.png"))), len(ids)*2)
        for png in images.glob("*.png"):
            self.assertEqual(png.read_bytes(), (control/"frames"/png.name).read_bytes())
        self.assertFalse(list(dest.rglob("*.rgb")) or list(dest.rglob("*.gray")))

        still = self.root/"stationary.insv"
        room_video.make(still, self.frames, [0]*9, tagged=False)
        bad = self.root/"stationary"
        outcome = subprocess.run([self.binary, "walk", still, bad, *flags], capture_output=True)
        self.assertNotEqual(outcome.returncode, 0)
        rejected = json.loads((bad/"keyframes.json").read_bytes())
        self.assertFalse(rejected["single_decode"])
        self.assertTrue(rejected["decode_fallback"])
        self.assertTrue(rejected["fallback"])
        self.assertEqual((rejected["poses"], rejected["direct_pairs"]), (0, 0))
        self.assertEqual(rejected["selected"], list(range(9)))
        self.assertEqual(rejected["attempts"], [dict(status="rejected", frames=list(range(9)),
                                                       sections=[], unguided_sections=0)])
        self.assertEqual(len(json.loads((bad/"project/project.json").read_bytes())["history"]), 1)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Video selection needs FFmpeg")
    def test_slam_preview_keeps_a_new_room_separate_and_recovers_the_original(self):
        self.require_x264()
        # Different wall textures, then a return. No shared points in either blackout.
        other = self.root/"other-room"
        room.generate(other, "oblique", prefix=16, clock=True)
        frames = self.root/"two-rooms"
        frames.mkdir()
        for i in range(16):
            names = room.frame("loop", i, clock=True)["images"]
            for k, src in enumerate((self.frames, other)):
                target = room.frame("loop", i+16*k, clock=True)["images"]
                for name, dest in zip(names, target):
                    shutil.copyfile(src/name, frames/dest)
        for name in room.frame("loop", 32, clock=True)["images"]:
            room.Image.new("L", (room.SIDE, room.SIDE), 0).save(frames/name)
        route = list(range(16))+[32]*8+list(range(16, 32))+[32]*8+list(range(12))
        video = self.root/"disconnected.insv"
        room_video.make(video, frames, route)
        dest = self.root/"local-maps"
        cmd = [self.binary, "walk", video, dest, "--step", "1", "--imu", "off", "--mask", "none",
               "--threads", PAIR_THREADS, "--backend", "cpu", "--decoder", "cpu", "--preview-only"]
        for flags in ([], ["--slam"], ["--slam", "--keyframes", "--reuse", str(self.frames)]):
            self.assertNotEqual(subprocess.run(cmd+flags, capture_output=True).returncode, 0)
            self.assertFalse(dest.exists())
        subprocess.run(cmd+["--slam", "--keyframes"], check=True, capture_output=True)
        self.assertEqual({f.name for f in dest.iterdir()}, {"selected.json", "measurements.json", "keyframes.json"})
        m = json.loads((dest/"measurements.json").read_bytes())
        t = json.loads((dest/"keyframes.json").read_bytes())
        self.assertEqual((m["status"], t["status"]), ("preview only", "preview only"))
        self.assertEqual((m["measured"], m["masks"], m["attempts"], m["preparation"]), (0, 0, [], None))
        self.assertEqual(t["guidance"], "not solved")
        self.assertEqual(t["tracking"], "independent submaps")
        self.assertFalse(t["continuous"])
        self.assertGreaterEqual(t["spans"], 3)
        self.assertGreaterEqual(t["recoveries"], 1)
        self.assertEqual([s["anchor"] for s in t["submaps"]], [0, 24])
        views = t["views"]
        self.assertEqual(len(views), len(route))
        for i, v in enumerate(views):
            self.assertEqual(v["frame"], i)
            self.assertEqual([l["pts"] for l in v["lenses"]], [i*2000]*2)
            if route[i] == 32:
                self.assertEqual((v["submap"], v["span"], v["r"], v["t"], v["direct"]), (None, None, [], [], None))
            if i and v["span"] != views[i-1]["span"]:
                self.assertTrue(v["keep"] and views[i-1]["keep"])
                self.assertIsNone(v["direct"])
            if v["direct"]:
                self.assertEqual(v["direct"]["from"], i-1)
                self.assertEqual(views[i-1]["span"], v["span"])
        self.assertGreaterEqual(sum(v["state"] == "tracked" and v["submap"] == 24 for v in views[24:40]), 10)
        self.assertGreaterEqual(sum(bool(v["direct"]) for v in views[24:40]), 8)
        self.assertEqual((views[48]["state"], views[48]["submap"]), ("recovered", 0))
        self.assertNotEqual(views[48]["span"], views[15]["span"])
        self.assertLess(views[48]["reference"], 16)

        # Both clocks advance normally, but a mapping exposure comes from
        # a completely different room. No gyro or mask can identify it.
        def substitute(count):
            swapped = self.root/f"swapped-{count}.insv"
            altered = list(range(16))+list(range(15, 7, -1))
            altered[12:12+count] = range(20, 20+count)
            room_video.make(swapped, frames, altered)
            probe = self.root/f"substitution-{count}"
            subprocess.run([self.binary, "walk", swapped, probe, "--slam", "--keyframes", "--preview-only",
                            "--step", "5", "--track-step", "4", "--imu", "off", "--mask", "none",
                            "--threads", PAIR_THREADS, "--backend", "cpu", "--decoder", "cpu"], check=True, capture_output=True)
            return json.loads((probe/"keyframes.json").read_bytes())

        timeline = substitute(1)
        self.assertFalse(timeline["continuous"])
        self.assertTrue(timeline["views"][11]["r"])
        self.assertEqual(timeline["views"][12]["state"], "lost")
        self.assertFalse(timeline["views"][12]["r"])
        self.assertIsNone(timeline["views"][12]["span"])
        self.assertIsNone(timeline["views"][12]["direct"])
        self.assertEqual(timeline["views"][13]["state"], "recovered")
        self.assertEqual(timeline["post_bootstrap_missing"], 1)
        self.assertEqual(timeline["views"][11]["submap"], timeline["views"][13]["submap"])
        self.assertNotEqual(timeline["views"][11]["span"], timeline["views"][13]["span"])

        # A moving foreign clip can support its own map. None of its
        # exposures may enter the original one, even between mapping ticks.
        clip = substitute(5)
        rows = clip["views"]
        self.assertFalse(clip["continuous"])
        self.assertTrue(all(v["submap"] != rows[11]["submap"] for v in rows[12:17]))
        self.assertTrue(any(v["r"] for v in rows[12:17]))
        self.assertEqual(rows[17]["state"], "recovered")
        self.assertEqual(rows[17]["submap"], rows[11]["submap"])
        self.assertNotEqual(rows[17]["span"], rows[11]["span"])
        self.assertIsNone(rows[17]["direct"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "Video tracking needs FFmpeg")
    def test_slam_temporal_poses_use_intermediate_images_and_exact_segment_clocks(self):
        self.require_x264()
        video = self.root/"temporal.insv"
        route = list(range(COUNT))+list(range(COUNT-2, COUNT-12, -1))
        room_video.make(video, self.frames, route)
        spool = self.root/"timeline"
        spool.mkdir()
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-copyts", "-f", "mov", "-i", video,
               "-filter_complex", ";".join(f"[0:v:{i}]scale=384:384:flags=bilinear,format=gray[p{i}]" for i in range(2))]
        for i in range(2):
            cmd += ["-map", f"[p{i}]", "-fps_mode", "passthrough", "-threads:v", "1",
                    "-stats_enc_pre", spool/f"{i}.txt", "-stats_enc_pre_fmt", "{ni} {ptsi} {tbi}",
                    "-c:v", "rawvideo", "-f", "rawvideo", spool/f"{i}.gray"]
        subprocess.run(cmd, check=True)

        def run(name, *args, refused=False, step=5, track_step=4, solve=False, imu="off"):
            dest = self.root/name
            flags = ["--slam", "--keyframes", "--preview-only", "--step", str(step), "--track-step", str(track_step),
                     "--imu", imu, "--mask", "none", "--threads", PAIR_THREADS, "--decoder", "cpu", "--backend", "cpu"]
            if solve:
                flags.remove("--preview-only")
                flags += ["--retries", "0"]
            result = subprocess.run([self.binary, "walk", video, dest, *flags, *args], capture_output=True)
            if refused:
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((dest/"keyframes.json").exists())
                return
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads((dest/"keyframes.json").read_bytes())

        t = run("timeline-whole")
        run("timeline-disabled-gyro", "--adaptive-track", refused=True)
        run("timeline-short-interval", "--adaptive-track", track_step=2, imu="auto", refused=True)
        # A recording without motion samples can still use the ordinary tracking schedule.
        checked = run("timeline-adaptive", "--adaptive-track", imu="auto")
        self.assertTrue(checked["adaptive_track"])
        self.assertFalse(checked["gyro_prediction"])
        self.assertEqual(checked["flow_checks"], [])
        self.assertEqual(checked["views"], t["views"])
        self.assertEqual(checked["selected"], t["selected"])
        posed = [v for v in t["views"] if v["r"]]
        self.assertEqual(t["selected"], list(range(0, len(route), 5)))
        self.assertEqual(t["mapping_views"], 9)
        dense = run("timeline-full-grid", step=1)
        self.assertEqual([(v["r"], v["t"]) for v in dense["views"]], [(v["r"], v["t"]) for v in t["views"]])
        self.assertLess(len(dense["selected"]), len(route))
        for v in dense["views"]:
            if not v["keep"]:
                self.assertGreaterEqual(min(v["bridge_front"], v["bridge_rear"]), 20)
                self.assertGreaterEqual(v["bridge_front"]+v["bridge_rear"], 90)
        solved = run("timeline-solve", step=1, solve=True)
        self.assertEqual(solved["views"], dense["views"])
        self.assertEqual(solved["selected"], dense["selected"])
        self.assertEqual(solved["guidance"], "verified rotations")
        self.assertEqual(solved["attempts"][-1]["frames"], dense["selected"])
        self.native("verify", self.root/"timeline-solve"/"project")
        self.assertEqual(t["poses"], t["longest_span"])
        self.assertEqual(t["poses"], len(posed))
        self.assertEqual(t["spans"], 1)
        self.assertTrue(t["continuous"])
        self.assertEqual(t["version"], 2)
        self.assertEqual(t["losses"], 0)
        self.assertGreaterEqual(t["flow_poses"], 18)
        self.assertEqual(len(t["submaps"]), 1)
        self.assertIsNone(t["calibration_units_per_unit"])
        for i, v in enumerate(t["views"]):
            self.assertEqual((v["frame"], v["candidate"], v["mapping"]), (i, i % 5 == 0, i % 4 == 0))
            if not v["mapping"] and v["r"]:
                self.assertGreaterEqual(v["confirmed"], 8)
                self.assertGreaterEqual(v["confirmed"]*2, v["held"])
                self.assertGreaterEqual(v["inliers"], 24)
        centers, rotations = room.path()
        target = [dict(r=rotations[i], t=-rotations[i] @ centers[i]) for i in (route[v["frame"]] for v in posed)]
        metrics, _, _ = alignment(posed, target, 1.)
        self.assertLess(metrics["center_rmse_over_span"], .02)
        self.assertLess(metrics["rotation_p95_deg"], 1.)
        args = ["--start", "4", "--limit", "22"]
        part = run("timeline-part", *args)
        replay = run("timeline-replay", *args, "--spool", spool)
        self.assertEqual(part["views"], replay["views"])
        self.assertEqual([v["frame"] for v in part["views"]], list(range(4, 26)))
        one = run("timeline-every", step=1, track_step=1)
        again = run("timeline-every-replay", "--spool", spool, step=1, track_step=1)
        self.assertEqual(one["views"], again["views"])
        self.assertEqual(one["selected"], again["selected"])
        # Removing an intermediate exposure cannot be hidden by interpolation.
        for i in range(2):
            with (spool/f"{i}.gray").open("r+b") as handle:
                handle.seek(13*384*384)
                handle.write(bytes(384*384))
        gap = run("timeline-gap", "--spool", spool)
        self.assertFalse(gap["continuous"])
        self.assertGreaterEqual(gap["losses"], 1)
        self.assertEqual(gap["views"][13]["state"], "lost")
        self.assertEqual(gap["views"][13]["r"], [])
        self.assertIsNone(gap["views"][13]["span"])
        self.assertNotEqual(gap["views"][12]["span"], gap["views"][16]["span"])
        self.assertEqual(gap["post_bootstrap_missing"], 1)
        self.assertTrue(gap["views"][14]["mapping"])
        self.assertEqual(gap["views"][14]["state"], "recovered")
        self.assertNotEqual(gap["views"][12]["span"], gap["views"][14]["span"])
        for i in range(2):
            with (spool/f"{i}.gray").open("r+b") as handle:
                handle.seek(14*384*384)
                handle.write(bytes(4*384*384))
        blackout = run("timeline-blackout", "--spool", spool)
        self.assertEqual(blackout["post_bootstrap_missing"], 5)
        self.assertTrue(all(v["mapping"] and not v["r"] for v in blackout["views"][13:18]))
        self.assertEqual(blackout["views"][18]["state"], "recovered")
        clock = spool/"1.txt"
        clock.write_text(clock.read_text().replace("13 26000 ", "13 26001 "))
        run("timeline-mismatch", "--spool", spool, refused=True)

    def test_slam_relocalizes_without_filling_missing_exposures(self):
        frames = self.root/"gap"
        shutil.copytree(self.frames, frames)
        spec = json.loads((frames/"rig.json").read_bytes())
        black = room.Image.new("L", (room.SIDE, room.SIDE), 0)
        for frame in spec["frames"][6:11]:
            for name in frame["masks"]:
                black.save(frames/"masks"/name)
        previous = None
        for mode in ("tracking", "solve"):
            out = self.root/mode
            cmd = [self.binary, "slam", frames/"rig.json", frames, out, "--threads", THREADS]
            if mode == "tracking":
                cmd.append("--track-only")
            result = subprocess.run(cmd, capture_output=True)
            self.assertEqual(result.returncode, 0 if mode == "tracking" else 2, result.stderr)
            trace = json.loads((out/"slam.json").read_bytes())
            self.assertEqual(trace["status"], "tracking only" if mode == "tracking" else "reconstruction rejected")
            self.assertFalse((out/"run.json").exists())
            self.assertEqual(len(json.loads((out/"project/project.json").read_bytes())["history"]), 1)
            for lost in trace["views"][6:11]:
                self.assertEqual((lost["state"], lost["r"], lost["t"]), ("lost", [], []))
            recovery = trace["views"][11]
            self.assertEqual(recovery["state"], "recovered")
            self.assertLess(recovery["reference"], 6)
            self.assertGreaterEqual(recovery["inliers"], 24)
            if previous:
                self.assertEqual(previous, trace["views"])
            previous = trace["views"]

    def test_changed_objects_exports_and_open_projects_are_rejected(self):
        copy = self.root/"copy"
        shutil.copytree(self.project, copy)
        with Project(copy) as w:
            block = copy/"objects"/w.archive(w.latest).chunks[0]["measurements"]
            # The native CLI needs an exclusive lock. A reader must keep it out.
            busy = subprocess.run([self.binary, "spatial", "verify", copy], capture_output=True)
            self.assertNotEqual(busy.returncode, 0)
        block.chmod(0o600)
        data = bytearray(block.read_bytes())
        data[len(data)//2] ^= 1
        block.write_bytes(data)
        with Project(copy) as w, self.assertRaisesRegex(ValueError, "Damaged project object"):
            list(w.archive(w.latest).points())
        report = json.loads((self.root/"run.json").read_bytes())
        report["points"][5]["obs"][0]["x"] += 1e-9
        changed = self.root/"changed.json"
        changed.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "Changed exported track 5"):
            verify_export(self.project, changed)
        changed.write_text(json.dumps(report)[:-1])
        with self.assertRaises(ValueError):
            list(Report(changed).points())

    def test_walk_scorers_recover_the_exported_reference(self):
        models = dict(blood=compare_walks.blood_poses(self.project))
        self.assertEqual(compare_walks.shared_inputs(self.project, self.project),
                         dict(shared=len(models["blood"]), only_project=0, only_baseline=0))
        reference = compare_walks.spirula_poses(self.model)
        result = compare_walks.agreement(models, reference, 1)["models"]["blood"]
        self.assertLess(result["center_rms_percent"]+result["rotation_p95_degrees"], 1e-6)
        pixels = walk_pixels.compare(self.project, self.model, self.model, set(reference))
        near = pixels["under_10s"]
        self.assertGreater(near["lens_pairs"], 0)
        self.assertLess(near["blood"]["median_deg"], .1)
        # The refitted lens may differ slightly from Mei, but not the poses.
        self.assertAlmostEqual(near["blood"]["median_deg"], near["spirula"]["median_deg"], places=2)

    def test_match_report_counts_the_same_landmarks_in_both_formats(self):
        frames, tracks, fps, *_ = match_compare.blood(self.project)
        other, cloud = match_compare.spirula(self.model)
        self.assertEqual((frames.tolist(), (tracks != cloud).nnz), (other.tolist(), 0))
        self.assertAlmostEqual(float(fps), 60000/1001)
        summary, html = match_compare.report((frames, tracks, None), (other, cloud, None), fps)
        assignment = re.search(r"\bconst\s+D\s*=\s*", html)
        self.assertIsNotNone(assignment)
        data, _ = json.JSONDecoder().raw_decode(html, assignment.end())
        self.assertEqual(data["common"], frames.tolist())
        # Count shared landmarks directly in this small room, independently of the sparse projection.
        visible = tracks.toarray().astype(bool)
        expected = []
        for i, j in combinations(range(len(frames)), 2):
            count = np.count_nonzero(visible[:, i] & visible[:, j])
            if count:
                expected.append((frames[i], frames[j], count))
        self.assertTrue(expected)
        self.assertEqual(len(data["models"]), 2)
        for model in data["models"]:
            self.assertEqual(model["frames"], frames.tolist())
            payload = base64.b64decode(model["cloud"], validate=True)
            self.assertEqual(sorted(struct.iter_unpack("<III", payload)), expected)
        self.assertEqual(summary["blood"]["cloud"], summary["spirula"]["cloud"])

    def test_support_density_and_ownership_on_an_unchanged_project(self):
        quality = walk_quality.blood(self.project)
        self.assertEqual((quality["registered"], quality["masked"]), (COUNT, 0))
        with Project(self.project) as w:
            common = walk_density.selection(w, w.revision(w.latest))
        density = walk_density.density(self.project, common)
        self.assertEqual(density["original_tracks3plus"], quality["tracks3"])
        same = revisit_score.compare(self.project, self.project)["measurements"]
        self.assertEqual((same["added"], same["missing"], same["moved"]), (0, 0, 0))
        self.assertEqual(same["original"], quality["obs"])

    def test_single_lens_edit_reuses_exactly_the_unaffected_cache(self):
        base, out = self.root/"baseline", self.root/"replay"
        base.mkdir()
        shutil.copytree(self.frames, base/"frames")
        for name in ("rig.json", "source-frames.json"):
            shutil.copy(self.frames/name, base/name)
        subprocess.run([self.binary, "rig", base/"rig.json", base/"frames", base/"result", "--backend", "cpu",
                        "--window", "5"], check=True, capture_output=True, env=dict(os.environ, BLOOD_THREADS=THREADS))
        with redirect_stdout(io.StringIO()):
            project_replay.replay(base, None, out, self.binary, threads=int(THREADS))
        metrics = json.loads((out/"measurements.json").read_bytes())["metrics"]
        self.assertEqual(metrics["reused"]["features"], 2*COUNT-1)
        self.assertEqual(metrics["edited"]["points"], metrics["fresh"]["points"])


if __name__ == "__main__":
    unittest.main()
