"""Run the independent benchmark suite, including its generated native room."""

from pathlib import Path
import unittest


# NativeWalk renders and solves the room once for these checks and the video tests.
REQUIRED = {
    "test_harness.NativeWalk.test_slam_selects_video_before_preparation_and_verifies_the_route",
    "test_harness.NativeWalk.test_slam_preview_keeps_a_new_room_separate_and_recovers_the_original",
    "test_harness.NativeWalk.test_slam_temporal_poses_use_intermediate_images_and_exact_segment_clocks",
    "test_harness.NativeWalk.test_export_and_audit_agree_with_the_native_archive",
    "test_harness.NativeWalk.test_known_room_geometry",
    "test_harness.NativeWalk.test_slam_rejects_repeated_exposure_times_even_with_a_valid_checksum",
}


class CIResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.missing = REQUIRED.copy()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.missing.discard(test.id())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2, resultclass=CIResult).run(suite)
    if result.skipped:
        raise SystemExit("CI requires every benchmark test. See the skip reasons above.")
    if not result.wasSuccessful():
        raise SystemExit(1)
    if result.missing:
        raise SystemExit("Missing native checks: " + ", ".join(sorted(result.missing)))
