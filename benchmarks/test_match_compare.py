"""Guard the rig/time semantics of the independent match-map comparison."""
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from match_compare import (covisibility, direct_support, incidence, pair_counts, report, return_overlap,
                           saved_pairs, source_rate, spirula, summarize, three_view_counts)


class MatchComparison(unittest.TestCase):
    def test_lens_matches_add_but_one_landmark_counts_once(self):
        # Nonsequential COLMAP image IDs, shuffled rows and sequential filenames.
        cameras = [(8, b"cam1/1.jpg"), (4, b"cam0/0.jpg"), (2, b"cam0/1.jpg"), (9, b"cam1/0.jpg")]
        images = pack("<Q", 4)
        matches = pack("<4sII", b"VKMT", 5, 4)
        for iid, name in cameras:
            images += pack("<I60x", iid) + name + b"\0" + pack("<Q24x", 1)
            matches += pack("<I", len(name)) + name + pack("<I", 50)
        points = pack("<Q43xQ", 1, 4) + b"".join(pack("<II", i, 0) for i, _ in cameras)
        matches += pack("<I", 4)
        for a, b, config, count in [(1, 2, 2, 17), (0, 3, 2, 9), (0, 1, 0, 40), (0, 2, 2, 15)]:
            matches += pack("<IIiI", a, b, config, count) + bytes(8*count)
        with TemporaryDirectory() as folder:
            path = Path(folder)/"model.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("model/sparse/0/images.bin", images)
                archive.writestr("model/sparse/0/points3D.bin", points)
                archive.writestr("model/matches.bin", matches)
            frames, tracks = spirula(path, [63, 1970])
            self.assertEqual(covisibility(frames, tracks).tolist(), [[63, 1970, 1]])
            lenses = {}
            direct = saved_pairs(path, [63, 1970], frames, lenses=lenses)
            self.assertEqual(direct, [(63, 1970, 26)])
            self.assertEqual(lenses, {(63, 1970): {(0, 0), (1, 1)}})

    def test_return_with_opposite_lenses_and_indirect_neighbors(self):
        cloud = np.array([[0, 90, 20], [1, 90, 23], [2, 90, 24], [3, 90, 19]])
        direct = [(0, 90, 2), (1, 90, 0), (3, 90, 80)]
        result = direct_support(cloud, direct, 1, {(0, 90): {(1, 0)}, (3, 90): {(1, 1)}})
        self.assertEqual(result["at_least_60s"], dict(shared_20=3, with_direct=1, without_direct=2,
                                                      direct_20=1, both_20=0,
                                                      one_lens_pair=1, only_opposite_lenses=1))
        common = np.array([0, 1, 2, 3, 90])
        overlap = return_overlap([cloud[1:], cloud], common, 1,
                                 lenses={(0, 90): {(1, 0)}, (2, 90): {(1, 0), (1, 1)}})
        groups = overlap["at_least_60s"]["common_by_spirula_lens"]
        self.assertEqual(groups["opposite_only"], dict(spirula_20=1, both_20=0))
        self.assertEqual(groups["both"], dict(spirula_20=1, both_20=1))
        self.assertEqual(groups["no_direct"], dict(spirula_20=1, both_20=1))

    def test_late_revisit_rows_do_not_erase_the_match_layer(self):
        rows = [dict(a=0, b=1, verified_inliers=0), dict(a=1, b=2, verified_inliers=31),
                dict(a=0, b=2, verified_inliers=None, revisit_links=8)]
        measured, unknown = pair_counts([10, 40, 100], rows)
        self.assertEqual(measured, [(10, 40, 0), (40, 100, 31)])
        self.assertEqual(unknown, [(10, 100)])

    def test_long_visibility_and_repeated_returns_do_not_overcount_revisit_landmarks(self):
        frames = np.array([0, 1, 61, 62, 122, 123, 136, 137])
        tracks = incidence([[0, 1, 2, 3, 4, 5], [0, 4, 5], [4, 5, 6, 7], [0, 5], [1, 7]], len(frames))
        info, _ = summarize(frames, tracks, None, frames, 1)
        self.assertEqual(info["three_spanning_60s"], 2)
        self.assertEqual(info["two_each_side_60s"], 1)
        self.assertEqual(info["two_each_side_10s"], 2)
        pairs = covisibility(frames, tracks)
        counts = three_view_counts(frames, tracks, pairs)
        by_time = {(a, b): (n, k) for (a, b, n), k in zip(pairs, counts)}
        self.assertEqual(by_time[0, 123], (3, 2))
        self.assertEqual(by_time[1, 137], (1, 0))

    def test_nearby_return_times_can_agree_without_sharing_exact_pairs(self):
        left = (np.array([0, 1, 60, 62]), incidence([[0, 1, 2, 3]]*20, 4), None)
        right = (np.array([0, 2, 60, 62]), incidence([[1, 3]]*20, 4), None)
        result, _ = report(left, right, 1)
        far = result["return_overlap"]["at_least_60s"]
        self.assertEqual(far["common_pairs"], dict(both=0, blood_only=2, spirula_only=0))
        self.assertEqual(far["all_interval_pairs"], dict(both=1, blood_only=0, spirula_only=0))
        result, _ = report(right, left, 1, unknown=[(0, 60)])
        missed = result["return_overlap"]["at_least_60s"]["common_pairs"]
        self.assertEqual(missed["spirula_only_with_blood_pair"], 1)
        self.assertEqual(missed["spirula_only_with_20_blood_inliers"], 0)

    def test_compare_at_common_endpoints_on_the_video_clock(self):
        samples = [[dict(frame=i, source="walk", pts=2*i, time_base=[1, 60]) for _ in range(2)]
                   for i in (120, 300, 1920)]
        clock = source_rate(samples)
        full = (np.array([120, 300, 1920]), incidence([[0, 1, 2]]*20, 3), None)
        other = (np.array([120, 1920]), incidence([[0, 1]]*19, 2), [])
        result, _ = report(full, other, clock)
        self.assertEqual(result["blood"]["cloud"]["all"]["positive"], 3)
        self.assertEqual(result["blood"]["three_spanning_60s"], 20)
        self.assertEqual(result["blood"]["three_common_positions"], 0)
        self.assertEqual(result["blood"]["cloud"]["all"]["five_second_intervals"],
                         {"from_10s": 3, "from_60s": 2})
        self.assertEqual(result["spirula"]["three_spanning_60s"], 0)
        self.assertEqual(result["blood"]["cloud"]["common"]["at_least_20"], [0, 0, 0, 0, 1])
        self.assertEqual(result["spirula"]["cloud"]["common"]["max_count_60s"], 19)
        support = result["return_overlap"]["at_least_60s"]["common_support"]
        self.assertEqual(support["spirula"]["connected_against_other_20"], 1)
        self.assertEqual(support["spirula"]["at_least"]["20"], 0)
        self.assertNotIn("verified", result["blood"])
        self.assertEqual(result["spirula"]["verified"]["all"]["positive"], 0)
        samples[1][1]["pts"] += 1
        with self.assertRaises(ValueError):
            source_rate(samples)


if __name__ == "__main__":
    unittest.main()
