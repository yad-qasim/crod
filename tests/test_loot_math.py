import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app.core.bot import Bot, loot_gate_allows


class LootMathTests(unittest.TestCase):
    def _bot(self, readings):
        bot = Bot.__new__(Bot)
        bot._read_hud_triplet_stable = Mock(side_effect=readings)
        bot._loot_totals = (0, 0, 0)
        bot._loot_prev_resources = (1_000_000, 1_000_000, 10_000)
        bot._loot_callback = None
        bot._loot_session_start_mono = 0
        bot._suppress_loot_negative_error_once = False
        return bot

    def test_plausible_positive_deltas_accumulate(self):
        bot = self._bot([(1_500_000, 1_200_000, 12_000)])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (500_000, 200_000, 2_000))
        self.assertEqual(bot._loot_prev_resources, (1_500_000, 1_200_000, 12_000))

    def test_negative_delta_does_not_subtract_from_session_loot(self):
        bot = self._bot([(500_000, 1_200_000, 12_000)])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (0, 0, 0))
        self.assertEqual(bot._loot_prev_resources, (500_000, 1_200_000, 12_000))

    def test_double_stacked_star_bonus_gain_remains_plausible(self):
        bot = self._bot([(5_200_000, 1_200_000, 12_000)])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (4_200_000, 200_000, 2_000))
        self.assertEqual(bot._loot_prev_resources, (5_200_000, 1_200_000, 12_000))

    def test_implausible_ocr_gain_is_discarded_but_baseline_refreshes(self):
        bot = self._bot([(6_500_000, 1_200_000, 12_000)])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (0, 0, 0))
        self.assertEqual(bot._loot_prev_resources, (6_500_000, 1_200_000, 12_000))

    def test_unstable_read_keeps_previous_baseline(self):
        bot = self._bot([None])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (0, 0, 0))
        self.assertEqual(bot._loot_prev_resources, (1_000_000, 1_000_000, 10_000))

    def test_storage_pin_requires_repeated_identical_reads(self):
        bot = self._bot([(1_000_000, 1_000_000, 10_000),
                         (1_000_000, 1_000_000, 10_000),
                         (1_200_000, 1_000_000, 10_000)])
        bot._gold_same_reads = 0
        bot._elixir_same_reads = 0
        bot._gold_pinned = False
        bot._elixir_pinned = False
        bot._loot_snapshot_before_attack()
        self.assertFalse(bot._gold_pinned)
        bot._loot_snapshot_before_attack()
        self.assertTrue(bot._gold_pinned)
        self.assertTrue(bot._elixir_pinned)
        bot._loot_snapshot_before_attack()
        self.assertFalse(bot._gold_pinned)
        self.assertTrue(bot._elixir_pinned)

    def test_loot_gate_requires_verified_available_loot(self):
        self.assertTrue(loot_gate_allows((600_000, 500_000, 0), 1_000_000))
        self.assertFalse(loot_gate_allows((600_000, 399_999, 0), 1_000_000))
        self.assertFalse(loot_gate_allows(None, 1_000_000))
        self.assertTrue(loot_gate_allows(None, 0))
        self.assertTrue(loot_gate_allows(None, 'not-a-number'))
        self.assertFalse(loot_gate_allows(('bad', 500_000, 0), 1_000_000))

    def test_available_loot_requires_two_matching_reads(self):
        bot = Bot.__new__(Bot)
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        bot.window = Mock()
        bot.window.screenshot.return_value = frame
        bot.stop_event = threading.Event()
        bot._update_config_size = lambda _frame: None
        parses = [None, (500_000, 600_000, 0), (500_000, 600_000, 0)]
        with patch('app.core.bot.VisionService.extract_grouped_numbers_in_region', return_value=['group']), patch('app.core.bot.VisionService.parse_available_loot_triplet', side_effect=parses) as parse:
            self.assertEqual(bot._read_available_loot(), (500_000, 600_000, 0))
            self.assertEqual(parse.call_count, 3)

    def test_available_loot_rejects_reads_that_never_agree(self):
        bot = Bot.__new__(Bot)
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        bot.window = Mock()
        bot.window.screenshot.return_value = frame
        bot.stop_event = threading.Event()
        bot._update_config_size = lambda _frame: None
        parses = [(500_000, 600_000, 0), (500_001, 600_000, 0), (500_000, 600_001, 0), (500_002, 600_000, 0)]
        with patch('app.core.bot.VisionService.extract_grouped_numbers_in_region', return_value=['group']), patch('app.core.bot.VisionService.parse_available_loot_triplet', side_effect=parses):
            self.assertIsNone(bot._read_available_loot())


if __name__ == '__main__':
    unittest.main()
