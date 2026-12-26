import unittest
from unittest.mock import patch

import numpy as np

from app.core.village_state import plausible_hud_triplet, read_hud_triplet_stable


class VillageStateMathTests(unittest.TestCase):
    def test_hud_plausibility_rejects_ocr_digit_explosions(self):
        self.assertFalse(plausible_hud_triplet((0, 115_000_000, 0)))
        self.assertFalse(plausible_hud_triplet((61_000_000, 0, 0)))
        self.assertFalse(plausible_hud_triplet((0, 0, 1_000_001)))
        self.assertTrue(plausible_hud_triplet((24_000_000, 24_000_000, 500_000)))
        self.assertTrue(plausible_hud_triplet((0, 0, 0)))

    def test_stable_hud_rejects_repeated_implausible_reads_then_accepts_valid_agreement(self):
        frame = np.zeros((10, 10, 3), dtype=np.uint8)
        values = [
            (0, 115_000_000, 0),
            (0, 115_000_000, 0),
            (20_000_000, 19_000_000, 300_000),
            (20_000_000, 19_000_000, 300_000),
        ]
        with patch('app.core.village_state.VisionService.extract_top_right_hud_numbers', return_value=['group']), \
             patch('app.core.village_state.VisionService.parse_hud_resources_triplet', side_effect=values):
            self.assertEqual(
                read_hud_triplet_stable(lambda: frame, lambda _s: False),
                (20_000_000, 19_000_000, 300_000),
            )

    def test_stable_hud_returns_none_when_only_implausible_reads_repeat(self):
        frame = np.zeros((10, 10, 3), dtype=np.uint8)
        with patch('app.core.village_state.VisionService.extract_top_right_hud_numbers', return_value=['group']), \
             patch('app.core.village_state.VisionService.parse_hud_resources_triplet', return_value=(0, 115_000_000, 0)):
            self.assertIsNone(read_hud_triplet_stable(lambda: frame, lambda _s: False, attempts=3))


if __name__ == '__main__':
    unittest.main()
