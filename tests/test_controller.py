"""Unit tests for HumanMouse controller using DryRunBackend (never moves real cursor)."""

from __future__ import annotations

import threading
import unittest

from human_mouse.backend import DryRunBackend
from human_mouse.controller import FailsafeTriggered, HumanMouse
from human_mouse.profiles import PROFILES
from human_mouse.trajectory import Point
from human_mouse.win32_backend import VK_ESCAPE, WHEEL_DELTA


class TestHumanMouseController(unittest.TestCase):
    def test_move_to_and_move_rel(self) -> None:
        backend = DryRunBackend(pos=Point(200, 300))
        mouse = HumanMouse(profile="normal", backend=backend, seed=42)

        end = mouse.move_to(1000, 700)
        self.assertEqual(end, Point(1000, 700))
        self.assertEqual(backend.pos, Point(1000, 700))
        self.assertGreater(backend.sim_time, 0.05)

        end2 = mouse.move_rel(-150, 80)
        self.assertEqual(end2, Point(850, 780))
        self.assertEqual(backend.pos, Point(850, 780))

    def test_click_hold_timing_and_double_click(self) -> None:
        backend = DryRunBackend(pos=Point(500, 500))
        profile = PROFILES["normal"]
        mouse = HumanMouse(profile=profile, backend=backend, seed=11)

        mouse.click(650, 520, button="left")
        downs = [e for e in backend.events if e.kind == "down"]
        ups = [e for e in backend.events if e.kind == "up"]
        self.assertEqual(len(downs), 1)
        self.assertEqual(len(ups), 1)
        self.assertEqual(downs[0].button, "left")
        hold = ups[0].timestamp - downs[0].timestamp
        self.assertGreaterEqual(hold, profile.click_hold_range[0] - 1e-9)
        self.assertLessEqual(hold, profile.click_hold_range[1] + 1e-9)

        backend2 = DryRunBackend(pos=Point(500, 500))
        mouse2 = HumanMouse(profile=profile, backend=backend2, seed=12)
        mouse2.double_click(button="left")
        click_events = [e for e in backend2.events if e.kind in ("down", "up")]
        self.assertEqual([e.kind for e in click_events], ["down", "up", "down", "up"])
        gap = click_events[2].timestamp - click_events[1].timestamp
        self.assertGreaterEqual(gap, profile.double_click_gap_range[0] - 1e-9)
        self.assertLessEqual(gap, profile.double_click_gap_range[1] + 1e-9)

        backend3 = DryRunBackend(pos=Point(300, 300))
        mouse3 = HumanMouse(profile=profile, backend=backend3, seed=13)
        mouse3.right_click()
        self.assertEqual([e.button for e in backend3.events if e.kind == "down"], ["right"])

    def test_drag_to_and_scroll_and_pause(self) -> None:
        backend = DryRunBackend(pos=Point(100, 100))
        mouse = HumanMouse(profile="normal", backend=backend, seed=21)

        final_pt = mouse.drag_to(900, 600, start_x=300, start_y=250)
        self.assertEqual(final_pt, Point(900, 600))
        self.assertEqual(backend.pressed_buttons, set())

        down_idx = next(i for i, e in enumerate(backend.events) if e.kind == "down")
        up_idx = next(i for i, e in enumerate(backend.events) if e.kind == "up")
        drag_moves = [e for e in backend.events[down_idx:up_idx] if e.kind == "move"]
        self.assertGreater(len(drag_moves), 5)

        mouse.scroll(-4)
        wheels = [e for e in backend.events if e.kind == "wheel"]
        self.assertEqual(sum(e.delta or 0 for e in wheels), -4 * WHEEL_DELTA)

        slept = mouse.pause(0.2, jitter=0.05)
        self.assertGreaterEqual(slept, 0.15)
        self.assertLessEqual(slept, 0.25)

    def test_esc_failsafe_during_move_and_drag_releases_button(self) -> None:
        # ESC pressed mid-move
        def trigger_esc_on_step_5(step_num: int, b: DryRunBackend) -> None:
            if step_num == 5:
                b.simulated_pressed_keys.add(VK_ESCAPE)

        backend = DryRunBackend(pos=Point(100, 100), on_step_hook=trigger_esc_on_step_5)
        mouse = HumanMouse(profile="normal", backend=backend, seed=31)
        with self.assertRaises(FailsafeTriggered):
            mouse.move_to(1400, 900)

        # ESC pressed mid-drag must release held mouse button
        def trigger_esc_during_drag(step_num: int, b: DryRunBackend) -> None:
            if "left" in b.pressed_buttons and step_num >= 8:
                b.simulated_pressed_keys.add(VK_ESCAPE)

        backend2 = DryRunBackend(pos=Point(200, 200), on_step_hook=trigger_esc_during_drag)
        mouse2 = HumanMouse(profile="normal", backend=backend2, seed=32)
        with self.assertRaises(FailsafeTriggered):
            mouse2.drag_to(1200, 700)
        self.assertEqual(backend2.pressed_buttons, set())
        self.assertEqual(backend2.events[-1].kind, "up")

    def test_physical_takeover_detection_and_button_release(self) -> None:
        def simulate_user_yank(step_num: int, b: DryRunBackend) -> None:
            if "left" in b.pressed_buttons and step_num >= 6:
                # Jump cursor far away from what script just sent
                b.pos = Point(10, 10)

        backend = DryRunBackend(pos=Point(300, 300), on_step_hook=simulate_user_yank)
        mouse = HumanMouse(
            profile="normal",
            backend=backend,
            takeover_threshold_px=50.0,
            seed=41,
        )
        with self.assertRaises(FailsafeTriggered):
            mouse.drag_to(1400, 900)
        self.assertEqual(backend.pressed_buttons, set())
        self.assertEqual(backend.events[-1].kind, "up")

    def test_run_actions_validation_and_execution(self) -> None:
        backend = DryRunBackend(pos=Point(500, 500))
        mouse = HumanMouse(profile="normal", backend=backend, seed=55)
        summary = mouse.run_actions(
            [
                {"action": "move", "x": 700, "y": 400},
                {"action": "click", "button": "left"},
                {"action": "double_click", "x": 750, "y": 420},
                {"action": "right_click"},
                {"action": "drag", "from_x": 750, "from_y": 420, "to_x": 900, "to_y": 500},
                {"action": "scroll", "clicks": 3},
                {"action": "pause", "seconds": 0.1},
                {"action": "move_rel", "dx": -50, "dy": 25},
            ]
        )
        self.assertEqual(len(summary), 8)
        self.assertEqual(backend.pos, Point(850, 525))
        self.assertEqual(backend.pressed_buttons, set())

        with self.assertRaises(ValueError):
            mouse.run_actions([{"action": "unknown_op"}])

    def test_type_text_press_hotkey_and_failsafe_release(self) -> None:
        backend = DryRunBackend(pos=Point(500, 500))
        mouse = HumanMouse(profile="normal", backend=backend, seed=71)

        mouse.type_text("搜索antigravity")
        u_downs = [e.char for e in backend.events if e.kind == "unicode_down"]
        u_ups = [e.char for e in backend.events if e.kind == "unicode_up"]
        self.assertEqual("".join(c or "" for c in u_downs), "搜索antigravity")
        self.assertEqual(u_downs, u_ups)

        backend.events.clear()
        mouse.press_key("enter")
        self.assertEqual(
            [(e.kind, e.vk) for e in backend.events if e.kind in ("key_down", "key_up")],
            [("key_down", 0x0D), ("key_up", 0x0D)],
        )

        backend.events.clear()
        mouse.hotkey("ctrl", "l")
        chord = [(e.kind, e.vk) for e in backend.events if e.kind in ("key_down", "key_up")]
        self.assertEqual(
            chord,
            [
                ("key_down", 0x11),
                ("key_down", ord("L")),
                ("key_up", ord("L")),
                ("key_up", 0x11),
            ],
        )
        self.assertEqual(backend.pressed_keys, set())

        # Trigger ESC during hotkey sleep after Ctrl is pressed down -> Ctrl must be released
        class EscDuringHotkeyBackend(DryRunBackend):
            def sleep(self, seconds: float) -> None:
                if 0x11 in self.pressed_keys:
                    self.simulated_pressed_keys.add(VK_ESCAPE)
                super().sleep(seconds)

        esc_backend = EscDuringHotkeyBackend()
        esc_mouse = HumanMouse(profile="normal", backend=esc_backend, seed=72)
        with self.assertRaises(FailsafeTriggered):
            esc_mouse.hotkey("ctrl", "l")
        self.assertEqual(esc_backend.pressed_keys, set())

    def test_run_actions_keyboard(self) -> None:
        backend = DryRunBackend(pos=Point(400, 400))
        mouse = HumanMouse(profile="normal", backend=backend, seed=88)
        summary = mouse.run_actions(
            [
                {"action": "hotkey", "keys": ["ctrl", "l"]},
                {"action": "type", "text": "搜索antigravity"},
                {"action": "press", "key": "enter"},
            ]
        )
        self.assertEqual(len(summary), 3)
        typed = "".join(e.char or "" for e in backend.events if e.kind == "unicode_down")
        self.assertEqual(typed, "搜索antigravity")
        self.assertEqual(backend.pressed_keys, set())

    def test_stop_event_open_url_and_on_action_start(self) -> None:
        stop_ev = threading.Event()

        def set_stop_mid_drag(step_num: int, b: DryRunBackend) -> None:
            if "left" in b.pressed_buttons and step_num >= 5:
                stop_ev.set()

        backend = DryRunBackend(pos=Point(200, 200), on_step_hook=set_stop_mid_drag)
        mouse = HumanMouse(profile="normal", backend=backend, stop_event=stop_ev, seed=91)
        with self.assertRaises(FailsafeTriggered):
            mouse.drag_to(1100, 700)
        self.assertEqual(backend.pressed_buttons, set())

        # open_url validation + DryRunBackend recording
        backend2 = DryRunBackend()
        mouse2 = HumanMouse(profile="normal", backend=backend2, seed=92)
        with self.assertRaises(ValueError):
            mouse2.open_url("ftp://invalid.example")

        seen: list[tuple[int, str]] = []
        mouse2.run_actions(
            [
                {"action": "open_url", "url": "https://www.bing.com"},
                {"action": "pause", "seconds": 0.05},
            ],
            on_action_start=lambda idx, item: seen.append((idx, str(item["action"]))),
        )
        self.assertEqual(seen, [(0, "open_url"), (1, "pause")])
        url_events = [e for e in backend2.events if e.kind == "open_url"]
        self.assertEqual([e.url for e in url_events], ["https://www.bing.com"])

    def test_loop_action_nested_and_stop_event(self) -> None:
        backend = DryRunBackend(pos=Point(200, 200))
        mouse = HumanMouse(profile="fast", backend=backend, seed=101)
        paths_seen: list[tuple[tuple[int, ...], str, str]] = []

        actions = [
            {"action": "move", "x": 400, "y": 300},
            {
                "action": "loop",
                "name": "输入循环",
                "repeat": 3,
                "interval": 0.05,
                "jitter": 0.0,
                "actions": [
                    {"action": "click", "x": 500, "y": 400},
                    {"action": "type", "text": "hi"},
                ],
            },
            {"action": "press", "key": "enter"},
        ]

        mouse.run_actions(
            actions,
            on_step_path=lambda p, item, ctx: paths_seen.append((p, str(item["action"]), ctx)),
        )
        # 1 pre-move + 1 loop header + 3*(click + type) + 1 post-press = 9 callbacks
        self.assertEqual(
            paths_seen,
            [
                ((0,), "move", ""),
                ((1,), "loop", ""),
                ((1, 0), "click", "输入循环 1/3"),
                ((1, 1), "type", "输入循环 1/3"),
                ((1, 0), "click", "输入循环 2/3"),
                ((1, 1), "type", "输入循环 2/3"),
                ((1, 0), "click", "输入循环 3/3"),
                ((1, 1), "type", "输入循环 3/3"),
                ((2,), "press", ""),
            ],
        )
        typed = "".join(e.char or "" for e in backend.events if e.kind == "unicode_down")
        self.assertEqual(typed, "hihihi")

        # Abort mid-loop via stop_event
        stop_ev = threading.Event()
        backend2 = DryRunBackend(pos=Point(200, 200))
        mouse2 = HumanMouse(profile="fast", backend=backend2, stop_event=stop_ev, seed=102)
        seen_count = 0

        def _abort_on_second_iter(
            _p: tuple[int, ...], _item: dict[str, object], ctx: str
        ) -> None:
            nonlocal seen_count
            seen_count += 1
            if "2/3" in ctx:
                stop_ev.set()

        with self.assertRaises(FailsafeTriggered):
            mouse2.run_actions(actions, on_step_path=_abort_on_second_iter)
        self.assertEqual(backend2.pressed_buttons, set())
        self.assertLess(seen_count, 9)


if __name__ == "__main__":
    unittest.main()
