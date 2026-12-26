import unittest
from unittest.mock import Mock

import numpy as np

from app.core.strategies import AttackStrategy


class StrategyGeometryTests(unittest.TestCase):
    def test_arc_through_three_points_preserves_endpoints_and_midpoint(self):
        left = (100.0, 100.0)
        top = (200.0, 40.0)
        right = (300.0, 100.0)
        pts = AttackStrategy._sample_arc_through_three((left, top, right), 11)
        self.assertEqual(len(pts), 11)
        self.assertEqual(pts[0], (100, 100))
        self.assertEqual(pts[-1], (300, 100))
        self.assertLessEqual(abs(pts[5][0] - 200), 1)
        self.assertLessEqual(abs(pts[5][1] - 40), 1)

    def test_point_in_polygon_even_odd_rules(self):
        poly = [(0, 0), (100, 0), (100, 100), (0, 100)]
        self.assertTrue(AttackStrategy._point_in_polygon(50, 50, poly))
        self.assertFalse(AttackStrategy._point_in_polygon(150, 50, poly))
        self.assertFalse(AttackStrategy._point_in_polygon(50, 50, poly[:2]))

    def test_horizontal_line_fraction_is_measured_from_bottom(self):
        self.assertEqual(AttackStrategy._earthquake_horizontal_y(101, 0, 10), 100)
        self.assertEqual(AttackStrategy._earthquake_horizontal_y(101, 10, 10), 0)
        self.assertEqual(AttackStrategy._earthquake_horizontal_y(101, 5, 10), 50)

    def test_polyline_distance_interpolates_across_segments(self):
        vertices = [(0, 0), (30, 0), (30, 40)]
        self.assertEqual(AttackStrategy._point_on_polyline_at_distance(vertices, 15), (15.0, 0.0))
        self.assertEqual(AttackStrategy._point_on_polyline_at_distance(vertices, 45), (30.0, 15.0))
        self.assertEqual(AttackStrategy._point_on_polyline_at_distance(vertices, 999), (30.0, 40.0))

    def test_even_diamond_slots_reserve_top_without_losing_deploy_count(self):
        strategy = AttackStrategy.__new__(AttackStrategy)
        strategy.config = Mock()
        strategy.config.scale_scalar.return_value = 20
        points = {'left': (0, 50), 'top': (50, 0), 'right': (100, 50)}
        strategy._point = lambda corner: points[corner]
        frame = np.zeros((100, 120, 3), dtype=np.uint8)
        normal = strategy._even_diamond_top_perimeter_points(frame, 4)
        reserved = strategy._even_diamond_top_perimeter_points(frame, 4, reserve_top_corner_slot=True)
        self.assertEqual(len(normal), 4)
        self.assertEqual(len(reserved), 4)
        self.assertTrue(all(0 <= x < 120 and 0 <= y < 100 for x, y in normal + reserved))


if __name__ == '__main__':
    unittest.main()
