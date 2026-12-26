import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from app.ui.qt.bot_controller import BotController
from app.ui.qt.pages.run import RunPage


class RunPageModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_multi_run_disables_single_player_until_maxed_mode(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            page = RunPage(BotController('test'), lambda _page: None)
            page._until_maxed.setChecked(True)
            page._multi_run.setChecked(True)
            self.assertFalse(page._until_maxed.isChecked())
            self.assertFalse(page._until_maxed.isEnabled())
            self.assertTrue(page._minutes_spin.isEnabled())
            page.deleteLater()

    def test_taskbar_stop_also_stops_an_idle_gap_in_daily_schedule(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            page = RunPage(BotController('test'), lambda _page: None)
            page._controller.is_running = mock.Mock(return_value=False)
            page._controller.is_scheduled_running = mock.Mock(return_value=True)
            page._controller.stop = mock.Mock()
            page.request_stop_from_taskbar()
            page._controller.stop.assert_called_once_with()
            page.deleteLater()

    def test_normal_start_launches_game_off_the_ui_thread(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            controller = BotController('test')
            controller.start = mock.Mock()
            page = RunPage(controller, lambda _page: None)
            page._until_maxed.setChecked(False)
            with (mock.patch('app.services.game_window.ensure_coc_open', return_value=True) as ensure,
                  mock.patch('app.ui.qt.pages.run.check_game_window_aspect_for_start', return_value=True)):
                page.start_bot()
                self.assertTrue(page._launch_pending)
                self.assertFalse(page._btn_start.isEnabled())
                page._launch_thread.join(2)
                self.assertFalse(page._launch_thread.is_alive())
                QApplication.processEvents()
                ensure.assert_called_once()
                controller.start.assert_called_once()
                self.assertEqual(controller.start.call_args.kwargs['minutes'], page._minutes_spin.value())
            page.deleteLater()


if __name__ == '__main__':
    unittest.main()
