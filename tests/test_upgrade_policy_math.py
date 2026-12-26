import unittest

from app.core.upgrade_menu import RESOURCE_DARK, RESOURCE_ELIXIR, RESOURCE_GOLD, SECTION_OTHER, UpgradeRow
from app.core.upgrade_policy import MODE_MAXER, MODE_RUSHER, ORDER_CHEAPEST, ORDER_PRICIEST, UpgradePolicy, can_pay, choose_upgrade


def row(label, cost, resource, section=SECTION_OTHER, affordable=True):
    return UpgradeRow(label, section, cost, resource, affordable, (100, 100), 100)


class UpgradePolicyMathTests(unittest.TestCase):
    def setUp(self):
        self.resources = (1_000_000, 2_000_000, 200_000)
        self.policy = UpgradePolicy(mode=MODE_MAXER, reserve_builders=1, gold_attack_buffer=50_000)

    def test_gold_attack_buffer_is_reserved_exactly(self):
        self.assertTrue(can_pay(row('Cannon', 950_000, RESOURCE_GOLD), self.resources, self.policy))
        self.assertFalse(can_pay(row('Cannon', 950_001, RESOURCE_GOLD), self.resources, self.policy))

    def test_elixir_and_dark_do_not_use_the_gold_attack_buffer(self):
        self.assertTrue(can_pay(row('Laboratory', 2_000_000, RESOURCE_ELIXIR), self.resources, self.policy))
        self.assertTrue(can_pay(row('Barbarian King', 200_000, RESOURCE_DARK), self.resources, self.policy))

    def test_free_builders_must_be_strictly_above_reserve(self):
        rows = [row('Cannon', 100_000, RESOURCE_GOLD)]
        self.assertIsNone(choose_upgrade(rows, self.resources, 1, self.policy))
        self.assertIsNotNone(choose_upgrade(rows, self.resources, 2, self.policy))
        self.assertIsNone(choose_upgrade(rows, self.resources, None, self.policy))

    def test_maxer_never_chooses_town_hall(self):
        rows = [
            row('Town Hall', 900_000, RESOURCE_GOLD),
            row('Cannon', 100_000, RESOURCE_GOLD),
        ]
        pick = choose_upgrade(rows, self.resources, 2, self.policy)
        self.assertEqual(pick.label, 'Cannon')

    def test_rusher_prefers_affordable_town_hall(self):
        rows = [
            row('Town Hall', 900_000, RESOURCE_GOLD),
            row('Cannon', 100_000, RESOURCE_GOLD),
        ]
        policy = UpgradePolicy(mode=MODE_RUSHER, reserve_builders=1, gold_attack_buffer=50_000)
        pick = choose_upgrade(rows, self.resources, 2, policy)
        self.assertEqual(pick.label, 'Town Hall')

    def test_priciest_order_uses_highest_cost_and_dark_elixir_priority(self):
        rows = [
            row('Gold building', 940_000, RESOURCE_GOLD),
            row('Hero', 150_000, RESOURCE_DARK),
        ]
        policy = UpgradePolicy(mode=MODE_MAXER, reserve_builders=1, gold_attack_buffer=50_000, order=ORDER_PRICIEST)
        pick = choose_upgrade(rows, self.resources, 2, policy)
        self.assertEqual(pick.label, 'Hero')

    def test_cheapest_order_uses_smallest_numeric_cost(self):
        rows = [
            row('Hero', 150_000, RESOURCE_DARK),
            row('Cannon', 100_000, RESOURCE_GOLD),
        ]
        policy = UpgradePolicy(mode=MODE_MAXER, reserve_builders=1, gold_attack_buffer=50_000, order=ORDER_CHEAPEST)
        pick = choose_upgrade(rows, self.resources, 2, policy)
        self.assertEqual(pick.label, 'Cannon')


if __name__ == '__main__':
    unittest.main()
