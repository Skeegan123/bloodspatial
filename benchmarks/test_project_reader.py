"""Small independent checks of streaming report and decoded archive records."""
from io import StringIO
import unittest
from unittest.mock import Mock

from project_reader import Archive, NO_FEATURE, UNKNOWN_FEATURE, Report, _Json


class Reader(unittest.TestCase):
    def test_header_number_can_cross_a_chunk_after_decimal_or_exponent(self):
        head = '{"model":"rig","schema":2,"p95_deg":'
        for start, rest, expected in [("0.", "125", .125), ("1e", "2", 100.), ("1E-", "3", .001)]:
            stream = Mock()
            stream.read.side_effect = [head+start, rest+',"points":[]}', ""]
            self.assertEqual(Report._header(_Json(stream))["p95_deg"], expected)
        with self.assertRaises(ValueError):
            list(_Json(StringIO('[1e-]')).array())

    def test_frame_feature_bound_applies_without_per_sensor_counts(self):
        archive = Archive.__new__(Archive)
        archive.header = dict(views=[dict(registered=True, features=1)]*2, width=32, height=32, registered=2)
        archive.summary = dict(tracks3=0, crossing3=[0], observed3=[0, 0], grid3=0)
        archive.lenses, archive.crossing, archive.count, archive.observations = 1, [1, 0], 1, 2

        def audit(feature):
            rows = [(i, feature, 1., 1.) for i in range(2)]
            archive._tracks = lambda: [([0., 0., 1.], [0]*3, rows, [(1., 1., 0.)]*2)]
            return archive.audit()

        for feature in (0, NO_FEATURE, UNKNOWN_FEATURE):
            self.assertEqual(audit(feature)["observations"], 2)
        with self.assertRaisesRegex(ValueError, "Detection outside"):
            audit(1)


if __name__ == "__main__":
    unittest.main()
