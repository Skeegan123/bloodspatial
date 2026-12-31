"""Exercise real manifest publication and selection without a solver or camera."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from spatial_session import SpatialSession
from workspace import Workspace, ids, mask_png


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.images = base / "frames"
        self.images.mkdir()
        self.project = base / "project"
        self.rig = base / "rig.json"
        self.black = bytes(32*32)
        self.white = b"\xff" * len(self.black)
        self.frames = [dict(name=str(i), images=[f"{i}-{s}.png" for s in (0, 1)]) for i in range(3)]
        for frame in self.frames:
            for name in frame["images"]:
                (self.images / name).write_bytes(mask_png((32, 32), self.white))
        self.prepare(self.frames[::2])
        with Workspace(self.project, create=True, budget=1) as w:
            w.import_rig(self.rig, self.images)
            w.edit(0, 2, {1: self.black})

    def prepare(self, frames):
        self.rig.write_text(json.dumps(dict(width=32, height=32, frames=frames,
                                            sensors=[dict(model="mei")]*2)))

    def test_verify_and_read_poses_without_optional_report_fields(self):
        folder = self.rig.parent
        project = folder / "legacy"
        views = [dict(self.frames[0], registered=True, r=[1,0,0,0,1,0,0,0,1], t=[-1,0,0]),
                 dict(self.frames[2], registered=False)]
        report = dict(schema=2, model="rig", layout="separate", width=64, height=32,
                      sensors=[dict(model="mei")]*2, views=views)
        with Workspace(project, create=True) as w:
            (folder / "run.json").write_text(json.dumps(dict(report, registered=2, points=[])))
            with self.assertRaisesRegex(ValueError, "registered count"):
                w.import_rig(self.rig, self.images, run=folder)
            (folder / "run.json").write_text(json.dumps(dict(report, points=[])))
            w.import_rig(self.rig, self.images, run=folder)
            self.assertEqual(w.verify(0)["registered"], 1)
        cli = Path(__file__).resolve().parents[1] / "cli" / "spatial.py"
        result = json.loads(subprocess.check_output([sys.executable, "-B", cli, "poses", project]))
        self.assertEqual((result["registered"], result["pairs"]), (1, []))
        self.assertEqual(result["views"][0]["t"], views[0]["t"])
        self.assertIsNone(result["views"][1]["r"])
        self.assertIsNone(result["views"][1]["t"])

    def test_inserting_same_frames_in_two_branches_keeps_their_masks_separate(self):
        self.prepare(self.frames)
        with Workspace(self.project) as w:
            before = ids(w.capture(w.revision(1)))
            masked = w.import_rig(self.rig, self.images, parent=1)
            plain = w.import_rig(self.rig, self.images, parent=0)
            self.assertEqual(masked["capture"], plain["capture"])
            self.assertEqual(ids(w.capture(masked))[::2], before)
            self.assertEqual(w.mask(masked, 2, 1), self.black)
            self.assertEqual(w.mask(plain, 2, 1), self.white)
        for i, edits in [(2, True), (3, False)]:
            args = SimpleNamespace(spec=self.project, binary=self.project/"missing", revision=i,
                                   backend="cpu", name=None, window=5)
            studio = SpatialSession(args)
            try:
                self.assertEqual(studio.base, i)
                self.assertEqual("masks" in studio.source(0)[0]["frames"][2], edits)
            finally:
                studio.close()

    def test_interrupted_commit_and_cache_eviction_preserve_history(self):
        replace = os.replace
        with Workspace(self.project) as w:
            def interrupt(src, dst):
                if dst == w.index:
                    raise OSError("simulated interruption")
                replace(src, dst)
            with patch("workspace.os.replace", interrupt), self.assertRaises(OSError):
                w.edit(1, 2, {0: self.black})
        with Workspace(self.project) as w:
            self.assertEqual(w.latest, 1)
            self.assertEqual(w.mask(w.revision(1), 1, 0), self.white)
            w.cache.mkdir()
            for digit in ("a", "b"):
                (w.cache / (digit*64 + ".bin")).write_bytes(bytes(700000))
            self.assertEqual(w.trim(), 700000)
            self.assertEqual(w.trim(clear=True), 0)
            w.verify(0)
            w.verify(1)
            self.assertEqual(w.mask(w.revision(1), 1, 1), self.black)

    def test_adaptive_eviction_keeps_old_links_within_a_bounded_share(self):
        with Workspace(self.project) as w:
            w.cache.mkdir()
            # Four link lists, an ambiguous feature-sized entry, and a recent detector.
            sizes = [40000]*4 + [48+144*277, 48+144*6400]
            paths = [w.cache / (str(i)*64 + ".bin") for i in range(len(sizes))]
            for adaptive, expected in ((None, {2, 3, 4, 5}), (object(), {1, 2, 3, 5})):
                for i, path in enumerate(paths):
                    path.write_bytes(bytes(sizes[i]))
                    os.utime(path, (100+i, 100+i))
                with w._trim_schedule(adaptive) as account:
                    account(self.rig)
                self.assertEqual({i for i, path in enumerate(paths) if path.exists()}, expected)
                self.assertLessEqual(sum(path.stat().st_size for path in w.cache.iterdir()), 1 << 20)

    def test_do_not_extend_damaged_constraints_or_rebind_images(self):
        with Workspace(self.project) as w:
            self.prepare(self.frames)
            (self.images / "2-0.png").write_bytes(mask_png((32, 32), self.black))
            with self.assertRaisesRegex(ValueError, "pixels"):
                w.import_rig(self.rig, self.images, parent=1)
            with self.assertRaisesRegex(ValueError, "Source image changed"):
                w.verify(1)
            name = w.spec(w.revision(1))["frames"][1]["masks"][1]
            (w.masks / name).write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "Changed project object"):
                w.edit(1, 1, {0: self.black})
            self.assertEqual(w.latest, 1)
            w.verify(0, images=False)


if __name__ == "__main__":
    unittest.main()
