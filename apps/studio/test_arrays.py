"""Small, synthetic rig with two independently readable blocks."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from archive_view import display
from arrays import Archive, _MAX_POINTS, save
from buffers import _LONG_POINT, buffers, from_points


class RigArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.report = self.root / "run.json"
        self.ids = [[f"source-{i}/{s}" for s in (0, 1)] for i in (7, 20, 31)]
        # A frame-wide feature index on lens 1 follows each of lens 0's features.
        n = _MAX_POINTS + 1
        views = [dict(name=str(i), registered=True, r=[1, 0, 0, 0, 1, 0, 0, 0, 1], t=[-i, 0, 0],
                      features=n+2, features_per_sensor=[2, n], observations_per_sensor=[0, n])
                 for i in range(3)]
        self.header = dict(schema=2, model="rig", width=256, height=128, registered=3,
                           sensors=[{}, {}], views=views, tracks3=n)
        self.points = [
            dict(xyz=[.123456789123+k, -.5, 10.0], rgb=[255, k % 251, 0],
                 obs=[dict(i=i, sensor=1, x=130.5+k%100, y=40.5, u=130.55+k%100,
                           v=41.000000000001, feature=k+2, error_deg=.051) for i in range(3)])
            for k in range(n)]
        del self.points[0]["obs"][0]["feature"]
        self.points[0]["obs"][1]["feature"] = (1 << 64)-1

    def store(self):
        self.report.write_text(json.dumps(dict(self.header, points=self.points)))
        return save(self.root, self.report, self.ids)

    def test_preserve_all_values_and_browser_geometry(self):
        key = self.store()
        expected = [buffers(self.report, summary_only=flag) for flag in (False, True)]
        self.report.unlink()
        archive = Archive(self.root, key)
        archive.verify()
        self.assertEqual(archive.header, self.header)
        self.assertEqual(archive.identities, self.ids)
        self.assertEqual(list(archive.points()), self.points)
        self.assertEqual(list(archive.track_positions()), [[0, 1, 2]]*archive.count)
        self.assertEqual(archive.point(archive.count-1), self.points[-1])
        for flag in (False, True):
            self.assertEqual(archive.buffers(summary_only=flag), expected[flag])

    def test_corruption_is_local_but_blocks_full_verification(self):
        before = self.store()
        self.points[-1]["obs"][0]["u"] += .5
        after = self.store()
        self.assertNotEqual(before, after)
        original = Archive(self.root, before)
        archive = Archive(self.root, after)
        self.assertNotEqual(original.point(archive.count-1), self.points[-1])
        self.assertEqual(original.chunks[-1]["measurements"], archive.chunks[-1]["measurements"])
        path = self.root / "objects" / archive.chunks[-1]["geometry"]
        path.write_bytes(b"bad data")
        self.assertEqual(archive.point(0), self.points[0])
        self.assertEqual(archive.buffers(summary_only=True)[2]["points"], archive.count)
        with self.assertRaises(ValueError):
            archive.point(archive.count-1)
        with self.assertRaises(ValueError):
            list(archive.track_positions())
        with self.assertRaises(ValueError):
            archive.verify()
        with self.assertRaises(ValueError):
            self.store()
        Archive(self.root, before).verify()

    def test_reject_broken_links_and_incomplete_report(self):
        key = self.store()
        valid = self.report.read_bytes()
        self.points[-1]["obs"][0]["sensor"] = 2
        with self.assertRaises(ValueError):
            self.store()
        self.report.write_bytes(valid[:-2])
        with self.assertRaises(ValueError):
            save(self.root, self.report, self.ids)
        Archive(self.root, key).verify()

    def test_tracks_must_cross_distinct_positions_in_order(self):
        # Swapping links keeps all per-view totals and feature ownership intact.
        left, right = self.points[100]["obs"], self.points[101]["obs"]
        left[0], right[1] = right[1], left[0]
        with self.assertRaises(ValueError):
            self.store()

    def test_archival_doubles_must_fit_the_browser_cloud_only_at_display_time(self):
        n = 257
        self.header.update(registered=n, tracks3=1, views=[
            dict(name=str(i), registered=True, r=[1,0,0,0,1,0,0,0,1], t=[-i,0,0]) for i in range(n)])
        self.ids = [[f"left-{i}", f"right-{i}"] for i in range(n)]
        self.points = self.points[:1]
        self.points[0]["xyz"][0] = -1e39
        archive = Archive(self.root, self.store())
        archive.verify()
        self.assertEqual(archive.point(0), self.points[0])
        for reader in (archive.buffers, archive.preview, lambda: display(archive)):
            with self.assertRaisesRegex(ValueError, "display"):
                reader()

    def test_preview_has_full_support_and_display_preserves_point_ids(self):
        # Small blocks make the preview skip part of the cloud. Mix track
        # lengths, sensors and strict-filter outcomes across the boundaries.
        n = 257
        self.header.update(registered=n, tracks3=26)
        self.header["views"] = [dict(name=str(i), registered=True, r=[1,0,0,0,1,0,0,0,1],
                                     t=[-i,0,0]) for i in range(n)]
        self.ids = [[f"left-{i}", f"right-{i}"] for i in range(n)]
        self.points = self.points[2:54]
        for k, point in enumerate(self.points):
            point["obs"][-1]["i"] = n-1
            if k % 2:
                del point["obs"][1]
            elif k % 4:
                point["obs"][1].update(sensor=0, x=12.5, u=12.4, error_deg=.17)
        with patch("arrays._MAX_POINTS", 2):
            archive = Archive(self.root, self.store())
        full, samples, summary = archive.buffers()
        self.assertEqual(display(archive), (full, samples, summary))
        preview = archive.preview()
        self.assertEqual(preview[:4*n], full[:4*n])
        self.assertLess(len(preview), len(full))
        size = _LONG_POINT.size
        self.assertEqual(preview[-size:], full[-size:])
        # Damage outside the preview must still prevent full display.
        block = next(chunk for chunk, end in zip(archive.chunks, archive.ends)
                     if full[4*n+(end-1)*size:4*n+end*size] not in preview)
        (archive.folder / block["measurements"]).write_bytes(b"truncated")
        self.assertEqual(archive.preview(), preview)
        with self.assertRaises(ValueError):
            display(archive)

    def test_long_track_endpoints_survive_archive_and_viewer_transfer(self):
        # The last two endpoints used to be packed as bytes. Include a cut
        # crossing a gap and repeated samples in a single coverage cell.
        n = 4097
        self.header.update(registered=n, tracks3=2)
        self.header["views"] = [dict(name=str(i), registered=True, r=[1,0,0,0,1,0,0,0,1],
                                     t=[-i,0,0]) for i in range(n)]
        self.ids = [[f"left-{i}", f"right-{i}"] for i in range(n)]
        self.points = self.points[2:4]
        for p in self.points:
            for o, i in zip(p["obs"], (257, 1000, n-1)):
                o["i"] = i
        archive = Archive(self.root, self.store())
        cloud, _, summary = archive.buffers()
        self.assertEqual(struct.unpack_from("<HH", cloud, 4*n+22), (257, n-1))
        self.assertEqual(summary["crossing3"][1001], 2)
        self.assertEqual(summary["grid3"], 3)
        self.assertEqual(archive.point(0), self.points[0])
        self.assertEqual(list(archive.track_positions()), [[257, 1000, n-1]]*2)
        self.points[0]["obs"][-1]["x"] = 1e30
        with self.assertRaises(ValueError):
            from_points(self.header, self.points, summary_only=True)

    def test_track_larger_than_one_block_round_trips_alongside_short_tracks(self):
        # This first track exceeds both the v1 block capacity and a MiB
        # of JSON. No empty block may precede it or consume its last link.
        n = 16385
        template = self.header["views"][0]
        self.header.update(registered=n, tracks3=2,
                           views=[dict(name=str(i), registered=True, r=template["r"], t=[-i,0,0])
                                  for i in range(n)])
        self.ids = [[f"left-{i}", f"right-{i}"] for i in range(n)]
        self.points = self.points[2:4]
        sample = self.points[0]["obs"][0]
        self.points[0]["obs"] = [dict(sample, i=i) for i in range(n)]
        archive = Archive(self.root, self.store())
        archive.verify()
        self.assertEqual(list(archive.points()), self.points)
        self.assertEqual(list(archive.track_positions()), [list(range(n)), [0, 1, 2]])
        self.assertEqual(display(archive), archive.buffers())

    def test_cannot_substitute_external_data_even_if_it_matches(self):
        key = self.store()
        archive = Archive(self.root, key)
        measurement = self.root / "objects" / archive.chunks[0]["measurements"]
        external = self.root / "another-file"
        measurement.rename(external)
        measurement.symlink_to(external)
        with self.assertRaises(ValueError):
            archive.point(0)
        with self.assertRaises(ValueError):
            next(archive.track_positions())
        with self.assertRaises(ValueError):
            self.store()


if __name__ == "__main__":
    unittest.main()
