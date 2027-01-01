"""Analytic controls for the independent translated-room scorer."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from check_splat import digest
from check_splat_geometry import check_reference, excess_contrast, render_view
from compare_splat_detail import broad_dots, compare, edge_agreement, edge_variation, excess_strokes, unsupported_dots


class TranslatedViews(unittest.TestCase):
    def test_compare_checks_the_pixels_used_for_training(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ('frames', 'masks', 'final'):
                (root/folder).mkdir()
            (root/'rig.json').write_text(json.dumps({'frames': [{'images': ['lens.png']}]}))
            path = root/'frames/lens.png'
            Image.new('RGB', (32, 32)).save(path)
            photo = dict(slot=0, lens=0, held_out=True, valid=64**2, image_sha256=digest(path))
            Image.new('RGB', (64, 64)).save(path)
            photo['training_image_sha256'] = digest(path)
            Image.new('L', (64, 64), 255).save(root/'masks/0-0.png')
            (root/'final/0-0.png').write_bytes(path.read_bytes())
            report = dict(photographs=[photo], final=dict(psnr_db=40))
            with patch('compare_splat_detail.matched', return_value=(report, report)):
                self.assertEqual(compare(root, root, root)['regularized']['dots_per_mp'], 0)
                del photo['training_image_sha256']
                with self.assertRaisesRegex(ValueError, 'Wrong reference'):
                    compare(root, root, root)

    def test_unmatched_diagonals_require_a_smooth_unmasked_reference(self):
        source = np.full((128, 128, 3), .5)
        valid = np.ones(source.shape[:2], bool)
        y, x = np.indices(valid.shape)
        for d in (x-y, x+y-127):
            render = source + (.22*np.exp(-d*d/5))[..., None]
            area, count, diagonal = excess_strokes(source, render, valid)
            self.assertEqual(area, 84**2)
            self.assertGreater(diagonal, 0)
            self.assertEqual(count, diagonal)
            self.assertEqual(excess_strokes(render, render, valid)[1:], (0, 0))
            self.assertEqual(excess_strokes(source, render, np.abs(d) > 12)[1:], (0, 0))
        vertical = source + (.22*np.exp(-(x-64)**2/5))[..., None]
        _, count, diagonal = excess_strokes(source, vertical, valid)
        self.assertGreater(count, 0)
        self.assertEqual(diagonal, 0)
        self.assertEqual(excess_strokes(source, source + .25, valid)[1:], (0, 0))
        self.assertEqual(excess_strokes(source, vertical, ~valid), (0, 0, 0))

    def test_broad_peaks_survive_area_averaging_but_not_masks(self):
        source = np.full((128, 127, 3), .4)
        render = source.copy()
        valid = np.ones(source.shape[:2], bool)
        y, x = np.indices(valid.shape)
        for row, col in [(40, 40), (40, 70), (70, 40)]:
            render += .22*np.exp(-((x-col)**2+(y-row)**2)/32)[..., None]
        self.assertEqual(unsupported_dots(render, source)[1:], (0, 0))
        self.assertEqual(broad_dots(render, source, valid), (90**2, 3, 3))
        self.assertEqual(broad_dots(render, render, valid)[1:], (0, 0))
        valid[39, 39] = False
        self.assertEqual(broad_dots(render, source, valid)[1:], (2, 0))

    def test_edge_variation_separates_a_ragged_contour_from_a_straight_edge(self):
        photo = np.zeros((100, 100, 3))
        photo[:, 50:] = .8
        valid = np.ones(photo.shape[:2], bool)
        count, along, across = edge_variation(photo, valid)
        self.assertGreater(count, 0)
        self.assertAlmostEqual(along, 0.)
        self.assertGreater(across, 0.)
        photo[::4, 48:50] = .8
        n, ripple, _ = edge_variation(photo, valid)
        self.assertGreater(n, 0)
        self.assertGreater(ripple/n, .005)
        self.assertEqual(edge_variation(photo, ~valid), (0, 0, 0))

    def test_edges_credit_a_pixel_shift_but_penalize_missing_or_reversed_detail(self):
        photo = np.zeros((32, 40, 3))
        photo[:, 18:] = .8
        valid = np.ones(photo.shape[:2], bool)
        hit, gt, match, output = edge_agreement(photo, np.roll(photo, 1, 1), valid)
        self.assertGreater(gt, 0)
        self.assertAlmostEqual(hit, gt)
        self.assertAlmostEqual(match, output)
        for erased in (1-photo, photo*0):
            hit, gt, match, _ = edge_agreement(photo, erased, valid)
            self.assertGreater(gt, 0)
            self.assertEqual(hit + match, 0)

    def test_clustered_islands_require_unmatched_same_sign_extrema(self):
        photo = np.full((96, 96, 3), .5)
        image = photo.copy()
        image[24, 22:24] = .8
        image[29, 28] = .15
        image[36, 20] = .8
        image[80, 60] = .2
        self.assertEqual(unsupported_dots(image, photo), (84**2, 4, 3))
        self.assertEqual(unsupported_dots(image, image), (84**2, 0, 0))
        photo[28, 29] = .85  # opposite polarity
        self.assertEqual(unsupported_dots(image, photo)[1:], (4, 3))
        photo[28, 29] = .4
        self.assertEqual(unsupported_dots(image, photo)[1:], (3, 0))
        mask = np.ones((96, 96), bool)
        mask[:40, :] = False
        self.assertEqual(unsupported_dots(image, photo, mask)[1:], (1, 0))

    def test_single_splat_and_empty_view(self):
        check_reference()

    def test_opaque_center_does_not_corrupt_other_rays(self):
        # The first pixel in a 2x2 view is exactly on the splat center.
        center = np.array([[-.9375, -.9375, 3.]])
        scene = center, np.eye(3)[None]*.1, np.ones(1), np.ones_like(center)
        walls = np.zeros((6, 800, 800), dtype=np.uint8)
        view = render_view(scene, np.zeros(3), np.array([0., 0., 1.]), walls, 2)
        self.assertTrue(np.isfinite(view.metrics).all())
        self.assertEqual(view.layers[0, 0, 1], 0.)
        self.assertGreater(view.layers[1, 1, 1], .9)

    def test_high_opacity_sites_can_hide_gaps_at_one_resolution(self):
        # One white splat per coarse pixel center on a white wall at z = 3 m.
        # Change only the tangential radius in units of the coarse pixel pitch.
        side = 16
        pitch = 3/(.8*side)
        y, x = (np.indices((side, side)) + .5 - side/2)*pitch
        centers = np.column_stack([x.ravel(), y.ravel(), np.full(side**2, 3.)])
        walls = np.full((6, 800, 800), 255, dtype=np.uint8)

        def wall(sigma, resolution):
            axes = np.tile(np.diag([sigma, sigma, .005])*pitch, (len(centers), 1, 1))
            scene = centers, axes, np.full(len(centers), .98), np.ones_like(centers)
            return render_view(scene, np.zeros(3), np.array([0., 0., 1.]), walls, resolution)

        coarse = wall(.08, side)
        dots = wall(.08, 4*side)
        continuous = wall(.8, 4*side)
        for view in (coarse, continuous):
            self.assertEqual(view.metrics[3], 0.)
            self.assertLess(view.metrics[4], .0001)  # Above 40 dB.
            self.assertLess((excess_contrast(view.color, view.photo) > .1).mean(), .01)
            self.assertEqual(unsupported_dots(view.color, view.photo)[1:], (0, 0))
        self.assertEqual(dots.metrics[3], 1.)
        self.assertGreater(dots.metrics[2], .8)
        self.assertGreater((excess_contrast(dots.color, dots.photo) > .1).mean(), .7)
        self.assertGreater(unsupported_dots(dots.color, dots.photo)[2], 100)

    def test_only_extra_contrast_counts_at_edges_and_thin_lines(self):
        photo = np.zeros((8, 12))
        photo[:, 5] = 1.
        color = np.repeat(photo[:, :, None], 3, axis=2)
        np.testing.assert_array_equal(excess_contrast(color, photo), 0.)
        color[:, 9] = .75
        color[0, 0, 1] = 1.
        expected = np.zeros_like(photo)
        expected[:, 8:11] = .75
        expected[0, :2] = expected[1, 0] = 1.
        np.testing.assert_array_equal(excess_contrast(color, photo), expected)
        np.testing.assert_array_equal(excess_contrast(1-color, 1-photo), expected)

    def test_translated_half_pixel_ray_and_both_sides_of_wall(self):
        # Put two layers on one ray, just above a strip boundary. The texture
        # is linear in world X so the nine samples average to the center value.
        side, x, y = 104, 60, 47
        eye = np.array([.2, -.3, .1])
        ray = np.r_[(np.array([x, y]) + .5 - side/2)/(.8*side), 1.]
        depth = 3 - eye[2]
        centers = eye + np.array([depth+.25, depth-.25])[:, None]*ray
        scene = centers, np.tile(.03*np.eye(3), (2, 1, 1)), np.array([.8, .75]), np.ones((2, 3))
        walls = np.zeros((6, 800, 800))
        walls[5] = np.arange(800)[:, None]/4
        view = render_view(scene, eye, np.array([0., 0., 1.]), walls, side)
        self.assertAlmostEqual(view.photo[y, x], (eye[0] + depth*ray[0] + 3)*132/4/255)
        np.testing.assert_allclose(view.layers[y, x], [.75, .05, .2], atol=1e-12)
        np.testing.assert_allclose(view.color[y, x], .95, atol=1e-12)
        np.testing.assert_allclose(view.layers[y-1, x], view.layers[y+1, x], atol=1e-12)
        np.testing.assert_array_equal(view.layers[-1, -1], [0., 1., 0.])


if __name__ == '__main__':
    unittest.main()
