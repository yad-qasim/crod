import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.utils.player_list_store import PlayerEntry, get_player_list_path, load_players, save_players


class PlayerListStoreTests(unittest.TestCase):

    def temp_localappdata(self):
        return tempfile.TemporaryDirectory()

    def test_missing_store_returns_empty_list_without_crashing(self):
        with self.temp_localappdata() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            self.assertEqual(load_players(), [])

    def test_save_and_load_round_trip_player_entries(self):
        with self.temp_localappdata() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            players = [PlayerEntry('Alpha', True), PlayerEntry('Bravo', False)]
            save_players(players)
            self.assertEqual(load_players(), players)

    def test_load_filters_malformed_entries_and_trims_names(self):
        with self.temp_localappdata() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            path = get_player_list_path()
            path.write_text(json.dumps([
                {'name': '  Alpha  ', 'enabled': False},
                {'name': ''},
                {'name': 12},
                'not-a-dict',
            ]), encoding='utf-8')
            self.assertEqual(load_players(), [PlayerEntry('Alpha', False)])

    def test_invalid_json_returns_empty_list(self):
        with self.temp_localappdata() as tmp, mock.patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            path = get_player_list_path()
            path.write_text('{broken json', encoding='utf-8')
            self.assertEqual(load_players(), [])


if __name__ == '__main__':
    unittest.main()
