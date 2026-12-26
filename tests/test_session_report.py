import os
import tempfile
import unittest
from unittest import mock

from app.utils.common import get_user_app_data_dir
from app.utils.session_report import read_sessions, totals_for
import datetime as dt


class SessionReportTests(unittest.TestCase):

    def test_read_sessions_sanitizes_corrupt_numeric_values(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            data_dir = get_user_app_data_dir()
            data_dir.mkdir(parents=True, exist_ok=True)
            path = data_dir / 'daily_report.jsonl'
            path.write_text(
                '{"date":"2026-12-26","seconds":"bad","battles":null,"walls":-2,"gold":"1200","elixir":5.0,"dark_elixir":{}}\n'
                'not-json\n'
                '{"date":123,"seconds":99}\n'
                '{"date":"2026-12-26","seconds":60,"battles":1,"walls":2,"gold":3000,"elixir":4000,"dark_elixir":50}\n',
                encoding='utf-8')

            sessions = read_sessions()
            self.assertEqual(len(sessions), 2)
            self.assertEqual(sessions[0]['seconds'], 0)
            self.assertEqual(sessions[0]['battles'], 0)
            self.assertEqual(sessions[0]['walls'], 0)
            self.assertEqual(sessions[0]['gold'], 1200)
            self.assertEqual(sessions[0]['elixir'], 5)
            self.assertEqual(sessions[0]['dark_elixir'], 0)

            totals = totals_for(dt.date(2026, 12, 26))
            self.assertEqual(totals['sessions'], 2)
            self.assertEqual(totals['seconds'], 60)
            self.assertEqual(totals['gold'], 4200)
            self.assertEqual(totals['elixir'], 4005)
            self.assertEqual(totals['dark_elixir'], 50)


if __name__ == '__main__':
    unittest.main()
