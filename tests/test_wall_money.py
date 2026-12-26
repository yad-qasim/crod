import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from app.core.bot import Bot
from app.core.wall_money import (
    millions_to_units,
    normalize_wall_cost_digits,
    resource_can_pay,
    valid_resource_amount,
    wallet_can_afford,
    wall_threshold_reached,
)
from app.services.vision import VisionService


class WallMoneyMathTests(unittest.TestCase):
    def test_millions_conversion_rounds_instead_of_truncating_floats(self):
        self.assertEqual(millions_to_units(4.0), 4_000_000)
        self.assertEqual(millions_to_units(5.6), 5_600_000)
        self.assertEqual(millions_to_units(4.3), 4_300_000)
        self.assertEqual(millions_to_units(0.1), 100_000)
        self.assertEqual(millions_to_units(0), 0)

    def test_threshold_is_trigger_not_cost_or_equality_gate(self):
        self.assertTrue(wall_threshold_reached(3_000_000, 0, 3_000_000))
        self.assertTrue(wall_threshold_reached(3_100_000, 0, 3_000_000))
        self.assertTrue(wall_threshold_reached(0, 3_100_000, 3_000_000))
        self.assertFalse(wall_threshold_reached(2_999_999, 0, 3_000_000))
        self.assertFalse(wall_threshold_reached(20_000_000, 20_000_000, 0))
        self.assertFalse(wall_threshold_reached(None, None, 3_000_000))

    def test_cost_affordability_requires_verified_money_and_cost(self):
        self.assertTrue(resource_can_pay(4_000_000, 4_000_000))
        self.assertTrue(resource_can_pay(4_000_001, 4_000_000))
        self.assertFalse(resource_can_pay(3_999_999, 4_000_000))
        self.assertFalse(resource_can_pay(None, 4_000_000))
        self.assertFalse(resource_can_pay(10_000_000, 0))
        self.assertTrue(wallet_can_afford(0, 4_000_000, 4_000_000))
        self.assertFalse(wallet_can_afford(None, None, 4_000_000))

    def test_zero_is_valid_money_but_none_is_unknown(self):
        self.assertTrue(valid_resource_amount(0))
        self.assertTrue(valid_resource_amount(1))
        self.assertFalse(valid_resource_amount(None))

    def test_wall_cost_ocr_normalization(self):
        self.assertEqual(normalize_wall_cost_digits('4 000 000'), 4_000_000)
        self.assertEqual(normalize_wall_cost_digits('5,600,000'), 5_600_000)
        self.assertEqual(normalize_wall_cost_digits('34900000'), 3_490_000)
        self.assertEqual(normalize_wall_cost_digits('40000000'), 4_000_000)
        self.assertIsNone(normalize_wall_cost_digits('000'))
        self.assertIsNone(normalize_wall_cost_digits('wall'))

    def test_hud_parser_normalizes_glued_digits(self):
        self.assertEqual(VisionService.parse_loot_amount_from_grouped_text('34900000'), 3_490_000)
        self.assertEqual(VisionService.parse_loot_amount_from_grouped_text('4 000 000'), 4_000_000)
        self.assertIsNone(VisionService.parse_loot_amount_from_grouped_text('no digits'))

    def test_hud_triplet_uses_vertical_order_not_width(self):
        groups = [
            SimpleNamespace(text='90000', top=120, height=20),       # dark elixir
            SimpleNamespace(text='1234567', top=20, height=20),      # gold
            SimpleNamespace(text='7654321', top=70, height=20),      # elixir
        ]
        self.assertEqual(
            VisionService.parse_hud_resources_triplet(groups),
            (1_234_567, 7_654_321, 90_000),
        )


class WallTriggerTests(unittest.TestCase):
    def _bot(self, wallet):
        bot = Bot.__new__(Bot)
        frame = np.zeros((100, 100, 3), dtype=np.uint8)
        bot.window = Mock()
        bot.window.screenshot.return_value = frame
        bot._update_config_size = Mock()
        bot._read_hud_triplet_stable = Mock(return_value=wallet)
        return bot

    def _run_should_upgrade(self, bot):
        with patch.object(VisionService, 'find_active_hgoldfull', return_value=(None, None)), \
             patch.object(VisionService, 'find_active_helixirfull', return_value=(None, None)):
            return bot._should_upgrade_walls()

    def test_threshold_crossing_starts_wall_pass_even_when_cost_is_higher(self):
        bot = self._bot((3_100_000, 0, 0))
        bot._wall_upgrade_threshold = 3_000_000
        bot._wall_cost = 4_000_000
        self.assertTrue(self._run_should_upgrade(bot))

    def test_affordable_cost_alone_does_not_start_before_threshold(self):
        bot = self._bot((5_000_000, 0, 0))
        bot._wall_upgrade_threshold = 6_000_000
        bot._wall_cost = 4_000_000
        self.assertFalse(self._run_should_upgrade(bot))

    def test_zero_threshold_means_no_amount_trigger_without_full_storage(self):
        bot = self._bot((20_000_000, 20_000_000, 0))
        bot._wall_upgrade_threshold = 0
        bot._wall_cost = 4_000_000
        self.assertFalse(self._run_should_upgrade(bot))

    def test_unstable_wallet_read_does_not_trigger(self):
        bot = self._bot(None)
        bot._wall_upgrade_threshold = 3_000_000
        bot._wall_cost = 4_000_000
        self.assertFalse(self._run_should_upgrade(bot))


class WalletReadTests(unittest.TestCase):
    def test_wallet_zero_balances_are_valid_not_missing(self):
        bot = Bot.__new__(Bot)
        bot._read_hud_triplet_stable = Mock(return_value=(0, 0, 0))
        self.assertEqual(bot._read_wallet_stable(), [0, 0])

    def test_wallet_none_is_unknown(self):
        bot = Bot.__new__(Bot)
        bot._read_hud_triplet_stable = Mock(return_value=None)
        self.assertIsNone(bot._read_wallet_stable())


class WallBarSpendTests(unittest.TestCase):
    def _bot(self):
        bot = Bot.__new__(Bot)
        frame = np.zeros((1000, 1000, 3), dtype=np.uint8)
        bot.window = Mock()
        bot.window.screenshot.return_value = frame
        bot.stop_event = Mock()
        bot.stop_event.wait.return_value = False
        bot.input = Mock()
        bot.vision = Mock()
        bot.vision.find_words_ocr.return_value = [
            SimpleNamespace(text='wall', left=30, top=760, width=80, height=20),
        ]
        bot.config = Mock()
        points = {
            'wallupg_elixir': (700, 900),
            'wallupg_gold': (500, 900),
        }
        bot.config.get_point.side_effect = lambda key: points[key]
        bot._update_config_size = Mock()
        bot._wall_confirm_dialog = Mock(return_value='bought')
        bot._last_wall_resource = None
        return bot

    def test_wall_bar_never_spends_with_unknown_wallet(self):
        bot = self._bot()
        result = bot._wall_bar_upgrade(4_000_000, 4_000_000, (None, None))
        self.assertEqual(result, 'skip')
        bot.input.click.assert_not_called()
        bot._wall_confirm_dialog.assert_not_called()

    def test_wall_bar_spends_from_verified_affordable_resource(self):
        bot = self._bot()
        result = bot._wall_bar_upgrade(4_000_000, 4_000_000, (4_000_000, 0))
        self.assertEqual(result, 'bought')
        bot.input.click.assert_called_once_with(500, 900, pause=0.6, rand=False)
        self.assertEqual(bot._last_wall_resource, 'gold')
        bot._wall_confirm_dialog.assert_called_once_with(4_000_000)

    def test_wall_bar_reports_broke_only_with_verified_insufficient_wallet(self):
        bot = self._bot()
        result = bot._wall_bar_upgrade(4_000_000, 4_000_000, (3_999_999, 0))
        self.assertEqual(result, 'broke')
        bot.input.click.assert_not_called()


if __name__ == '__main__':
    unittest.main()
