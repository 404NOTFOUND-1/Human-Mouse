"""Windows native SendInput mouse backend with Per-Monitor DPI v2 support."""

from __future__ import annotations

import ctypes
import os
import sys
import time
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes

from .backend import ScreenBounds
from .trajectory import Point, clamp_int

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120
VK_ESCAPE = 0x1B

EXTENDED_VKS: frozenset[int] = frozenset(
    {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C}
)

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "super": 0x5B,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}

SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_BUTTON_DOWN_FLAGS: dict[str, int] = {
    "left": MOUSEEVENTF_LEFTDOWN,
    "right": MOUSEEVENTF_RIGHTDOWN,
    "middle": MOUSEEVENTF_MIDDLEDOWN,
}

_BUTTON_UP_FLAGS: dict[str, int] = {
    "left": MOUSEEVENTF_LEFTUP,
    "right": MOUSEEVENTF_RIGHTUP,
    "middle": MOUSEEVENTF_MIDDLEUP,
}

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_u", _INPUT_UNION),
    ]


def normalize_virtual_coords(x: int, y: int, bounds: ScreenBounds) -> tuple[int, int]:
    """Map physical virtual-desktop pixel `(x, y)` to Win32 absolute `[0..65535]` range.

    Adding `0.5` pixel offset before scaling ensures both `int(dx * width / 65536)` and
    `round(dx * (width - 1) / 65535)` map cleanly back to the exact target pixel.
    """
    cx = clamp_int(int(x), bounds.left, bounds.right)
    cy = clamp_int(int(y), bounds.top, bounds.bottom)
    w = max(1, bounds.width)
    h = max(1, bounds.height)
    dx = int(((cx - bounds.left) + 0.5) * 65536.0 / w)
    dy = int(((cy - bounds.top) + 0.5) * 65536.0 / h)
    return (clamp_int(dx, 0, 65535), clamp_int(dy, 0, 65535))


def resolve_vk(key: str | int) -> int:
    """Resolve a key name (e.g. 'ctrl', 'enter', 'l') or integer VK code to a Win32 VK."""
    if isinstance(key, int) and not isinstance(key, bool):
        if 1 <= key <= 255:
            return key
        raise ValueError(f"Virtual-key code out of range [1..255]: {key}")
    if not isinstance(key, str):
        raise ValueError(f"Unsupported key specification: {key!r}")
    name = key.strip().lower()
    if name in VK_MAP:
        return VK_MAP[name]
    if len(name) == 1 and name.isascii() and name.isalnum():
        return ord(name.upper())
    raise ValueError(f"Unknown key name {key!r}")


def encode_utf16_units(char: str) -> list[int]:
    """Encode a single Unicode character into UTF-16-LE 16-bit code units for KEYEVENTF_UNICODE."""
    if not isinstance(char, str) or len(char) != 1:
        raise ValueError(f"Expected a single character, got {char!r}")
    raw = char.encode("utf-16-le")
    return [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]


def enable_dpi_awareness() -> str:
    """Enable the best available Windows DPI awareness mode for this process."""
    if sys.platform != "win32":
        return "unsupported"

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (HANDLE)-4
    try:
        func = user32.SetProcessDpiAwarenessContext
        func.argtypes = [ctypes.c_void_p]
        func.restype = wintypes.BOOL
        if func(ctypes.c_void_p(-4)):
            return "per_monitor_v2"
    except (AttributeError, OSError):
        pass

    # Fallback: shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE = 2)
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        func2 = shcore.SetProcessDpiAwareness
        func2.argtypes = [ctypes.c_int]
        func2.restype = ctypes.c_long
        hr = func2(2)
        # S_OK (0) or E_ACCESSDENIED (0x80070005 as signed -2147024891 if already set)
        if hr == 0:
            return "per_monitor"
        if hr == -2147024891:
            return "already_set"
    except (AttributeError, OSError):
        pass

    # Legacy fallback: SetProcessDPIAware()
    try:
        func3 = user32.SetProcessDPIAware
        func3.argtypes = []
        func3.restype = wintypes.BOOL
        if func3():
            return "system"
    except (AttributeError, OSError):
        pass

    return "unchanged"


class Win32MouseBackend:
    """Mouse backend using Windows `SendInput` and high-resolution timer sleeps."""

    def __init__(self, dpi_aware: bool = True) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Win32MouseBackend is only supported on Windows.")

        self.dpi_mode = enable_dpi_awareness() if dpi_aware else "disabled"

        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._configure_user32()

        self._winmm = self._load_winmm()

    def _configure_user32(self) -> None:
        u = self._user32
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SendInput.restype = wintypes.UINT

        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL

        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int

        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = wintypes.SHORT

        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND

        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL

    @staticmethod
    def _load_winmm():
        try:
            winmm = ctypes.WinDLL("winmm")
            winmm.timeBeginPeriod.argtypes = [wintypes.UINT]
            winmm.timeBeginPeriod.restype = wintypes.UINT
            winmm.timeEndPeriod.argtypes = [wintypes.UINT]
            winmm.timeEndPeriod.restype = wintypes.UINT
            return winmm
        except (AttributeError, OSError):
            return None

    def _send_inputs(self, inputs: list[INPUT]) -> None:
        if not inputs:
            return
        arr = (INPUT * len(inputs))(*inputs)
        ctypes.set_last_error(0)
        sent = self._user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            err = ctypes.get_last_error()
            raise OSError(
                err,
                f"SendInput failed (returned {sent}/{len(inputs)}, winerror={err}). "
                "If targeting an elevated window, run Python as Administrator.",
            )

    def _send_mouse_input(self, dx: int, dy: int, mouse_data: int, flags: int) -> None:
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.mi = MOUSEINPUT(
            dx=int(dx),
            dy=int(dy),
            mouseData=int(mouse_data) & 0xFFFFFFFF,
            dwFlags=int(flags),
            time=0,
            dwExtraInfo=0,
        )
        self._send_inputs([inp])

    def get_cursor_pos(self) -> Point:
        pt = wintypes.POINT()
        ctypes.set_last_error(0)
        if not self._user32.GetCursorPos(ctypes.byref(pt)):
            err = ctypes.get_last_error()
            if err == 5:
                raise OSError(
                    err,
                    "GetCursorPos failed (winerror=5: access denied — desktop may be locked "
                    "or non-interactive; run in an active desktop session)",
                )
            raise OSError(err, f"GetCursorPos failed (winerror={err})")
        return Point(int(pt.x), int(pt.y))

    def get_virtual_bounds(self) -> ScreenBounds:
        left = self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        top = self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        width = self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        height = self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        if width <= 0 or height <= 0:
            left = 0
            top = 0
            width = self._user32.GetSystemMetrics(SM_CXSCREEN)
            height = self._user32.GetSystemMetrics(SM_CYSCREEN)
        return ScreenBounds(int(left), int(top), max(1, int(width)), max(1, int(height)))

    def move_abs(self, x: int, y: int) -> None:
        bounds = self.get_virtual_bounds()
        dx, dy = normalize_virtual_coords(x, y, bounds)
        flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self._send_mouse_input(dx, dy, 0, flags)

    def mouse_down(self, button: str) -> None:
        flag = _BUTTON_DOWN_FLAGS.get(button)
        if flag is None:
            raise ValueError(f"Unsupported mouse button {button!r}")
        self._send_mouse_input(0, 0, 0, flag)

    def mouse_up(self, button: str) -> None:
        flag = _BUTTON_UP_FLAGS.get(button)
        if flag is None:
            raise ValueError(f"Unsupported mouse button {button!r}")
        self._send_mouse_input(0, 0, 0, flag)

    def scroll(self, delta: int, horizontal: bool = False) -> None:
        flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
        self._send_mouse_input(0, 0, int(delta), flag)

    def key_down(self, vk_code: int) -> None:
        vk = int(vk_code)
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        self._send_inputs([inp])

    def key_up(self, vk_code: int) -> None:
        vk = int(vk_code)
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        self._send_inputs([inp])

    def _send_unicode_char(self, char: str, keyup: bool) -> None:
        base_flag = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if keyup else 0)
        inputs: list[INPUT] = []
        for unit in encode_utf16_units(char):
            inp = INPUT()
            inp.type = INPUT_KEYBOARD
            inp.ki = KEYBDINPUT(wVk=0, wScan=unit, dwFlags=base_flag, time=0, dwExtraInfo=0)
            inputs.append(inp)
        self._send_inputs(inputs)

    def unicode_down(self, char: str) -> None:
        self._send_unicode_char(char, keyup=False)

    def unicode_up(self, char: str) -> None:
        self._send_unicode_char(char, keyup=True)

    def get_foreground_window_rect(self) -> ScreenBounds | None:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None
        rect = wintypes.RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        width = int(rect.right - rect.left)
        height = int(rect.bottom - rect.top)
        if width <= 0 or height <= 0:
            return None
        return ScreenBounds(int(rect.left), int(rect.top), width, height)

    def open_url(self, url: str) -> None:
        cleaned = url.strip()
        if not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError(f"URL must start with http:// or https://, got {url!r}")
        try:
            os.startfile(cleaned)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            webbrowser.open(cleaned, new=2)

    def is_key_pressed(self, vk_code: int) -> bool:
        return bool(self._user32.GetAsyncKeyState(int(vk_code)) & 0x8000)

    @contextmanager
    def high_res_timer(self) -> Iterator[None]:
        active = False
        if self._winmm is not None:
            active = self._winmm.timeBeginPeriod(1) == 0
        try:
            yield
        finally:
            if active and self._winmm is not None:
                self._winmm.timeEndPeriod(1)

    def sleep(self, seconds: float) -> None:
        if seconds <= 0.0:
            return
        deadline = time.perf_counter() + seconds
        while True:
            remaining = deadline - time.perf_counter()
            if remaining <= 0.0:
                break
            if remaining > 0.0025:
                time.sleep(remaining - 0.002)
            else:
                # Brief spin for sub-2ms accuracy at ~125 Hz step rate
                while time.perf_counter() < deadline:
                    pass
                break

    def now(self) -> float:
        return time.perf_counter()
