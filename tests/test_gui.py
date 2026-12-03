"""Hidden-Tk GUI integration smoke tests (never moves real cursor or opens browser)."""

from __future__ import annotations

import gc
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from human_mouse.gui import (
    HumanMouseApp,
    _compute_restored_window_geometry,
    _parse_tk_geometry,
    run_self_test,
)
from human_mouse.updater import get_patch_dir, load_settings
from human_mouse.win11_theme import DARK_PALETTE, LIGHT_PALETTE

ROOT = Path(__file__).resolve().parent.parent
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.make_release import create_release


class TestHumanMouseGUI(unittest.TestCase):
    def tearDown(self) -> None:
        gc.collect()

    def test_gui_customize_save_load_and_dry_run_execution(self) -> None:
        root = tk.Tk()
        root.withdraw()
        app = HumanMouseApp(root, dry_run_default=True, enable_live_cursor_poll=False)
        try:
            # 1. Add a custom click step at explicit coordinates
            app.select_action_type("click")
            app.x_var.set("820")
            app.y_var.set("360")
            app.radius_var.set("5")
            app.add_step_from_form()

            # 2. Add a custom Chinese+ASCII type step
            app.select_action_type("type")
            app.text_var.set("搜索antigravity")
            app.add_step_from_form()

            self.assertEqual(len(app.actions), 2)
            self.assertEqual(app.actions[0]["x"], 820)
            self.assertEqual(app.actions[1]["text"], "搜索antigravity")

            # 3. Update selected step (index 1 is currently selected)
            app.text_var.set("搜索antigravity 定制")
            app.update_selected_from_form()
            self.assertEqual(app.actions[1]["text"], "搜索antigravity 定制")

            # 4. Reorder up and save/load JSON round-trip
            app.move_selected(-1)
            self.assertEqual(app.actions[0]["action"], "type")
            self.assertEqual(app.actions[1]["action"], "click")

            with tempfile.TemporaryDirectory() as tmp:
                wf_path = Path(tmp) / "gui_wf.json"
                app.save_to_file(wf_path)
                app.clear_steps()
                self.assertEqual(len(app.actions), 0)
                app.load_from_file(wf_path)
                self.assertEqual(len(app.actions), 2)

            # 5. Load preset browser template and execute in Dry-Run mode
            app.load_template("打开浏览器搜索 antigravity")
            self.assertEqual(len(app.actions), 7)
            app.dry_run_var.set(True)
            app.start_execution()

            deadline = time.monotonic() + 5.0
            while app._is_running and time.monotonic() < deadline:
                app.drain_ui_events()
                root.update()
                time.sleep(0.01)
            app.drain_ui_events()
            root.update()

            self.assertFalse(app._is_running)
            log_contents = app.log_text.get("1.0", tk.END)
            self.assertIn("[演练完成]", log_contents)
        finally:
            app.shutdown()
            root.destroy()
            del app
            del root
            gc.collect()

    def test_run_self_test_writes_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "self_test.txt"
            code = run_self_test(report_path)
            content = report_path.read_text(encoding="utf-8")
        self.assertEqual(code, 0)
        self.assertIn("tk_ok=True", content)
        self.assertIn("dry_run_ok=True", content)

    def test_gui_group_into_loop_edit_ungroup_and_dry_run(self) -> None:
        root = tk.Tk()
        root.withdraw()
        app = HumanMouseApp(root, dry_run_default=True, enable_live_cursor_poll=False)
        try:
            # 1. Add 3 top-level steps
            app.select_action_type("click")
            app.x_var.set("700")
            app.y_var.set("350")
            app.add_step_from_form()

            app.select_action_type("type")
            app.text_var.set("搜索antigravity")
            app.add_step_from_form()

            app.select_action_type("press")
            app.key_var.set("enter")
            app.add_step_from_form()

            self.assertEqual(len(app.actions), 3)

            # 2. Multi-select steps 2 & 3 (iids "1", "2") and group into a loop
            app.tree.selection_set(("1", "2"))
            loop_path = app.group_selected_into_loop(
                name="输入循环", repeat=3, interval=0.1, jitter=0.0
            )
            self.assertEqual(loop_path, (1,))
            self.assertEqual(len(app.actions), 2)
            self.assertEqual(app.actions[1]["action"], "loop")
            self.assertEqual(len(app.actions[1]["actions"]), 2)
            self.assertTrue(app.tree.exists("1.0"))
            self.assertTrue(app.tree.exists("1.1"))

            # 3. Append a pause directly into the selected loop
            app.tree.selection_set("1")
            app.select_action_type("pause")
            app.seconds_var.set("0.2")
            child_path, _ = app.add_step_to_selected_loop()
            self.assertEqual(child_path, (1, 2))
            self.assertEqual(len(app.actions[1]["actions"]), 3)

            # 4. Update loop repeat from form while preserving children
            app.tree.selection_set("1")
            app.select_action_type("loop")
            app.loop_repeat_var.set("2")
            app.update_selected_from_form()
            self.assertEqual(app.actions[1]["repeat"], 2)
            self.assertEqual(len(app.actions[1]["actions"]), 3)

            # 5. Execute in Dry-Run mode
            app.dry_run_var.set(True)
            app.start_execution()
            deadline = time.monotonic() + 5.0
            while app._is_running and time.monotonic() < deadline:
                app.drain_ui_events()
                root.update()
                time.sleep(0.01)
            app.drain_ui_events()
            root.update()

            self.assertFalse(app._is_running)
            self.assertIn("[演练完成]", app.log_text.get("1.0", tk.END))

            # 6. Ungroup loop back into flat top-level steps
            app.tree.selection_set("1")
            app.ungroup_selected_loop()
            self.assertEqual(len(app.actions), 4)
            self.assertEqual([a["action"] for a in app.actions], ["click", "type", "press", "pause"])
        finally:
            app.shutdown()
            root.destroy()
            del app
            del root
            gc.collect()

    def test_gui_check_and_apply_patch_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            app_dir = tmp_path / "app_data"
            rel_dir = tmp_path / "release"
            create_release(mode="patch", version="9.9.9", out_dir=rel_dir, notes="GUI patch test")

            with mock.patch.dict(os.environ, {"HUMAN_MOUSE_APP_DIR": str(app_dir)}):
                root = tk.Tk()
                root.withdraw()
                app = HumanMouseApp(root, dry_run_default=True, enable_live_cursor_poll=False)
                try:
                    app.set_update_source(str(rel_dir), auto_check=False)
                    app.check_updates_now(interactive=False)

                    deadline = time.monotonic() + 5.0
                    while app._checking_update and time.monotonic() < deadline:
                        app.drain_ui_events()
                        root.update()
                        time.sleep(0.01)
                    app.drain_ui_events()
                    root.update()

                    self.assertFalse(app._checking_update)
                    self.assertIsNotNone(app._pending_update)
                    assert app._pending_update is not None
                    self.assertTrue(app._pending_update.has_update)
                    self.assertIn("9.9.9", app.update_btn.cget("text"))

                    app.apply_pending_update(restart=False, interactive=False)
                    deadline = time.monotonic() + 5.0
                    while app._updating and time.monotonic() < deadline:
                        app.drain_ui_events()
                        root.update()
                        time.sleep(0.01)
                    app.drain_ui_events()
                    root.update()

                    self.assertFalse(app._updating)
                    self.assertTrue((get_patch_dir() / "human_mouse" / "__init__.py").is_file())
                    self.assertIn("热更新 v9.9.9", app.log_text.get("1.0", tk.END))
                finally:
                    app.shutdown()
                    root.destroy()
                    del app
                    del root
                    gc.collect()

    def test_gui_win11_theme_switching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HUMAN_MOUSE_APP_DIR": tmp}):
                root = tk.Tk()
                root.withdraw()
                app = HumanMouseApp(root, dry_run_default=True, enable_live_cursor_poll=False)
                try:
                    app.apply_theme("dark", persist=True)
                    self.assertEqual(app._palette, DARK_PALETTE)
                    self.assertEqual(app.log_text.cget("bg"), DARK_PALETTE.bg_log)
                    self.assertEqual(load_settings()["theme"], "dark")

                    app.apply_theme("light", persist=True)
                    self.assertEqual(app._palette, LIGHT_PALETTE)
                    self.assertEqual(app.log_text.cget("bg"), LIGHT_PALETTE.bg_log)
                    self.assertEqual(load_settings()["theme"], "light")
                finally:
                    app.shutdown()
                    root.destroy()
                    del app
                    del root
                    gc.collect()

    def test_geometry_helpers_parsing_scaling_and_clamping(self) -> None:
        self.assertEqual(_parse_tk_geometry("1120x740+120+80"), (1120, 740, 120, 80))
        self.assertEqual(_parse_tk_geometry("1120x740+-200+80"), (1120, 740, -200, 80))
        self.assertIsNone(_parse_tk_geometry("invalid"))
        self.assertIsNone(_parse_tk_geometry("100x100+0+0"))

        # Default fallback when no saved state exists
        w, h, x, y, max_flag, ratio = _compute_restored_window_geometry(None, 1920, 1080)
        self.assertEqual((w, h, x, y, max_flag, ratio), (1240, 810, None, None, False, None))

        # Exact restoration on same resolution
        saved = {
            "width": 1340,
            "height": 860,
            "x": 120,
            "y": 90,
            "screen_width": 1920,
            "screen_height": 1080,
            "maximized": False,
            "paned_ratio": 0.45,
        }
        self.assertEqual(
            _compute_restored_window_geometry(saved, 1920, 1080),
            (1340, 860, 120, 90, False, 0.45),
        )

        # Proportional scaling when display resolution changes
        w2, h2, x2, y2, max2, ratio2 = _compute_restored_window_geometry(saved, 2560, 1440)
        self.assertEqual((w2, h2), (1787, 1147))
        self.assertIsNone(x2)
        self.assertIsNone(y2)
        self.assertFalse(max2)
        self.assertEqual(ratio2, 0.45)

        # Clamping to min size and dropping off-screen position
        off_screen = {
            "width": 600,
            "height": 400,
            "x": 5000,
            "y": 3000,
            "screen_width": 1920,
            "screen_height": 1080,
            "maximized": True,
            "paned_ratio": 0.95,
        }
        self.assertEqual(
            _compute_restored_window_geometry(off_screen, 1920, 1080),
            (900, 620, None, None, True, 0.85),
        )

    def test_gui_persists_and_restores_window_proportion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HUMAN_MOUSE_APP_DIR": tmp}):
                root1 = tk.Tk()
                root1.withdraw()
                app1 = HumanMouseApp(root1, dry_run_default=True, enable_live_cursor_poll=False)
                try:
                    app1._last_paned_ratio = 0.45
                    with mock.patch.object(root1, "geometry", return_value="1340x860+120+90"):
                        app1._on_close()
                finally:
                    if not app1._closed:
                        app1.shutdown()
                    try:
                        root1.destroy()
                    except tk.TclError:
                        pass
                    del app1
                    del root1

                saved = load_settings()["window"]
                self.assertIsNotNone(saved)
                assert saved is not None
                self.assertEqual(saved["width"], 1340)
                self.assertEqual(saved["height"], 860)
                self.assertEqual(saved["x"], 120)
                self.assertEqual(saved["y"], 90)
                self.assertEqual(saved["paned_ratio"], 0.45)

                root2 = tk.Tk()
                root2.withdraw()
                app2 = HumanMouseApp(root2, dry_run_default=True, enable_live_cursor_poll=False)
                try:
                    root2.update_idletasks()
                    self.assertEqual(root2.geometry(), "1340x860+120+90")
                    self.assertEqual(app2._pending_paned_ratio, 0.45)

                    # Theme persistence must keep saved window layout intact
                    app2.apply_theme("dark", persist=True)
                    self.assertEqual(load_settings()["window"], saved)

                    with mock.patch.object(app2.main_paned, "sashpos") as mock_sashpos:
                        applied = app2._apply_pending_paned_ratio(width_override=1200)
                        self.assertTrue(applied)
                        mock_sashpos.assert_called_once_with(0, 540)
                finally:
                    app2.shutdown()
                    root2.destroy()
                    del app2
                    del root2
                    gc.collect()


if __name__ == "__main__":
    unittest.main()
