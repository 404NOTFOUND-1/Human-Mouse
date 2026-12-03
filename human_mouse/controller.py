"""High-level human-like mouse controller with safety failsafes and workflow runner."""

from __future__ import annotations

import math
import random
import threading
from collections.abc import Callable
from typing import Any

from .backend import MouseBackend, ScreenBounds
from .profiles import HumanProfile, get_profile
from .trajectory import (
    Point,
    clamp_point,
    generate_scroll_plan,
    generate_trajectory,
    generate_typing_plan,
    sample_target_point,
)
from .win32_backend import VK_ESCAPE, WHEEL_DELTA, Win32MouseBackend, resolve_vk

_VALID_BUTTONS = ("left", "right", "middle")


class FailsafeTriggered(RuntimeError):
    """Raised when the user presses the failsafe key or physically takes over the mouse."""


class HumanMouse:
    """Controls the mouse with human-like trajectories, timing, and safety failsafes."""

    def __init__(
        self,
        profile: str | HumanProfile = "normal",
        backend: MouseBackend | None = None,
        failsafe_key: int | None = VK_ESCAPE,
        takeover_threshold_px: float | None = 50.0,
        seed: int | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.profile: HumanProfile = get_profile(profile)
        self.backend: MouseBackend = backend if backend is not None else Win32MouseBackend()
        self.failsafe_key: int | None = failsafe_key
        self.takeover_threshold_px: float | None = takeover_threshold_px
        self.rng: random.Random = random.Random(seed)
        self.stop_event: threading.Event | None = stop_event
        self._held_buttons: set[str] = set()
        self._held_keys: list[int] = []

    def position(self) -> Point:
        """Return the current cursor position."""
        return self.backend.get_cursor_pos()

    def screen_bounds(self) -> ScreenBounds:
        """Return the virtual desktop bounds."""
        return self.backend.get_virtual_bounds()

    def foreground_window_rect(self) -> ScreenBounds | None:
        """Return the active foreground window rectangle, or None if unavailable."""
        return self.backend.get_foreground_window_rect()

    def check_failsafe(self) -> None:
        """Raise FailsafeTriggered if the stop event is set or the abort key is pressed."""
        if self.stop_event is not None and self.stop_event.is_set():
            raise FailsafeTriggered("Stopped by user.")
        if self.failsafe_key is not None and self.backend.is_key_pressed(self.failsafe_key):
            raise FailsafeTriggered(
                f"Failsafe key (VK=0x{self.failsafe_key:02X}) pressed; aborting."
            )

    def _sleep_checked(self, seconds: float) -> None:
        self.check_failsafe()
        if seconds <= 0.0:
            return
        remaining = float(seconds)
        while remaining > 0.0:
            chunk = min(remaining, 0.02)
            self.backend.sleep(chunk)
            remaining -= chunk
            self.check_failsafe()

    @staticmethod
    def _validate_button(button: str) -> str:
        normalized = button.strip().lower()
        if normalized not in _VALID_BUTTONS:
            raise ValueError(
                f"Unsupported button {button!r}. Expected one of: {', '.join(_VALID_BUTTONS)}"
            )
        return normalized

    @staticmethod
    def _validate_xy_pair(x: int | None, y: int | None, label: str = "x/y") -> None:
        if (x is None) != (y is None):
            raise ValueError(f"Both coordinates in {label} must be provided together.")

    def _button_down(self, button: str) -> None:
        self.backend.mouse_down(button)
        self._held_buttons.add(button)

    def _button_up(self, button: str) -> None:
        self._held_buttons.discard(button)
        self.backend.mouse_up(button)

    def _release_all_held_buttons(self) -> None:
        for btn in list(self._held_buttons):
            try:
                self.backend.mouse_up(btn)
            except Exception:
                pass
            finally:
                self._held_buttons.discard(btn)

    def move_to(
        self,
        x: int,
        y: int,
        duration: float | None = None,
        speed: float = 1.0,
        radius: float = 0.0,
        allow_overshoot: bool = True,
    ) -> Point:
        """Move cursor along a curved human-like trajectory to `(x, y)`."""
        self.check_failsafe()
        bounds = self.backend.get_virtual_bounds()
        start = self.backend.get_cursor_pos()
        aimed = sample_target_point(x, y, radius, self.rng)
        target = clamp_point(aimed.x, aimed.y, bounds.as_tuple())
        steps = generate_trajectory(
            start=start,
            end=target,
            profile=self.profile,
            rng=self.rng,
            duration=duration,
            speed=speed,
            allow_overshoot=allow_overshoot,
            bounds=bounds.as_tuple(),
        )

        prev_sent: Point | None = None
        with self.backend.high_res_timer():
            for step in steps:
                self._sleep_checked(step.dt)
                if self.takeover_threshold_px is not None and prev_sent is not None:
                    actual = self.backend.get_cursor_pos()
                    drift = math.hypot(actual.x - prev_sent.x, actual.y - prev_sent.y)
                    if drift > self.takeover_threshold_px:
                        raise FailsafeTriggered(
                            f"Physical mouse takeover detected (moved {drift:.1f}px unexpectedly)."
                        )
                self.backend.move_abs(step.x, step.y)
                prev_sent = Point(step.x, step.y)

        return target

    def move_rel(
        self,
        dx: int,
        dy: int,
        duration: float | None = None,
        speed: float = 1.0,
        radius: float = 0.0,
        allow_overshoot: bool = True,
    ) -> Point:
        """Move cursor relative to its current position by `(dx, dy)`."""
        cur = self.backend.get_cursor_pos()
        return self.move_to(
            cur.x + int(dx),
            cur.y + int(dy),
            duration=duration,
            speed=speed,
            radius=radius,
            allow_overshoot=allow_overshoot,
        )

    def _perform_click(self, button: str, hold_range: tuple[float, float]) -> None:
        self._button_down(button)
        self._sleep_checked(self.rng.uniform(*hold_range))
        self._button_up(button)

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        radius: float = 0.0,
        duration: float | None = None,
        speed: float = 1.0,
    ) -> Point:
        """Optionally move to `(x, y)` and perform a realistic mouse click."""
        self._validate_xy_pair(x, y)
        btn = self._validate_button(button)
        self.check_failsafe()

        target: Point
        if x is not None and y is not None:
            target = self.move_to(x, y, duration=duration, speed=speed, radius=radius)
        else:
            target = self.backend.get_cursor_pos()

        self._sleep_checked(self.rng.uniform(*self.profile.pre_click_pause))
        try:
            self._perform_click(btn, self.profile.click_hold_range)
        finally:
            self._release_all_held_buttons()
        return target

    def double_click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        radius: float = 0.0,
        duration: float | None = None,
        speed: float = 1.0,
    ) -> Point:
        """Optionally move to `(x, y)` and perform a realistic double-click."""
        self._validate_xy_pair(x, y)
        btn = self._validate_button(button)
        self.check_failsafe()

        target: Point
        if x is not None and y is not None:
            target = self.move_to(x, y, duration=duration, speed=speed, radius=radius)
        else:
            target = self.backend.get_cursor_pos()

        self._sleep_checked(self.rng.uniform(*self.profile.pre_click_pause))
        try:
            self._perform_click(btn, self.profile.double_click_hold_range)
            self._sleep_checked(self.rng.uniform(*self.profile.double_click_gap_range))
            self._perform_click(btn, self.profile.double_click_hold_range)
        finally:
            self._release_all_held_buttons()
        return target

    def right_click(
        self,
        x: int | None = None,
        y: int | None = None,
        radius: float = 0.0,
        duration: float | None = None,
        speed: float = 1.0,
    ) -> Point:
        """Convenience wrapper for a right mouse click."""
        return self.click(
            x=x, y=y, button="right", radius=radius, duration=duration, speed=speed
        )

    def middle_click(
        self,
        x: int | None = None,
        y: int | None = None,
        radius: float = 0.0,
        duration: float | None = None,
        speed: float = 1.0,
    ) -> Point:
        """Convenience wrapper for a middle mouse click."""
        return self.click(
            x=x, y=y, button="middle", radius=radius, duration=duration, speed=speed
        )

    def drag_to(
        self,
        x: int,
        y: int,
        start_x: int | None = None,
        start_y: int | None = None,
        button: str = "left",
        duration: float | None = None,
        speed: float = 1.0,
    ) -> Point:
        """Press button (optionally moving to start first), drag smoothly to `(x, y)`, and release."""
        self._validate_xy_pair(start_x, start_y, label="start_x/start_y")
        if speed <= 0.0:
            raise ValueError(f"speed must be positive, got {speed}")
        btn = self._validate_button(button)
        self.check_failsafe()

        if start_x is not None and start_y is not None:
            self.move_to(start_x, start_y, speed=speed, allow_overshoot=False)

        self._sleep_checked(self.rng.uniform(*self.profile.pre_click_pause))
        try:
            self._button_down(btn)
            self._sleep_checked(self.rng.uniform(*self.profile.drag_grab_pause))
            drag_speed = speed / self.profile.drag_speed_factor
            end_pt = self.move_to(
                x, y, duration=duration, speed=drag_speed, allow_overshoot=False
            )
            self._sleep_checked(self.rng.uniform(*self.profile.drag_release_pause))
            self._button_up(btn)
            return end_pt
        finally:
            self._release_all_held_buttons()

    def scroll(
        self,
        clicks: int,
        horizontal: bool = False,
        x: int | None = None,
        y: int | None = None,
    ) -> None:
        """Scroll wheel by `clicks` notches (positive=up/right, negative=down/left)."""
        self._validate_xy_pair(x, y)
        self.check_failsafe()
        if x is not None and y is not None:
            self.move_to(x, y)

        plan = generate_scroll_plan(clicks, self.profile, self.rng, wheel_delta=WHEEL_DELTA)
        with self.backend.high_res_timer():
            for step in plan:
                self._sleep_checked(step.dt)
                self.backend.scroll(step.delta, horizontal=horizontal)

    def pause(self, seconds: float, jitter: float = 0.0) -> float:
        """Pause for `seconds` +/- `jitter`, returning the actual slept duration."""
        if seconds < 0.0 or jitter < 0.0:
            raise ValueError("seconds and jitter must be non-negative.")
        actual = max(0.0, float(seconds) + self.rng.uniform(-jitter, jitter))
        self._sleep_checked(actual)
        return actual

    def _key_down(self, vk: int) -> None:
        self.backend.key_down(vk)
        if vk not in self._held_keys:
            self._held_keys.append(vk)

    def _key_up(self, vk: int) -> None:
        if vk in self._held_keys:
            self._held_keys.remove(vk)
        self.backend.key_up(vk)

    def _release_all_held_keys(self) -> None:
        for vk in reversed(list(self._held_keys)):
            try:
                self.backend.key_up(vk)
            except Exception:
                pass
        self._held_keys.clear()

    def press_key(self, key: str | int, hold: float | None = None) -> None:
        """Press and release a single virtual key with realistic dwell time."""
        vk = resolve_vk(key)
        self.check_failsafe()
        dwell = float(hold) if hold is not None else self.rng.uniform(*self.profile.type_hold_range)
        try:
            self._key_down(vk)
            self._sleep_checked(max(0.0, dwell))
            self._key_up(vk)
        finally:
            self._release_all_held_keys()

    def hotkey(self, *keys: str | int) -> None:
        """Press a key chord (e.g. 'ctrl', 'l') with human stagger and LIFO release."""
        if not keys:
            raise ValueError("hotkey requires at least one key.")
        vks = [resolve_vk(k) for k in keys]
        self.check_failsafe()
        try:
            for idx, vk in enumerate(vks):
                if idx > 0:
                    self._sleep_checked(self.rng.uniform(*self.profile.hotkey_stagger_range))
                self._key_down(vk)
            self._sleep_checked(self.rng.uniform(*self.profile.type_hold_range))
            for idx, vk in enumerate(reversed(vks)):
                if idx > 0:
                    self._sleep_checked(self.rng.uniform(0.012, 0.032))
                self._key_up(vk)
        finally:
            self._release_all_held_keys()

    def type_text(self, text: str, speed: float = 1.0) -> None:
        """Type Unicode text (Chinese, ASCII, symbols) with human-like cadence."""
        self.check_failsafe()
        plan = generate_typing_plan(text, self.profile, self.rng, speed=speed)
        with self.backend.high_res_timer():
            for step in plan:
                self._sleep_checked(step.dt)
                if step.char == "\n":
                    self.press_key("enter", hold=step.hold)
                elif step.char == "\t":
                    self.press_key("tab", hold=step.hold)
                else:
                    self.backend.unicode_down(step.char)
                    try:
                        self._sleep_checked(step.hold)
                    finally:
                        self.backend.unicode_up(step.char)

    def open_url(self, url: str) -> None:
        """Validate URL scheme and open it via the backend."""
        self.check_failsafe()
        cleaned = str(url).strip()
        if not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError(f"URL must start with http:// or https://, got {url!r}")
        self.backend.open_url(cleaned)

    def run_actions(
        self,
        actions: list[dict[str, Any]],
        on_action_start: Callable[[int, dict[str, Any]], None] | None = None,
        on_step_path: Callable[[tuple[int, ...], dict[str, Any], str], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a sequence of declarative action dictionaries (including nested loops)."""
        return self._run_actions_recursive(
            actions=actions,
            on_action_start=on_action_start,
            on_step_path=on_step_path,
            path_prefix=(),
            loop_ctx="",
        )

    def _run_actions_recursive(
        self,
        actions: list[dict[str, Any]],
        on_action_start: Callable[[int, dict[str, Any]], None] | None,
        on_step_path: Callable[[tuple[int, ...], dict[str, Any], str], None] | None,
        path_prefix: tuple[int, ...],
        loop_ctx: str,
    ) -> list[dict[str, Any]]:
        if not isinstance(actions, list):
            raise ValueError("actions must be a list of action objects.")

        results: list[dict[str, Any]] = []
        for idx, item in enumerate(actions):
            if not isinstance(item, dict):
                raise ValueError(f"Action #{idx} must be a JSON object/dict.")
            kind = item.get("action")
            if not isinstance(kind, str) or not kind.strip():
                raise ValueError(f"Action #{idx} is missing a valid 'action' field.")
            kind = kind.strip().lower()

            step_path = path_prefix + (idx,)
            if not path_prefix and on_action_start is not None:
                on_action_start(idx, item)
            if on_step_path is not None:
                on_step_path(step_path, item, loop_ctx)

            if kind == "loop":
                pos = self._execute_loop_action(
                    idx, item, step_path, loop_ctx, on_step_path
                )
            else:
                pos = self._execute_single_action(idx, kind, item)

            results.append(
                {
                    "index": idx,
                    "action": kind,
                    "position": {"x": pos.x, "y": pos.y},
                }
            )
        return results

    def _execute_loop_action(
        self,
        idx: int,
        item: dict[str, Any],
        step_path: tuple[int, ...],
        parent_ctx: str,
        on_step_path: Callable[[tuple[int, ...], dict[str, Any], str], None] | None,
    ) -> Point:
        repeat_raw = item.get("repeat", 1)
        if isinstance(repeat_raw, bool) or not isinstance(repeat_raw, (int, float)):
            raise ValueError(f"Action #{idx} (loop) requires numeric 'repeat'.")
        repeat = int(round(repeat_raw))
        if repeat < 1:
            raise ValueError(f"Action #{idx} (loop) 'repeat' must be >= 1.")

        interval = float(item.get("interval", 0.0) or 0.0)
        jitter = float(item.get("jitter", 0.0) or 0.0)
        if interval < 0.0 or jitter < 0.0:
            raise ValueError(f"Action #{idx} (loop) 'interval' and 'jitter' must be >= 0.")

        sub_actions = item.get("actions")
        if not isinstance(sub_actions, list) or not sub_actions:
            raise ValueError(f"Action #{idx} (loop) requires a non-empty 'actions' list.")

        name = str(item.get("name") or "循环组").strip() or "循环组"
        for iteration in range(1, repeat + 1):
            self.check_failsafe()
            if iteration > 1 and (interval > 0.0 or jitter > 0.0):
                self.pause(interval, jitter=jitter)
            iter_label = f"{name} {iteration}/{repeat}"
            child_ctx = f"{parent_ctx} / {iter_label}" if parent_ctx else iter_label
            self._run_actions_recursive(
                actions=sub_actions,
                on_action_start=None,
                on_step_path=on_step_path,
                path_prefix=step_path,
                loop_ctx=child_ctx,
            )
        return self.position()

    def _require_int(self, item: dict[str, Any], key: str, idx: int) -> int:
        if key not in item or item[key] is None:
            raise ValueError(f"Action #{idx} ({item.get('action')}) requires field {key!r}.")
        val = item[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"Action #{idx} field {key!r} must be numeric, got {val!r}.")
        return int(round(val))

    def _execute_single_action(
        self, idx: int, kind: str, item: dict[str, Any]
    ) -> Point:
        if kind == "move":
            x = self._require_int(item, "x", idx)
            y = self._require_int(item, "y", idx)
            return self.move_to(
                x,
                y,
                duration=item.get("duration"),
                speed=float(item.get("speed", 1.0)),
                radius=float(item.get("radius", 0.0)),
                allow_overshoot=bool(item.get("allow_overshoot", True)),
            )

        if kind == "move_rel":
            dx = self._require_int(item, "dx", idx)
            dy = self._require_int(item, "dy", idx)
            return self.move_rel(
                dx,
                dy,
                duration=item.get("duration"),
                speed=float(item.get("speed", 1.0)),
                radius=float(item.get("radius", 0.0)),
                allow_overshoot=bool(item.get("allow_overshoot", True)),
            )

        if kind in ("click", "double_click", "right_click", "middle_click"):
            x = int(round(item["x"])) if item.get("x") is not None else None
            y = int(round(item["y"])) if item.get("y") is not None else None
            radius = float(item.get("radius", 0.0))
            duration = item.get("duration")
            speed = float(item.get("speed", 1.0))
            if kind == "double_click":
                return self.double_click(
                    x=x,
                    y=y,
                    button=str(item.get("button", "left")),
                    radius=radius,
                    duration=duration,
                    speed=speed,
                )
            default_btn = (
                "right" if kind == "right_click" else "middle" if kind == "middle_click" else "left"
            )
            button = str(item.get("button", default_btn))
            return self.click(
                x=x, y=y, button=button, radius=radius, duration=duration, speed=speed
            )

        if kind == "drag":
            to_x_key = "to_x" if "to_x" in item else "x"
            to_y_key = "to_y" if "to_y" in item else "y"
            to_x = self._require_int(item, to_x_key, idx)
            to_y = self._require_int(item, to_y_key, idx)
            sx_raw = item.get("from_x", item.get("start_x"))
            sy_raw = item.get("from_y", item.get("start_y"))
            sx = int(round(sx_raw)) if sx_raw is not None else None
            sy = int(round(sy_raw)) if sy_raw is not None else None
            return self.drag_to(
                to_x,
                to_y,
                start_x=sx,
                start_y=sy,
                button=str(item.get("button", "left")),
                duration=item.get("duration"),
                speed=float(item.get("speed", 1.0)),
            )

        if kind == "scroll":
            clicks = self._require_int(item, "clicks", idx)
            x = int(round(item["x"])) if item.get("x") is not None else None
            y = int(round(item["y"])) if item.get("y") is not None else None
            self.scroll(
                clicks,
                horizontal=bool(item.get("horizontal", False)),
                x=x,
                y=y,
            )
            return self.position()

        if kind == "pause":
            seconds = float(item.get("seconds", 0.0))
            jitter = float(item.get("jitter", 0.0))
            self.pause(seconds, jitter=jitter)
            return self.position()

        if kind == "type":
            text = item.get("text")
            if not isinstance(text, str):
                raise ValueError(f"Action #{idx} (type) requires a string 'text' field.")
            self.type_text(text, speed=float(item.get("speed", 1.0)))
            return self.position()

        if kind == "press":
            key = item.get("key")
            if key is None:
                raise ValueError(f"Action #{idx} (press) requires field 'key'.")
            hold = item.get("hold")
            self.press_key(key, hold=float(hold) if hold is not None else None)
            return self.position()

        if kind == "hotkey":
            keys = item.get("keys")
            if not isinstance(keys, list) or not keys:
                raise ValueError(f"Action #{idx} (hotkey) requires a non-empty 'keys' list.")
            self.hotkey(*keys)
            return self.position()

        if kind == "open_url":
            url = item.get("url")
            if not isinstance(url, str) or not url.strip():
                raise ValueError(f"Action #{idx} (open_url) requires a non-empty 'url' field.")
            self.open_url(url)
            return self.position()

        raise ValueError(f"Action #{idx} has unsupported action type {kind!r}.")
