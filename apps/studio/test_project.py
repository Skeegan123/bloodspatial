"""Legacy Studio brush publication on disposable local files."""
from contextlib import closing
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from project import Project, link_media, png


class BrushTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.images = root / "images"
        self.images.mkdir()
        frames = [dict(name=name, images=[name+".png"]) for name in ("a", "b")]
        for frame in frames:
            (self.images / frame["images"][0]).write_bytes(png(32, 32, [bytes(32)]*32))
        rig = root / "rig.json"
        rig.write_text(json.dumps(dict(width=32, height=32, sensors=[dict(model="mei")], frames=frames)))
        self.args = SimpleNamespace(binary=Path(sys.executable).resolve(), spec=rig, images=self.images,
                                    project=root / "project", run=None, left=None, right=None, cache=None)
        devices = patch("project.available_devices", return_value=None)
        devices.start()
        self.addCleanup(devices.stop)

    def inherited_masks(self, names):
        spec = json.loads(self.args.spec.read_bytes())
        frames = spec["frames"] = spec["frames"][:1]
        folder = self.images / "masks"
        folder.mkdir()
        for i, name in enumerate(names):
            image = f"image-{i}.png"
            (self.images / image).write_bytes((self.images / "a.png").read_bytes())
            frames.append(dict(name=str(i), images=[image], masks=[name]))
        self.args.spec.write_text(json.dumps(spec))
        return folder

    def test_preserve_distinct_and_repeated_masks_on_case_insensitive_destination(self):
        folder = self.inherited_masks(["Left.png", "left.png", "Left.png"])
        values = [png(32, 32, [bytes([v])*32]*32) for v in (42, 99)]
        files = {"Left.png": "first.png", "left.png": "second.png"}
        for name, data in zip(files.values(), values, strict=True):
            (folder / name).write_bytes(data)

        # Model two independent input files and a case-folding output volume
        # even when the test runs entirely on one filesystem.
        join = Path.__truediv__
        def resolve(path, name):
            if path == folder:
                name = files.get(name, name)
            elif path.name == "masks":
                name = name.lower()
            return join(path, name)

        with patch.object(Path, "__truediv__", resolve), closing(Project(self.args)) as p:
            saved = p.paint(0, 1, bytes(1024))
            inherited = [p.media(saved, i, 0, "masks") for i in (1, 2, 3)]
            self.assertEqual([f.read_bytes() for f in inherited], [values[0], values[1], values[0]])
            self.assertEqual(inherited[0], inherited[2])

    def test_generated_brush_name_does_not_replace_an_inherited_mask(self):
        name = "brush-1-1-0.png"
        folder = self.inherited_masks([name])
        previous = png(32, 32, [b"\xff"*32]*32)
        (folder / name).write_bytes(previous)
        with closing(Project(self.args)) as p:
            saved = p.paint(0, 1, bytes(1024))
        with closing(Project(self.args)) as p:
            self.assertEqual(p.media(saved, 0, 0, "masks").read_bytes(), png(32, 32, [bytes(32)]*32))
            self.assertEqual(p.media(saved, 1, 0, "masks").read_bytes(), previous)
        self.assertEqual((folder / name).read_bytes(), previous)

    def test_reject_image_replaced_during_brush_and_before_retry(self):
        def replace_next(source, target):
            link_media(source, target)
            if source.name == "a.png":
                fresh = self.images / "new.png"
                fresh.write_bytes(png(32, 32, [b"\xff"*32]*32))
                fresh.replace(self.images / "b.png")

        with closing(Project(self.args)) as p:
            with patch("project.link_media", replace_next), self.assertRaisesRegex(ValueError, "Source changed"):
                p.paint(0, 1, bytes(1024))
            with patch("project.link_media", side_effect=AssertionError), self.assertRaisesRegex(ValueError, "Source changed"):
                p.paint(0, 1, bytes(1024))
            self.assertFalse(any(job.get("revision") for job in p.jobs))

    def test_recheck_cached_mask_source_even_when_original_images_are_unchanged(self):
        with closing(Project(self.args)) as p:
            first = p.paint(0, 1, bytes(1024))
            mask = p.media(first, 0, 0, "masks")
            mask.write_bytes(png(32, 32, [b"\xff"*32]*32))
            with self.assertRaisesRegex(ValueError, "Source changed"):
                p.paint(first, 2, bytes(1024))

    def test_failed_reservation_is_retryable_and_orphan_contents_survive_reopen(self):
        with closing(Project(self.args)) as p:
            with patch("project.os.replace", side_effect=OSError("interrupted")), self.assertRaises(OSError):
                p.paint(0, 1, bytes(1024))
            self.assertFalse(p.state()["jobs"])
            first = p.paint(0, 1, bytes(1024))
        orphan = self.args.project / "job-0002"
        orphan.mkdir()
        (orphan / "keep").write_bytes(b"previous work")
        with closing(Project(self.args)) as p:
            second = p.paint(first, 2, bytes(1024))
        with closing(Project(self.args)) as p:
            self.assertTrue(p.media(second, 0, 0, "masks").is_file())
            self.assertTrue(p.media(second, 1, 0, "masks").is_file())
        self.assertEqual([f.read_bytes() for f in self.args.project.rglob("keep")], [b"previous work"])

    def test_failed_final_save_does_not_publish_the_rejected_revision(self):
        replace = os.replace
        with closing(Project(self.args)) as p:
            def interrupt(src, dst):
                if p.jobs[-1]["status"] == "done":
                    raise OSError("interrupted")
                replace(src, dst)
            with patch("project.os.replace", interrupt), self.assertRaises(OSError):
                p.paint(0, 1, bytes(1024))
            self.assertFalse(p.jobs[-1].get("revision"))
        with closing(Project(self.args)) as p:
            with self.assertRaisesRegex(ValueError, "No such mask revision"):
                p.source(1)
            p.paint(0, 2, bytes(1024))
