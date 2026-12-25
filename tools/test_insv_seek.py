"""Sparse retries must preserve image bytes and both input clocks."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from insv_seek import _decode, extract_extra
from insv_selection import extract_indices
from source_frames import _probe


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg 6+")
class SeekTests(unittest.TestCase):
    def test_overlapping_readers_verify_both_ranges_before_publication(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root/"parallel.insv"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=d=36:s=128x64:r=30", "-c:v", "mpeg4", "-bf", "2", "-g", "15",
                            "-threads", "1", "-f", "mp4", str(source)], check=True)
            indices = list(range(0, 1080, 30))
            expected = extract_indices(source, root/"full", indices, 64, "cpu")

            # Exercise the real seeks and timestamp checks without requiring
            # VideoToolbox on the test host.
            def decode(source, work, subset, clocks, size, decoder, png_threads):
                _decode(source, work, subset, clocks, size, "cpu")

            with patch("insv_seek._decode", side_effect=decode) as readers, \
                    patch("insv_seek.extract_indices", side_effect=AssertionError("Unexpected fallback")):
                self.assertEqual(extract_extra(source, root/"split", indices, 64, "videotoolbox",
                                               parallel=True), expected)
                self.assertEqual(readers.call_count, 2)
            for frame in expected[0]:
                for name in frame["images"]:
                    self.assertEqual((root/"split"/name).read_bytes(), (root/"full"/name).read_bytes())

            # A bad clock in the second range invalidates the entire batch,
            # including the fallback from the beginning.
            bad = _probe(source, indices)
            for lens in bad[-1]:
                lens[1] += 1

            def fallback(source, out, subset, size, decoder):
                return extract_indices(source, out, subset, size, "cpu")

            with patch("insv_seek._decode", decode), patch("insv_seek._probe", return_value=bad), \
                    patch("insv_seek.extract_indices", fallback), self.assertRaisesRegex(ValueError, "sequential"):
                extract_extra(source, root/"bad", indices, 64, "videotoolbox", parallel=True)
            self.assertFalse((root/"bad").exists())

            before = set(root.iterdir())
            started = Barrier(2, timeout=5)

            def interrupt(source, work, subset, *args):
                (work/"partial").touch()
                started.wait()
                if subset[0] == 0:
                    raise KeyboardInterrupt()

            with patch("insv_seek._decode", interrupt), self.assertRaises(KeyboardInterrupt):
                extract_extra(source, root/"cancel", indices, 64, "videotoolbox", parallel=True)
            self.assertEqual(set(root.iterdir()), before)

    def test_sparse_seeks_keep_original_pts_and_both_image_planes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root/"variable.insv"
            # Reordered pictures, nonzero start time, and two absent display
            # ticks before the second requested window rule out FPS shortcuts.
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=d=14:s=128x64:r=15", "-vf", "setpts='PTS+if(gte(N,50),2,0)'",
                            "-fps_mode", "passthrough", "-c:v", "mpeg4", "-bf", "2", "-g", "12",
                            "-threads", "1", "-video_track_timescale", "90000", "-output_ts_offset", "3",
                            "-f", "mp4", str(source)], check=True)
            indices = [0, 7, 98, 103, 209]
            expected = extract_indices(source, root/"full", indices, 64, "cpu")
            with patch("insv_seek.extract_indices", side_effect=AssertionError("Scanned whole video")):
                frames, clocks = extract_extra(source, root/"sparse", indices, 64, "cpu")
            self.assertEqual((frames, clocks), expected)
            with patch("insv_seek._decode", side_effect=ValueError("bad keyframe timestamp")):
                self.assertEqual(extract_extra(source, root/"retry", indices, 64, "cpu"), expected)
            for frame in frames:
                for name in frame["images"]:
                    self.assertEqual((root/"sparse"/name).read_bytes(), (root/"full"/name).read_bytes())
            # Losing one PTS must fail without publishing a partial directory,
            # even if an earlier window has already been decoded.
            bad = _probe(source, indices)
            for lens in bad[-1]:
                lens[1] += 1
            with patch("insv_seek._probe", return_value=bad), self.assertRaises(ValueError):
                extract_extra(source, root/"missing", indices, 64, "cpu")
            self.assertFalse((root/"missing").exists())
