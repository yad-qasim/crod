import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from app.ui.qt.pages.settings import SettingsPage
from app.utils.profile_settings_store import ProfileSettings, load_profile_settings, save_profile_settings


class SettingsPageTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_fractional_money_values_round_trip_through_the_ui(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            save_profile_settings(ProfileSettings(wall_upgrade_threshold_m=3.5, wall_cost_m=4.5, min_loot_m=1.5))
            page = SettingsPage()
            self.assertEqual(page._wall_threshold.value(), 3.5)
            self.assertEqual(page._wall_cost.value(), 4.5)
            self.assertEqual(page._min_loot.value(), 1.5)
            page._wall_threshold.setValue(2.5)
            page._min_loot.setValue(0.5)
            page._on_save()
            saved = load_profile_settings()
            self.assertEqual(saved.wall_upgrade_threshold_m, 2.5)
            self.assertEqual(saved.min_loot_m, 0.5)
            save_profile_settings(ProfileSettings(wall_upgrade_threshold_m=25.0))
            self.assertEqual(load_profile_settings().wall_upgrade_threshold_m, 25.0)
            page.deleteLater()


if __name__ == '__main__':
    unittest.main()
