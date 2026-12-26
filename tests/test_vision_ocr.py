import math
import unittest
from unittest import mock

import numpy as np

import app.services.vision as vision_module
from app.services.vision import VisionService


class VisionOcrTests(unittest.TestCase):

    def test_psm10_glyph_confidence_prefers_exact_expected_character(self):
        mono = np.zeros((40, 30), dtype=np.uint8)
        data = {
            'level': [5, 5],
            'text': ['x', '1'],
            'conf': [95, 80],
        }
        with mock.patch.object(vision_module.pytesseract, 'image_to_data', return_value=data):
            conf = VisionService._tesseract_single_glyph_confidence_psm10(mono, 2, 2, 20, 30, expected_char='1')
        self.assertEqual(conf, 80.0)

    def test_psm10_glyph_confidence_uses_best_token_when_no_exact_match(self):
        mono = np.zeros((40, 30), dtype=np.uint8)
        data = {
            'level': [5, 5],
            'text': ['x', 'y'],
            'conf': [70, 92],
        }
        with mock.patch.object(vision_module.pytesseract, 'image_to_data', return_value=data):
            conf = VisionService._tesseract_single_glyph_confidence_psm10(mono, 2, 2, 20, 30, expected_char='1')
        self.assertEqual(conf, 92.0)

    def test_find_chars_ocr_psm10_rebuilds_boxes_without_crashing(self):
        frame = np.full((100, 100, 3), 255, dtype=np.uint8)
        with mock.patch.object(vision_module.pytesseract, 'image_to_boxes', return_value='1 10 20 30 40 0\n'), \
             mock.patch.object(VisionService, '_tesseract_single_glyph_confidence_psm10', return_value=88.0):
            chars = VisionService.find_chars_ocr(frame, preprocess=False, psm10_glyph_confidence=True)
        self.assertEqual(len(chars), 1)
        self.assertEqual(chars[0].text, '1')
        self.assertEqual(chars[0].confidence, 88.0)


if __name__ == '__main__':
    unittest.main()
