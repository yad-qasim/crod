import os
import tempfile
import unittest
from unittest import mock

from app.utils.window_settings_store import (
    WindowSelection,
    clear_window_selection,
    get_window_selection_path,
    load_window_selection,
    save_window_selection,
)


class WindowSettingsStoreTests(unittest.TestCase):

    def test_missing_selection_returns_auto_detect_default(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            selection = load_window_selection()
            self.assertEqual(selection, WindowSelection())
            self.assertFalse(selection.is_set())

    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            selection = WindowSelection('Clash of Clans', 'top', 'CROSVM')
            save_window_selection(selection)
            self.assertEqual(load_window_selection(), selection)
            self.assertTrue(load_window_selection().is_set())

    def test_corrupt_json_returns_safe_default(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            get_window_selection_path().write_text('{broken json', encoding='utf-8')
            self.assertEqual(load_window_selection(), WindowSelection())

    def test_clear_window_selection_removes_saved_pin_and_tolerates_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            save_window_selection(WindowSelection('Clash of Clans'))
            path = get_window_selection_path()
            self.assertTrue(path.is_file())
            clear_window_selection()
            self.assertFalse(path.exists())
            clear_window_selection()


if __name__ == '__main__':
    unittest.main()
