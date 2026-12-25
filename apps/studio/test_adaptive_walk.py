"""Checks for irreversible mistakes in adaptive measurement and reuse."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from scipy.spatial.transform import Rotation

from adaptive_walk import Retry, _insert, expand, remap, trim_duplicates
from long_walk import boundaries
from section_graph import align
from section_motion import observe
from test_section_graph import centers, view


class AdaptiveWalkTests(unittest.TestCase):
    def test_gyro_gauge_cancels_and_metric_priors_need_excitation(self):
        i = np.arange(160)
        t = i*.5
        r = Rotation.from_euler("y", .01*i).as_matrix()
        external = Rotation.from_euler("xy",[.7,.4]).as_matrix()
        lever = np.array([.02, 0., .01])
        for excited in [True, False]:
            path = np.column_stack([.15*t,.3*np.cos(t),np.sin(t/3)]) if excited else np.column_stack([t,0*t,0*t])
            accel = np.diff(path+r.transpose(0,2,1)@lever,n=2,axis=0)/.25
            force = np.einsum("nij,nj->ni",r[1:-1],accel+[0,9.81,0])
            m = dict(keyframes=i,times=t,rotations=r@external,key_forces=force,lever=lever)
            sections = [(a,[view(k,path[k]/1.7,j) for k in range(a,a+72)]) for j,a in enumerate((0,44,88))]
            obs = observe(sections,m,{})
            if excited:
                result = align(sections,observations=obs)
                np.testing.assert_allclose(centers(result),path,atol=1e-7)
            else:
                self.assertFalse(obs)

    def test_isolated_omission_requires_support_after_slot_numbers_change(self):
        f = list(range(0,600,2))
        rejected = dict(sections=[dict(accepted=False,start=0,count=180,missing=[80])])
        more, drop = expand(f,rejected,set(),False)
        self.assertEqual([o["frame"] for o in drop],[160])
        self.assertFalse(expand(f,rejected,set(),True)[1])
        r = Retry(None,[],None)
        r.frames = sorted(set(f+more)-{160})
        r.omitted = drop
        k = r.frames.index(159)
        report = dict(p95_deg=.12,tracks3=60000,pairs=[dict(a=k,b=k+1,shared_tracks=19)])
        with self.assertRaises(ValueError):
            r.validate(report)
        report["pairs"][0]["shared_tracks"] = 20
        r.validate(report)
        for unregistered in ([0],[4,5],list(range(20,180))):
            rejected["sections"][0]["missing"] = unregistered
            self.assertFalse(expand(f,rejected,set(),False)[1])

    def test_split_only_oversize_window_and_check_reuse_integrity(self):
        old = list(range(0,1600,2))
        new = sorted(old+list(range(1,220,2)))
        before = boundaries(len(old))
        edge = before[1][0]
        rows = [dict(accepted=True) for _ in before]
        rows[1] = dict(accepted=False,missing=[edge])
        plan,trimmed = trim_duplicates(before,rows,old)
        self.assertEqual(trimmed,{1:old[edge]})
        self.assertEqual(plan[1][0],edge+1)
        self.assertEqual(plan[0],before[0])
        rows[0]["accepted"] = False
        self.assertEqual(trim_duplicates(before,rows,old),(before,{}))
        after = remap(before,old,new)
        self.assertGreater(len(after),len(before))
        self.assertTrue(all(b-a<=256 for a,b in after))
        for (a,b),(x,y) in zip(before[1:],after[-len(before)+1:],strict=True):
            self.assertEqual(old[a:b],new[x:y])
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            r = Retry(root,[],None)
            r.begin(old,dict(solves=[]))
            config = root/"config"
            config.write_bytes(b"settings and mask hash")
            def solve(config,out,rig,budget):
                out.mkdir()
                (out/"run.json").write_bytes(b"verified")
                return 0
            r.invoke(config,root/"first",5,solve,"section")
            # Two consumers of the first report must count just one native
            # invocation. Never accept a different budget as an early result.
            initial = r.row["solves"][-1]
            r.early.append(initial)
            r.begin(old,dict(solves=[]))
            self.assertFalse(r.invoke(config,root/"checked",5,None,"section")[1])
            self.assertEqual(r.row["solves"][-1]["early_s"],initial["seconds"])
            r.early.append(initial)
            with self.assertRaises(ValueError):
                r.invoke(config,root/"wrong",12,None,"section")
            r.begin(new,dict(solves=[]))
            self.assertTrue(r.invoke(config,root/"second",5,None,"section")[1])
            self.assertFalse(r.invoke(config,root/"wide",12,solve,"section")[1])
            (root/"first/run.json").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                r.invoke(config,root/"third",5,None,"section")

    def test_omission_retains_the_original_images_and_mask_history(self):
        from source_frames import write_sidecar
        from workspace import Workspace, encode, mask_png

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            video = root/"original.insv"
            video.write_bytes(b"mock recording identity")
            frames = [dict(name=f"frame-{i:08d}", images=[f"frame-{i:08d}-{j}.png" for j in range(2)])
                      for i in range(5)]
            images = root/"images"
            images.mkdir()
            black = bytes(32*32)
            for frame in frames:
                for name in frame["images"]:
                    (images/name).write_bytes(mask_png((32,32),black))
            spec = dict(frames=frames,width=32,height=32,sensors=[dict(model="mei")]*2)
            write_sidecar(root/"source-frames.json",spec,video,
                          [[[j,i,[1,30]] for j in range(2)] for i in range(5)])
            rig = root/"rig.json"
            rig.write_bytes(encode(spec))
            with Workspace(root/"project",create=True) as w:
                w.import_rig(rig,images)
                w.edit(0,3,{0:black})
                w.edit(1,4,{1:black})
                with self.assertRaises(ValueError):
                    w.omit(2,[dict(frame=1),dict(frame=2)])
                rev = w.omit(2,[dict(frame=2,reason="unregistered")])
                self.assertEqual([r[0]["frame"] for r in w.capture(rev)["lenses"]],[0,1,3,4])
                self.assertEqual(w.mask(rev,2,1),black)
                self.assertEqual(w.mask(w.revision(2),2,0),black)
                w.verify(2)
                w.verify(3)

                # The retry publishes a new selection while the old
                # frame and both revisions of its masks remain readable.
                def probe(path, indices):
                    return [[[j,i,[1,30]] for j in range(2)] for i in indices]

                def extract(path, out, indices, size, decoder):
                    out.mkdir()
                    f = dict(name="frame-00000005",images=["frame-00000005-0.png","frame-00000005-1.png"])
                    for name in f["images"]:
                        (out/name).write_bytes(mask_png((32,32),black))
                    return [f], probe(path,indices)

                dest = root/"attempt"
                dest.mkdir()
                args = SimpleNamespace(source=video,decoder="cpu",mask="none")
                with patch("adaptive_walk.extract_extra",extract), patch("source_frames._probe",probe):
                    self.assertEqual(_insert(args,w,[0,1,3,4],[5],dest,{}),[0,1,3,4,5])
                    self.assertEqual(w.mask(w.revision(4),2,1),black)
                    w.verify(4)
