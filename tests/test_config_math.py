import unittest

from app.config import ASPECT_16_9, ASPECT_16_10, Config, resolve_aspect_key


class ConfigMathTests(unittest.TestCase):

    def test_aspect_resolution(self):
        self.assertEqual(resolve_aspect_key(2560, 1440), ASPECT_16_9)
        self.assertEqual(resolve_aspect_key(2560, 1600), ASPECT_16_10)
        self.assertIsNone(resolve_aspect_key(1000, 1000))
        self.assertIsNone(resolve_aspect_key(0, 1000))

    def test_coordinate_scaling_uses_independent_xy_ratios(self):
        cfg = Config()
        old = (cfg.aspect_key, cfg.ref_width, cfg.ref_height, cfg.width, cfg.height)
        try:
            cfg._apply_aspect(ASPECT_16_9)
            cfg.set_target_size(1280, 720)
            self.assertEqual(cfg.scale_factors(), (0.5, 0.5))
            self.assertEqual(cfg.scale_point([100, 201]), [50, 100])
            self.assertEqual(cfg.scale_scalar(21), 10)
        finally:
            cfg._apply_aspect(old[0])
            cfg.width = old[3]
            cfg.height = old[4]


if __name__ == '__main__':
    unittest.main()
