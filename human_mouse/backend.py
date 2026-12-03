"""Abstract mouse backend protocol and dry-run simulation backend."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol

from .trajectory import Point


@dataclass(frozen=True)
class ScreenBounds:
    """Virtual desktop bounding rectangle in physical screen pixels."""

    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width - 1

    @property
    def bottom(self) -> int:
        return self.top + self.height - 1

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)


@dataclass(frozen=True)
class RecordedEvent:
    """Single mouse, keyboard, or timing event recorded by DryRunBackend."""

    kind: str
    timestamp: float
    x: int | None = None
    y: int | None = None
    button: str | None = None
    delta: int | None = None
    duration: float | None = None
    vk: int | None = None
    char: str | None = None
    url: str | None = None


class MouseBackend(Protocol):
    """Protocol implemented by both Win32MouseBackend and DryRunBackend."""

    def get_cursor_pos(self) -> Point: ...

    def get_virtual_bounds(self) -> ScreenBounds: ...

    def get_foreground_window_rect(self) -> ScreenBounds | None: ...

    def move_abs(self, x: int, y: int) -> None: ...

    def mouse_down(self, button: str) -> None: ...

    def mouse_up(self, button: str) -> None: ...

    def scroll(self, delta: int, horizontal: bool = False) -> None: ...

    def key_down(self, vk_code: int) -> None: ...

    def key_up(self, vk_code: int) -> None: ...

    def unicode_down(self, char: str) -> None: ...

    def unicode_up(self, char: str) -> None: ...

    def open_url(self, url: str) -> None: ...

    def is_key_pressed(self, vk_code: int) -> bool: ...

    @contextmanager
    def high_res_timer(self) -> Iterator[None]: ...

    def sleep(self, seconds: float) -> None: ...

    def now(self) -> float: ...


@dataclass
class DryRunBackend:
    """In-memory mouse/keyboard backend for testing, previews, and CI without touching OS input."""

    pos: Point = Point(960, 540)
    bounds: ScreenBounds = ScreenBounds(0, 0, 2160, 1440)
    foreground_rect: ScreenBounds | None = ScreenBounds(160, 80, 1840, 1280)
    realtime: bool = False
    events: list[RecordedEvent] = field(default_factory=list)
    pressed_buttons: set[str] = field(default_factory=set)
    pressed_keys: set[int] = field(default_factory=set)
    sim_time: float = 0.0
    simulated_pressed_keys: set[int] = field(default_factory=set)
    on_step_hook: Callable[[int, DryRunBackend], None] | None = None
    _move_count: int = 0

    def get_cursor_pos(self) -> Point:
        return self.pos

    def get_virtual_bounds(self) -> ScreenBounds:
        return self.bounds

    def get_foreground_window_rect(self) -> ScreenBounds | None:
        return self.foreground_rect

    def move_abs(self, x: int, y: int) -> None:
        self.pos = Point(int(x), int(y))
        self.events.append(
            RecordedEvent(kind="move", timestamp=self.sim_time, x=self.pos.x, y=self.pos.y)
        )
        self._move_count += 1
        if self.on_step_hook is not None:
            self.on_step_hook(self._move_count, self)

    def mouse_down(self, button: str) -> None:
        self.pressed_buttons.add(button)
        self.events.append(
            RecordedEvent(
                kind="down",
                timestamp=self.sim_time,
                x=self.pos.x,
                y=self.pos.y,
                button=button,
            )
        )

    def mouse_up(self, button: str) -> None:
        self.pressed_buttons.discard(button)
        self.events.append(
            RecordedEvent(
                kind="up",
                timestamp=self.sim_time,
                x=self.pos.x,
                y=self.pos.y,
                button=button,
            )
        )

    def scroll(self, delta: int, horizontal: bool = False) -> None:
        kind = "hwheel" if horizontal else "wheel"
        self.events.append(
            RecordedEvent(
                kind=kind,
                timestamp=self.sim_time,
                x=self.pos.x,
                y=self.pos.y,
                delta=int(delta),
            )
        )

    def key_down(self, vk_code: int) -> None:
        vk = int(vk_code)
        self.pressed_keys.add(vk)
        self.events.append(RecordedEvent(kind="key_down", timestamp=self.sim_time, vk=vk))

    def key_up(self, vk_code: int) -> None:
        vk = int(vk_code)
        self.pressed_keys.discard(vk)
        self.events.append(RecordedEvent(kind="key_up", timestamp=self.sim_time, vk=vk))

    def unicode_down(self, char: str) -> None:
        self.events.append(
            RecordedEvent(kind="unicode_down", timestamp=self.sim_time, char=char)
        )

    def unicode_up(self, char: str) -> None:
        self.events.append(
            RecordedEvent(kind="unicode_up", timestamp=self.sim_time, char=char)
        )

    def open_url(self, url: str) -> None:
        self.events.append(
            RecordedEvent(kind="open_url", timestamp=self.sim_time, url=str(url))
        )

    def is_key_pressed(self, vk_code: int) -> bool:
        return vk_code in self.simulated_pressed_keys

    @contextmanager
    def high_res_timer(self) -> Iterator[None]:
        yield

    def sleep(self, seconds: float) -> None:
        if seconds <= 0.0:
            return
        if self.realtime:
            time.sleep(seconds)
        self.sim_time += seconds
        self.events.append(
            RecordedEvent(kind="sleep", timestamp=self.sim_time, duration=seconds)
        )

    def now(self) -> float:
        return self.sim_time
