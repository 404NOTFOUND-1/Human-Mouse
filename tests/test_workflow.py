"""Unit tests for human_mouse.workflow validation, serialization, and runner."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from human_mouse.backend import DryRunBackend
from human_mouse.trajectory import Point
from human_mouse.workflow import (
    ACTION_SPECS,
    PRESET_TEMPLATES,
    WorkflowRunner,
    format_action_summary,
    load_workflow,
    parse_hotkey_text,
    save_workflow,
    validate_action,
)


class TestWorkflow(unittest.TestCase):
    def test_validate_all_13_action_types_and_loop(self) -> None:
        self.assertEqual(len(ACTION_SPECS), 13)
        samples = [
            {"action": "click", "x": 100, "y": 200, "button": "left", "radius": 3},
            {"action": "double_click", "x": 150, "y": 250},
            {"action": "right_click"},
            {"action": "move", "x": 400, "y": 300, "speed": 1.2},
            {"action": "move_rel", "dx": -50, "dy": 30},
            {"action": "drag", "from_x": 100, "from_y": 100, "to_x": 500, "to_y": 400},
            {"action": "type", "text": "搜索antigravity", "speed": 1.0},
            {"action": "press", "key": "enter"},
            {"action": "hotkey", "keys": ["ctrl", "l"]},
            {"action": "scroll", "clicks": -5, "horizontal": False},
            {"action": "pause", "seconds": 0.5, "jitter": 0.1},
            {"action": "open_url", "url": "https://www.bing.com"},
            {
                "action": "loop",
                "name": "内层循环",
                "repeat": 2,
                "interval": 0.3,
                "jitter": 0.1,
                "actions": [{"action": "pause", "seconds": 0.2}],
            },
        ]
        for raw in samples:
            cleaned = validate_action(raw)
            self.assertEqual(cleaned["action"], raw["action"])
            self.assertTrue(format_action_summary(cleaned))

        # Nested loop up to depth 5 allowed, >5 rejected
        deep: dict[str, object] = {"action": "pause", "seconds": 0.1}
        for _ in range(7):
            deep = {"action": "loop", "repeat": 1, "actions": [deep]}
        with self.assertRaises(ValueError):
            validate_action(deep)

        invalid_cases = [
            {"action": "unknown"},
            {"action": "move", "x": 100},
            {"action": "click", "x": 100},
            {"action": "type", "text": ""},
            {"action": "press", "key": "bad_key_name"},
            {"action": "hotkey", "keys": []},
            {"action": "open_url", "url": "file:///C:/test.txt"},
            {"action": "pause", "seconds": -1},
            {"action": "loop", "repeat": 2, "actions": []},
            {"action": "loop", "repeat": 0, "actions": [{"action": "pause", "seconds": 0.1}]},
        ]
        for bad in invalid_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_action(bad)

    def test_parse_hotkey_text(self) -> None:
        self.assertEqual(parse_hotkey_text("ctrl+l"), ["ctrl", "l"])
        self.assertEqual(parse_hotkey_text("Ctrl, Shift, S"), ["ctrl", "shift", "s"])
        with self.assertRaises(ValueError):
            parse_hotkey_text("")
        with self.assertRaises(ValueError):
            parse_hotkey_text("ctrl+badkey")

    def test_save_and_load_roundtrip_and_sample_file(self) -> None:
        sample_path = Path(__file__).resolve().parent.parent / "examples" / "sample_workflow.json"
        loaded_sample = load_workflow(sample_path)
        self.assertEqual(loaded_sample["profile"], "normal")
        self.assertEqual(len(loaded_sample["actions"]), 6)

        tpl = PRESET_TEMPLATES["打开浏览器搜索 antigravity"]
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "custom.json"
            save_workflow(
                out_path,
                tpl["actions"],
                profile="casual",
                repeat=2,
                start_delay=1.5,
            )
            loaded = load_workflow(out_path)
        self.assertEqual(loaded["profile"], "casual")
        self.assertEqual(loaded["repeat"], 2)
        self.assertEqual(loaded["start_delay"], 1.5)
        self.assertEqual(len(loaded["actions"]), len(tpl["actions"]))

    def test_workflow_runner_loops_callbacks_and_stop_event(self) -> None:
        runner = WorkflowRunner()
        actions = [
            {"action": "open_url", "url": "https://www.bing.com"},
            {"action": "click", "x": 800, "y": 400},
            {"action": "type", "text": "搜索antigravity"},
            {"action": "press", "key": "enter"},
        ]
        backend = DryRunBackend(pos=Point(200, 200))
        steps_seen: list[tuple[int, int, int, int, str]] = []
        logs: list[str] = []

        res = runner.run(
            actions=actions,
            profile="fast",
            repeat=2,
            start_delay=1.0,
            dry_run=True,
            seed=42,
            backend=backend,
            on_log=logs.append,
            on_step=lambda r, tr, i, ti, item: steps_seen.append(
                (r, tr, i, ti, str(item["action"]))
            ),
        )
        self.assertFalse(res.aborted)
        self.assertEqual(res.completed_rounds, 2)
        self.assertEqual(res.executed_actions, 8)
        self.assertEqual(len(steps_seen), 8)
        self.assertGreater(res.dry_run_events, 0)
        self.assertGreater(res.simulated_duration, 0.0)
        self.assertTrue(logs)

        # Mid-run stop_event abort
        stop_ev = threading.Event()
        backend2 = DryRunBackend(pos=Point(100, 100))

        def abort_on_second_step(
            _r: int, _tr: int, action_idx: int, _ti: int, _item: dict[str, object]
        ) -> None:
            if action_idx == 1:
                stop_ev.set()

        res2 = runner.run(
            actions=actions,
            repeat=1,
            dry_run=True,
            stop_event=stop_ev,
            backend=backend2,
            on_step=abort_on_second_step,
        )
        self.assertTrue(res2.aborted)
        self.assertEqual(res2.completed_rounds, 0)

    def test_loop_template_roundtrip_and_runner_paths(self) -> None:
        tpl = PRESET_TEMPLATES["组合步骤循环示例"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "loop_wf.json"
            save_workflow(path, tpl["actions"], profile="normal", repeat=1, start_delay=1.5)
            loaded = load_workflow(path)
        self.assertEqual(len(loaded["actions"]), 4)
        self.assertEqual(loaded["actions"][2]["action"], "loop")

        runner = WorkflowRunner()
        tree_events: list[tuple[tuple[int, ...], str, str]] = []
        res = runner.run(
            actions=loaded["actions"],
            profile="fast",
            repeat=1,
            dry_run=True,
            seed=7,
            on_tree_step=lambda _r, _tr, path_t, item, ctx: tree_events.append(
                (path_t, str(item["action"]), ctx)
            ),
        )
        self.assertFalse(res.aborted)
        # 1 open_url + 1 pause + 3*(click + scroll + pause) + 1 pause = 12 leaf actions
        self.assertEqual(res.executed_actions, 12)
        self.assertIn(((2, 0), "click", "翻页浏览 2/3"), tree_events)


if __name__ == "__main__":
    unittest.main()
