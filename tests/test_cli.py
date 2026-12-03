"""Unit tests for human_mouse CLI in dry-run mode (never moves real cursor)."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from human_mouse.backend import DryRunBackend
from human_mouse.cli import main


class TestCLI(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_move_click_drag_scroll_demo_dry_run(self) -> None:
        cases = [
            ["move", "800", "500", "--dry-run", "--seed", "42"],
            ["--dry-run", "--seed", "42", "click", "800", "500", "--double"],
            ["drag", "1100", "650", "--from-x", "400", "--from-y", "300", "--dry-run"],
            ["scroll", "-5", "--dry-run", "--seed", "7"],
            ["demo", "--dry-run", "--seed", "42"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, err = self._run_cli(argv)
                self.assertEqual(code, 0, msg=f"stderr={err}")
                self.assertIn("[DRY-RUN]", out)
                self.assertIn("simulated_duration=", out)

    def test_run_workflow_dry_run(self) -> None:
        workflow = {
            "profile": "casual",
            "actions": [
                {"action": "move", "x": 600, "y": 400},
                {"action": "pause", "seconds": 0.1},
                {"action": "click"},
                {"action": "scroll", "clicks": -2},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            wf_path = Path(tmp) / "wf.json"
            wf_path.write_text(json.dumps(workflow), encoding="utf-8")
            code, out, err = self._run_cli(
                ["run", str(wf_path), "--dry-run", "--seed", "99"]
            )
        self.assertEqual(code, 0, msg=f"stderr={err}")
        self.assertIn("[DRY-RUN]", out)
        self.assertIn("4 actions", out)
        self.assertIn("profile=casual", out)

    def test_invalid_workflow_returns_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf_path = Path(tmp) / "bad.json"
            wf_path.write_text(json.dumps({"actions": [{"action": "bogus"}]}), encoding="utf-8")
            code, _, err = self._run_cli(["run", str(wf_path), "--dry-run"])
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)

    def test_info_handles_unavailable_cursor_gracefully(self) -> None:
        class LockedDesktopBackend(DryRunBackend):
            def get_cursor_pos(self):
                raise OSError(5, "GetCursorPos failed (winerror=5)")

        with mock.patch("human_mouse.cli._make_backend", return_value=LockedDesktopBackend()):
            code, out, err = self._run_cli(["info"])
        self.assertEqual(code, 0, msg=f"stderr={err}")
        self.assertIn("Virtual screen:", out)
        self.assertIn("unavailable", out)

    def test_type_press_hotkey_dry_run(self) -> None:
        cases = [
            ["type", "搜索antigravity", "--dry-run", "--seed", "42"],
            ["press", "enter", "--dry-run"],
            ["hotkey", "ctrl", "l", "--dry-run"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, err = self._run_cli(argv)
                self.assertEqual(code, 0, msg=f"stderr={err}")
                self.assertIn("[DRY-RUN]", out)
                self.assertIn("keys=", out)


if __name__ == "__main__":
    unittest.main()
