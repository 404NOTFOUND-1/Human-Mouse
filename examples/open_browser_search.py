"""Open a browser, move cursor naturally to the address bar/search box, and type text.

Run safely in dry-run mode (no browser launched, no real input):
    python examples/open_browser_search.py --dry-run --seed 42

Run live in your own Windows desktop terminal:
    python examples/open_browser_search.py
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from human_mouse import PROFILES, DryRunBackend, FailsafeTriggered, HumanMouse


def _open_browser(browser: str, url: str) -> None:
    if browser == "default":
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return
        except (AttributeError, OSError):
            webbrowser.open(url, new=2)
            return

    exe = "msedge" if browser == "edge" else "chrome"
    subprocess.Popen(["cmd", "/c", "start", "", exe, url])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Open a browser and type a search query with human-like mouse & keyboard input."
    )
    parser.add_argument("--text", default="搜索antigravity", help="Text to type.")
    parser.add_argument("--url", default="https://www.bing.com", help="URL to open.")
    parser.add_argument(
        "--browser",
        choices=("default", "edge", "chrome"),
        default="default",
        help="Browser to launch (default: system default).",
    )
    parser.add_argument(
        "--wait",
        type=float,
        default=2.5,
        help="Seconds to wait for the browser window to appear (default: 2.5).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="Countdown seconds before starting live actions (default: 1.5).",
    )
    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES),
        default="normal",
        help="Human behavior profile (default: normal).",
    )
    parser.add_argument("--x", type=int, default=None, help="Optional explicit click X.")
    parser.add_argument("--y", type=int, default=None, help="Optional explicit click Y.")
    parser.add_argument(
        "--no-submit",
        action="store_true",
        help="Type the text without pressing Enter.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate without launching a browser or sending real OS input.",
    )
    parser.add_argument("--seed", type=int, default=None, help="Optional RNG seed.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if (args.x is None) != (args.y is None):
        parser.error("--x and --y must be provided together.")

    backend = DryRunBackend() if args.dry_run else None
    mouse = HumanMouse(profile=args.profile, backend=backend, seed=args.seed)

    if not args.dry_run and args.delay > 0.0:
        print(
            f"Starting in {args.delay:.1f}s -> opening {args.browser} ({args.url}) "
            f"[press ESC or yank mouse to abort]..."
        )
        time.sleep(args.delay)

    try:
        if args.dry_run:
            print(f"[DRY-RUN] Would open browser ({args.browser}): {args.url}")
        else:
            _open_browser(args.browser, args.url)

        mouse.pause(max(0.0, args.wait))

        if args.x is not None and args.y is not None:
            target_x, target_y = args.x, args.y
            use_ctrl_l = False
        else:
            rect = mouse.foreground_window_rect() or mouse.screen_bounds()
            target_x = rect.left + int(rect.width * 0.46)
            target_y = rect.top + min(95, max(55, int(rect.height * 0.065)))
            use_ctrl_l = True

        clicked = mouse.click(target_x, target_y, radius=5.0)
        if use_ctrl_l:
            mouse.pause(0.15, jitter=0.04)
            mouse.hotkey("ctrl", "l")

        mouse.pause(0.25, jitter=0.07)
        mouse.type_text(args.text)

        if not args.no_submit:
            mouse.pause(0.30, jitter=0.08)
            mouse.press_key("enter")

        if isinstance(mouse.backend, DryRunBackend):
            b = mouse.backend
            moves = sum(1 for e in b.events if e.kind == "move")
            clicks = sum(1 for e in b.events if e.kind == "down")
            keys = sum(1 for e in b.events if e.kind in ("key_down", "unicode_down"))
            print(
                f"[DRY-RUN] browser-search target=({clicked.x}, {clicked.y}) "
                f"ctrl_l={use_ctrl_l} submit={not args.no_submit} text={args.text!r}"
            )
            print(
                f"  events={len(b.events)} moves={moves} presses={clicks} keys={keys} "
                f"simulated_duration={b.sim_time:.3f}s final_pos=({b.pos.x}, {b.pos.y})"
            )
        else:
            print(
                f"Completed: clicked=({clicked.x}, {clicked.y}), typed={args.text!r}, "
                f"submitted={not args.no_submit}."
            )
        return 0
    except FailsafeTriggered as exc:
        print(f"Aborted safely: {exc}", file=sys.stderr)
        return 130
    except KeyboardInterrupt:
        print("Interrupted by user.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
