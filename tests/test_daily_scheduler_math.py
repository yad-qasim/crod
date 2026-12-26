import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

from app.core.daily_scheduler import (
    AWAKE_END_M,
    AWAKE_START_H,
    BLOCKS_HI,
    BLOCKS_LO,
    GAP_MIN_MINUTES,
    _rand_blocks,
    fmt_ampm,
    generate_plan,
    load_plan,
    valid_plan,
)
from app.core import daily_scheduler


class DailySchedulerMathTests(unittest.TestCase):

    def test_rand_blocks_preserves_total_within_integer_rounding(self):
        for total in (210, 300, 510, 540, 570):
            parts = _rand_blocks(total)
            self.assertIn(len(parts), (BLOCKS_LO, BLOCKS_HI))
            self.assertLessEqual(abs(sum(parts) - total), len(parts))
            self.assertTrue(all(p > 0 for p in parts))

    def test_generated_plan_stays_inside_awake_window_with_safe_gaps(self):
        day = dt.date(2026, 12, 26)
        day_start = dt.datetime.combine(day, dt.time())
        awake_start = day_start + dt.timedelta(hours=AWAKE_START_H)
        midnight = day_start + dt.timedelta(minutes=AWAKE_END_M)
        for _ in range(200):
            blocks = generate_plan(day)
            self.assertIn(len(blocks), (BLOCKS_LO, BLOCKS_HI))
            previous_end = None
            for start, end in blocks:
                self.assertGreaterEqual(start, awake_start)
                self.assertLessEqual(end, midnight)
                self.assertGreater(end, start)
                if previous_end is not None:
                    self.assertGreaterEqual((start - previous_end).total_seconds() / 60, GAP_MIN_MINUTES)
                previous_end = end

    def test_fmt_ampm_is_portable_and_correct(self):
        self.assertEqual(fmt_ampm(dt.time(0, 5)), '12:05 AM')
        self.assertEqual(fmt_ampm(dt.time(9, 7)), '9:07 AM')
        self.assertEqual(fmt_ampm(dt.time(12, 0)), '12:00 PM')
        self.assertEqual(fmt_ampm(dt.time(23, 47)), '11:47 PM')

    def test_legacy_overnight_persisted_plan_is_regenerated(self):
        day = dt.date(2026, 12, 26)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            from app.utils.common import get_user_app_data_dir
            data_dir = get_user_app_data_dir()
            data_dir.mkdir(parents=True, exist_ok=True)
            start = dt.datetime.combine(day, dt.time(3, 32))
            end = dt.datetime.combine(day, dt.time(5, 41))
            (data_dir / 'farm_schedule.json').write_text(json.dumps({
                'date': day.isoformat(),
                'blocks': [{'start': start.isoformat(), 'end': end.isoformat()}],
            }), encoding='utf-8')
            blocks = load_plan(day)
            self.assertTrue(valid_plan(blocks, day))
            self.assertTrue(all(start.hour >= AWAKE_START_H for start, _end in blocks))

    def test_failed_bot_retries_mid_block_with_a_small_cap(self):
        starts = []
        scheduler = daily_scheduler.DailyScheduler(
            lambda: starts.append(1), lambda: None, lambda: False)
        loop_waits = []
        mono_values = iter(range(0, 10_000, 31))

        def fake_wait(seconds):
            if seconds == 10:
                loop_waits.append(seconds)
                if len(loop_waits) >= 5:
                    scheduler._stop.set()
                    return True
            return False

        scheduler._wait = fake_wait
        end = dt.datetime.now() + dt.timedelta(minutes=60)
        with (mock.patch.object(daily_scheduler, 'coc_find', return_value=123),
              mock.patch.object(daily_scheduler, 'coc_ensure_visible', return_value=True),
              mock.patch.object(daily_scheduler, 'coc_close', return_value=None),
              mock.patch.object(daily_scheduler.time, 'monotonic', side_effect=lambda: next(mono_values))):
            scheduler._run_block(end)
        self.assertEqual(len(starts), 4)  # initial start + three bounded relaunches


if __name__ == '__main__':
    unittest.main()
