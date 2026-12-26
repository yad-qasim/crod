import datetime as dt
import unittest

from app.ui.qt.pages.stats import _fmt_duration, _fmt_num, _totals, sessions_within_days


class StatsMathTests(unittest.TestCase):

    def test_sessions_within_days_includes_exactly_requested_calendar_window(self):
        today = dt.date(2026, 12, 26)
        sessions = [
            {'date': '2026-12-26'},
            {'date': '2026-12-20'},
            {'date': '2026-12-19'},
        ]
        self.assertEqual(len(sessions_within_days(sessions, today, 7)), 2)
        self.assertEqual(len(sessions_within_days(sessions, today, 8)), 3)

    def test_totals_sum_numeric_fields(self):
        sessions = [
            {'seconds': 60, 'battles': 2, 'walls': 3, 'gold': 1000, 'elixir': 2000, 'dark_elixir': 30},
            {'seconds': 120, 'battles': 4, 'walls': 5, 'gold': 3000, 'elixir': 4000, 'dark_elixir': 70},
        ]
        self.assertEqual(_totals(sessions), {
            'sessions': 2, 'seconds': 180, 'battles': 6, 'walls': 8,
            'gold': 4000, 'elixir': 6000, 'dark_elixir': 100,
        })

    def test_compact_formatting(self):
        self.assertEqual(_fmt_num(999), '999')
        self.assertEqual(_fmt_num(10_000), '10k')
        self.assertEqual(_fmt_num(4_250_000), '4.3M')
        self.assertEqual(_fmt_duration(0), '0h00m')
        self.assertEqual(_fmt_duration(3_660), '1h01m')


if __name__ == '__main__':
    unittest.main()
