"""Exercise visual retrieval independently of the later geometric checks."""
import json
import unittest

import numpy as np

from track_rotation import roll
from track_search import Blocks, _exclude_local


class TrackSearch(unittest.TestCase):
    def test_vote_exclusion_at_both_boundaries_and_across_gaps(self):
        source = np.array([0, 3, 4, 10, 12, 21, 37], dtype=np.int32)
        gallery = np.array([0, 0, 3, 4, 7, 7, 14, 14, 15, 18, 24, 25], dtype=np.int32)
        scores = np.zeros((len(source), len(gallery)), np.float32)
        _exclude_local(scores, source, gallery)
        np.testing.assert_array_equal(scores, np.where(np.abs(source[:, None]-gallery) <= 3, -1, 0))

    def test_finds_reversed_visits_even_when_trajectory_misses_them(self):
        # Four short revisits hidden among unrelated distractor blocks. The
        # predicted centers move straight ahead, always missing these returns.
        rng = np.random.default_rng(52)
        n, length = 72, 96
        slots = np.repeat(np.arange(4*n), length//4)
        descriptors = np.sqrt(rng.gamma(.45, 1, (n, length, 128))).astype(np.float32)
        expected = set()
        for i, j in ((2, 62), (3, 61), (23, 35), (24, 34)):
            descriptors[j, :28] = descriptors[i, :28][::-1]+.15*rng.random((28, 128))
            expected.update((i*length+k, j*length+27-k) for k in range(28))
        descriptors = descriptors.reshape(-1, 128)
        descriptors /= np.linalg.norm(descriptors, axis=1, keepdims=True)
        order = rng.permutation(len(slots))
        times = .5*np.arange(4*n)
        positions = times[:, None]*np.array([[1., 0., 0.]])
        blocks = Blocks(slots[order], times, positions)
        descriptors = descriptors[order]
        info = {}
        a, b, q = blocks.candidates(descriptors, info, threads=2)
        json.dumps(info, allow_nan=False)
        links = set(zip(order[a], order[b]))
        self.assertEqual(len(links), len(a))
        self.assertTrue(expected <= links)
        self.assertTrue(np.all(np.isfinite(q) & (q > 0) & (q <= 1)))
        for first, second in zip((a, b, q), blocks.candidates(descriptors, {}, threads=1), strict=True):
            np.testing.assert_array_equal(first, second)

    def test_direct_rotation_preserves_shuffled_track_ids_and_scores(self):
        rng = np.random.default_rng(152)
        source = rng.random((96, 128), dtype=np.float32)
        other = rng.random((109, 128), dtype=np.float32)
        other[:len(source)] = source+.1*other[:len(source)]
        order = rng.permutation(len(source)+len(other))
        descriptors = np.vstack((source, other))[order]
        descriptors /= np.linalg.norm(descriptors, axis=1, keepdims=True)
        turns = rng.uniform(-180, 180, len(other))
        turns = np.r_[turns[:len(source)], turns][order]
        slots = np.repeat([2, 21], [len(source), len(other)])[order]
        blocks = Blocks(slots, np.arange(22))
        expected = blocks.candidates(roll(descriptors, turns), {})
        result = blocks.candidates(descriptors, {}, orient=lambda inv: roll(descriptors, turns, inverse=inv))
        self.assertEqual(len(expected[0]), len(source))
        for actual, reference in zip(result, expected, strict=True):
            np.testing.assert_array_equal(actual, reference)

    def test_repeated_patterns_without_a_distinct_match_do_not_propose_links(self):
        features = np.tile(np.eye(128, dtype=np.float32)[:12], (80, 1))
        slots = np.repeat(np.arange(40)*4, 24)
        a, _, _ = Blocks(slots, np.arange(160)).candidates(features, {})
        self.assertEqual(len(a), 0)
