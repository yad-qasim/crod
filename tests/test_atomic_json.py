import json
import tempfile
import unittest
from pathlib import Path

from app.utils.common import prune_debug_frames, write_json_atomic


class AtomicJsonTests(unittest.TestCase):
    def test_write_json_atomic_replaces_existing_file_without_temp_leftovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            path.write_text('{broken', encoding='utf-8')
            write_json_atomic(path, {'value': 3})
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'value': 3})
            self.assertEqual(list(Path(tmp).glob('*.tmp')), [])

    def test_prune_debug_frames_keeps_only_newest_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for i in range(105):
                path = root / f'frame_{i:03d}.jpg'
                path.write_bytes(b'x')
                paths.append(path)
            keep_note = root / 'keep.txt'
            keep_note.write_text('not an image', encoding='utf-8')
            prune_debug_frames(root, keep=3)
            remaining = sorted(p.name for p in root.glob('*.jpg'))
            self.assertEqual(len(remaining), 3)
            self.assertTrue(keep_note.exists())


if __name__ == '__main__':
    unittest.main()
