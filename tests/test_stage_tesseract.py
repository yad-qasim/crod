import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.stage_tesseract import RUNTIME_FILES, stage_tesseract


class StageTesseractTests(unittest.TestCase):

    def _source(self, root):
        for name in RUNTIME_FILES:
            (root / name).write_bytes(b'x')
        (root / 'tessdata').mkdir()
        (root / 'tessdata' / 'eng.traineddata').write_bytes(b'eng')
        (root / 'doc').mkdir()
        (root / 'doc' / 'LICENSE').write_text('license', encoding='utf-8')

    def test_stages_only_runtime_files_eng_data_and_license(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'source'
            destination = Path(td) / 'bundle'
            source.mkdir()
            self._source(source)
            # Installer payloads such as training tools must not enter the release bundle.
            (source / 'lstmtraining.exe').write_bytes(b'extra')
            destination.mkdir()
            (destination / 'stale-training-tool.exe').write_bytes(b'stale')
            done = subprocess.CompletedProcess(['tesseract'], 0, 'tesseract v5\n', '')
            with patch('tools.stage_tesseract.subprocess.run', return_value = done), patch('builtins.print'):
                self.assertEqual(stage_tesseract(source, destination), 0)
            self.assertTrue((destination / 'tesseract.exe').is_file())
            self.assertTrue((destination / 'tessdata' / 'eng.traineddata').is_file())
            self.assertEqual((destination / 'LICENSE.tesseract.txt').read_text(encoding='utf-8'), 'license')
            self.assertFalse((destination / 'lstmtraining.exe').exists())
            self.assertFalse((destination / 'stale-training-tool.exe').exists())
            self.assertEqual(len(list((destination / 'tessdata').iterdir())), 1)

    def test_missing_english_data_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'source'
            source.mkdir()
            for name in RUNTIME_FILES:
                (source / name).write_bytes(b'x')
            with self.assertRaises(FileNotFoundError):
                stage_tesseract(source, Path(td) / 'bundle')


if __name__ == '__main__':
    unittest.main()
