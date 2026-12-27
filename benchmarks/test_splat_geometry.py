"""Analytic controls for the independent translated-room scorer."""
import unittest

import numpy as np

from check_splat_geometry import check_reference, excess_contrast, render_view


class TranslatedViews(unittest.TestCase):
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
        self.assertEqual(dots.metrics[3], 1.)
        self.assertGreater(dots.metrics[2], .8)
        self.assertGreater((excess_contrast(dots.color, dots.photo) > .1).mean(), .7)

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
