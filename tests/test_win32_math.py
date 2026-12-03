"""Unit tests for Win32 ctypes struct layout and virtual desktop coordinate math."""

from __future__ import annotations

import ctypes
import unittest

from human_mouse.backend import ScreenBounds
from human_mouse.win32_backend import (
    INPUT,
    MOUSEINPUT,
    encode_utf16_units,
    normalize_virtual_coords,
    resolve_vk,
)


class TestWin32Math(unittest.TestCase):
    def test_struct_sizes(self) -> None:
        is_64bit = ctypes.sizeof(ctypes.c_void_p) == 8
        if is_64bit:
            self.assertEqual(ctypes.sizeof(MOUSEINPUT), 32)
            self.assertEqual(ctypes.sizeof(INPUT), 40)
        else:
            self.assertEqual(ctypes.sizeof(MOUSEINPUT), 24)
            self.assertEqual(ctypes.sizeof(INPUT), 28)

    def test_normalize_single_monitor_2160x1440_all_pixels(self) -> None:
        bounds = ScreenBounds(left=0, top=0, width=2160, height=1440)
        for x in range(0, bounds.width):
            dx, dy = normalize_virtual_coords(x, 0, bounds)
            self.assertEqual(int(dx * bounds.width / 65536), x)
            self.assertEqual(round(dx * (bounds.width - 1) / 65535), x)
            self.assertGreaterEqual(dy, 0)

        for y in range(0, bounds.height):
            _, dy = normalize_virtual_coords(0, y, bounds)
            self.assertEqual(int(dy * bounds.height / 65536), y)
            self.assertEqual(round(dy * (bounds.height - 1) / 65535), y)

    def test_normalize_multimonitor_negative_left_offset(self) -> None:
        bounds = ScreenBounds(left=-1920, top=0, width=3840, height=1080)
        test_xs = [-1920, -1919, -960, -1, 0, 1, 960, 1918, 1919]
        for x in test_xs:
            dx, _ = normalize_virtual_coords(x, 540, bounds)
            rec_floor = int(dx * bounds.width / 65536) + bounds.left
            rec_round = round(dx * (bounds.width - 1) / 65535) + bounds.left
            self.assertEqual(rec_floor, x)
            self.assertEqual(rec_round, x)

        # Out-of-bounds clamping
        dx_min, dy_min = normalize_virtual_coords(-5000, -100, bounds)
        dx_edge, dy_edge = normalize_virtual_coords(bounds.left, bounds.top, bounds)
        self.assertEqual((dx_min, dy_min), (dx_edge, dy_edge))

        dx_max, dy_max = normalize_virtual_coords(9999, 9999, bounds)
        dx_edge2, dy_edge2 = normalize_virtual_coords(bounds.right, bounds.bottom, bounds)
        self.assertEqual((dx_max, dy_max), (dx_edge2, dy_edge2))

    def test_resolve_vk_and_utf16_encoding(self) -> None:
        self.assertEqual(resolve_vk("enter"), 0x0D)
        self.assertEqual(resolve_vk("CTRL"), 0x11)
        self.assertEqual(resolve_vk("l"), ord("L"))
        self.assertEqual(resolve_vk("f6"), 0x75)
        self.assertEqual(resolve_vk(0x1B), 0x1B)
        with self.assertRaises(ValueError):
            resolve_vk("nonexistent_key")

        self.assertEqual(encode_utf16_units("a"), [0x0061])
        self.assertEqual(encode_utf16_units("搜"), [0x641C])
        # Non-BMP emoji splits into UTF-16-LE surrogate pair
        self.assertEqual(len(encode_utf16_units("🚀")), 2)


if __name__ == "__main__":
    unittest.main()
