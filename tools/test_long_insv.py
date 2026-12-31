"""Check sparse to dense selection against a fresh decode, including reordered packets."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import long_insv
from insv_seek import extract_extra
from source_frames import records
from walk_infill import suggest


class InfillTest(unittest.TestCase):
    def test_target_the_first_attempt_then_expand_only_at_failed_boundaries(self):
        indices = list(range(0, 115, 19))
        samples = [[dict(frame=i, source="video")] for i in indices]
        pairs = [dict(a=i, b=i+1, candidates=700, first_candidates=70 if i in (2, 5) else 700)
                 for i in range(6)]
        pairs.extend(dict(a=i, b=i+2, candidates=200) for i in range(5))
        rejection = dict(status="rejected", source="video", count=7, source_frames=indices,
                         sections=[dict(start=0, count=7, accepted=False)], pairs=pairs)
        initial = suggest(samples, rejection, 7, targeted=True)
        self.assertEqual(initial, [0, 19, 38, 44, 51, 57, 76, 95, 101, 108, 114])
        failed = dict(status="rejected", source="video", count=len(initial), source_frames=initial,
                      sections=[dict(start=0, count=len(initial), accepted=False, missing=[4])])
        expanded = suggest(samples, rejection, 7, targeted=True, after=[failed])
        self.assertEqual(expanded, sorted(initial + [41, 48, 54, 63, 70]))
        with self.assertRaises(ValueError):
            suggest(samples, rejection, 7, targeted=True, after=[failed, failed])
        # A registered window can still lose support at fusion. Revisit
        # the full neighborhood and keep every earlier measured timestamp.
        fused = dict(failed, sections=[dict(accepted=True)], failed_fusion=True,
                     weak_cuts=[dict(cut=6, crossing3=30)])
        reinforced = suggest(samples, rejection, 7, targeted=True, after=[fused])
        self.assertEqual(reinforced, suggest(samples, rejection, 7))

    def test_keep_good_intervals_and_refuse_a_different_recording(self):
        indices = [0, 10, 21, 24, 28]
        samples = [[dict(frame=i, source="first")] for i in indices]
        evidence = dict(status="rejected", count=5, source="first", source_frames=indices,
                        sections=[dict(start=0, count=2, accepted=True),
                                  dict(start=1, count=4, accepted=False)],
                        pairs=[dict(a=1, b=2, candidates=2100), dict(a=1, b=3, candidates=900)])
        # No crossing evidence for the two final steps. Keep every real frame
        # there, with neither duplicates nor additions on the strong intervals.
        self.assertEqual(suggest(samples, evidence, 5), [0, 10, *range(21, 29)])
        with self.assertRaises(ValueError):
            suggest(samples, dict(evidence, source="other"), 5)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg 6+")
class LongSelectionTest(unittest.TestCase):
    def test_insert_nonuniform_frames_and_reuse_subset_again(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "combined.insv"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=d=1:s=128x64:r=15", "-c:v", "mpeg4", "-bf", "2", "-threads", "1",
                            "-video_track_timescale", "90000", "-output_ts_offset", "3", "-f", "mp4",
                            str(source)], check=True)

            def run(name, selection, reuse=None):
                out = root / name
                options = ["--every", str(selection)]
                if isinstance(selection, list):
                    path = root / (name + ".json")
                    path.write_text(json.dumps(selection))
                    options = ["--indices", str(path)]
                if reuse:
                    options += ["--reuse", str(reuse)]
                with patch("long_insv.calibration", return_value=[{}, {}]), redirect_stdout(StringIO()):
                    long_insv.main([str(source), str(out), "--size", "256", *options])
                return out

            original = run("base", 5)
            selected = [0, 2, 3, 5, 10, 11, 13]
            filled = run("filled", selected, original)
            subset = run("subset", [2, 3, 10], filled)
            write = long_insv.write_sidecar

            def interrupt(path, rig, video, clocks):
                write(path, rig, video, clocks)
                (path.parent / "frames" / rig["frames"][0]["images"][0]).unlink()

            with patch("long_insv.write_sidecar", interrupt), redirect_stderr(StringIO()) as err:
                with self.assertRaises(SystemExit):
                    run("interrupted", [2, 3, 10], filled)
            self.assertIn("Missing prepared PNG", err.getvalue())
            self.assertFalse((root / "interrupted").exists())
            all_frames = run("rest", 1, filled)
            fresh = run("fresh", 1)
            spec = json.loads((filled / "rig.json").read_bytes())
            samples = records(spec, source, sidecar=filled / "source-frames.json")
            self.assertEqual([pair[0]["frame"] for pair in samples], selected)
            self.assertEqual((fresh / "source-frames.json").read_bytes(),
                             (all_frames / "source-frames.json").read_bytes())
            for path in (fresh / "frames").glob("*.png"):
                name = path.relative_to(fresh)
                self.assertEqual(path.read_bytes(), (all_frames / name).read_bytes())
                for prep in (original, filled, subset):
                    if (prep / name).exists():
                        self.assertTrue((prep / name).samefile(all_frames / name))
            for bad in ([2, 2], [1, 0], [False, 2], [0, 15]):
                with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                    run("bad", bad, original)
                self.assertFalse((root / "bad").exists())

    def test_share_previous_frames_and_masks_when_densifying(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "selection.insv"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=d=1:s=64x64:r=15", "-map", "0:v", "-map", "0:v", "-c:v",
                            "mpeg4", "-bf", "2", "-threads", "1", "-video_track_timescale", "90000",
                            "-output_ts_offset", "3", "-f", "mp4", str(source)], check=True)
            mask = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
                                            "-i", "color=white:s=256x256,format=gray", "-frames:v", "1",
                                            "-threads:v", "1", "-c:v", "png", "-f", "image2pipe", "-"])
            masked = []

            def mask_people(images, frames, side, mode, padding, sensors):
                masked.append(len(frames))
                (images / "masks").mkdir()
                for frame in frames:
                    frame["masks"] = frame["images"]
                    for name in frame["images"]:
                        (images / "masks" / name).write_bytes(mask)
                report = dict(mode=mode, padding_px=padding, elapsed_s=0.)
                (images.parent / "masking.json").write_text(json.dumps(report))

            def run(name, every, *options):
                out = root / name
                selection = ["--every", str(every), "--start", "1", "--limit", "8193"]
                if isinstance(every, list):
                    indices = root / (name + ".json")
                    indices.write_text(json.dumps(every))
                    selection = ["--indices", str(indices)]
                with patch("long_insv.calibration", return_value=[{}, {}]), \
                        patch("long_insv.mask_people", mask_people), redirect_stdout(StringIO()):
                    long_insv.main([str(source), str(out), *selection, "--size", "256", "--mask-mode", "x5",
                                    "--mask-padding", "14", *options])
                return out

            sparse = run("sparse", 4)
            (sparse / long_insv.TABLE).unlink()
            prep = json.loads((sparse / "preparation.json").read_bytes())
            del prep["png_manifest_sha256"]
            (sparse / "preparation.json").write_text(json.dumps(prep))
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                run("missing", 2, "--reuse", str(sparse))
            # Simulate a legacy preparation that predates both provenance files.
            del prep["preparation_version"]
            (sparse / "preparation.json").write_text(json.dumps(prep))
            (sparse / "source-frames.json").unlink()
            with redirect_stderr(StringIO()) as err:
                dense = run("dense", 2, "--reuse", str(sparse))
            self.assertIn("legacy", err.getvalue())
            fresh = run("fresh", 2)
            subset = run("subset", [1, 7, 13], "--reuse", str(dense))
            # A new manifest cannot vouch for inherited, unverified exposures.
            from types import SimpleNamespace
            opts = SimpleNamespace(source=source, indices=root / "subset.json", reuse=[dense], size=256,
                                   every=None, decoder="cpu", mask_mode="x5", mask_padding=14)
            with patch("long_insv.calibration", return_value=[{}, {}]):
                with self.assertRaisesRegex(ValueError, "verified PNG manifest"):
                    long_insv.prepare(opts, root, require_manifest=True)
            infill = run("infill", [1, 3, 7, 8, 13], "--reuse", str(subset))
            combined = run("combined", [1, 3, 5, 7, 8, 9, 11, 13], "--reuse", str(dense), "--reuse", str(infill))
            self.assertEqual(masked, [4, 3, 7, 2])
            # Exercise the pipelined preparation on a CPU, including a last
            # batch of only one frame and an out-of-range final sample.
            def decode(source, out, indices, size, decoder, *, parallel):
                return extract_extra(source, out, indices, size, "cpu", parallel=parallel)

            with patch("long_insv.MASK_BATCH", 3), patch("long_insv.extract_extra", decode), \
                    redirect_stderr(StringIO()):
                batched = run("batched", list(range(1, 15, 2)), "--decoder", "videotoolbox")
                self.assertEqual(masked[-3:], [3, 3, 1])
                for leaf in ("source-frames.json", "rig.json"):
                    self.assertEqual((batched / leaf).read_bytes(), (fresh / leaf).read_bytes())
                self.assertEqual(json.loads((batched / long_insv.TABLE).read_bytes())["sha256"],
                                 json.loads((fresh / long_insv.TABLE).read_bytes())["sha256"])
                # A hash calculated under the next decode must still describe
                # the exact file at publication, even after a same-size edit.
                def change_mask(path, *args):
                    mask = next((path.parent / "frames/masks").glob("*.png"))
                    replacement = mask.with_suffix(".tmp")
                    replacement.write_bytes(b"x" * mask.stat().st_size)
                    replacement.replace(mask)

                with patch("long_insv.write_sidecar", change_mask), self.assertRaises(SystemExit):
                    run("changed", list(range(1, 15, 2)), "--decoder", "videotoolbox")
                self.assertFalse((root / "changed").exists())
                with self.assertRaises(SystemExit):
                    run("truncated", [1, 3, 7, 15], "--decoder", "videotoolbox")
                self.assertFalse((root / "truncated").exists())
            stats = json.loads((combined / "preparation.json").read_bytes())
            self.assertEqual((stats["new_png_bytes"], stats["reused_frames"], stats["reused_mask_pairs"]), (0, 8, 8))
            for prep in (dense, infill):
                for path in (prep / "frames").rglob("*.png"):
                    if not (dense / path.relative_to(prep)).exists() or prep == dense:
                        self.assertTrue(path.samefile(combined / path.relative_to(prep)))
            self.assertEqual((fresh / "source-frames.json").read_bytes(), (dense / "source-frames.json").read_bytes())
            self.assertEqual((fresh / "rig.json").read_bytes(), (dense / "rig.json").read_bytes())
            for path in (fresh / "frames").rglob("*.png"):
                name = path.relative_to(fresh)
                self.assertEqual((dense / name).read_bytes(), path.read_bytes())
                if (sparse / name).exists():
                    self.assertTrue((sparse / name).samefile(dense / name))
                if (subset / name).exists():
                    self.assertTrue((subset / name).samefile(dense / name))
                    self.assertTrue((subset / name).samefile(infill / name))
            stats = json.loads((subset / "preparation.json").read_bytes())
            self.assertEqual((stats["new_png_bytes"], stats["reused_frames"], stats["reused_mask_pairs"]), (0, 3, 3))
            spec = json.loads((subset / "rig.json").read_bytes())
            self.assertEqual(records(spec, source), records(spec, sidecar=subset / "source-frames.json"))
            old_recipe = json.loads((fresh / long_insv.TABLE).read_bytes())["recipe"]
            old_recipe["decode"]["scale"] = "bilinear"
            with patch("long_insv._recipe", return_value=old_recipe), redirect_stderr(StringIO()) as err, \
                    self.assertRaises(SystemExit):
                run("mixed", 2, "--reuse", str(fresh))
            self.assertIn("extraction recipe", err.getvalue())
            for kind, folder, color in (("image", "frames", "white"), ("mask", "frames/masks", "black")):
                path = fresh / folder / spec["frames"][0]["images"][0]
                original = path.read_bytes()
                changed = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", path,
                    "-vf", f"drawbox=x=0:y=0:w=1:h=1:color={color}:t=fill",
                    "-pix_fmt", "gray" if kind == "mask" else "rgb24", "-frames:v", "1",
                    "-threads:v", "1", "-c:v", "png", "-f", "image2pipe", "-"])
                self.assertNotEqual(original, changed)
                path.write_bytes(changed)
                with self.assertRaises(SystemExit), patch("sys.stderr", StringIO()) as err:
                    run(kind, 2, "--reuse", str(fresh))
                self.assertIn(path.name, err.getvalue())
                self.assertFalse((root / kind).exists())
                # Simulate independently prepared, internally valid outputs that
                # disagree on an overlapping image or mask.
                table = json.loads((fresh / long_insv.TABLE).read_bytes())
                table["sha256"][path.relative_to(fresh / "frames").as_posix()] = long_insv._sha256(path)
                old_table = (fresh / long_insv.TABLE).read_bytes()
                (fresh / long_insv.TABLE).write_text(json.dumps(table))
                meta = json.loads((fresh / "preparation.json").read_bytes())
                old_meta = (fresh / "preparation.json").read_bytes()
                meta["png_manifest_sha256"] = long_insv._sha256(fresh / long_insv.TABLE)
                (fresh / "preparation.json").write_text(json.dumps(meta))
                with self.assertRaises(SystemExit), redirect_stderr(StringIO()) as err:
                    run("conflict", 2, "--reuse", str(dense), "--reuse", str(fresh))
                self.assertIn("Conflicting prepared PNGs", err.getvalue())
                self.assertFalse((root / "conflict").exists())
                (fresh / long_insv.TABLE).write_bytes(old_table)
                (fresh / "preparation.json").write_bytes(old_meta)
                path.write_bytes(original)
            with source.open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaises(SystemExit), patch("sys.stderr", StringIO()):
                run("rejected", 2, "--reuse", str(dense))
            self.assertFalse((root / "rejected").exists())


if __name__ == "__main__":
    unittest.main()
