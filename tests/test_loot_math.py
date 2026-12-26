import unittest
from unittest.mock import Mock

from app.core.bot import Bot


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

    def test_implausible_ocr_gain_is_discarded_but_baseline_refreshes(self):
        bot = self._bot([(5_000_000, 1_200_000, 12_000)])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (0, 0, 0))
        self.assertEqual(bot._loot_prev_resources, (5_000_000, 1_200_000, 12_000))

    def test_unstable_read_keeps_previous_baseline(self):
        bot = self._bot([None])
        bot._loot_snapshot_before_attack()
        self.assertEqual(bot._loot_totals, (0, 0, 0))
        self.assertEqual(bot._loot_prev_resources, (1_000_000, 1_000_000, 10_000))


if __name__ == '__main__':
    unittest.main()
