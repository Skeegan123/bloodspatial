"""Exercise the real demuxer/decoder boundary on tiny generated videos."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from insv import extract
from source_frames import records, write_sidecar, packet_cache, _probe


class SourceFramesTest(unittest.TestCase):
    def test_clock_cache_rejects_stale_packet_positions(self):
        with TemporaryDirectory() as tmp, patch("source_frames._read_packets") as read:
            video = Path(tmp)/"example.insv"
            video.write_bytes(b"example")
            read.side_effect = [({0: [1,30]}, {0: [n]}) for n in (1, 2, 3)]
            with packet_cache():
                _probe(video, [0])[0][0][2][0] = 5
                self.assertEqual(_probe(video, [0])[0][0], [0, 1, [1,30]])
                video.write_bytes(b"replacement")
                self.assertEqual(_probe(video, [0])[0][0][1], 2)
            self.assertEqual(_probe(video, [0])[0][0][1], 3)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg 6+")
    def test_packet_backfill_equals_decoded_originals_after_reselection(self):
        for combined in (True, False):
            with self.subTest(combined=combined), TemporaryDirectory() as temp:
                root = Path(temp)
                video = root / "selection.insv"
                size = "128x64" if combined else "64x64"
                # B frames put packets out of order. The clip starts at t=3s.
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                                f"testsrc2=d=0.6:s={size}:r=15", "-map", "0:v",
                                *([] if combined else ["-map", "0:v"]), "-c:v", "mpeg4",
                                "-bf", "2", "-threads", "1", "-video_track_timescale", "90000",
                                "-output_ts_offset", "3", "-f", "mp4", str(video)], check=True)
                clocks = []
                frames = extract(video, root / "out", every=2, start=2, limit=3, size=32, clocks=clocks)
                spec = dict(frames=frames, sensors=[{}, {}])
                sidecar = root / "source-frames.json"
                write_sidecar(sidecar, spec, video, clocks)
                full = records(spec, sidecar=sidecar)
                self.assertEqual([[s["frame"], s["pts"], s["time_base"]] for pair in full for s in pair],
                                 [[i, 270000 + i*6000, [1, 90000]] for i in (2, 4, 6) for _ in (0, 1)])
                self.assertEqual([s["stream"] for s in full[0]], [0, 0] if combined else [0, 1])
                self.assertEqual(len({s["id"] for pair in full for s in pair}), 6)
                sparse = dict(spec, frames=frames[::-2])
                video = video.rename(root / "renamed.insv")
                self.assertEqual(records(sparse, video), full[::-2])
                self.assertEqual(records(sparse, sidecar=sidecar), full[::-2])
                frames[0]["images"].reverse()
                with self.assertRaises(ValueError):
                    records(spec, sidecar=sidecar)
                frames[0]["images"].reverse()
                modified = json.loads(sidecar.read_bytes())
                modified["clocks"][frames[0]["name"]][0][1] += 1
                sidecar.write_text(json.dumps(modified))
                with self.assertRaises(ValueError):
                    records(spec, sidecar=sidecar)

    def test_lens_tick_precision(self):
        with TemporaryDirectory() as temp:
            video = Path(temp) / "clock.insv"
            video.write_bytes(b"synthetic clock test")
            path = Path(temp) / "sidecar"
            name = "frame-00000001"
            spec = dict(sensors=[{}, {}], frames=[dict(name=name, images=[name+"-0.png", name+"-1.png"])])
            ticks = 2**53 + 1
            clocks = [[[0, ticks, [1, 90000]], [1, ticks*2, [1, 180000]]]]
            write_sidecar(path, spec, video, clocks)
            self.assertEqual(records(spec, sidecar=path)[0][1]["pts"], ticks*2)
            clocks[0][1][1] += 1
            with self.assertRaisesRegex(ValueError, "synchronized"):
                write_sidecar(Path(temp) / "shifted", spec, video, clocks)

    def test_untimed_split_photo_survives_renumbering(self):
        def ids(i):
            frame = dict(name="kitchen.insp", images=[f"photo-{i:04d}-{j}.png" for j in (0, 1)])
            pair = records(dict(sensors=[{}, {}], frames=[frame]))[0]
            for lens in pair:
                self.assertIsNone(lens["frame"])
                self.assertIsNone(lens["pts"])
                self.assertIsNone(lens["time_base"])
            return [lens["id"] for lens in pair]

        self.assertEqual(ids(0), ids(1))
