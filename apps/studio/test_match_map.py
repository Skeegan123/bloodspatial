"""Small measurement checks independent of the solver and private captures."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from match_map import match_map, measure
from workspace import Workspace, mask_png
from source_frames import write_sidecar


def track(*positions):
    return dict(xyz=[0, 0, 10], rgb=[1, 2, 3],
                obs=[dict(i=i, sensor=0, x=16, y=16, u=16, v=16, error_deg=0) for i in positions])


class MatchMapTests(unittest.TestCase):
    def test_distant_tie_and_large_candidate_counts_hide_an_interior_gap(self):
        pairs = [dict(a=0, b=1, candidates=5), dict(a=0, b=2, candidates=0),
                 dict(a=1, b=6, candidates=2, revisit_links=1),
                 dict(a=3, b=4, candidates=3000, first_candidates=90),
                 dict(a=2, b=5, candidates=1000, shared_tracks=999)]
        header = dict(views=[{} for _ in range(8)], pairs=pairs, walk=dict(joins=[dict(cut=2)]))
        tracks = [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 6, 7], [3, 4]]
        result = measure(header, iter(tracks), max_gap=2)
        cuts = result["cuts"]
        self.assertEqual([c["local3"] for c in cuts], [2, 1, 1, 0, 1, 1, 2])
        self.assertEqual([c["crossing3"] for c in cuts], [2, 2, 2, 1, 2, 2, 2])
        self.assertEqual(cuts[3]["crossing"], 2)
        self.assertEqual(result["summary"]["relative_weakest"][0], 4)
        self.assertFalse(cuts[3]["join"])
        self.assertTrue(cuts[1]["join"])
        self.assertFalse(cuts[1]["adjacent_attempted"])
        self.assertEqual([(p["shared_tracks"], p["shared3"]) for p in result["pairs"]],
                         [(2, 2), (1, 1), (1, 1), (1, 0), (0, 0)])
        self.assertEqual(measure(header, tracks, max_gap=5)["cuts"][3]["local3"], 1)

    def test_verified_loop_is_independent_of_fused_tracks(self):
        attempt = dict(slots=[0, 1, 8, 9], accepted=True,
                       geometry=dict(accepted=True, crossing=70, strict_crossing=35),
                       confirmations=[dict(slots=[4, 5, 6, 7]),
                                      dict(slots=[2, 3, 10, 11],
                                           geometry=dict(accepted=True, crossing=44, strict_crossing=21))])
        pairs = [dict(a=a, b=b, candidates=20) for a, b in [(0, 1), (0, 8), (4, 7), (3, 10), (1, 11)]]
        header = dict(views=[{}]*12, pairs=pairs, walk=dict(loops=dict(attempts=[attempt])))
        result = measure(header, [[0, 1, 2], [8, 9, 10]])
        self.assertEqual([p.get("loop_trials") for p in result["pairs"]],
                         [None, ["1A"], ["1B1"], ["1B2"], None])
        self.assertEqual([(t["strict_crossing"], t["graph_accepted"]) for t in result["loop_trials"]],
                         [(35, True), (None, None), (21, None)])
        self.assertEqual(result["pairs"][1]["shared_tracks"], 0)
        self.assertEqual(result["cuts"][5]["crossing3"], 0)

    def test_unlisted_pairs_come_only_from_saved_measurements(self):
        # A and C share both a direct two-view track and a longer one through B.
        # The graph also tested an unsuccessful return to a different exposure.
        blocks = [[0, 4, 30, 8, 0]]
        header = dict(views=[{}]*7, pairs=[dict(a=0, b=1, verified_inliers=25)],
                      walk=dict(loops=None, track_graph=dict(accepted=False, blocks=blocks,
                                                             reason="Conflicting returns")))
        result = measure(header, [[0, 1, 2], [0, 2], [1, 3]])
        self.assertEqual(sorted(result["other_shared"]), [[0, 2, 2, 1], [1, 2, 1, 1], [1, 3, 1, 0]])
        self.assertEqual(result["summary"]["attempted_pairs"], 1)
        self.assertEqual(result["pairs"][0]["shared_tracks"], 1)
        self.assertEqual(result["track_blocks"], blocks)
        self.assertFalse(result["summary"]["track_graph"]["accepted"])

    def test_archive_keeps_source_time_distinct_from_position(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            images = root/"images"
            images.mkdir()
            samples = [11, 29, 31]
            names = [f"frame-{i:08d}" for i in samples]
            frames = [dict(name=name, images=[f"{name}-{s}.png" for s in (0, 1)]) for name in names]
            for f in frames:
                for image in f["images"]:
                    (images/image).write_bytes(mask_png((32, 32), bytes(1024)))
            spec = dict(width=32, height=32, frames=frames, sensors=[dict(model="mei")]*2)
            (root/"rig.json").write_text(json.dumps(spec))
            (root/"source.insv").write_bytes(b"synthetic")
            clocks = [[[s, i+10, [1, 30]] for s in (0, 1)] for i in samples]
            write_sidecar(root/"source-frames.json", spec, root/"source.insv", clocks)
            views = [dict(f, registered=True, r=[1,0,0,0,1,0,0,0,1], t=[-i,0,0])
                     for i, f in enumerate(frames)]
            report = dict(schema=2, model="rig", layout="separate", views=views, width=64, height=32,
                          sensors=spec["sensors"], pairs=[dict(a=0, b=2, candidates=4)], points=[track(0, 1, 2)])
            (root/"run.json").write_text(json.dumps(report))
            with Workspace(root/"project", create=True) as w:
                w.import_rig(root/"rig.json", images, run=root)
            result = match_map(root/"project")
            self.assertTrue(result["single_clock"])
            self.assertEqual(result["exposures"][0], (11, 21/30))
            self.assertEqual([(c["cut"], c["frame"], c["seconds"]) for c in result["cuts"]],
                             [(1, 29, 39/30), (2, 31, 41/30)])
            self.assertEqual(result["pairs"][0]["shared3"], 1)
