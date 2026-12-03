"""HumanMouse Studio: zero-dependency tkinter desktop GUI for custom workflows."""

from __future__ import annotations

import argparse
import copy
import queue
import re
import sys
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from .profiles import PROFILES
from .updater import (
    UpdateInfo,
    apply_update,
    check_for_updates,
    clear_patch,
    get_patch_dir,
    is_running_patched,
    load_settings,
    save_settings,
)
from .version import __version__
from .win11_theme import (
    FluentPalette,
    apply_dwm_window_style,
    apply_fluent_theme,
    get_palette,
)
from .win32_backend import Win32MouseBackend, enable_dpi_awareness
from .workflow import (
    ACTION_SPECS,
    PRESET_TEMPLATES,
    WorkflowResult,
    WorkflowRunner,
    format_action_label,
    format_action_summary,
    format_hotkey_text,
    load_workflow,
    parse_hotkey_text,
    save_workflow,
    validate_action,
)

_LABEL_TO_ACTION: dict[str, str] = {label: key for key, label in ACTION_SPECS}
_ACTION_TO_LABEL: dict[str, str] = dict(ACTION_SPECS)

_COMMON_KEYS = (
    "enter",
    "tab",
    "space",
    "backspace",
    "esc",
    "delete",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "f5",
)

_COMMON_HOTKEYS = (
    "ctrl+l",
    "ctrl+a",
    "ctrl+c",
    "ctrl+v",
    "ctrl+x",
    "ctrl+z",
    "ctrl+s",
    "ctrl+t",
    "ctrl+w",
    "alt+tab",
)


_MIN_WINDOW_WIDTH = 900
_MIN_WINDOW_HEIGHT = 620
_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")


def _parse_tk_geometry(geom: str) -> tuple[int, int, int, int] | None:
    """Parse a Tk geometry string like '1120x740+-200+80' into `(w, h, x, y)`."""
    if not isinstance(geom, str):
        return None
    match = _GEOMETRY_RE.match(geom.strip())
    if not match:
        return None
    w, h, x, y = (int(part) for part in match.groups())
    if w < 200 or h < 200:
        return None
    return (w, h, x, y)


def _compute_restored_window_geometry(
    saved: dict[str, Any] | None,
    screen_w: int,
    screen_h: int,
    virtual_bounds: tuple[int, int, int, int] | None = None,
    min_w: int = _MIN_WINDOW_WIDTH,
    min_h: int = _MIN_WINDOW_HEIGHT,
) -> tuple[int, int, int | None, int | None, bool, float | None]:
    """Compute startup window size, position, maximized flag, and split ratio."""
    if not isinstance(saved, dict) or "width" not in saved or "height" not in saved:
        sw = max(1280, screen_w)
        sh = max(800, screen_h)
        width = min(1240, max(920, int(sw * 0.72)))
        height = min(840, max(640, int(sh * 0.75)))
        return (width, height, None, None, False, None)

    raw_w = int(saved["width"])
    raw_h = int(saved["height"])
    saved_sw = saved.get("screen_width")
    saved_sh = saved.get("screen_height")

    if (
        isinstance(saved_sw, int)
        and isinstance(saved_sh, int)
        and saved_sw > 0
        and saved_sh > 0
        and (saved_sw != screen_w or saved_sh != screen_h)
    ):
        target_w = int(round(raw_w * (screen_w / saved_sw)))
        target_h = int(round(raw_h * (screen_h / saved_sh)))
        x: int | None = None
        y: int | None = None
    else:
        target_w = raw_w
        target_h = raw_h
        raw_x = saved.get("x")
        raw_y = saved.get("y")
        left, top, right, bottom = (
            virtual_bounds
            if virtual_bounds is not None
            else (0, 0, max(1, screen_w) - 1, max(1, screen_h) - 1)
        )
        if (
            isinstance(raw_x, int)
            and isinstance(raw_y, int)
            and not isinstance(raw_x, bool)
            and not isinstance(raw_y, bool)
            and (left - target_w + 120) <= raw_x <= (right - 120)
            and top <= raw_y <= (bottom - 80)
        ):
            x = raw_x
            y = raw_y
        else:
            x = None
            y = None

    width = max(min_w, min(max(min_w, screen_w), target_w))
    height = max(min_h, min(max(min_h, screen_h), target_h))
    maximized = bool(saved.get("maximized", False))

    raw_ratio = saved.get("paned_ratio")
    paned_ratio: float | None = None
    if not isinstance(raw_ratio, bool) and isinstance(raw_ratio, (int, float)):
        ratio_val = float(raw_ratio)
        if 0.0 < ratio_val < 1.0:
            paned_ratio = max(0.15, min(0.85, ratio_val))

    return (width, height, x, y, maximized, paned_ratio)


def _safe_int_str(raw: str, field_label: str) -> int:
    s = raw.strip()
    if not s:
        raise ValueError(f"请填写 {field_label}")
    try:
        return int(round(float(s)))
    except ValueError as exc:
        raise ValueError(f"{field_label} 必须是整数，当前输入: {raw!r}") from exc


def _safe_float_str(raw: str, field_label: str) -> float:
    s = raw.strip()
    if not s:
        raise ValueError(f"请填写 {field_label}")
    try:
        return float(s)
    except ValueError as exc:
        raise ValueError(f"{field_label} 必须是数字，当前输入: {raw!r}") from exc


class HumanMouseApp:
    """Interactive desktop GUI for configuring and running human-like mouse/keyboard workflows."""

    def __init__(
        self,
        root: tk.Tk,
        initial_workflow: Path | None = None,
        dry_run_default: bool = False,
        enable_live_cursor_poll: bool = True,
    ) -> None:
        self.root = root
        self.enable_live_cursor_poll = enable_live_cursor_poll
        self.actions: list[dict[str, Any]] = []
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._is_running = False
        self._closed = False
        self._poll_after_id: str | None = None
        self._pick_after_id: str | None = None
        self._queue_after_id: str | None = None
        self._auto_update_after_id: str | None = None
        self._restore_after_id: str | None = None
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._minimized_for_run = False
        self._cursor_backend: Win32MouseBackend | None = None
        self._runner = WorkflowRunner()
        self._settings = load_settings()
        self._theme_pref: str = str(self._settings.get("theme", "system"))
        self._palette: FluentPalette = get_palette(self._theme_pref)
        self._card_borders: list[tk.Frame] = []
        self._dividers: list[tk.Frame] = []
        self._pending_update: UpdateInfo | None = None
        self._checking_update = False
        self._updating = False
        self._last_normal_geometry: tuple[int, int, int, int] | None = None
        self._last_normal_size: tuple[int, int] = (_MIN_WINDOW_WIDTH, _MIN_WINDOW_HEIGHT)
        self._was_maximized: bool = False
        self._last_paned_ratio: float | None = None
        self._pending_paned_ratio: float | None = None
        self._restore_maximized: bool = False

        self._configure_window()
        self._init_vars(dry_run_default)
        self._build_ui()
        self.apply_theme(self._theme_pref, persist=False)
        self.select_action_type("click")

        if initial_workflow is not None:
            self.load_from_file(initial_workflow)
        else:
            self.append_log("就绪：可在左侧定制坐标/文本步骤，或从右上角载入预设模板。")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.main_paned.bind("<Configure>", self._on_paned_configure, add="+")
        self.main_paned.bind("<ButtonRelease-1>", self._on_paned_release, add="+")
        self._schedule_ui_pump()
        # Re-apply DWM frame attributes and deferred layout restoration once mapped.
        self._restore_after_id = self.root.after(0, self._on_startup_mapped)
        if self.enable_live_cursor_poll:
            self._schedule_cursor_poll()
            if self._settings.get("auto_check_updates") and self._settings.get("update_source"):
                try:
                    self._auto_update_after_id = self.root.after(
                        1500, lambda: self.check_updates_now(interactive=False)
                    )
                except tk.TclError:
                    pass

    def _configure_window(self) -> None:
        patch_badge = " [热更新]" if is_running_patched() else ""
        self.root.title(f"HumanMouse Studio v{__version__}{patch_badge} — 拟人化键鼠定制工具")
        screen_w = max(1, self.root.winfo_screenwidth())
        screen_h = max(1, self.root.winfo_screenheight())
        backend = self._get_cursor_backend()
        virtual_bounds = backend.get_virtual_bounds().as_tuple() if backend is not None else None
        width, height, x, y, maximized, paned_ratio = _compute_restored_window_geometry(
            self._settings.get("window"),
            screen_w,
            screen_h,
            virtual_bounds=virtual_bounds,
        )
        self.root.minsize(_MIN_WINDOW_WIDTH, _MIN_WINDOW_HEIGHT)
        if x is not None and y is not None:
            self.root.geometry(f"{width}x{height}+{x}+{y}")
            self._last_normal_geometry = (width, height, x, y)
        else:
            self.root.geometry(f"{width}x{height}")
            self._last_normal_geometry = None
        self._last_normal_size = (width, height)
        self._was_maximized = maximized
        self._restore_maximized = maximized
        self._last_paned_ratio = paned_ratio
        self._pending_paned_ratio = paned_ratio

    def _init_vars(self, dry_run_default: bool) -> None:
        # Global settings
        self.profile_var = tk.StringVar(value="normal")
        self.start_delay_var = tk.StringVar(value="2.0")
        self.repeat_var = tk.StringVar(value="1")
        self.failsafe_var = tk.BooleanVar(value=True)
        self.takeover_var = tk.BooleanVar(value=True)
        self.minimize_var = tk.BooleanVar(value=True)
        self.dry_run_var = tk.BooleanVar(value=dry_run_default)

        # Cursor strip & template
        self.cursor_pos_var = tk.StringVar(value="当前鼠标: (等待读取)")
        self.template_var = tk.StringVar(value=next(iter(PRESET_TEMPLATES)))
        self.status_var = tk.StringVar(value="状态: 空闲")

        # Action editor vars
        self.action_label_var = tk.StringVar(value=_ACTION_TO_LABEL["click"])
        self.x_var = tk.StringVar(value="960")
        self.y_var = tk.StringVar(value="540")
        self.to_x_var = tk.StringVar(value="1100")
        self.to_y_var = tk.StringVar(value="620")
        self.dx_var = tk.StringVar(value="120")
        self.dy_var = tk.StringVar(value="0")
        self.button_var = tk.StringVar(value="left")
        self.radius_var = tk.StringVar(value="4")
        self.speed_var = tk.StringVar(value="1.0")
        self.text_var = tk.StringVar(value="搜索antigravity")
        self.key_var = tk.StringVar(value="enter")
        self.hotkey_var = tk.StringVar(value="ctrl+l")
        self.clicks_var = tk.StringVar(value="-5")
        self.horizontal_var = tk.BooleanVar(value=False)
        self.seconds_var = tk.StringVar(value="0.5")
        self.jitter_var = tk.StringVar(value="0.1")
        self.url_var = tk.StringVar(value="https://www.bing.com")
        self.loop_name_var = tk.StringVar(value="循环组")
        self.loop_repeat_var = tk.StringVar(value="3")
        self.loop_interval_var = tk.StringVar(value="0.5")
        self.loop_jitter_var = tk.StringVar(value="0.1")

    def _create_card(
        self,
        parent: tk.Misc,
        title: str | None = None,
        padding: tuple[int, int] = (14, 10),
    ) -> tuple[tk.Frame, ttk.Frame]:
        border = tk.Frame(
            parent,
            bg=self._palette.border_card,
            bd=0,
            highlightthickness=0,
            padx=1,
            pady=1,
        )
        self._card_borders.append(border)
        card = ttk.Frame(border, style="Card.TFrame", padding=padding)
        card.pack(fill=tk.BOTH, expand=True)
        if not title:
            return border, card

        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 6))
        sep = tk.Frame(card, bg=self._palette.border_card, height=1, bd=0, highlightthickness=0)
        sep.pack(fill=tk.X, pady=(0, 8))
        self._dividers.append(sep)
        body = ttk.Frame(card, style="Card.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        return border, body

    def apply_theme(self, theme_pref: str, persist: bool = False) -> None:
        pref = str(theme_pref or "system").strip().lower()
        if pref not in ("system", "light", "dark"):
            pref = "system"
        self._theme_pref = pref
        self._palette = get_palette(pref)
        apply_fluent_theme(self.root, self._palette)
        apply_dwm_window_style(self.root, self._palette)

        for border in self._card_borders:
            try:
                border.configure(bg=self._palette.border_card)
            except tk.TclError:
                pass
        for sep in self._dividers:
            try:
                sep.configure(bg=self._palette.border_card)
            except tk.TclError:
                pass
        if hasattr(self, "_log_border"):
            try:
                self._log_border.configure(bg=self._palette.border_control)
            except tk.TclError:
                pass
        if hasattr(self, "log_text"):
            try:
                self.log_text.configure(
                    bg=self._palette.bg_log,
                    fg=self._palette.fg_primary,
                    insertbackground=self._palette.fg_primary,
                    selectbackground=self._palette.selection_bg,
                    selectforeground=self._palette.selection_fg,
                )
            except tk.TclError:
                pass
        if hasattr(self, "theme_btn"):
            try:
                self.theme_btn.configure(text="☀" if self._palette.is_dark else "🌙")
            except tk.TclError:
                pass
        if persist:
            self._settings["theme"] = pref
            save_settings(self._settings)

    def _toggle_light_dark(self) -> None:
        next_theme = "light" if self._palette.is_dark else "dark"
        self.apply_theme(next_theme, persist=True)
        self.append_log(f"已切换为 Windows 11 {'深色' if next_theme == 'dark' else '浅色'}主题。")

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, style="Canvas.TFrame", padding=(14, 12))
        outer.pack(fill=tk.BOTH, expand=True)

        # 0. Windows 11 Fluent Header Bar
        header = ttk.Frame(outer, style="Canvas.TFrame")
        header.pack(fill=tk.X, pady=(0, 10))

        hdr_left = ttk.Frame(header, style="Canvas.TFrame")
        hdr_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(hdr_left, text="HumanMouse Studio", style="AppTitle.TLabel").pack(side=tk.LEFT)
        badge_txt = f"v{__version__} · 热更新" if is_running_patched() else f"v{__version__}"
        ttk.Label(hdr_left, text=badge_txt, style="Badge.TLabel").pack(side=tk.LEFT, padx=(10, 10))
        ttk.Label(
            hdr_left,
            text="拟人化 Windows 键鼠自动化工作台",
            style="CanvasMuted.TLabel",
        ).pack(side=tk.LEFT)

        hdr_right = ttk.Frame(header, style="Canvas.TFrame")
        hdr_right.pack(side=tk.RIGHT)
        self.theme_btn = ttk.Button(
            hdr_right,
            text="🌙",
            width=3,
            command=self._toggle_light_dark,
        )
        self.theme_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.update_btn = ttk.Button(
            hdr_right,
            text="🔄 检查更新",
            command=self._on_update_button_click,
        )
        self.update_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.settings_btn = ttk.Button(
            hdr_right,
            text="⚙ 设置",
            command=self.open_settings_dialog,
            width=8,
        )
        self.settings_btn.pack(side=tk.LEFT)

        # 1. Global config card
        top_border, top_bar = self._create_card(outer, title=None, padding=(14, 9))
        top_border.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(top_bar, text="行为风格:", style="Card.TLabel").grid(
            row=0, column=0, sticky=tk.W, padx=(0, 4)
        )
        ttk.Combobox(
            top_bar,
            textvariable=self.profile_var,
            values=sorted(PROFILES),
            state="readonly",
            width=10,
        ).grid(row=0, column=1, padx=(0, 14))

        ttk.Label(top_bar, text="启动倒计时(秒):", style="Card.TLabel").grid(
            row=0, column=2, sticky=tk.W, padx=(0, 4)
        )
        ttk.Entry(top_bar, textvariable=self.start_delay_var, width=7).grid(
            row=0, column=3, padx=(0, 14)
        )

        ttk.Label(top_bar, text="循环次数:", style="Card.TLabel").grid(
            row=0, column=4, sticky=tk.W, padx=(0, 4)
        )
        ttk.Entry(top_bar, textvariable=self.repeat_var, width=6).grid(
            row=0, column=5, padx=(0, 14)
        )

        ttk.Checkbutton(top_bar, text="ESC 急停", variable=self.failsafe_var).grid(
            row=0, column=6, padx=6
        )
        ttk.Checkbutton(top_bar, text="物理鼠标接管急停", variable=self.takeover_var).grid(
            row=0, column=7, padx=6
        )
        ttk.Checkbutton(top_bar, text="执行时最小化", variable=self.minimize_var).grid(
            row=0, column=8, padx=6
        )
        ttk.Checkbutton(top_bar, text="演练模式 (Dry-Run)", variable=self.dry_run_var).grid(
            row=0, column=9, padx=6
        )

        # 2. Live cursor & picker card strip
        cursor_border, cursor_bar = self._create_card(outer, title=None, padding=(12, 8))
        cursor_border.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(
            cursor_bar,
            textvariable=self.cursor_pos_var,
            style="Mono.TLabel",
        ).pack(side=tk.LEFT, padx=(0, 12))

        self.pick_primary_btn = ttk.Button(
            cursor_bar,
            text="🎯 3秒后拾取坐标",
            command=lambda: self.start_coordinate_picker("primary"),
        )
        self.pick_primary_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.pick_end_btn = ttk.Button(
            cursor_bar,
            text="🎯 3秒后拾取终点",
            command=lambda: self.start_coordinate_picker("end"),
        )

        ttk.Label(
            cursor_bar,
            text="提示：点击拾取后把鼠标移到目标按钮上等待 3 秒，坐标会自动填入表单。",
            style="Muted.TLabel",
        ).pack(side=tk.LEFT, padx=(8, 0))

        # 3. Main split pane: left editor card, right step list card
        self.main_paned = ttk.Panedwindow(outer, orient=tk.HORIZONTAL)
        self.main_paned.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        left_border, left_pane = self._create_card(
            self.main_paned, title="步骤编辑器 · 定制点击坐标与输入内容", padding=(14, 10)
        )
        right_border, right_pane = self._create_card(
            self.main_paned, title="任务步骤列表", padding=(14, 10)
        )
        self.main_paned.add(left_border, weight=2)
        self.main_paned.add(right_border, weight=3)

        self._build_editor_pane(left_pane)
        self._build_list_pane(right_pane)

        # 4. Bottom execution & log card
        bottom_border, bottom = self._create_card(outer, title=None, padding=(14, 10))
        bottom_border.pack(fill=tk.BOTH, expand=False)

        ctrl_row = ttk.Frame(bottom, style="Card.TFrame")
        ctrl_row.pack(fill=tk.X, pady=(0, 8))

        self.start_btn = ttk.Button(
            ctrl_row,
            text="▶ 开始执行",
            style="Accent.TButton",
            command=self.start_execution,
            width=14,
        )
        self.start_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.stop_btn = ttk.Button(
            ctrl_row,
            text="⏹ 停止 (ESC)",
            style="Danger.TButton",
            command=self.stop_execution,
            state=tk.DISABLED,
            width=14,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(ctrl_row, textvariable=self.status_var, style="Card.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )

        self._log_border = tk.Frame(
            bottom,
            bg=self._palette.border_control,
            bd=0,
            highlightthickness=0,
            padx=1,
            pady=1,
        )
        self._log_border.pack(fill=tk.BOTH, expand=True)

        log_frame = ttk.Frame(self._log_border, style="Card.TFrame")
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = tk.Text(
            log_frame,
            height=6,
            wrap=tk.WORD,
            state=tk.DISABLED,
            bd=0,
            highlightthickness=0,
            relief=tk.FLAT,
            padx=8,
            pady=6,
            font=("Consolas", 9),
        )
        log_scroll = ttk.Scrollbar(
            log_frame,
            orient=tk.VERTICAL,
            style="Vertical.TScrollbar",
            command=self.log_text.yview,
        )
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def _build_editor_pane(self, parent: ttk.Frame) -> None:
        type_row = ttk.Frame(parent, style="Card.TFrame")
        type_row.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(type_row, text="动作类型:", width=11, style="Card.TLabel").pack(side=tk.LEFT)
        self.action_combo = ttk.Combobox(
            type_row,
            textvariable=self.action_label_var,
            values=[label for _, label in ACTION_SPECS],
            state="readonly",
            width=18,
        )
        self.action_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.action_combo.bind("<<ComboboxSelected>>", lambda _e: self._rebuild_form_fields())

        self.fields_frame = ttk.Frame(parent, style="Card.TFrame")
        self.fields_frame.pack(fill=tk.BOTH, expand=True, pady=(4, 8))

        btn_row = ttk.Frame(parent, style="Card.TFrame")
        btn_row.pack(fill=tk.X, pady=(4, 0))

        ttk.Button(
            btn_row,
            text="➕ 添加步骤",
            style="Accent.TButton",
            command=self._on_add_step,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            btn_row,
            text="↳ 加入选中循环",
            command=self._on_add_to_loop,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            btn_row,
            text="✏️ 更新选中",
            command=self._on_update_selected,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            btn_row,
            text="重置字段",
            command=self._reset_form_defaults,
        ).pack(side=tk.LEFT)

    def _build_list_pane(self, parent: ttk.Frame) -> None:
        file_row = ttk.Frame(parent, style="Card.TFrame")
        file_row.pack(fill=tk.X, pady=(0, 8))

        ttk.Button(file_row, text="📂 导入 JSON", command=self._on_import_json).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(file_row, text="💾 保存 JSON", command=self._on_save_json).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        ttk.Combobox(
            file_row,
            textvariable=self.template_var,
            values=list(PRESET_TEMPLATES.keys()),
            state="readonly",
            width=24,
        ).pack(side=tk.LEFT, padx=(0, 6), fill=tk.X, expand=True)
        ttk.Button(file_row, text="⚡ 载入模板", command=self._on_load_template).pack(side=tk.LEFT)

        tree_frame = ttk.Frame(parent, style="Card.TFrame")
        tree_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        self.tree = ttk.Treeview(
            tree_frame,
            columns=("idx", "action", "detail"),
            show="tree headings",
            selectmode="extended",
        )
        self.tree.heading("#0", text="层级")
        self.tree.heading("idx", text="#")
        self.tree.heading("action", text="动作")
        self.tree.heading("detail", text="参数详情")
        self.tree.column("#0", width=46, minwidth=36, anchor=tk.CENTER, stretch=False)
        self.tree.column("idx", width=56, minwidth=44, anchor=tk.CENTER, stretch=False)
        self.tree.column("action", width=110, minwidth=85, anchor=tk.W, stretch=False)
        self.tree.column("detail", width=330, minwidth=170, anchor=tk.W, stretch=True)

        tree_scroll = ttk.Scrollbar(
            tree_frame,
            orient=tk.VERTICAL,
            style="Vertical.TScrollbar",
            command=self.tree.yview,
        )
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        row_btns = ttk.Frame(parent, style="Card.TFrame")
        row_btns.pack(fill=tk.X, pady=(0, 5))

        ttk.Button(row_btns, text="↑ 上移", command=lambda: self.move_selected(-1)).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(row_btns, text="↓ 下移", command=lambda: self.move_selected(1)).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(row_btns, text="复制", command=self.duplicate_selected).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(row_btns, text="删除", command=self.delete_selected).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(row_btns, text="清空全部", command=self.clear_steps).pack(side=tk.RIGHT)

        loop_btns = ttk.Frame(parent, style="Card.TFrame")
        loop_btns.pack(fill=tk.X)
        ttk.Button(
            loop_btns,
            text="🔁 组合为循环（可多选 Ctrl/Shift）",
            command=self._on_group_into_loop,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            loop_btns,
            text="📤 拆分循环",
            command=self._on_ungroup_loop,
        ).pack(side=tk.LEFT)

    def current_action_type(self) -> str:
        return _LABEL_TO_ACTION.get(self.action_label_var.get(), "click")

    def select_action_type(self, action_key: str) -> None:
        key = action_key.strip().lower()
        if key not in _ACTION_TO_LABEL:
            raise ValueError(f"Unsupported action type: {action_key!r}")
        self.action_label_var.set(_ACTION_TO_LABEL[key])
        self._rebuild_form_fields()

    def _add_field_row(
        self,
        row: int,
        label: str,
        var: tk.StringVar,
        hint: str = "",
        width: int = 22,
    ) -> ttk.Entry:
        ttk.Label(self.fields_frame, text=label, width=12, style="Card.TLabel").grid(
            row=row, column=0, sticky=tk.W, pady=4, padx=(0, 6)
        )
        entry = ttk.Entry(self.fields_frame, textvariable=var, width=width)
        entry.grid(row=row, column=1, sticky=tk.EW, pady=4)
        if hint:
            ttk.Label(self.fields_frame, text=hint, style="Muted.TLabel").grid(
                row=row, column=2, sticky=tk.W, padx=(8, 0)
            )
        return entry

    def _rebuild_form_fields(self) -> None:
        for child in self.fields_frame.winfo_children():
            child.destroy()
        self.fields_frame.columnconfigure(1, weight=1)

        kind = self.current_action_type()
        if kind == "drag":
            self.pick_primary_btn.configure(text="🎯 3秒拾取起点")
            if not self.pick_end_btn.winfo_ismapped():
                self.pick_end_btn.pack(side=tk.LEFT, padx=(0, 6), after=self.pick_primary_btn)
        else:
            self.pick_primary_btn.configure(text="🎯 3秒后拾取坐标")
            if self.pick_end_btn.winfo_ismapped():
                self.pick_end_btn.pack_forget()

        r = 0
        if kind in ("click", "double_click", "right_click"):
            self._add_field_row(r, "目标 X:", self.x_var, "留空则点击当前位置")
            r += 1
            self._add_field_row(r, "目标 Y:", self.y_var, "像素坐标")
            r += 1
            if kind != "right_click":
                ttk.Label(self.fields_frame, text="鼠标按键:", width=12).grid(
                    row=r, column=0, sticky=tk.W, pady=4, padx=(0, 6)
                )
                ttk.Combobox(
                    self.fields_frame,
                    textvariable=self.button_var,
                    values=("left", "right", "middle"),
                    state="readonly",
                    width=16,
                ).grid(row=r, column=1, sticky=tk.W, pady=4)
                r += 1
            self._add_field_row(r, "落点半径(px):", self.radius_var, "随机微偏移半径，0为精确点")
            r += 1
            self._add_field_row(r, "移动速度:", self.speed_var, "默认 1.0")
        elif kind == "move":
            self._add_field_row(r, "目标 X:", self.x_var, "像素坐标")
            r += 1
            self._add_field_row(r, "目标 Y:", self.y_var, "像素坐标")
            r += 1
            self._add_field_row(r, "落点半径(px):", self.radius_var, "默认 0~5")
            r += 1
            self._add_field_row(r, "速度倍率:", self.speed_var, "默认 1.0")
        elif kind == "move_rel":
            self._add_field_row(r, "水平偏移 dX:", self.dx_var, "右正左负")
            r += 1
            self._add_field_row(r, "垂直偏移 dY:", self.dy_var, "下正上负")
            r += 1
            self._add_field_row(r, "速度倍率:", self.speed_var, "默认 1.0")
        elif kind == "drag":
            self._add_field_row(r, "起点 X:", self.x_var, "留空则从当前位置拖")
            r += 1
            self._add_field_row(r, "起点 Y:", self.y_var, "留空则从当前位置拖")
            r += 1
            self._add_field_row(r, "终点 X:", self.to_x_var, "必填")
            r += 1
            self._add_field_row(r, "终点 Y:", self.to_y_var, "必填")
            r += 1
            ttk.Label(self.fields_frame, text="鼠标按键:", width=12).grid(
                row=r, column=0, sticky=tk.W, pady=4, padx=(0, 6)
            )
            ttk.Combobox(
                self.fields_frame,
                textvariable=self.button_var,
                values=("left", "right", "middle"),
                state="readonly",
                width=16,
            ).grid(row=r, column=1, sticky=tk.W, pady=4)
            r += 1
            self._add_field_row(r, "速度倍率:", self.speed_var, "默认 1.0")
        elif kind == "type":
            self._add_field_row(r, "输入文本:", self.text_var, "支持中英文混合逐字输入", width=28)
            r += 1
            self._add_field_row(r, "打字速度:", self.speed_var, "默认 1.0")
        elif kind == "press":
            ttk.Label(self.fields_frame, text="按键名称:", width=12, style="Card.TLabel").grid(
                row=r, column=0, sticky=tk.W, pady=4, padx=(0, 6)
            )
            ttk.Combobox(
                self.fields_frame,
                textvariable=self.key_var,
                values=_COMMON_KEYS,
                width=20,
            ).grid(row=r, column=1, sticky=tk.EW, pady=4)
            ttk.Label(self.fields_frame, text="如 enter / tab / f5", style="Muted.TLabel").grid(
                row=r, column=2, sticky=tk.W, padx=(8, 0)
            )
        elif kind == "hotkey":
            ttk.Label(self.fields_frame, text="组合快捷键:", width=12, style="Card.TLabel").grid(
                row=r, column=0, sticky=tk.W, pady=4, padx=(0, 6)
            )
            ttk.Combobox(
                self.fields_frame,
                textvariable=self.hotkey_var,
                values=_COMMON_HOTKEYS,
                width=20,
            ).grid(row=r, column=1, sticky=tk.EW, pady=4)
            ttk.Label(self.fields_frame, text="用 + 连接，如 ctrl+l", style="Muted.TLabel").grid(
                row=r, column=2, sticky=tk.W, padx=(8, 0)
            )
        elif kind == "scroll":
            self._add_field_row(r, "滚动格数:", self.clicks_var, "正数向上/右，负数向下/左")
            r += 1
            self._add_field_row(r, "可选 X:", self.x_var, "留空则在当前位置滚动")
            r += 1
            self._add_field_row(r, "可选 Y:", self.y_var, "留空则在当前位置滚动")
            r += 1
            ttk.Checkbutton(
                self.fields_frame,
                text="横向滚动 (Horizontal)",
                variable=self.horizontal_var,
            ).grid(row=r, column=1, sticky=tk.W, pady=4)
        elif kind == "pause":
            self._add_field_row(r, "等待秒数:", self.seconds_var, "例如 0.5 或 2.5")
            r += 1
            self._add_field_row(r, "随机波动(±秒):", self.jitter_var, "让停顿更自然")
        elif kind == "open_url":
            self._add_field_row(r, "网址 URL:", self.url_var, "以 http:// 或 https:// 开头", width=30)
        elif kind == "loop":
            self._add_field_row(r, "循环组名称:", self.loop_name_var, "例如 翻页浏览")
            r += 1
            self._add_field_row(r, "循环次数:", self.loop_repeat_var, "至少 1 次")
            r += 1
            self._add_field_row(r, "每轮间隔(秒):", self.loop_interval_var, "轮次之间的停顿")
            r += 1
            self._add_field_row(r, "间隔波动(±秒):", self.loop_jitter_var, "随机微调间隔")
            r += 1
            ttk.Label(
                self.fields_frame,
                text="提示：选中右侧多个步骤点「🔁 组合为循环」，或选中循环组后修改上方参数点「✏️ 更新选中」。",
                style="Muted.TLabel",
                wraplength=310,
                justify=tk.LEFT,
            ).grid(row=r, column=0, columnspan=3, sticky=tk.W, pady=(6, 0))

    def _build_action_from_form(
        self,
        existing_loop_actions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        kind = self.current_action_type()
        raw: dict[str, Any] = {"action": kind}

        if kind in ("click", "double_click", "right_click"):
            sx, sy = self.x_var.get().strip(), self.y_var.get().strip()
            if (sx == "") != (sy == ""):
                raise ValueError("目标 X 和 Y 必须同时填写或同时留空")
            if sx and sy:
                raw["x"] = _safe_int_str(sx, "目标 X")
                raw["y"] = _safe_int_str(sy, "目标 Y")
            raw["button"] = "right" if kind == "right_click" else self.button_var.get()
            raw["radius"] = _safe_float_str(self.radius_var.get() or "0", "落点半径")
            raw["speed"] = _safe_float_str(self.speed_var.get() or "1.0", "移动速度")
        elif kind == "move":
            raw["x"] = _safe_int_str(self.x_var.get(), "目标 X")
            raw["y"] = _safe_int_str(self.y_var.get(), "目标 Y")
            raw["radius"] = _safe_float_str(self.radius_var.get() or "0", "落点半径")
            raw["speed"] = _safe_float_str(self.speed_var.get() or "1.0", "速度倍率")
        elif kind == "move_rel":
            raw["dx"] = _safe_int_str(self.dx_var.get(), "水平偏移 dX")
            raw["dy"] = _safe_int_str(self.dy_var.get(), "垂直偏移 dY")
            raw["speed"] = _safe_float_str(self.speed_var.get() or "1.0", "速度倍率")
        elif kind == "drag":
            sx, sy = self.x_var.get().strip(), self.y_var.get().strip()
            if (sx == "") != (sy == ""):
                raise ValueError("起点 X 和起点 Y 必须同时填写或同时留空")
            if sx and sy:
                raw["from_x"] = _safe_int_str(sx, "起点 X")
                raw["from_y"] = _safe_int_str(sy, "起点 Y")
            raw["to_x"] = _safe_int_str(self.to_x_var.get(), "终点 X")
            raw["to_y"] = _safe_int_str(self.to_y_var.get(), "终点 Y")
            raw["button"] = self.button_var.get()
            raw["speed"] = _safe_float_str(self.speed_var.get() or "1.0", "速度倍率")
        elif kind == "type":
            raw["text"] = self.text_var.get()
            raw["speed"] = _safe_float_str(self.speed_var.get() or "1.0", "打字速度")
        elif kind == "press":
            raw["key"] = self.key_var.get()
        elif kind == "hotkey":
            raw["keys"] = parse_hotkey_text(self.hotkey_var.get())
        elif kind == "scroll":
            raw["clicks"] = _safe_int_str(self.clicks_var.get(), "滚动格数")
            sx, sy = self.x_var.get().strip(), self.y_var.get().strip()
            if (sx == "") != (sy == ""):
                raise ValueError("可选 X 和 Y 必须同时填写或同时留空")
            if sx and sy:
                raw["x"] = _safe_int_str(sx, "可选 X")
                raw["y"] = _safe_int_str(sy, "可选 Y")
            raw["horizontal"] = bool(self.horizontal_var.get())
        elif kind == "pause":
            raw["seconds"] = _safe_float_str(self.seconds_var.get(), "等待秒数")
            raw["jitter"] = _safe_float_str(self.jitter_var.get() or "0", "随机波动")
        elif kind == "open_url":
            raw["url"] = self.url_var.get()
        elif kind == "loop":
            if not existing_loop_actions:
                raise ValueError("请先在右侧选中要循环的步骤，再点击「🔁 组合为循环」")
            raw["name"] = self.loop_name_var.get().strip() or "循环组"
            raw["repeat"] = _safe_int_str(self.loop_repeat_var.get(), "循环次数")
            raw["interval"] = _safe_float_str(self.loop_interval_var.get() or "0", "每轮间隔")
            raw["jitter"] = _safe_float_str(self.loop_jitter_var.get() or "0", "间隔波动")
            raw["actions"] = copy.deepcopy(existing_loop_actions)

        return validate_action(raw)

    def _populate_form_from_action(self, item: dict[str, Any]) -> None:
        kind = str(item["action"])
        self.select_action_type(kind)

        if kind in ("click", "double_click", "right_click"):
            self.x_var.set(str(item["x"]) if "x" in item else "")
            self.y_var.set(str(item["y"]) if "y" in item else "")
            self.button_var.set(str(item.get("button", "left")))
            self.radius_var.set(str(item.get("radius", 0.0)))
            self.speed_var.set(str(item.get("speed", 1.0)))
        elif kind == "move":
            self.x_var.set(str(item["x"]))
            self.y_var.set(str(item["y"]))
            self.radius_var.set(str(item.get("radius", 0.0)))
            self.speed_var.set(str(item.get("speed", 1.0)))
        elif kind == "move_rel":
            self.dx_var.set(str(item["dx"]))
            self.dy_var.set(str(item["dy"]))
            self.speed_var.set(str(item.get("speed", 1.0)))
        elif kind == "drag":
            self.x_var.set(str(item["from_x"]) if "from_x" in item else "")
            self.y_var.set(str(item["from_y"]) if "from_y" in item else "")
            self.to_x_var.set(str(item["to_x"]))
            self.to_y_var.set(str(item["to_y"]))
            self.button_var.set(str(item.get("button", "left")))
            self.speed_var.set(str(item.get("speed", 1.0)))
        elif kind == "type":
            self.text_var.set(str(item.get("text", "")))
            self.speed_var.set(str(item.get("speed", 1.0)))
        elif kind == "press":
            self.key_var.set(str(item.get("key", "enter")))
        elif kind == "hotkey":
            self.hotkey_var.set(format_hotkey_text(list(item.get("keys", []))))
        elif kind == "scroll":
            self.clicks_var.set(str(item.get("clicks", -5)))
            self.x_var.set(str(item["x"]) if "x" in item else "")
            self.y_var.set(str(item["y"]) if "y" in item else "")
            self.horizontal_var.set(bool(item.get("horizontal", False)))
        elif kind == "pause":
            self.seconds_var.set(str(item.get("seconds", 0.5)))
            self.jitter_var.set(str(item.get("jitter", 0.0)))
        elif kind == "open_url":
            self.url_var.set(str(item.get("url", "https://www.bing.com")))
        elif kind == "loop":
            self.loop_name_var.set(str(item.get("name", "循环组")))
            self.loop_repeat_var.set(str(item.get("repeat", 3)))
            self.loop_interval_var.set(str(item.get("interval", 0.5)))
            self.loop_jitter_var.set(str(item.get("jitter", 0.1)))

    @staticmethod
    def _path_to_iid(path: tuple[int, ...]) -> str:
        return ".".join(str(i) for i in path)

    @staticmethod
    def _iid_to_path(iid: str) -> tuple[int, ...]:
        return tuple(int(part) for part in iid.split("."))

    def _get_container_and_index(
        self, path: tuple[int, ...]
    ) -> tuple[list[dict[str, Any]], int]:
        container: list[dict[str, Any]] = self.actions
        for idx in path[:-1]:
            container = container[idx]["actions"]
        return container, path[-1]

    def _get_action_at(self, path: tuple[int, ...]) -> dict[str, Any]:
        container, idx = self._get_container_and_index(path)
        return container[idx]

    def _selected_paths(self) -> list[tuple[int, ...]]:
        return sorted(self._iid_to_path(iid) for iid in self.tree.selection())

    def _selected_path(self) -> tuple[int, ...] | None:
        paths = self._selected_paths()
        return paths[0] if len(paths) == 1 else None

    def _refresh_tree(self, select_path: tuple[int, ...] | None = None) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)

        def _insert_items(
            items: list[dict[str, Any]],
            parent_iid: str,
            prefix: tuple[int, ...],
        ) -> None:
            for idx, item in enumerate(items):
                path = prefix + (idx,)
                iid = self._path_to_iid(path)
                num_label = ".".join(str(i + 1) for i in path)
                self.tree.insert(
                    parent_iid,
                    tk.END,
                    iid=iid,
                    text="",
                    open=True,
                    values=(
                        num_label,
                        format_action_label(str(item["action"])),
                        format_action_summary(item),
                    ),
                )
                if item.get("action") == "loop":
                    _insert_items(list(item.get("actions", [])), parent_iid=iid, prefix=path)

        _insert_items(self.actions, parent_iid="", prefix=())
        if select_path is not None:
            iid = self._path_to_iid(select_path)
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)

    def _on_tree_select(self, _event: Any) -> None:
        path = self._selected_path()
        if path is not None:
            try:
                item = self._get_action_at(path)
                self._populate_form_from_action(item)
            except (IndexError, KeyError):
                pass

    def _reset_form_defaults(self) -> None:
        self.x_var.set("960")
        self.y_var.set("540")
        self.to_x_var.set("1100")
        self.to_y_var.set("620")
        self.dx_var.set("120")
        self.dy_var.set("0")
        self.button_var.set("left")
        self.radius_var.set("4")
        self.speed_var.set("1.0")
        self.text_var.set("搜索antigravity")
        self.key_var.set("enter")
        self.hotkey_var.set("ctrl+l")
        self.clicks_var.set("-5")
        self.horizontal_var.set(False)
        self.seconds_var.set("0.5")
        self.jitter_var.set("0.1")
        self.url_var.set("https://www.bing.com")
        self.loop_name_var.set("循环组")
        self.loop_repeat_var.set("3")
        self.loop_interval_var.set("0.5")
        self.loop_jitter_var.set("0.1")

    def add_step_from_form(self) -> dict[str, Any]:
        action = self._build_action_from_form()
        self.actions.append(action)
        self._refresh_tree(select_path=(len(self.actions) - 1,))
        return action

    def add_step_to_selected_loop(self) -> tuple[tuple[int, ...], dict[str, Any]]:
        path = self._selected_path()
        if path is None:
            raise ValueError("请先在右侧选中一个「循环组合」节点（或其内部子步骤）")
        if self.current_action_type() == "loop":
            raise ValueError("请先在左侧选择要加入循环的具体动作（如点击、输入文本、等待等）")

        selected = self._get_action_at(path)
        action = self._build_action_from_form()
        if selected.get("action") == "loop":
            target_list = selected["actions"]
            target_list.append(action)
            new_path = path + (len(target_list) - 1,)
        elif len(path) > 1:
            container, idx = self._get_container_and_index(path)
            container.insert(idx + 1, action)
            new_path = path[:-1] + (idx + 1,)
        else:
            raise ValueError("选中的不是循环组；请先选中「循环组合」或其子步骤")

        self._refresh_tree(select_path=new_path)
        return new_path, action

    def update_selected_from_form(self) -> dict[str, Any]:
        path = self._selected_path()
        if path is None:
            raise ValueError("请先在右侧列表中选中单个要更新的步骤")
        container, idx = self._get_container_and_index(path)
        existing = container[idx]
        existing_sub = existing.get("actions") if existing.get("action") == "loop" else None
        action = self._build_action_from_form(existing_loop_actions=existing_sub)
        container[idx] = action
        self._refresh_tree(select_path=path)
        return action

    def _on_add_step(self) -> None:
        try:
            action = self.add_step_from_form()
            self.append_log(
                f"已添加步骤 #{len(self.actions)}: {format_action_label(action['action'])} "
                f"({format_action_summary(action)})"
            )
        except ValueError as exc:
            messagebox.showerror("参数无效", str(exc), parent=self.root)

    def _on_add_to_loop(self) -> None:
        try:
            new_path, action = self.add_step_to_selected_loop()
            step_num = ".".join(str(i + 1) for i in new_path)
            self.append_log(
                f"已加入循环步骤 #{step_num}: {format_action_label(action['action'])} "
                f"({format_action_summary(action)})"
            )
        except ValueError as exc:
            messagebox.showerror("无法加入循环", str(exc), parent=self.root)

    def _on_update_selected(self) -> None:
        try:
            path = self._selected_path()
            action = self.update_selected_from_form()
            assert path is not None
            step_num = ".".join(str(i + 1) for i in path)
            self.append_log(
                f"已更新步骤 #{step_num}: {format_action_label(action['action'])} "
                f"({format_action_summary(action)})"
            )
        except ValueError as exc:
            messagebox.showerror("无法更新", str(exc), parent=self.root)

    def move_selected(self, delta: int) -> None:
        path = self._selected_path()
        if path is None:
            return
        container, idx = self._get_container_and_index(path)
        new_idx = idx + delta
        if 0 <= new_idx < len(container):
            container[idx], container[new_idx] = container[new_idx], container[idx]
            self._refresh_tree(select_path=path[:-1] + (new_idx,))

    def duplicate_selected(self) -> None:
        path = self._selected_path()
        if path is None:
            return
        container, idx = self._get_container_and_index(path)
        copied = copy.deepcopy(container[idx])
        container.insert(idx + 1, copied)
        self._refresh_tree(select_path=path[:-1] + (idx + 1,))

    def _prune_empty_loops(self, items: list[dict[str, Any]]) -> int:
        removed = 0
        kept: list[dict[str, Any]] = []
        for item in items:
            if item.get("action") == "loop":
                sub = item.get("actions", [])
                removed += self._prune_empty_loops(sub)
                if not sub:
                    removed += 1
                    continue
            kept.append(item)
        items[:] = kept
        return removed

    def delete_selected(self) -> None:
        paths = self._selected_paths()
        if not paths:
            return
        last_parent: tuple[int, ...] = ()
        first_idx = 0
        for path in reversed(paths):
            container, idx = self._get_container_and_index(path)
            del container[idx]
            last_parent = path[:-1]
            first_idx = idx
        pruned = self._prune_empty_loops(self.actions)
        if pruned:
            self.append_log("已自动移除变为空的循环组合。")
        next_path: tuple[int, ...] | None = None
        if not pruned:
            try:
                container = self.actions
                for p_idx in last_parent:
                    container = container[p_idx]["actions"]
                if container:
                    next_path = last_parent + (min(first_idx, len(container) - 1),)
            except (IndexError, KeyError):
                next_path = None
        self._refresh_tree(select_path=next_path)

    def clear_steps(self) -> None:
        self.actions.clear()
        self._refresh_tree()

    def group_selected_into_loop(
        self,
        name: str = "循环组",
        repeat: int = 3,
        interval: float = 0.5,
        jitter: float = 0.1,
    ) -> tuple[int, ...]:
        paths = self._selected_paths()
        if not paths:
            raise ValueError("请先在右侧步骤列表中选中要组合的步骤（支持 Ctrl/Shift 多选）")
        parents = {p[:-1] for p in paths}
        if len(parents) != 1:
            raise ValueError("请选择同一层级中的步骤进行组合（不能跨循环层级混选）")
        parent_prefix = next(iter(parents))
        indices = [p[-1] for p in paths]
        if indices != list(range(indices[0], indices[-1] + 1)):
            raise ValueError("请选择连续的步骤进行组合（可使用 Shift 连续多选）")

        container = self.actions
        for p_idx in parent_prefix:
            container = container[p_idx]["actions"]

        grouped = [copy.deepcopy(container[i]) for i in indices]
        loop_action = validate_action(
            {
                "action": "loop",
                "name": name,
                "repeat": repeat,
                "interval": interval,
                "jitter": jitter,
                "actions": grouped,
            }
        )
        container[indices[0] : indices[-1] + 1] = [loop_action]
        new_path = parent_prefix + (indices[0],)
        self._refresh_tree(select_path=new_path)
        self._populate_form_from_action(loop_action)
        self.append_log(
            f"已组合 {len(grouped)} 个步骤为循环：{format_action_summary(loop_action)}"
        )
        return new_path

    def ungroup_selected_loop(self) -> tuple[int, ...]:
        path = self._selected_path()
        if path is None:
            raise ValueError("请先选中一个「循环组合」节点")
        container, idx = self._get_container_and_index(path)
        item = container[idx]
        if item.get("action") != "loop":
            raise ValueError("选中的步骤不是「循环组合」")
        children = copy.deepcopy(item["actions"])
        container[idx : idx + 1] = children
        first_path = path[:-1] + (idx,)
        self._refresh_tree(select_path=first_path)
        self.append_log(f"已拆分循环「{item.get('name', '循环组')}」，还原 {len(children)} 个步骤。")
        return first_path

    def _on_group_into_loop(self) -> None:
        paths = self._selected_paths()
        if not paths:
            messagebox.showwarning(
                "提示",
                "请先在右侧选中要循环的步骤（可按住 Ctrl 或 Shift 多选）。",
                parent=self.root,
            )
            return
        parents = {p[:-1] for p in paths}
        indices = [p[-1] for p in paths]
        if len(parents) != 1 or indices != list(range(indices[0], indices[-1] + 1)):
            messagebox.showerror(
                "无法组合",
                "请选择同一层级中连续的步骤进行组合（可先用 ↑ 上移 / ↓ 下移 调整顺序）。",
                parent=self.root,
            )
            return

        dlg = tk.Toplevel(self.root)
        dlg.title("组合步骤为循环")
        dlg.configure(bg=self._palette.bg_canvas)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)
        apply_dwm_window_style(dlg, self._palette)

        name_v = tk.StringVar(value=self.loop_name_var.get() or "循环组")
        rep_v = tk.StringVar(value=self.loop_repeat_var.get() or "3")
        int_v = tk.StringVar(value=self.loop_interval_var.get() or "0.5")
        jit_v = tk.StringVar(value=self.loop_jitter_var.get() or "0.1")

        frm = ttk.Frame(dlg, style="Canvas.TFrame", padding=16)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frm,
            text=f"已选 {len(paths)} 个连续步骤，设置循环参数：",
            style="Canvas.TLabel",
        ).grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 8))
        rows = [
            ("循环组名称:", name_v),
            ("循环次数:", rep_v),
            ("每轮间隔(秒):", int_v),
            ("间隔波动(±秒):", jit_v),
        ]
        for r_idx, (lbl, var) in enumerate(rows, start=1):
            ttk.Label(frm, text=lbl, width=14, style="Canvas.TLabel").grid(
                row=r_idx, column=0, sticky=tk.W, pady=4
            )
            ttk.Entry(frm, textvariable=var, width=20).grid(row=r_idx, column=1, sticky=tk.EW, pady=4)

        def _confirm() -> None:
            try:
                repeat = _safe_int_str(rep_v.get(), "循环次数")
                interval = _safe_float_str(int_v.get() or "0", "每轮间隔")
                jitter = _safe_float_str(jit_v.get() or "0", "间隔波动")
                self.group_selected_into_loop(
                    name=name_v.get().strip() or "循环组",
                    repeat=repeat,
                    interval=interval,
                    jitter=jitter,
                )
                dlg.destroy()
            except ValueError as exc:
                messagebox.showerror("参数无效", str(exc), parent=dlg)

        btn_frm = ttk.Frame(frm, style="Canvas.TFrame")
        btn_frm.grid(row=len(rows) + 1, column=0, columnspan=2, sticky=tk.E, pady=(12, 0))
        ttk.Button(btn_frm, text="确定组合", style="Accent.TButton", command=_confirm).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(btn_frm, text="取消", command=dlg.destroy).pack(side=tk.LEFT)
        dlg.bind("<Return>", lambda _e: _confirm())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

    def _on_ungroup_loop(self) -> None:
        try:
            self.ungroup_selected_loop()
        except ValueError as exc:
            messagebox.showwarning("提示", str(exc), parent=self.root)

    def load_template(self, name: str) -> None:
        if name not in PRESET_TEMPLATES:
            raise ValueError(f"Unknown preset template: {name!r}")
        tpl = PRESET_TEMPLATES[name]
        self.profile_var.set(str(tpl.get("profile", "normal")))
        self.repeat_var.set(str(tpl.get("repeat", 1)))
        self.start_delay_var.set(str(tpl.get("start_delay", 2.0)))
        self.actions = [validate_action(a) for a in tpl["actions"]]
        self._refresh_tree(select_path=(0,) if self.actions else None)
        if self.actions:
            self._populate_form_from_action(self.actions[0])
        self.append_log(f"已载入模板「{name}」（共 {len(self.actions)} 个顶层步骤）。")

    def _on_load_template(self) -> None:
        try:
            self.load_template(self.template_var.get())
        except Exception as exc:
            messagebox.showerror("载入模板失败", str(exc), parent=self.root)

    def save_to_file(self, path: Path) -> None:
        repeat = _safe_int_str(self.repeat_var.get(), "循环次数")
        delay = _safe_float_str(self.start_delay_var.get() or "0", "启动倒计时")
        save_workflow(
            path,
            self.actions,
            profile=self.profile_var.get(),
            repeat=repeat,
            start_delay=delay,
        )
        self.append_log(f"已保存工作流到: {path}")

    def load_from_file(self, path: Path) -> None:
        loaded = load_workflow(path)
        self.profile_var.set(loaded["profile"])
        self.repeat_var.set(str(loaded["repeat"]))
        self.start_delay_var.set(str(loaded["start_delay"]))
        self.actions = list(loaded["actions"])
        self._refresh_tree(select_path=(0,) if self.actions else None)
        if self.actions:
            self._populate_form_from_action(self.actions[0])
        self.append_log(f"已导入工作流: {path}（共 {len(self.actions)} 步）")

    def _on_save_json(self) -> None:
        if not self.actions:
            messagebox.showwarning("提示", "当前步骤列表为空，请先添加步骤。", parent=self.root)
            return
        file_path = filedialog.asksaveasfilename(
            parent=self.root,
            title="保存任务工作流",
            defaultextension=".json",
            filetypes=[("JSON 工作流", "*.json"), ("所有文件", "*.*")],
        )
        if not file_path:
            return
        try:
            self.save_to_file(Path(file_path))
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self.root)

    def _on_import_json(self) -> None:
        file_path = filedialog.askopenfilename(
            parent=self.root,
            title="导入任务工作流",
            filetypes=[("JSON 工作流", "*.json"), ("所有文件", "*.*")],
        )
        if not file_path:
            return
        try:
            self.load_from_file(Path(file_path))
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc), parent=self.root)

    def _get_cursor_backend(self) -> Win32MouseBackend | None:
        if self._cursor_backend is None:
            try:
                self._cursor_backend = Win32MouseBackend(dpi_aware=False)
            except Exception:
                return None
        return self._cursor_backend

    def _schedule_cursor_poll(self) -> None:
        if self._closed:
            return
        backend = self._get_cursor_backend()
        if backend is None:
            self.cursor_pos_var.set("当前鼠标: 不可用（非 Windows 桌面）")
        else:
            try:
                pt = backend.get_cursor_pos()
                self.cursor_pos_var.set(f"当前鼠标: ({pt.x}, {pt.y})")
            except OSError:
                self.cursor_pos_var.set("当前鼠标: 不可用（非活动桌面）")
        try:
            self._poll_after_id = self.root.after(120, self._schedule_cursor_poll)
        except tk.TclError:
            pass

    def start_coordinate_picker(self, target: str = "primary") -> None:
        if self._pick_after_id is not None:
            try:
                self.root.after_cancel(self._pick_after_id)
            except tk.TclError:
                pass
            self._pick_after_id = None

        self._tick_picker(3, target)

    def _tick_picker(self, seconds_left: int, target: str) -> None:
        if self._closed:
            return
        if seconds_left > 0:
            self.status_var.set(f"拾取倒计时 {seconds_left} 秒：请将鼠标移动到目标位置...")
            try:
                self._pick_after_id = self.root.after(
                    1000, lambda: self._tick_picker(seconds_left - 1, target)
                )
            except tk.TclError:
                pass
            return

        self._pick_after_id = None
        backend = self._get_cursor_backend()
        if backend is None:
            self.status_var.set("拾取失败：无法初始化 Windows 鼠标读取")
            return
        try:
            pt = backend.get_cursor_pos()
        except OSError as exc:
            self.status_var.set(f"拾取失败：{exc}")
            messagebox.showwarning("无法读取鼠标坐标", str(exc), parent=self.root)
            return

        if target == "end" and self.current_action_type() == "drag":
            self.to_x_var.set(str(pt.x))
            self.to_y_var.set(str(pt.y))
            self.append_log(f"已拾取拖拽终点坐标: ({pt.x}, {pt.y})")
        else:
            self.x_var.set(str(pt.x))
            self.y_var.set(str(pt.y))
            self.append_log(f"已拾取坐标: ({pt.x}, {pt.y})")
        self.status_var.set(f"已填入坐标 ({pt.x}, {pt.y})")

    def append_log(self, message: str) -> None:
        if self._closed:
            return
        ts = time.strftime("%H:%M:%S")
        try:
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, f"[{ts}] {message}\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        except tk.TclError:
            pass

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if not self._closed:
            self._ui_queue.put(fn)

    def drain_ui_events(self) -> None:
        """Execute all queued worker-thread UI callbacks safely on the main thread."""
        while not self._closed:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            fn()

    def _schedule_ui_pump(self) -> None:
        if self._closed:
            return
        self.drain_ui_events()
        try:
            self._queue_after_id = self.root.after(30, self._schedule_ui_pump)
        except tk.TclError:
            pass

    def start_execution(self) -> None:
        if self._is_running:
            return
        if not self.actions:
            messagebox.showwarning("提示", "请先添加至少一个步骤后再执行。", parent=self.root)
            return

        try:
            repeat = _safe_int_str(self.repeat_var.get(), "循环次数")
            if repeat < 1:
                raise ValueError("循环次数必须大于等于 1")
            start_delay = _safe_float_str(self.start_delay_var.get() or "0", "启动倒计时")
            if start_delay < 0.0:
                raise ValueError("启动倒计时不能小于 0")
            actions_snapshot = [validate_action(a) for a in self.actions]
        except ValueError as exc:
            messagebox.showerror("配置有误", str(exc), parent=self.root)
            return

        profile = self.profile_var.get()
        dry_run = bool(self.dry_run_var.get())
        enable_failsafe = bool(self.failsafe_var.get())
        enable_takeover = bool(self.takeover_var.get())
        minimize = bool(self.minimize_var.get()) and not dry_run

        self._stop_event.clear()
        self._is_running = True
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.status_var.set("状态: 演练执行中..." if dry_run else "状态: 正在执行...")

        if minimize:
            self._minimized_for_run = True
            self.root.iconify()

        def on_log(msg: str) -> None:
            self._post_ui(lambda m=msg: self.append_log(m))

        def on_tree_step(
            round_idx: int,
            total_rounds: int,
            step_path: tuple[int, ...],
            _item: dict[str, Any],
            loop_ctx: str,
        ) -> None:
            def _ui_step() -> None:
                step_num = ".".join(str(i + 1) for i in step_path)
                ctx_txt = f" · {loop_ctx}" if loop_ctx else ""
                self.status_var.set(
                    f"状态: 第 {round_idx}/{total_rounds} 轮{ctx_txt} · 步骤 {step_num}"
                )
                iid = self._path_to_iid(step_path)
                if self.tree.exists(iid):
                    self.tree.selection_set(iid)
                    self.tree.see(iid)

            self._post_ui(_ui_step)

        def _worker() -> None:
            try:
                result = self._runner.run(
                    actions=actions_snapshot,
                    profile=profile,
                    repeat=repeat,
                    start_delay=start_delay,
                    dry_run=dry_run,
                    enable_failsafe=enable_failsafe,
                    enable_takeover=enable_takeover,
                    stop_event=self._stop_event,
                    on_log=on_log,
                    on_tree_step=on_tree_step,
                )
                self._post_ui(lambda r=result: self._on_execution_finished(r))
            except Exception as exc:
                self._post_ui(lambda err=exc: self._on_execution_error(err))

        self._worker_thread = threading.Thread(target=_worker, daemon=True)
        self._worker_thread.start()

    def _restore_after_run(self) -> None:
        self._is_running = False
        try:
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)
            if self._minimized_for_run:
                self._minimized_for_run = False
                self.root.deiconify()
                self.root.lift()
        except tk.TclError:
            pass

    def _on_execution_finished(self, result: WorkflowResult) -> None:
        self._restore_after_run()
        self.status_var.set(f"状态: {result.message}")

    def _on_execution_error(self, exc: Exception) -> None:
        self._restore_after_run()
        msg = f"执行出错: {exc}"
        self.append_log(msg)
        self.status_var.set(f"状态: {msg}")
        if not self._closed:
            messagebox.showerror("执行失败", str(exc), parent=self.root)

    def stop_execution(self) -> None:
        if self._is_running:
            self._stop_event.set()
            self.status_var.set("状态: 正在中止...")
            self.append_log("收到停止请求，正在安全中止...")

    def set_update_source(self, source: str, auto_check: bool | None = None) -> None:
        self._settings["update_source"] = source.strip()
        if auto_check is not None:
            self._settings["auto_check_updates"] = bool(auto_check)
        save_settings(self._settings)
        self._pending_update = None
        try:
            self.update_btn.configure(text="🔄 检查更新", state=tk.NORMAL)
        except tk.TclError:
            pass

    def _on_update_button_click(self) -> None:
        if self._checking_update or self._updating:
            return
        if self._pending_update is not None and self._pending_update.has_update:
            info = self._pending_update
            pkg_label = "免编译热更新 (.zip)" if info.package_type == "patch" else "完整程序更新 (.exe)"
            confirm = messagebox.askyesno(
                "确认更新",
                f"当前版本: v{info.current_version}\n"
                f"最新版本: v{info.latest_version}\n"
                f"更新类型: {pkg_label}\n\n"
                f"更新说明:\n{info.notes or '无'}\n\n"
                "是否立即下载并安装更新？",
                parent=self.root,
            )
            if confirm:
                self.apply_pending_update(restart=True, interactive=True)
            return

        src = str(self._settings.get("update_source", "")).strip()
        if not src:
            self.append_log("尚未配置更新源地址，已打开设置窗口。")
            self.open_settings_dialog()
            return
        self.check_updates_now(interactive=True)

    def check_updates_now(
        self,
        source_override: str | None = None,
        interactive: bool = False,
    ) -> None:
        if self._checking_update or self._updating:
            return
        src = (
            source_override
            if source_override is not None
            else str(self._settings.get("update_source", ""))
        ).strip()
        if not src:
            if interactive:
                messagebox.showinfo("提示", "请先在设置中填写更新源地址。", parent=self.root)
            return

        self._checking_update = True
        try:
            self.update_btn.configure(text="检查中...", state=tk.DISABLED)
            self.status_var.set("状态: 正在检查更新...")
        except tk.TclError:
            pass

        def _worker() -> None:
            try:
                info = check_for_updates(src, current_version=__version__)
                self._post_ui(lambda i=info: self._on_check_finished(i, interactive))
            except Exception as exc:
                self._post_ui(lambda err=exc: self._on_check_failed(err, interactive))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_check_finished(self, info: UpdateInfo, interactive: bool) -> None:
        self._checking_update = False
        if info.has_update:
            self._pending_update = info
            try:
                self.update_btn.configure(text=f"⬆ 更新到 v{info.latest_version}", state=tk.NORMAL)
            except tk.TclError:
                pass
            self.status_var.set(
                f"状态: 发现新版本 v{info.latest_version}，点击右上角按钮即可更新"
            )
            self.append_log(
                f"发现新版本 v{info.latest_version}（当前 v{info.current_version}，类型 {info.package_type}）。"
            )
            if interactive and not self._closed:
                pkg_label = "免编译热更新 (.zip)" if info.package_type == "patch" else "完整程序更新 (.exe)"
                if messagebox.askyesno(
                    "发现新版本",
                    f"发现新版本 v{info.latest_version}（当前 v{info.current_version}）\n"
                    f"更新方式: {pkg_label}\n\n"
                    f"更新说明:\n{info.notes or '无'}\n\n"
                    "是否立即点击下载并更新？",
                    parent=self.root,
                ):
                    self.apply_pending_update(restart=True, interactive=True)
        else:
            self._pending_update = None
            try:
                self.update_btn.configure(text="🔄 检查更新", state=tk.NORMAL)
            except tk.TclError:
                pass
            self.status_var.set(f"状态: 已是最新版本 v{__version__}")
            self.append_log(
                f"检查更新完成：当前 v{__version__} 已是最新版本（远程 v{info.latest_version}）。"
            )
            if interactive and not self._closed:
                messagebox.showinfo(
                    "检查更新",
                    f"当前版本 v{__version__} 已是最新版本！",
                    parent=self.root,
                )

    def _on_check_failed(self, exc: Exception, interactive: bool) -> None:
        self._checking_update = False
        try:
            self.update_btn.configure(text="🔄 检查更新", state=tk.NORMAL)
        except tk.TclError:
            pass
        self.status_var.set("状态: 检查更新失败")
        self.append_log(f"检查更新失败: {exc}")
        if interactive and not self._closed:
            messagebox.showerror("检查更新失败", str(exc), parent=self.root)

    def apply_pending_update(self, restart: bool = True, interactive: bool = False) -> None:
        if self._updating or self._pending_update is None:
            return
        info = self._pending_update
        self._updating = True
        try:
            self.update_btn.configure(text="更新中...", state=tk.DISABLED)
            self.status_var.set(f"状态: 正在下载更新 v{info.latest_version}...")
        except tk.TclError:
            pass

        def _on_progress(done: int, total: int | None) -> None:
            if total and total > 0:
                pct = min(100, int(done * 100 / total))
                txt = f"状态: 正在下载更新 {pct}% ({done // 1024} KB / {total // 1024} KB)"
            else:
                txt = f"状态: 正在下载更新 ({done // 1024} KB)"
            self._post_ui(lambda t=txt: self.status_var.set(t))

        def _worker() -> None:
            try:
                outcome = apply_update(info, restart=restart, on_progress=_on_progress)
                self._post_ui(lambda out=outcome, ver=info.latest_version: self._on_apply_finished(out, ver, interactive))
            except Exception as exc:
                self._post_ui(lambda err=exc, ver=info.latest_version: self._on_apply_failed(err, ver, interactive))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_apply_finished(self, outcome: str, version: str, interactive: bool) -> None:
        self._updating = False
        if outcome in ("restarting_patch", "restarting_exe"):
            self.append_log(f"更新 v{version} 已就绪，正在重启应用...")
            if not self._closed:
                self._on_close()
            return

        self._pending_update = None
        try:
            self.update_btn.configure(text="🔄 检查更新", state=tk.NORMAL)
        except tk.TclError:
            pass
        self.status_var.set(f"状态: 已安装热更新 v{version}")
        self.append_log(f"热更新 v{version} 已安装完成。")
        if interactive and not self._closed:
            messagebox.showinfo("更新完成", f"热更新 v{version} 已安装完成！", parent=self.root)

    def _on_apply_failed(self, exc: Exception, version: str, interactive: bool) -> None:
        self._updating = False
        try:
            self.update_btn.configure(text=f"⬆ 更新到 v{version}", state=tk.NORMAL)
        except tk.TclError:
            pass
        self.status_var.set("状态: 更新失败")
        self.append_log(f"更新失败: {exc}")
        if interactive and not self._closed:
            messagebox.showerror("更新失败", str(exc), parent=self.root)

    def open_settings_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("软件设置与更新")
        dlg.configure(bg=self._palette.bg_canvas)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)
        apply_dwm_window_style(dlg, self._palette)

        frm = ttk.Frame(dlg, style="Canvas.TFrame", padding=16)
        frm.pack(fill=tk.BOTH, expand=True)

        mode_txt = "独立 EXE" if getattr(sys, "frozen", False) else "Python 源码模式"
        patch_txt = "已启用热更新补丁" if is_running_patched() else "内置原始版本"
        ttk.Label(
            frm,
            text=f"当前版本: v{__version__}    运行模式: {mode_txt}（{patch_txt}）",
            style="Canvas.TLabel",
            font=("Microsoft YaHei UI", 10, "bold"),
        ).grid(row=0, column=0, columnspan=3, sticky=tk.W, pady=(0, 12))

        theme_labels = {"system": "跟随系统", "light": "浅色 (Win11)", "dark": "深色 (Win11)"}
        label_to_theme = {v: k for k, v in theme_labels.items()}
        ttk.Label(frm, text="界面主题:", width=12, style="Canvas.TLabel").grid(
            row=1, column=0, sticky=tk.W, pady=4
        )
        theme_var = tk.StringVar(value=theme_labels.get(self._theme_pref, "跟随系统"))
        ttk.Combobox(
            frm,
            textvariable=theme_var,
            values=list(theme_labels.values()),
            state="readonly",
            width=18,
        ).grid(row=1, column=1, sticky=tk.W, pady=4)

        ttk.Label(frm, text="更新源地址:", width=12, style="Canvas.TLabel").grid(
            row=2, column=0, sticky=tk.W, pady=4
        )
        src_var = tk.StringVar(value=str(self._settings.get("update_source", "")))
        src_entry = ttk.Entry(frm, textvariable=src_var, width=46)
        src_entry.grid(row=2, column=1, sticky=tk.EW, pady=4, padx=(0, 6))

        def _pick_dir() -> None:
            chosen = filedialog.askdirectory(parent=dlg, title="选择包含 version.json 的更新文件夹")
            if chosen:
                src_var.set(chosen)

        ttk.Button(frm, text="📂 选择目录", command=_pick_dir).grid(row=2, column=2, pady=4)

        ttk.Label(
            frm,
            text="支持：version.json 网址、github:用户名/仓库名、或本地/局域网共享文件夹路径",
            style="CanvasMuted.TLabel",
        ).grid(row=3, column=1, columnspan=2, sticky=tk.W, pady=(0, 8))

        auto_var = tk.BooleanVar(value=bool(self._settings.get("auto_check_updates", False)))
        auto_chk = tk.Checkbutton(
            frm,
            text="启动时自动检查更新",
            variable=auto_var,
            bg=self._palette.bg_canvas,
            fg=self._palette.fg_primary,
            activebackground=self._palette.bg_canvas,
            activeforeground=self._palette.fg_primary,
            selectcolor=self._palette.bg_input,
        )
        auto_chk.grid(row=4, column=1, sticky=tk.W, pady=(0, 12))

        btn_row = ttk.Frame(frm, style="Canvas.TFrame")
        btn_row.grid(row=5, column=0, columnspan=3, sticky=tk.EW)

        def _apply_dialog_settings() -> None:
            chosen_theme = label_to_theme.get(theme_var.get(), "system")
            self.apply_theme(chosen_theme, persist=False)
            self.set_update_source(src_var.get(), auto_check=auto_var.get())

        def _save() -> None:
            _apply_dialog_settings()
            self.append_log("已保存界面主题与更新设置。")
            dlg.configure(bg=self._palette.bg_canvas)
            auto_chk.configure(
                bg=self._palette.bg_canvas,
                fg=self._palette.fg_primary,
                activebackground=self._palette.bg_canvas,
                activeforeground=self._palette.fg_primary,
                selectcolor=self._palette.bg_input,
            )
            apply_dwm_window_style(dlg, self._palette)
            messagebox.showinfo("已保存", "设置已保存。", parent=dlg)

        def _check_or_apply() -> None:
            _apply_dialog_settings()
            dlg.destroy()
            self._on_update_button_click()

        def _restore_builtin() -> None:
            if not get_patch_dir().exists():
                messagebox.showinfo("提示", "当前未安装热更新补丁，已是内置版本。", parent=dlg)
                return
            if messagebox.askyesno("恢复内置版本", "确定清除热更新补丁并恢复内置版本吗？", parent=dlg):
                clear_patch()
                self.append_log("已清除热更新补丁，重启应用后恢复内置版本。")
                messagebox.showinfo("已清除", "补丁已清除，下次启动将使用内置版本。", parent=dlg)

        ttk.Button(btn_row, text="💾 保存设置", command=_save).pack(side=tk.LEFT, padx=(0, 6))
        action_label = (
            f"⬆ 立即更新 v{self._pending_update.latest_version}"
            if (self._pending_update is not None and self._pending_update.has_update)
            else "🔄 检查更新"
        )
        ttk.Button(
            btn_row,
            text=action_label,
            style="Accent.TButton",
            command=_check_or_apply,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_row, text="↩ 恢复内置版本", command=_restore_builtin).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(btn_row, text="关闭", command=dlg.destroy).pack(side=tk.RIGHT)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

    def _on_startup_mapped(self) -> None:
        self._restore_after_id = None
        if self._closed:
            return
        apply_dwm_window_style(self.root, self._palette)
        if self._restore_maximized:
            try:
                if self.root.state() != "withdrawn":
                    self.root.state("zoomed")
            except tk.TclError:
                pass
        self._apply_pending_paned_ratio()

    def _on_root_configure(self, event: Any) -> None:
        if self._closed or getattr(event, "widget", None) is not self.root:
            return
        try:
            state = self.root.state()
        except tk.TclError:
            return
        if state == "zoomed":
            self._was_maximized = True
        elif state == "normal":
            self._was_maximized = False
            parsed = _parse_tk_geometry(self.root.geometry())
            if parsed is not None:
                w, h, _x, _y = parsed
                if w >= _MIN_WINDOW_WIDTH and h >= _MIN_WINDOW_HEIGHT:
                    self._last_normal_geometry = parsed
                    self._last_normal_size = (w, h)

    def _apply_pending_paned_ratio(self, width_override: int | None = None) -> bool:
        if self._closed or self._pending_paned_ratio is None:
            return False
        try:
            total_w = (
                int(width_override)
                if width_override is not None
                else int(self.main_paned.winfo_width())
            )
        except tk.TclError:
            return False
        if total_w < 300:
            return False
        target = max(180, min(total_w - 180, int(round(total_w * self._pending_paned_ratio))))
        try:
            self.main_paned.sashpos(0, target)
            state = self.root.state()
        except tk.TclError:
            return False
        if (not self._restore_maximized) or state == "zoomed":
            self._pending_paned_ratio = None
            self._restore_maximized = False
        return True

    def _on_paned_configure(self, event: Any) -> None:
        if self._pending_paned_ratio is not None:
            self._apply_pending_paned_ratio(getattr(event, "width", None))

    def _on_paned_release(self, _event: Any) -> None:
        if self._closed or self._pending_paned_ratio is not None:
            return
        try:
            total_w = int(self.main_paned.winfo_width())
            pos = int(self.main_paned.sashpos(0))
        except tk.TclError:
            return
        if total_w >= 200 and 0 < pos < total_w:
            self._last_paned_ratio = round(max(0.15, min(0.85, pos / total_w)), 4)

    def save_window_state(self) -> dict[str, Any] | None:
        """Persist current window dimensions, position, maximized state, and split ratio."""
        try:
            state = self.root.state()
        except tk.TclError:
            state = "normal"

        if state == "zoomed":
            maximized = True
        elif state == "normal":
            maximized = False
        else:
            maximized = self._was_maximized

        geom: tuple[int, int, int, int] | None = None
        if state in ("normal", "withdrawn"):
            try:
                geom = _parse_tk_geometry(self.root.geometry())
            except tk.TclError:
                geom = None
        if geom is None:
            geom = self._last_normal_geometry

        if geom is not None:
            w, h, x, y = geom
        else:
            w, h = self._last_normal_size
            x, y = None, None

        if state in ("normal", "zoomed"):
            try:
                total_w = int(self.main_paned.winfo_width())
                pos = int(self.main_paned.sashpos(0))
                if total_w >= 200 and 0 < pos < total_w:
                    self._last_paned_ratio = round(max(0.15, min(0.85, pos / total_w)), 4)
            except tk.TclError:
                pass

        try:
            screen_w = max(1, int(self.root.winfo_screenwidth()))
            screen_h = max(1, int(self.root.winfo_screenheight()))
        except tk.TclError:
            screen_w, screen_h = 1920, 1080

        window_cfg: dict[str, Any] = {
            "width": w,
            "height": h,
            "screen_width": screen_w,
            "screen_height": screen_h,
            "maximized": maximized,
        }
        if x is not None and y is not None:
            window_cfg["x"] = x
            window_cfg["y"] = y
        if self._last_paned_ratio is not None:
            window_cfg["paned_ratio"] = self._last_paned_ratio

        self._settings["window"] = window_cfg
        try:
            save_settings(self._settings)
        except OSError:
            pass
        return window_cfg

    def shutdown(self) -> None:
        self._closed = True
        self._stop_event.set()
        for after_id in (
            self._poll_after_id,
            self._pick_after_id,
            self._queue_after_id,
            self._auto_update_after_id,
            self._restore_after_id,
        ):
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except tk.TclError:
                    pass
        self._poll_after_id = None
        self._pick_after_id = None
        self._queue_after_id = None
        self._auto_update_after_id = None
        self._restore_after_id = None
        if (
            self._worker_thread is not None
            and self._worker_thread.is_alive()
            and self._worker_thread is not threading.current_thread()
        ):
            self._worker_thread.join(timeout=1.0)

    def _on_close(self) -> None:
        if not self._closed:
            self.save_window_state()
        self.shutdown()
        self.root.destroy()


def run_self_test(out_path: Path | None = None) -> int:
    """Run an automated hidden-Tk + Dry-Run self-test (safe for frozen EXE verification)."""
    dpi = "non-windows"
    dry_run_ok = False
    try:
        if sys.platform == "win32":
            dpi = enable_dpi_awareness()

        root = tk.Tk()
        root.withdraw()
        app = HumanMouseApp(root, dry_run_default=True, enable_live_cursor_poll=False)
        try:
            app.load_template("组合步骤循环示例")
            app.start_execution()
            deadline = time.monotonic() + 5.0
            while app._is_running and time.monotonic() < deadline:
                app.drain_ui_events()
                root.update()
                time.sleep(0.01)
            app.drain_ui_events()
            root.update()

            log_text = app.log_text.get("1.0", tk.END)
            dry_run_ok = (not app._is_running) and ("[演练完成]" in log_text)
        finally:
            app.shutdown()
            root.destroy()

        report = (
            f"frozen={getattr(sys, 'frozen', False)}\n"
            f"version={__version__}\n"
            f"patched={is_running_patched()}\n"
            f"dpi_mode={dpi}\n"
            f"tk_ok=True\n"
            f"dry_run_ok={dry_run_ok}\n"
        )
        if out_path is not None:
            Path(out_path).write_text(report, encoding="utf-8")
        if sys.stdout is not None:
            print(report, end="", flush=True)
        return 0 if dry_run_ok else 1
    except Exception as exc:
        err_report = f"frozen={getattr(sys, 'frozen', False)}\nerror={exc}\n"
        if out_path is not None:
            try:
                Path(out_path).write_text(err_report, encoding="utf-8")
            except OSError:
                pass
        if sys.stderr is not None:
            print(err_report, end="", file=sys.stderr, flush=True)
        return 1


def launch_gui(workflow_path: Path | None = None, dry_run: bool = False) -> int:
    """Initialize DPI awareness and launch the HumanMouse Studio GUI window."""
    if sys.platform == "win32":
        enable_dpi_awareness()
    root = tk.Tk()
    HumanMouseApp(root, initial_workflow=workflow_path, dry_run_default=dry_run)
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch HumanMouse Studio desktop GUI.")
    parser.add_argument("workflow", nargs="?", type=Path, default=None, help="Optional JSON workflow.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Start the GUI with Dry-Run simulation mode enabled by default.",
    )
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--self-test-out", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test(args.self_test_out)
    return launch_gui(workflow_path=args.workflow, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
