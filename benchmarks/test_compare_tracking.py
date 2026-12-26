"""Audit the time, support and transform conventions used by the tracking comparison."""
from io import BytesIO
import unittest

import numpy as np

from check_tracking import evidence
from compare_tracking import check_clocks, clock_offset, preview_poses, track
from compare_walks import agreement


def recording():
    header = ("spirula-track 4\r\nvideo 30 1 1\r\n"
              "lens 0 1 0 0 0 0 0 0\r\nlens 1 0 0 1 0 2 0 0\r\nchunk 0 1 1 0 2 0 0\r\n")
    for i, (state, support) in enumerate(((1, 0), (2, 0), (1, 40), (0, 0), (3, 30))):
        header += (f"frame {i} 0 {state} {i/30} 0.707106781 0 0 0.707106781 "
                   f"1 3 0 0 0 {support} 0 0\r\n")
    return header.encode()


class TrackingComparison(unittest.TestCase):
    def test_exact_check_keeps_nested_landmarks_clocks_and_coverage(self):
        row = dict(frame=3, active=80, lenses=[dict(pts=42)], gyro_error_deg=0.1)
        sample = dict(weak=[dict(middle=2, shared=3)], receipt="first", feature_s=12)
        plan = dict(views=[row], prefetch=sample, tracking_s=1.0, gpu_pairs=142, mask_workers=2)
        trial = dict(plan, prefetch=dict(sample, receipt="new", feature_s=9),
                     decoder_wait_s=2.0, tracking_s=0.75, gpu_pairs=104, mask_workers=4)
        self.assertEqual(evidence(plan), evidence(trial))
        for changed in (dict(row, active=81), dict(row, lenses=[dict(pts=43)])):
            self.assertNotEqual(evidence(plan), evidence(dict(trial, views=[changed])))
        self.assertNotEqual(evidence(plan), evidence(dict(trial, prefetch=dict(sample, weak=[]))))

    def test_shared_split_exposes_metric_scale_even_for_exact_similarity(self):
        truth = {i: (np.array([i, i % 3, i % 5], float), np.eye(3)) for i in range(20)}
        doubled = {i: (2*c, r) for i, (c, r) in truth.items() if i >= 4}
        scores = agreement(dict(camera=doubled, reference=truth), truth, 1)
        self.assertEqual(scores["held_out"], 8)
        model = scores["models"]["camera"]
        self.assertAlmostEqual(model["scale_to_reference"], 0.5)
        self.assertAlmostEqual(model["center_rms_percent"], 0)

    def test_rejected_and_interpolated_rows_are_counted_but_cannot_improve_an_alignment(self):
        model, seconds, report = track(BytesIO(recording()), 5, 30)
        self.assertEqual(list(model), [2])
        for key in ("measured", "unsupported", "untracked", "interpolated", "bridged"):
            self.assertEqual(report[key], 1)
        np.testing.assert_allclose(seconds, np.arange(5)/30)
        center, rotation = model[2]
        np.testing.assert_allclose(center, [1, 2, 0])
        np.testing.assert_allclose(rotation, [[0, -1, 0], [1, 0, 0], [0, 0, 1]], atol=1e-8)

    def test_rig_and_lens_translations_are_not_centers(self):
        forward = np.eye(3).flatten()
        around = np.diag([-1, 1, -1]).flatten()
        sensors = [dict(r=forward, t=[0, 0, 0]), dict(r=around, t=[2, 0, 0])]
        view = dict(r=[0, -1, 0, 1, 0, 0, 0, 0, 1], t=[3, -1, 0])
        center, front = preview_poses([2], [view], sensors)[2]
        np.testing.assert_allclose(center, [1, 2, 0])
        np.testing.assert_allclose(front, np.reshape(view["r"], (3, 3)))

    def test_sixty_hz_reference_keeps_real_display_indices(self):
        sample = recording().replace(b"video 30", b"video 60")
        for i in reversed(range(1, 5)):
            sample = sample.replace(f"frame {i} ".encode(), f"frame {2*i} ".encode())
        poses, times, report = track(BytesIO(sample), 10, 60)
        self.assertEqual(list(poses), [4])
        self.assertEqual(report["sampled"], 5)
        self.assertTrue(np.isnan(times[1::2]).all())
        with self.assertRaises(ValueError):
            track(BytesIO(sample.replace(b"frame 6 ", b"frame 7 ")), 10, 60)
        with self.assertRaises(ValueError):
            check_clocks(dict(motion=None), times, None)

    def test_changed_clocks_and_ambiguous_reference_frames_fail_closed(self):
        timestamps = np.array([0.015, 0.048, 0.081])
        self.assertAlmostEqual(clock_offset([0, 2], [0, 0.066], timestamps), 0.015)
        with self.assertRaises(ValueError):
            clock_offset([0, 2], [0, 0.033], timestamps)
        for a, b in [(b"frame 2", b"frame 1"), (b"chunk 0 1", b"chunk 0 0"),
                     (b"video 30", b"video 29"), (b"0.707106781", b"0.5"),
                     (b"frame 1 0 2", b"frame 1 0 4")]:
            with self.subTest(change=b), self.assertRaises(ValueError):
                track(BytesIO(recording().replace(a, b)), 5, 30)
