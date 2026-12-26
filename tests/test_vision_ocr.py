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

    def test_white_text_preprocess_keeps_pale_resource_tints_but_rejects_saturated_bars(self):
        # Rows: neutral white, pale gold text, pale elixir text, saturated gold bar.
        bgr = np.array([
            [[255, 255, 255]],
            [[204, 251, 255]],
            [[253, 232, 255]],
            [[114, 221, 244]],
        ], dtype=np.uint8)
        binary = VisionService.preprocess_bw_ui_text(bgr, white_text=True, reject_saturated_ink=True)
        self.assertEqual(binary[:, 0].tolist(), [0, 0, 0, 255])

    def test_merge_numeric_cluster_rejects_overlapping_duplicate_glyph(self):
        boxes = [
            vision_module.OcrWordBox(0, 0, 11, 14, '4', float('nan')),
            # A narrow duplicate overlapping the real digit; Tesseract sometimes
            # emits this in addition to the wider glyph box.
            vision_module.OcrWordBox(8, 0, 6, 14, '7', float('nan')),
            vision_module.OcrWordBox(15, 0, 10, 14, '2', float('nan')),
        ]
        merged = VisionService.merge_numeric_cluster(boxes, join_separator='')
        self.assertEqual(merged.text, '')

    def test_merge_numeric_cluster_keeps_marginally_overlapping_adjacent_digits(self):
        boxes = [
            vision_module.OcrWordBox(0, 0, 11, 14, '4', float('nan')),
            vision_module.OcrWordBox(10, 0, 10, 14, '2', float('nan')),
        ]
        merged = VisionService.merge_numeric_cluster(boxes, join_separator='')
        self.assertEqual(merged.text, '42')

    def test_top_right_hud_uses_conservative_speck_filter_without_large_glyph_cutoff(self):
        frame = np.zeros((954, 1696, 3), dtype=np.uint8)
        with mock.patch.object(VisionService, 'extract_grouped_numbers_in_region', return_value=[]) as extract:
            VisionService.extract_top_right_hud_numbers(frame)
        kwargs = extract.call_args.kwargs
        (scaled_min, _scaled_max) = VisionService.scaled_cc_ink_bounds(1696, 954)
        self.assertEqual(kwargs['cc_min_area'], max(1, int(round(scaled_min * vision_module._HUD_CC_MIN_AREA_FRACTION))))
        self.assertEqual(kwargs['cc_max_area'], vision_module._HUD_CC_MAX_AREA_DISABLED)
        self.assertTrue(kwargs['reject_saturated_ink'])

    def test_grouped_number_extraction_leaves_saturated_text_enabled_by_default(self):
        frame = np.zeros((954, 1696, 3), dtype=np.uint8)
        with mock.patch.object(VisionService, 'find_chars_ocr', return_value=[]) as find_chars:
            VisionService.extract_grouped_numbers_in_region(frame, (0, 0, 200, 100))
        self.assertFalse(find_chars.call_args.kwargs['reject_saturated_ink'])


if __name__ == '__main__':
    unittest.main()
