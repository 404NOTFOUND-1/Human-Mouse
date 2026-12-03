"""Unit tests for Windows 11 Fluent Design theme tokens and DWM/ttk styling."""

from __future__ import annotations

import gc
import tkinter as tk
import unittest
from unittest.mock import MagicMock

from human_mouse.win11_theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    _hex_to_colorref,
    _refresh_nonclient_frame,
    apply_dwm_window_style,
    apply_fluent_theme,
    get_palette,
    resolve_theme,
)


class TestWin11Theme(unittest.TestCase):
    def test_theme_resolution_and_palettes(self) -> None:
        self.assertEqual(resolve_theme("light"), "light")
        self.assertEqual(resolve_theme("dark"), "dark")
        self.assertIn(resolve_theme("system"), ("light", "dark"))

        self.assertEqual(get_palette("light"), LIGHT_PALETTE)
        self.assertEqual(get_palette("dark"), DARK_PALETTE)

        # #RRGGBB -> 0x00BBGGRR COLORREF
        self.assertEqual(_hex_to_colorref("#0067C0"), 0x00C06700)
        with self.assertRaises(ValueError):
            _hex_to_colorref("bad")

    def test_apply_fluent_theme_and_dwm_on_hidden_tk(self) -> None:
        root = tk.Tk()
        root.withdraw()
        try:
            for palette in (LIGHT_PALETTE, DARK_PALETTE):
                style = apply_fluent_theme(root, palette)
                self.assertEqual(style.theme_use(), "clam")
                self.assertEqual(root.cget("bg"), palette.bg_canvas)
                # Should execute cleanly without raising on Windows 10 or Windows 11
                result = apply_dwm_window_style(root, palette)
                self.assertIsInstance(result, bool)
        finally:
            root.destroy()
            del root
            gc.collect()

    def test_refresh_nonclient_frame_invokes_win32_repaint_sequence(self) -> None:
        hwnd = 0x123456
        # Case 1: visible and currently active foreground window -> toggle NCACTIVATE 0 -> 1
        user32 = MagicMock()
        dwmapi = MagicMock()
        user32.IsWindowVisible.return_value = 1
        user32.GetForegroundWindow.return_value = hwnd

        _refresh_nonclient_frame(hwnd, user32, dwmapi)

        user32.SetWindowPos.assert_called_once_with(hwnd, 0, 0, 0, 0, 0, 0x0237)
        self.assertEqual(
            [c.args for c in user32.SendMessageW.call_args_list],
            [(hwnd, 0x0086, 0, 0), (hwnd, 0x0086, 1, 0)],
        )
        user32.RedrawWindow.assert_called_once_with(hwnd, None, None, 0x0581)
        dwmapi.DwmFlush.assert_called_once_with()

        # Case 2: visible and inactive background window -> toggle NCACTIVATE 1 -> 0
        user32.reset_mock()
        dwmapi.reset_mock()
        user32.IsWindowVisible.return_value = 1
        user32.GetForegroundWindow.return_value = 0x999999

        _refresh_nonclient_frame(hwnd, user32, dwmapi)

        self.assertEqual(
            [c.args for c in user32.SendMessageW.call_args_list],
            [(hwnd, 0x0086, 1, 0), (hwnd, 0x0086, 0, 0)],
        )

        # Case 3: hidden window -> skip WM_NCACTIVATE flicker
        user32.reset_mock()
        dwmapi.reset_mock()
        user32.IsWindowVisible.return_value = 0

        _refresh_nonclient_frame(hwnd, user32, dwmapi)

        user32.SendMessageW.assert_not_called()
        user32.RedrawWindow.assert_called_once_with(hwnd, None, None, 0x0581)
        dwmapi.DwmFlush.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
