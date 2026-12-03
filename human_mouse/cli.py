"""Command-line interface for human_mouse."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from .backend import DryRunBackend, MouseBackend
from .controller import FailsafeTriggered, HumanMouse
from .profiles import PROFILES
from .win32_backend import VK_ESCAPE, Win32MouseBackend


def _build_common_options(parser: argparse.ArgumentParser, suppress_defaults: bool = False) -> None:
    d: dict[str, Any] = {"default": argparse.SUPPRESS} if suppress_defaults else {}

    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES),
        **({"default": "normal"} if not suppress_defaults else d),
        help="Behavior profile (default: normal).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        **({"default": None} if not suppress_defaults else d),
        help="Optional RNG seed for reproducible paths.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        **({"default": False} if not suppress_defaults else d),
        help="Simulate without moving or clicking the real Windows cursor.",
    )
    parser.add_argument(
        "--no-takeover",
        action="store_true",
        **({"default": False} if not suppress_defaults else d),
        help="Disable physical mouse takeover detection.",
    )
    parser.add_argument(
        "--no-failsafe",
        action="store_true",
        **({"default": False} if not suppress_defaults else d),
        help="Disable ESC key failsafe abort.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        **({"default": None} if not suppress_defaults else d),
        help="Countdown delay in seconds before executing live actions.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="human-mouse",
        description="Human-like Windows mouse controller using native SendInput.",
    )
    _build_common_options(parser, suppress_defaults=False)

    sub_common = argparse.ArgumentParser(add_help=False)
    _build_common_options(sub_common, suppress_defaults=True)

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "info",
        parents=[sub_common],
        help="Show DPI awareness status, virtual screen bounds, and cursor position.",
    )

    p_pos = sub.add_parser(
        "pos",
        parents=[sub_common],
        help="Print current cursor coordinates (or watch live with --watch).",
    )
    p_pos.add_argument("--watch", action="store_true", help="Continuously print cursor position.")
    p_pos.add_argument(
        "--interval",
        type=float,
        default=0.1,
        help="Polling interval in seconds for --watch (default: 0.1).",
    )

    p_move = sub.add_parser("move", parents=[sub_common], help="Move cursor to (x, y).")
    p_move.add_argument("x", type=int)
    p_move.add_argument("y", type=int)
    p_move.add_argument("--duration", type=float, default=None)
    p_move.add_argument("--speed", type=float, default=1.0)
    p_move.add_argument("--radius", type=float, default=0.0)

    p_click = sub.add_parser(
        "click",
        parents=[sub_common],
        help="Click at current position or target (x, y).",
    )
    p_click.add_argument("x", nargs="?", type=int, default=None)
    p_click.add_argument("y", nargs="?", type=int, default=None)
    p_click.add_argument("--button", choices=("left", "right", "middle"), default="left")
    p_click.add_argument("--double", action="store_true", help="Perform a double click.")
    p_click.add_argument("--radius", type=float, default=0.0)
    p_click.add_argument("--duration", type=float, default=None)
    p_click.add_argument("--speed", type=float, default=1.0)

    p_drag = sub.add_parser("drag", parents=[sub_common], help="Drag smoothly to (to_x, to_y).")
    p_drag.add_argument("to_x", type=int)
    p_drag.add_argument("to_y", type=int)
    p_drag.add_argument("--from-x", type=int, default=None)
    p_drag.add_argument("--from-y", type=int, default=None)
    p_drag.add_argument("--button", choices=("left", "right", "middle"), default="left")
    p_drag.add_argument("--duration", type=float, default=None)
    p_drag.add_argument("--speed", type=float, default=1.0)

    p_scroll = sub.add_parser("scroll", parents=[sub_common], help="Scroll mouse wheel.")
    p_scroll.add_argument("clicks", type=int, help="Signed wheel notches (positive=up/right).")
    p_scroll.add_argument("--horizontal", action="store_true")
    p_scroll.add_argument("--x", type=int, default=None)
    p_scroll.add_argument("--y", type=int, default=None)

    p_run = sub.add_parser(
        "run", parents=[sub_common], help="Run a JSON workflow file of mouse actions."
    )
    p_run.add_argument("workflow", type=Path, help="Path to workflow JSON file.")

    p_type = sub.add_parser(
        "type", parents=[sub_common], help="Type Unicode text with human-like cadence."
    )
    p_type.add_argument("text", help="Text to type (supports Chinese and ASCII).")
    p_type.add_argument("--speed", type=float, default=1.0)

    p_press = sub.add_parser("press", parents=[sub_common], help="Press and release a single key.")
    p_press.add_argument("key", help="Key name (e.g. enter, tab, esc, a, f5).")

    p_hotkey = sub.add_parser(
        "hotkey", parents=[sub_common], help="Press a key combination (e.g. ctrl l)."
    )
    p_hotkey.add_argument("keys", nargs="+", help="Keys to press simultaneously.")

    sub.add_parser(
        "demo",
        parents=[sub_common],
        help="Run a safe non-clicking curved movement demo near screen center.",
    )

    p_gui = sub.add_parser(
        "gui",
        parents=[sub_common],
        help="Launch the HumanMouse Studio desktop GUI application.",
    )
    p_gui.add_argument(
        "workflow",
        nargs="?",
        type=Path,
        default=None,
        help="Optional workflow JSON file to load on startup.",
    )

    return parser


def _make_backend(dry_run: bool) -> MouseBackend:
    if dry_run:
        return DryRunBackend()
    return Win32MouseBackend()


def _make_controller(args: argparse.Namespace, profile_override: str | None = None) -> HumanMouse:
    backend = _make_backend(args.dry_run)
    return HumanMouse(
        profile=profile_override or args.profile,
        backend=backend,
        failsafe_key=None if args.no_failsafe else VK_ESCAPE,
        takeover_threshold_px=None if args.no_takeover else 50.0,
        seed=args.seed,
    )


def _countdown(delay: float | None, dry_run: bool) -> None:
    if dry_run or delay is None or delay <= 0.0:
        return
    print(f"Starting in {delay:.1f}s (press ESC or move mouse quickly to abort)...")
    time.sleep(delay)


def _print_dry_run_summary(label: str, backend: DryRunBackend) -> None:
    move_count = sum(1 for e in backend.events if e.kind == "move")
    click_count = sum(1 for e in backend.events if e.kind == "down")
    scroll_count = sum(1 for e in backend.events if e.kind in ("wheel", "hwheel"))
    key_count = sum(1 for e in backend.events if e.kind in ("key_down", "unicode_down"))
    print(f"[DRY-RUN] {label}")
    extra = f" keys={key_count}" if key_count else ""
    print(
        f"  events={len(backend.events)} moves={move_count} "
        f"presses={click_count} scrolls={scroll_count}{extra}"
    )
    print(f"  simulated_duration={backend.sim_time:.3f}s final_pos=({backend.pos.x}, {backend.pos.y})")


def _load_workflow(path: Path) -> tuple[str | None, list[dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return None, data
    if isinstance(data, dict) and isinstance(data.get("actions"), list):
        wf_profile = data.get("profile")
        if wf_profile is not None and not isinstance(wf_profile, str):
            raise ValueError("Workflow 'profile' field must be a string.")
        return wf_profile, data["actions"]
    raise ValueError("Workflow JSON must be a list of actions or an object with an 'actions' list.")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "info":
            backend = _make_backend(args.dry_run)
            bounds = backend.get_virtual_bounds()
            dpi_mode = getattr(backend, "dpi_mode", "dry_run")
            print(f"DPI awareness : {dpi_mode}")
            print(
                f"Virtual screen: left={bounds.left}, top={bounds.top}, "
                f"size={bounds.width}x{bounds.height}"
            )
            try:
                pos = backend.get_cursor_pos()
                print(f"Cursor pos    : ({pos.x}, {pos.y})")
            except OSError as exc:
                print(f"Cursor pos    : unavailable ({exc})")
            return 0

        if args.command == "pos":
            backend = _make_backend(args.dry_run)
            if not args.watch:
                pos = backend.get_cursor_pos()
                print(f"{pos.x}, {pos.y}")
                return 0
            last = None
            print("Watching cursor position (Ctrl+C to stop)...")
            while True:
                pos = backend.get_cursor_pos()
                if pos != last:
                    print(f"x={pos.x}, y={pos.y}", flush=True)
                    last = pos
                time.sleep(max(0.02, args.interval))

        if args.command == "gui":
            from .gui import launch_gui

            return launch_gui(args.workflow, dry_run=args.dry_run)

        if args.command == "run":
            wf_profile, actions = _load_workflow(args.workflow)
            # Use workflow profile only when user did not explicitly set --profile
            cli_argv = sys.argv[1:] if argv is None else argv
            profile_explicit = "--profile" in cli_argv
            effective_profile = args.profile if profile_explicit or wf_profile is None else wf_profile
            mouse = _make_controller(args, profile_override=effective_profile)
            _countdown(args.delay, args.dry_run)
            results = mouse.run_actions(actions)
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(
                    f"workflow {args.workflow} ({len(results)} actions, profile={mouse.profile.name})",
                    mouse.backend,
                )
            else:
                pos = mouse.position()
                print(f"Completed {len(results)} actions. Final pos: ({pos.x}, {pos.y})")
            return 0

        mouse = _make_controller(args)

        if args.command == "move":
            _countdown(args.delay, args.dry_run)
            pos = mouse.move_to(
                args.x,
                args.y,
                duration=args.duration,
                speed=args.speed,
                radius=args.radius,
            )
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(f"move -> ({pos.x}, {pos.y})", mouse.backend)
            else:
                print(f"Moved to ({pos.x}, {pos.y})")
            return 0

        if args.command == "click":
            if (args.x is None) != (args.y is None):
                parser.error("click requires both x and y when specifying coordinates.")
            _countdown(args.delay, args.dry_run)
            if args.double:
                pos = mouse.double_click(
                    x=args.x,
                    y=args.y,
                    button=args.button,
                    radius=args.radius,
                    duration=args.duration,
                    speed=args.speed,
                )
            else:
                pos = mouse.click(
                    x=args.x,
                    y=args.y,
                    button=args.button,
                    radius=args.radius,
                    duration=args.duration,
                    speed=args.speed,
                )
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(
                    f"{'double_' if args.double else ''}click ({args.button}) at ({pos.x}, {pos.y})",
                    mouse.backend,
                )
            else:
                print(f"Clicked ({args.button}) at ({pos.x}, {pos.y})")
            return 0

        if args.command == "drag":
            if (args.from_x is None) != (args.from_y is None):
                parser.error("drag requires both --from-x and --from-y together.")
            _countdown(args.delay, args.dry_run)
            pos = mouse.drag_to(
                args.to_x,
                args.to_y,
                start_x=args.from_x,
                start_y=args.from_y,
                button=args.button,
                duration=args.duration,
                speed=args.speed,
            )
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(f"drag ({args.button}) -> ({pos.x}, {pos.y})", mouse.backend)
            else:
                print(f"Dragged ({args.button}) to ({pos.x}, {pos.y})")
            return 0

        if args.command == "scroll":
            if (args.x is None) != (args.y is None):
                parser.error("scroll requires both --x and --y together.")
            _countdown(args.delay, args.dry_run)
            mouse.scroll(args.clicks, horizontal=args.horizontal, x=args.x, y=args.y)
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(
                    f"scroll {args.clicks} ({'horizontal' if args.horizontal else 'vertical'})",
                    mouse.backend,
                )
            else:
                print(f"Scrolled {args.clicks} notches.")
            return 0

        if args.command == "type":
            _countdown(args.delay, args.dry_run)
            mouse.type_text(args.text, speed=args.speed)
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(f"type ({len(args.text)} chars)", mouse.backend)
            else:
                print(f"Typed {len(args.text)} characters.")
            return 0

        if args.command == "press":
            _countdown(args.delay, args.dry_run)
            mouse.press_key(args.key)
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(f"press {args.key}", mouse.backend)
            else:
                print(f"Pressed {args.key}.")
            return 0

        if args.command == "hotkey":
            _countdown(args.delay, args.dry_run)
            mouse.hotkey(*args.keys)
            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary(f"hotkey {'+'.join(args.keys)}", mouse.backend)
            else:
                print(f"Sent hotkey {'+'.join(args.keys)}.")
            return 0

        if args.command == "demo":
            demo_delay = 2.0 if (not args.dry_run and args.delay is None) else args.delay
            _countdown(demo_delay, args.dry_run)
            bounds = mouse.screen_bounds()
            cx = bounds.left + bounds.width // 2
            cy = bounds.top + bounds.height // 2
            dx = max(120, min(320, bounds.width // 6))
            dy = max(90, min(220, bounds.height // 6))
            waypoints = [
                (cx - dx, cy - dy // 2),
                (cx + dx, cy - dy // 2),
                (cx, cy + dy),
                (cx, cy),
            ]
            for wx, wy in waypoints:
                mouse.move_to(wx, wy)
                mouse.pause(0.18, jitter=0.05)

            if isinstance(mouse.backend, DryRunBackend):
                _print_dry_run_summary("demo (non-clicking curved figure)", mouse.backend)
            else:
                print(f"Demo finished safely at ({cx}, {cy}).")
            return 0

        parser.error(f"Unknown command: {args.command}")
        return 2

    except FailsafeTriggered as exc:
        print(f"Aborted: {exc}", file=sys.stderr)
        return 130
    except KeyboardInterrupt:
        print("Interrupted by user.", file=sys.stderr)
        return 130
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
