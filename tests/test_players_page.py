import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from app.ui.qt.pages.players import PlayersPage
from app.utils.player_list_store import PlayerEntry, load_players


class PlayersPageTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_move_row_swaps_adjacent_players_and_persists_order(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            page = PlayersPage()
            for name in ('Alpha', 'Bravo', 'Charlie'):
                page._add_row(PlayerEntry(name = name, enabled = True))

            page._move_row(page._rows[1], -1)
            self.assertEqual([row.to_entry().name for row in page._rows], ['Bravo', 'Alpha', 'Charlie'])
            self.assertEqual([p.name for p in load_players()], ['Bravo', 'Alpha', 'Charlie'])

            page._move_row(page._rows[1], 1)
            self.assertEqual([row.to_entry().name for row in page._rows], ['Bravo', 'Charlie', 'Alpha'])
            self.assertEqual([p.name for p in load_players()], ['Bravo', 'Charlie', 'Alpha'])
            page.deleteLater()

    def test_move_row_at_edges_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            page = PlayersPage()
            for name in ('Alpha', 'Bravo'):
                page._add_row(PlayerEntry(name = name, enabled = True))
            page._move_row(page._rows[0], -1)
            page._move_row(page._rows[-1], 1)
            self.assertEqual([row.to_entry().name for row in page._rows], ['Alpha', 'Bravo'])
            page.deleteLater()


if __name__ == '__main__':
    unittest.main()
