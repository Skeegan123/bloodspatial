"""Image-only retrieval must work away from endpoints and allow no return."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from loop_search import candidates


class LoopSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.images = Path(temp.name).resolve()
        self.masks = self.images / "masks"
        self.masks.mkdir()
        self.spec = dict(width=160, height=160, sensors=[{}, {}], frames=[])
        self.rng = np.random.default_rng(4482)

    def append(self, pixels, masked=False):
        i = len(self.spec["frames"])
        names = [f"{i}-{k}.png" for k in (0, 1)]
        for name, lens in zip(names, pixels):
            Image.fromarray(lens).save(self.images / name)
            if masked:
                Image.new("L", (160, 160), 0).save(self.masks / name)
        self.spec["frames"].append(dict(images=names, masks=names if masked else []))

    def texture(self):
        return self.rng.integers(15, 220, (2, 160, 160), dtype=np.uint8)

    def test_swapped_lenses_with_motion_and_exposure_change(self):
        visits = [self.texture() for _ in range(46)]
        for i in (4, 5):
            visits[i+36] = np.roll(visits[i][::-1]//2 + 40, (4, -6), axis=(1, 2))
        for frame in visits:
            self.append(frame)
        stats = {}
        hits = candidates(self.spec, self.images, self.masks, [], evidence=stats)
        json.dumps([stats, hits], allow_nan=False)
        self.assertEqual(len(hits), 1)
        hit = hits[0]
        self.assertTrue(hit["swapped"])
        self.assertEqual({(p["a"], p["b"]) for p in [hit, hit["neighbor"]]}, {(4, 40), (5, 41)})

    def test_masked_return_and_blank_frames_give_no_evidence(self):
        first = self.texture()
        self.append(first)
        for _ in range(44):
            self.append(np.zeros_like(first))
        self.append(first, masked=True)
        stats = {}
        self.assertEqual(candidates(self.spec, self.images, self.masks, [], evidence=stats), [])
        self.assertEqual(stats["mask_reads"], 2)

    def test_stationary_textured_camera_is_not_a_distinctive_return(self):
        same = self.texture()
        for _ in range(46):
            self.append(same)
        self.assertEqual(candidates(self.spec, self.images, self.masks, []), [])
