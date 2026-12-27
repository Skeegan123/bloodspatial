"""Generated v3 records with known angular rates and specific force."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from scipy.spatial.transform import Rotation

from x5_motion import exposure_clocks, read_motion


class MotionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"motion.insv"

    def read(self, *, spin=0, gap=False, first=1000000, vary=False):
        # Sensor z maps closely to rig x. Rotation about z leaves the linear
        # ramp of acceleration along that axis independent of angular speed.
        imu = b"".join(struct.pack("<q6H", 1000000+1000*i, 32768, 32768, 33792+i,
                                   32768, 32768, 32768+spin)
                       for i in range(-5, 510) if not (gap and i == 100))
        shutter = b"".join(struct.pack("<qd", 1000000+33333*i, .004 if vary and i % 2 else .002)
                           for i in range(-1, 16))
        body = struct.pack("<6x") + imu + struct.pack("<BBI", 0, 3, len(imu))
        directory = struct.pack("<BBII", 3, 0, len(imu), 6)
        directory += struct.pack("<BBII", 4, 0, len(shutter), len(body))
        body += shutter + struct.pack("<BBI", 0, 4, len(shutter))
        body += directory + struct.pack("<BBI", 0, 0, len(directory))
        self.path.write_bytes(body + struct.pack("<32xI36x", len(body)+72))
        profile = {2: b"Insta360 X5", 80: 1, 20: 30, 29: 1, 62: 1, 24: first,
                   28: struct.pack("<d", 0.), 65: bytes([8, 32, 16, 208, 15])}
        with patch("x5_motion.metadata", return_value=profile):
            return read_motion(self.path, 16)

    def test_variable_shutter_clocks_keep_the_same_display_indices(self):
        motion = self.read(vary=True)
        with patch("x5_motion.metadata", return_value={2: b"Insta360 X5", 20: 30, 24: 1000000}):
            ticks, centers = exposure_clocks(self.path, 16)
        np.testing.assert_allclose(ticks, np.arange(16)*.033333)
        np.testing.assert_allclose(centers, motion.frames(list(range(16)))["times"])
        np.testing.assert_allclose(np.diff(centers-ticks), [-.001, .001]*7+[-.001])

    def test_irregular_triangular_average_and_turn(self):
        motion = self.read(spin=2048)
        data = motion.frames([0, 3, 12, 15])
        json.dumps([data, motion.summary], allow_nan=False)
        times = np.array(data["times"])
        rot = np.array(data["rotations"])
        change = Rotation.from_matrix(rot[-1] @ rot[0].T).as_rotvec()
        self.assertAlmostEqual(np.rad2deg(change[0]), -125*(times[-1]-times[0]), places=3)
        # The mean of a linear function under a triangular kernel equals
        # its value at the centroid, even for asymmetric time intervals.
        means = (times[:-2]+times[1:-1]+times[2:])/3
        expected = (1024+1000*means)*(9.80665/1024)
        np.testing.assert_allclose(np.array(data["forces"])[:, 0]-.08828128, expected, atol=.001)
        self.assertEqual(self.read().select(12), [0, 12, 15])
        self.assertEqual(motion.select(12), [0, 6, 12, 15])

    def test_refuse_gaps_and_invalid_source_clocks(self):
        with self.assertRaisesRegex(ValueError, "Discontinuous"):
            self.read(gap=True)
        with self.assertRaisesRegex(ValueError, "Unaligned"):
            self.read(first=1000500)
        motion = self.read()
        for indices in ([0, 0, 3], [0, 16], [-1, 1], [0, 7, 4]):
            with self.assertRaises(ValueError):
                motion.frames(indices)
