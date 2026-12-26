import ctypes
import unittest
from ctypes import wintypes

from app.services.window import WindowService


class _FakeUser32:
    def __init__(self):
        self.released = []

    def GetWindowRect(self, hwnd, rect_ref):
        rect = rect_ref._obj
        rect.left = 0
        rect.top = 0
        rect.right = 8
        rect.bottom = 8
        return 1

    def GetWindowDC(self, hwnd):
        return 10

    def PrintWindow(self, hwnd, dc, flags):
        return 1

    def ReleaseDC(self, hwnd, dc):
        self.released.append((hwnd, dc))
        return 1


class _FakeGdi32:
    def __init__(self):
        self.calls = []

    def CreateCompatibleDC(self, dc):
        self.calls.append(('create_dc', dc))
        return 20

    def CreateCompatibleBitmap(self, dc, width, height):
        self.calls.append(('create_bitmap', width, height))
        return 30

    def SelectObject(self, dc, obj):
        self.calls.append(('select', dc, obj))
        return 40 if obj == 30 else 30

    def GetDIBits(self, dc, bitmap, start, height, buffer_ref, bmi_ref, usage):
        size = 8 * 8 * 4
        ctypes.memmove(buffer_ref, b'\x80' * size, size)
        self.calls.append(('get_bits', bitmap))
        return height

    def DeleteObject(self, obj):
        self.calls.append(('delete_obj', obj))
        return 1

    def DeleteDC(self, dc):
        self.calls.append(('delete_dc', dc))
        return 1


class WindowCaptureTests(unittest.TestCase):
    def test_capture_restores_bitmap_before_deleting_and_cleans_gdi_objects(self):
        service = WindowService.__new__(WindowService)
        service.hwnd = 123
        service.user32 = _FakeUser32()
        service.gdi32 = _FakeGdi32()
        frame = service._capture()
        self.assertEqual(frame.shape[:2], (8, 8))
        calls = service.gdi32.calls
        self.assertIn(('select', 20, 30), calls)
        self.assertIn(('select', 20, 40), calls)
        self.assertLess(calls.index(('select', 20, 40)), calls.index(('delete_obj', 30)))
        self.assertIn(('delete_dc', 20), calls)
        self.assertEqual(service.user32.released, [(123, 10)])


if __name__ == '__main__':
    unittest.main()
