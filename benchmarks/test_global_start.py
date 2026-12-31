"""A diagnostic replay must preserve all observed images and trusted priors."""
import unittest

from global_start import export, plan


class Retry(unittest.TestCase):
    def setUp(self):
        ids = [20, 21, 24, 32, 34, 36]
        self.route = [dict(frame=i, r=[1]*9, metric_t=[1]*3, relative_t=[2]*3) for i in ids]
        frames = [dict(name=f'frame-{i:08d}', images=[f'{i}-0.png', f'{i}-1.png']) for i in ids]
        self.rig = dict(frames=frames, walk_roll=True, layout='separate',
                        width=512, height=512, sensors=[dict(xi=2)]*2)
        self.pivot = dict(slot=4, resolved=23, consistent=4)
        self.rel = dict(status='unverified joint scale', weak_cuts=[1, 2, 3],
                        adjusted=dict(depth=dict(cut=2)),
                        joints=dict(disputed=1, profile=[self.pivot]))
        init = dict(status='disconnected poses', relative=self.rel)
        self.report = dict(views=[dict(f, registered=True) for f in frames],
                           sensors=self.rig['sensors'], width=1024, height=512,
                           layout='separate', roll_requests=10,
                           slam_route=dict(frames=ids, initialization=init))

    def test_one_probe_per_gap_cluster_and_no_fabricated_pose(self):
        decision = plan(self.rig, self.route, self.report)
        data = export(self.rig, self.route, decision)
        self.assertEqual(data['indices'], [20, 21, 22, 24, 32, 34, 36])
        self.assertEqual(data['rig']['frames'][2]['images'],
                         ['frame-00000022-0.png', 'frame-00000022-1.png'])
        candidate = data['candidate']
        self.assertFalse(candidate[2]['r'] or candidate[2]['metric_t'] or candidate[2].get('relative_t'))
        self.assertEqual(candidate[-2], self.route[-2])
        self.assertTrue(self.route[-1]['relative_t'])
        self.assertFalse(candidate[-1]['metric_t'] or candidate[-1]['relative_t'])
        self.assertEqual(candidate[-1]['r'], self.route[-1]['r'])
        for treatment, control in zip(candidate, data['control'], strict=True):
            self.assertEqual(treatment['r'], control['r'])
            self.assertFalse(control['relative_t'] or control['metric_t'])

    def test_no_resection_for_interior_dispute_or_accepted_start(self):
        self.rel['weak_cuts'] = [1]
        self.pivot['slot'] = 2
        self.assertEqual(plan(self.rig, self.route, self.report)['resect'], [])
        self.pivot['slot'] = 1
        self.rel.update(status='accepted', weak_cuts=[3])
        decision = plan(self.rig, self.route, self.report)
        self.assertEqual((decision['add'], decision['resect']), ([], []))

    def test_new_pair_inherits_prepared_masks_and_rejects_mixed_inputs(self):
        for frame in self.rig['frames']:
            frame['masks'] = frame['images']
        with self.assertRaisesRegex(ValueError, 'masks'):
            plan(self.rig, self.route, self.report)
        for view in self.report['views']:
            view['masks'] = view['images']
        decision = plan(self.rig, self.route, self.report)
        data = export(self.rig, self.route, decision)
        self.assertEqual(data['indices'][2], 22)
        for frame in data['rig']['frames']:
            self.assertEqual(frame['masks'], frame['images'])
        del self.rig['frames'][0]['masks']
        with self.assertRaisesRegex(ValueError, 'masks'):
            export(self.rig, self.route, decision)

    def test_early_failure_can_request_a_real_image_before_adjustment(self):
        self.rel.clear()
        self.rel.update(status='weak starting geometry', training=dict(cut=3))
        decision = plan(self.rig, self.route, self.report)
        self.assertEqual(decision['add'], [28])
        self.assertEqual(decision['resect'], [])
        for view in self.report['views'][3:]:
            view['registered'] = False
        self.assertEqual(plan(self.rig, self.route, self.report)['add'], [22, 28, 33])

    def test_stale_or_invalid_diagnostics(self):
        self.rel['weak_cuts'] = [0]
        with self.assertRaises(ValueError):
            plan(self.rig, self.route, self.report)
        self.rel['weak_cuts'] = []
        with self.assertRaises(ValueError):
            plan(self.rig, self.route, dict(self.report, roll_requests=0))
        self.report['slam_route']['frames'].reverse()
        with self.assertRaises(ValueError):
            plan(self.rig, self.route, self.report)


if __name__ == '__main__':
    unittest.main()
