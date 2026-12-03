"""Windows 11 Fluent Design (WinUI 3) theme, palette, and DWM window styling for tkinter."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from ctypes import wintypes
from dataclasses import dataclass
from tkinter import ttk
from typing import Any


@dataclass(frozen=True)
class FluentPalette:
    """Color tokens for a Windows 11 Fluent Design Light or Dark theme."""

    name: str
    is_dark: bool
    bg_canvas: str
    bg_card: str
    bg_subtle: str
    bg_hover: str
    bg_pressed: str
    bg_input: str
    bg_log: str
    border_card: str
    border_control: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_fg: str
    danger: str
    danger_hover: str
    danger_fg: str
    fg_primary: str
    fg_secondary: str
    selection_bg: str
    selection_fg: str
    badge_bg: str
    badge_fg: str
    scroll_trough: str
    scroll_thumb: str
    scroll_thumb_hover: str


LIGHT_PALETTE = FluentPalette(
    name="light",
    is_dark=False,
    bg_canvas="#F3F3F3",
    bg_card="#FFFFFF",
    bg_subtle="#F9F9F9",
    bg_hover="#EFEFEF",
    bg_pressed="#E5E5E5",
    bg_input="#FFFFFF",
    bg_log="#FAFAFA",
    border_card="#E5E5E5",
    border_control="#D1D1D1",
    accent="#0067C0",
    accent_hover="#1975C5",
    accent_pressed="#005A9E",
    accent_fg="#FFFFFF",
    danger="#C42B1C",
    danger_hover="#B3261E",
    danger_fg="#FFFFFF",
    fg_primary="#1A1A1A",
    fg_secondary="#5F5F5F",
    selection_bg="#EBF3FC",
    selection_fg="#003E73",
    badge_bg="#E8F1FA",
    badge_fg="#005A9E",
    scroll_trough="#F3F3F3",
    scroll_thumb="#C4C4C4",
    scroll_thumb_hover="#9E9E9E",
)

DARK_PALETTE = FluentPalette(
    name="dark",
    is_dark=True,
    bg_canvas="#202020",
    bg_card="#2B2B2B",
    bg_subtle="#323232",
    bg_hover="#3B3B3B",
    bg_pressed="#444444",
    bg_input="#252525",
    bg_log="#1A1A1A",
    border_card="#3D3D3D",
    border_control="#4D4D4D",
    accent="#60CDFF",
    accent_hover="#7AD6FF",
    accent_pressed="#4CC2FF",
    accent_fg="#000000",
    danger="#E05246",
    danger_hover="#EC665B",
    danger_fg="#FFFFFF",
    fg_primary="#FFFFFF",
    fg_secondary="#B8B8B8",
    selection_bg="#2B4055",
    selection_fg="#FFFFFF",
    badge_bg="#1E3A54",
    badge_fg="#8AD8FF",
    scroll_trough="#242424",
    scroll_thumb="#5A5A5A",
    scroll_thumb_hover="#787878",
)


def detect_system_theme() -> str:
    """Detect Windows system app theme preference ('light' or 'dark')."""
    if sys.platform != "win32":
        return "light"
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "dark" if int(value) == 0 else "light"
    except Exception:
        return "light"


def resolve_theme(preference: str) -> str:
    """Resolve 'system' / 'light' / 'dark' to 'light' or 'dark'."""
    pref = str(preference or "system").strip().lower()
    if pref == "system":
        return detect_system_theme()
    if pref == "dark":
        return "dark"
    return "light"


def get_palette(preference: str = "system") -> FluentPalette:
    """Return the FluentPalette matching a theme preference."""
    return DARK_PALETTE if resolve_theme(preference) == "dark" else LIGHT_PALETTE


def _hex_to_colorref(hex_color: str) -> int:
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Expected #RRGGBB color, got {hex_color!r}")
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    return (b << 16) | (g << 8) | r


def _get_win32_apis() -> tuple[Any, Any]:
    """Return user32 and dwmapi handles with 64-bit-safe argtypes and restypes."""
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi

    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.RedrawWindow.argtypes = [
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    user32.RedrawWindow.restype = wintypes.BOOL
    user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SendMessageW.restype = wintypes.LPARAM

    dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    dwmapi.DwmFlush.argtypes = []
    dwmapi.DwmFlush.restype = ctypes.c_long
    return user32, dwmapi


def _refresh_nonclient_frame(hwnd: int, user32: Any, dwmapi: Any) -> None:
    """Force Windows DWM to repaint a window's title bar / non-client frame immediately."""
    # SWP_NOSIZE (0x01) | SWP_NOMOVE (0x02) | SWP_NOZORDER (0x04)
    # | SWP_NOACTIVATE (0x10) | SWP_FRAMECHANGED (0x20) | SWP_NOOWNERZORDER (0x0200)
    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0237)

    if user32.IsWindowVisible(hwnd):
        wm_ncactivate = 0x0086
        is_active = user32.GetForegroundWindow() == hwnd
        first, second = (0, 1) if is_active else (1, 0)
        user32.SendMessageW(hwnd, wm_ncactivate, first, 0)
        user32.SendMessageW(hwnd, wm_ncactivate, second, 0)

    # RDW_INVALIDATE (0x01) | RDW_ALLCHILDREN (0x80) | RDW_UPDATENOW (0x0100) | RDW_FRAME (0x0400)
    user32.RedrawWindow(hwnd, None, None, 0x0581)
    try:
        dwmapi.DwmFlush()
    except Exception:
        pass


def apply_dwm_window_style(window: tk.Misc, palette: FluentPalette) -> bool:
    """Apply Windows 11 DWM rounded corners, dark mode, and caption/border colors safely."""
    if sys.platform != "win32":
        return False
    try:
        window.update_idletasks()
        user32, dwmapi = _get_win32_apis()
        wid = window.winfo_id()
        # GA_ROOT = 2
        hwnd = user32.GetAncestor(wid, 2) or user32.GetParent(wid) or wid
        applied = False

        dark_val = ctypes.c_int(1 if palette.is_dark else 0)
        # Try Win10 20H1+/Win11 attribute 20, fallback to Win10 1903/1909 attribute 19
        hr_dark = dwmapi.DwmSetWindowAttribute(
            hwnd,
            20,
            ctypes.byref(dark_val),
            ctypes.sizeof(dark_val),
        )
        if hr_dark != 0:
            hr_dark = dwmapi.DwmSetWindowAttribute(
                hwnd,
                19,
                ctypes.byref(dark_val),
                ctypes.sizeof(dark_val),
            )
        if hr_dark == 0:
            applied = True

        attrs = [
            (33, 2),  # DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND
            (35, _hex_to_colorref(palette.bg_canvas)),  # DWMWA_CAPTION_COLOR
            (34, _hex_to_colorref(palette.border_card)),  # DWMWA_BORDER_COLOR
        ]
        for attr, val in attrs:
            c_val = ctypes.c_int(val)
            hr = dwmapi.DwmSetWindowAttribute(
                hwnd,
                attr,
                ctypes.byref(c_val),
                ctypes.sizeof(c_val),
            )
            if hr == 0:
                applied = True

        _refresh_nonclient_frame(hwnd, user32, dwmapi)
        return applied
    except Exception:
        return False


def apply_fluent_theme(root: tk.Tk, palette: FluentPalette) -> ttk.Style:
    """Configure ttk 'clam' styles to closely match Windows 11 Fluent Design."""
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    root.configure(bg=palette.bg_canvas)
    root.option_add("*Font", ("Microsoft YaHei UI", 9))
    root.option_add("*TCombobox*Listbox.background", palette.bg_card)
    root.option_add("*TCombobox*Listbox.foreground", palette.fg_primary)
    root.option_add("*TCombobox*Listbox.selectBackground", palette.selection_bg)
    root.option_add("*TCombobox*Listbox.selectForeground", palette.selection_fg)

    # Surfaces
    style.configure("Canvas.TFrame", background=palette.bg_canvas)
    style.configure("Card.TFrame", background=palette.bg_card)
    style.configure("Subtle.TFrame", background=palette.bg_subtle)
    style.configure("TPanedwindow", background=palette.bg_canvas)
    style.configure("Sash", background=palette.bg_canvas, sashthickness=8, gripcount=0)

    # Typography
    style.configure("TLabel", background=palette.bg_card, foreground=palette.fg_primary)
    style.configure("Canvas.TLabel", background=palette.bg_canvas, foreground=palette.fg_primary)
    style.configure("Card.TLabel", background=palette.bg_card, foreground=palette.fg_primary)
    style.configure(
        "AppTitle.TLabel",
        background=palette.bg_canvas,
        foreground=palette.fg_primary,
        font=("Microsoft YaHei UI", 13, "bold"),
    )
    style.configure(
        "CardTitle.TLabel",
        background=palette.bg_card,
        foreground=palette.fg_primary,
        font=("Microsoft YaHei UI", 10, "bold"),
    )
    style.configure(
        "Muted.TLabel",
        background=palette.bg_card,
        foreground=palette.fg_secondary,
        font=("Microsoft YaHei UI", 9),
    )
    style.configure(
        "CanvasMuted.TLabel",
        background=palette.bg_canvas,
        foreground=palette.fg_secondary,
        font=("Microsoft YaHei UI", 9),
    )
    style.configure(
        "Badge.TLabel",
        background=palette.badge_bg,
        foreground=palette.badge_fg,
        padding=(8, 2),
        font=("Microsoft YaHei UI", 8, "bold"),
    )
    style.configure(
        "Mono.TLabel",
        background=palette.badge_bg,
        foreground=palette.badge_fg,
        padding=(10, 4),
        font=("Consolas", 10, "bold"),
    )

    # Secondary button (Fluent subtle border + card surface)
    style.configure(
        "TButton",
        background=palette.bg_card,
        foreground=palette.fg_primary,
        bordercolor=palette.border_control,
        lightcolor=palette.bg_card,
        darkcolor=palette.bg_card,
        focuscolor=palette.accent,
        relief="solid",
        borderwidth=1,
        padding=(11, 5),
        font=("Microsoft YaHei UI", 9),
    )
    style.map(
        "TButton",
        background=[
            ("disabled", palette.bg_subtle),
            ("pressed", palette.bg_pressed),
            ("active", palette.bg_hover),
        ],
        foreground=[("disabled", palette.fg_secondary)],
        bordercolor=[
            ("disabled", palette.border_card),
            ("focus", palette.accent),
            ("active", palette.border_control),
        ],
    )

    # Primary Accent button
    style.configure(
        "Accent.TButton",
        background=palette.accent,
        foreground=palette.accent_fg,
        bordercolor=palette.accent,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        focuscolor=palette.accent_fg,
        relief="flat",
        borderwidth=1,
        padding=(12, 5),
        font=("Microsoft YaHei UI", 9, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[
            ("disabled", palette.bg_subtle),
            ("pressed", palette.accent_pressed),
            ("active", palette.accent_hover),
        ],
        foreground=[("disabled", palette.fg_secondary)],
        bordercolor=[
            ("disabled", palette.border_card),
            ("pressed", palette.accent_pressed),
            ("active", palette.accent_hover),
        ],
    )

    # Danger Stop button
    style.configure(
        "Danger.TButton",
        background=palette.danger,
        foreground=palette.danger_fg,
        bordercolor=palette.danger,
        lightcolor=palette.danger,
        darkcolor=palette.danger,
        focuscolor=palette.danger_fg,
        relief="flat",
        borderwidth=1,
        padding=(12, 5),
        font=("Microsoft YaHei UI", 9, "bold"),
    )
    style.map(
        "Danger.TButton",
        background=[
            ("disabled", palette.bg_subtle),
            ("pressed", palette.danger_hover),
            ("active", palette.danger_hover),
        ],
        foreground=[("disabled", palette.fg_secondary)],
        bordercolor=[("disabled", palette.border_card)],
    )

    # Inputs
    style.configure(
        "TEntry",
        fieldbackground=palette.bg_input,
        foreground=palette.fg_primary,
        insertcolor=palette.fg_primary,
        bordercolor=palette.border_control,
        lightcolor=palette.bg_input,
        darkcolor=palette.bg_input,
        relief="solid",
        borderwidth=1,
        padding=(7, 4),
    )
    style.map(
        "TEntry",
        bordercolor=[("focus", palette.accent), ("active", palette.border_control)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=palette.bg_input,
        background=palette.bg_card,
        foreground=palette.fg_primary,
        arrowcolor=palette.fg_secondary,
        bordercolor=palette.border_control,
        lightcolor=palette.bg_input,
        darkcolor=palette.bg_input,
        relief="solid",
        borderwidth=1,
        padding=(7, 4),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", palette.bg_input)],
        foreground=[("readonly", palette.fg_primary)],
        bordercolor=[("focus", palette.accent), ("active", palette.border_control)],
        background=[("active", palette.bg_hover)],
    )

    style.configure(
        "TCheckbutton",
        background=palette.bg_card,
        foreground=palette.fg_primary,
        indicatorbackground=palette.bg_input,
        indicatorforeground=palette.accent_fg,
        focuscolor=palette.accent,
        padding=(4, 2),
    )
    style.map(
        "TCheckbutton",
        background=[("active", palette.bg_card)],
        indicatorbackground=[("selected", palette.accent), ("active", palette.bg_hover)],
    )

    # Treeview
    style.configure(
        "Treeview",
        background=palette.bg_card,
        fieldbackground=palette.bg_card,
        foreground=palette.fg_primary,
        bordercolor=palette.border_card,
        lightcolor=palette.bg_card,
        darkcolor=palette.bg_card,
        relief="flat",
        borderwidth=0,
        rowheight=30,
        font=("Microsoft YaHei UI", 9),
    )
    style.map(
        "Treeview",
        background=[("selected", palette.selection_bg)],
        foreground=[("selected", palette.selection_fg)],
    )
    style.configure(
        "Treeview.Heading",
        background=palette.bg_subtle,
        foreground=palette.fg_secondary,
        bordercolor=palette.border_card,
        lightcolor=palette.bg_subtle,
        darkcolor=palette.bg_subtle,
        relief="flat",
        borderwidth=0,
        padding=(8, 6),
        font=("Microsoft YaHei UI", 9, "bold"),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", palette.bg_hover)],
    )

    # Minimal Scrollbar
    style.configure(
        "Vertical.TScrollbar",
        background=palette.scroll_thumb,
        troughcolor=palette.scroll_trough,
        bordercolor=palette.scroll_trough,
        arrowcolor=palette.fg_secondary,
        lightcolor=palette.scroll_thumb,
        darkcolor=palette.scroll_thumb,
        relief="flat",
        borderwidth=0,
        width=10,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", palette.scroll_thumb_hover)],
    )

    return style
