"""Distributed visual proposals are independent of time origin and scene gauge."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

from return_search import candidates


class ReturnTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.identity = np.eye(3)
        self.turn = np.diag([-1., 1., -1.])
        self.spec = dict(width=160, height=160, sensors=[dict(r=r.ravel().tolist())
                         for r in (self.identity, self.turn)], frames=[])

    def walk(self, length):
        rng = np.random.default_rng(862)
        poses = []
        for i in range(2*length):
            out = i < length
            j = i if out else 2*length-1-i
            r = self.identity if out else self.turn
            poses.append(dict(r=r.ravel().tolist(), t=(-r @ [j, 1., np.sin(.16*j)]).tolist()))
            names = [f"{i}-{k}.png" for k in (0, 1)]
            for k, name in enumerate(names):
                if out:
                    pixels = rng.integers(10, 230, (160, 160), dtype=np.uint8)
                else:
                    with Image.open(self.root/f"{j}-{1-k}.png") as img:
                        pixels = np.roll(np.asarray(img)//2+25, (3, -6), axis=(0, 1))
                Image.fromarray(pixels).save(self.root/name)
            self.spec["frames"].append(dict(images=names))
        return poses

    def search(self, poses, cache):
        stats = {}
        rows = candidates(self.spec, self.root, self.root, [(0, [{}]*len(poses))], poses,
                          120+np.arange(len(poses)), stats, cache)
        json.dumps([stats, rows], allow_nan=False)
        return rows, stats

    def test_reversed_visits_are_distributed_and_keep_their_mask_lineage(self):
        poses = self.walk(64)
        cache = {}
        rows, _ = self.search(poses, cache)
        self.assertGreater(len(rows), 3)
        self.assertTrue(any(row["b"]-row["a"] >= 60 for row in rows))
        self.assertTrue(any(20 <= row["b"]-row["a"] < 60 for row in rows))
        for row in rows:
            self.assertTrue(row["swapped"])
            self.assertEqual(row["a"]+row["b"], len(poses)-1)
        for pose in poses:
            pose["t"] = [x*5. for x in pose["t"]]
        replay, stats = self.search(poses, cache)
        self.assertEqual(rows, replay)
        self.assertEqual(stats["image_reads"], 0)
        # Same filenames and cameras, newly masked second visit.
        Image.new("L", (160,160), 0).save(self.root/"hidden.png")
        for frame in self.spec["frames"][64:]:
            frame["masks"] = ["hidden.png"]*2
        replay, stats = self.search(poses, cache)
        self.assertEqual(replay, [])
        self.assertGreater(stats["mask_reads"], 0)

    def test_visual_retrieval_survives_a_pose_graph_missing_the_entire_return(self):
        poses = self.walk(24)
        for i, p in enumerate(poses):
            p.update(r=self.identity.ravel().tolist(), t=[float(i), 0., 0.])
        cache = {}
        for swapped in (True, False):
            rows, _ = self.search(poses, cache)
            self.assertTrue(rows)
            for row in rows:
                self.assertEqual(row["origin"], "appearance")
                self.assertEqual(row["swapped"], swapped)
                self.assertEqual(row["a"]+row["b"], len(poses)-1)
            for frame in self.spec["frames"][24:]:
                frame["images"].reverse()

        # Static texture across the entire walk has no distinctive visit.
        self.spec["frames"] = self.spec["frames"][:1]*len(poses)
        self.assertEqual(self.search(poses, {})[0], [])
        self.assertEqual(self.search([poses[0]]*len(poses), {})[0], [])
