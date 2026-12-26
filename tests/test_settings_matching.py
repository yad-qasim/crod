import unittest

from app.services.window import WindowCandidate
from app.ui.qt.pages.settings import _candidate_matches_selection
from app.utils.window_settings_store import WindowSelection


class SettingsWindowMatchingTests(unittest.TestCase):

    def test_saved_title_and_class_must_match_when_present(self):
        cand = WindowCandidate(title = 'Clash of Clans', top_class = 'HwndWrapper', child_class = 'CROSVM_1')
        self.assertTrue(_candidate_matches_selection(cand, WindowSelection('Clash of Clans', 'HwndWrapper', 'CROSVM_1')))
        self.assertFalse(_candidate_matches_selection(cand, WindowSelection('Other Game', 'HwndWrapper', 'CROSVM_1')))
        self.assertFalse(_candidate_matches_selection(cand, WindowSelection('Clash of Clans', 'OtherClass', 'CROSVM_1')))

    def test_empty_saved_fields_are_wildcards(self):
        cand = WindowCandidate(title = 'Clash of Clans', top_class = 'HwndWrapper', child_class = 'CROSVM_1')
        self.assertTrue(_candidate_matches_selection(cand, WindowSelection('', '', 'CROSVM_1')))
        self.assertTrue(_candidate_matches_selection(cand, WindowSelection('clash of clans', '', 'CROSVM_1')))


if __name__ == '__main__':
    unittest.main()
