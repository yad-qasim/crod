import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from app.ui.qt.bot_controller import BotController


class BotControllerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _controller(self):
        controller = BotController('test')
        controller._bot.start = mock.Mock(return_value=None)
        return controller

    def test_normal_bot_finish_emits_bot_finished(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            controller = self._controller()
            finished = []
            controller.botFinished.connect(finished.append)
            controller.start(method=1, minutes=1, star_bonus=False, ranked_fill=False,
                             upgrade_walls=False, multi_run_players=None)
            controller._bot_thread.join(2)
            QApplication.processEvents()
            self.assertEqual(finished, [None])

    def test_scheduled_block_finish_does_not_end_schedule_ui_state(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            controller = self._controller()
            finished = []
            controller.botFinished.connect(finished.append)
            controller.start(method=1, minutes=0, star_bonus=False, ranked_fill=False,
                             upgrade_walls=False, multi_run_players=None, _from_schedule=True)
            controller._bot_thread.join(2)
            QApplication.processEvents()
            self.assertEqual(finished, [])

    def test_stop_keeps_closing_scheduler_visible_until_thread_exits(self):
        controller = self._controller()
        scheduler = mock.Mock()
        scheduler.is_running.return_value = True
        controller._sched = scheduler
        controller.stop()
        scheduler.stop.assert_called_once_with()
        self.assertTrue(controller.is_scheduled_running())


if __name__ == '__main__':
    unittest.main()
